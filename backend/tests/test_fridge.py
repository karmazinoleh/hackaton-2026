"""Тести розумного холодильника (A6): фізика, скан/терміни, AI-кухар fallback,
валідація налаштувань (A7).

Запуск:  cd backend && .venv/bin/python -m tests.test_fridge
"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.fridge_chef import draft_meals, slot_for
from app.devices import REGISTRY
from app.devices.base import validate_config_updates
from app.fridge import scan_item, sweep_expiry, inventory
from app.models import Base, Device, FoodItem, FridgeInventory, Room, User

NOW = datetime(2026, 12, 5, 13, 0)


def _fridge():
    cls = REGISTRY["smart_fridge"]
    cfg = dict(cls.manifest["defaults"]["config"])
    return cls("fridge_kitchen", "Розумний холодильник", 1, cfg, None)


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(Room(id=1, home_id=1, name="Kitchen"))
    db.add(Device(id="fridge_kitchen", room_id=1, type="smart_fridge",
                  name="Розумний холодильник",
                  config=dict(REGISTRY["smart_fridge"].manifest["defaults"]["config"]),
                  state={}))
    from app.fridge import FOOD_CATALOG
    for f in FOOD_CATALOG:
        db.add(FoodItem(**f))
    db.commit()
    return db


# ---------- фізика девайса ----------

def test_fridge_cools_with_hysteresis():
    f = _fridge()
    f.state["temp_c"] = 9.0
    f.tick(NOW, 1, 22.0)
    assert f.state["power_w"] == f.config["watts_cool"], "компресор надривається"
    assert f.state["temp_c"] < 9.0
    # домотали до цілі -> компресор у паузі, лише standby
    f.state["temp_c"] = 3.0
    f.tick(NOW, 1, 22.0)
    assert f.state["power_w"] == f.config["standby_w"]


def test_fridge_door_open_costs_energy():
    f = _fridge()
    f.apply_action("door_open", {}, NOW)
    assert f.state["door"] == "open"
    t0 = f.state["temp_c"]
    f.tick(NOW, 30, 22.0)   # півгодини з відчиненими дверима
    assert f.state["door_minutes"] == 30
    assert f.state["temp_c"] > t0, "тепло проникає всередину"
    assert f.state["power_w"] > f.config["standby_w"]
    f.apply_action("door_close", {}, NOW)
    assert f.state["door_minutes"] == 0.0


def test_fridge_eco_mode_shifts_target():
    f = _fridge()
    f.apply_action("set_mode", {"mode": "eco"}, NOW)
    assert f._eff_target() == f.state["target_c"] + f.config["eco_offset_c"]
    f.apply_action("set_mode", {"mode": "vacation"}, NOW)
    assert f._eff_target() == f.config["vacation_target_c"]


# ---------- скан / інвентар / терміни ----------

def test_scan_adds_and_deduplicates():
    db = _db()
    item = scan_item(db, "fridge_kitchen", "smarthome:food:milk", 2, NOW)
    assert item["name"] == "Молоко" and item["qty"] == 2
    assert item["days_left"] == 7.0, "термін = shelf_life від моменту скану"
    # повторний скан = дозакладка того ж активного запису
    item2 = scan_item(db, "fridge_kitchen", "smarthome:food:milk", 1, NOW)
    assert item2["qty"] == 3 and item2["id"] == item["id"]


def test_scan_unknown_code_raises():
    db = _db()
    try:
        scan_item(db, "fridge_kitchen", "smarthome:food:unicorn", 1, NOW)
        raise AssertionError("мав бути KeyError")
    except KeyError:
        pass


def test_expiry_sweep_marks_expired():
    db = _db()
    scan_item(db, "fridge_kitchen", "smarthome:food:salmon", 1,
              NOW - timedelta(days=3))   # лосось: 2 доби терміну
    expired = sweep_expiry(db, NOW)
    assert len(expired) == 1 and expired[0]["status"] == "expired"
    # active інвентар більше не містить лосося
    names = [i["name"] for i in inventory(db, "fridge_kitchen", NOW)]
    assert "Лосось (стейк)" not in names


def test_expires_soon_flag():
    db = _db()
    scan_item(db, "fridge_kitchen", "smarthome:food:berries", 1,
              NOW - timedelta(days=2))   # 3 доби терміну -> 1 лишилось
    # дні до кінця терміну рахуємо від ПОТОЧНОГО віртуального часу
    item = inventory(db, "fridge_kitchen", NOW)[0]
    assert item["days_left"] == 1.0 and item["expires_soon"] is True


# ---------- AI-кухар: слоти + детермінований fallback ----------

def test_slot_for_time_of_day():
    assert slot_for(datetime(2026, 12, 5, 8, 0)) == "breakfast"
    assert slot_for(datetime(2026, 12, 5, 13, 0)) == "lunch"
    assert slot_for(datetime(2026, 12, 5, 19, 0)) == "dinner"
    assert slot_for(datetime(2026, 12, 5, 23, 0)) == "snack"


def test_draft_meals_match_inventory():
    items = [
        {"category": "eggs", "expires_soon": False},
        {"category": "dairy", "expires_soon": True},
        {"category": "grain", "expires_soon": False},
    ]
    meals = draft_meals(items, "breakfast", "none", 3)
    assert any("Сирники" in m["title"] for m in meals)
    # пріоритет: сирники гасять dairy, що скоро псуватиметься
    assert meals[0]["uses_expiring_soon"] is True


def test_draft_meals_diet_filters():
    items = [{"category": c, "expires_soon": False}
             for c in ("meat", "fish", "veg", "grain")]
    veg = draft_meals(items, "dinner", "vegetarian", 5)
    assert all("Куриця" not in m["title"] for m in veg), "мясо відсіяно"
    vegan = draft_meals(items, "dinner", "vegan", 5)
    assert all("Паста з тунцем" not in m["title"] for m in vegan)
    # без дієти — м'ясні страви доступні
    omnivore = draft_meals(items, "dinner", "none", 5)
    assert any("Куриця" in m["title"] for m in omnivore)


def test_draft_meals_empty_fridge():
    assert draft_meals([], "lunch", "none", 3) == []


# ---------- валідація налаштувань (A7) ----------

def test_config_validation_ok():
    m = REGISTRY["smart_fridge"].manifest
    clean, errors = validate_config_updates(
        m, {"watts_cool": 200, "diet": "vegan", "auto_suggest": False})
    assert errors == [] and clean["watts_cool"] == 200.0
    assert clean["diet"] == "vegan" and clean["auto_suggest"] is False


def test_config_validation_rejects_garbage():
    m = REGISTRY["smart_fridge"].manifest
    clean, errors = validate_config_updates(
        m, {"watts_cool": 99999, "diet": "keto", "hack_the_planet": 1,
            "auto_suggest": "так"})
    assert clean == {}
    assert len(errors) == 4, "межа + невідомий enum + невідомий ключ + не bool"


def test_config_validation_unknown_key_on_settingless_type():
    m = REGISTRY["smart_lock"].manifest   # без секції settings
    clean, errors = validate_config_updates(m, {"anything": 1})
    assert clean == {} and errors


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів холодильника")


if __name__ == "__main__":
    main()
