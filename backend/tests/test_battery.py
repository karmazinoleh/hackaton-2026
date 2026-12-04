"""Тести домашньої батареї: фізика девайса + планувальник арбітражу (E5).

Запуск:  cd backend && .venv/bin/python -m tests.test_battery
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.devices import REGISTRY
from app.models import Base, Device, Room, Rule, Tariff, User
from app.optimizer.battery_planner import plan_battery_day

G12D_TARIFFS = [
    ("kwh", 0, 360, 0.35), ("kwh", 360, 600, 0.70),
    ("kwh", 600, 1080, 0.95), ("kwh", 1080, 1320, 0.70), ("kwh", 1320, 1440, 0.35),
]
G11_TARIFFS = [("kwh", 0, 1440, 0.78)]


def _battery_device():
    cls = REGISTRY["battery"]
    defaults = cls.manifest["defaults"]["config"]
    return cls("battery_home", "Домашня батарея", 1, dict(defaults), None)


def test_battery_charge_physics():
    """Заряд: power_w>0, kwh_stored росте з η; заповнена — зупиняється."""
    b = _battery_device()
    b.apply_action("set_mode", {"mode": "charge"}, datetime(2026, 12, 4, 4, 0))
    assert b.state["mode"] == "charge" and b.state["power"] == "on"
    b.tick(datetime(2026, 12, 4, 4, 1), 60, 20.0)   # година заряду
    assert b.state["power_w"] == 2500
    # 2500 Вт × 1 год = 2.5 кВт·год × η 0.92 = 2.3 у батарейці
    assert abs(b.state["kwh_stored"] - 2.3) < 0.01


def test_battery_discharge_net_metering():
    """Розряд: power_w ВІДʼЄМНИЙ (нетто для лічильника); порожня — idle."""
    b = _battery_device()
    b.state["kwh_stored"] = 0.5
    b.apply_action("set_mode", {"mode": "discharge"}, datetime(2026, 12, 4, 19, 0))
    b.tick(datetime(2026, 12, 4, 19, 1), 10, 20.0)   # 10 хв: 0.25 кВт·год витікло
    assert b.state["power_w"] == -1500, "розряд зменшує нетто-імпорт дому"
    assert abs(b.state["kwh_stored"] - 0.25) < 0.01
    b.tick(datetime(2026, 12, 4, 19, 11), 10, 20.0)  # ще 10 хв -> порожня
    assert b.state["kwh_stored"] == 0.0
    assert b.state["mode"] == "idle" and b.state["power_w"] == 0


def _db(tariffs):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(Room(id=1, home_id=1, name="Hallway"))
    from app.devices import REGISTRY as R
    cfg = dict(R["battery"].manifest["defaults"]["config"])
    db.add(Device(id="battery_home", room_id=1, type="battery", name="Батарея",
                  config=cfg, state={"power": "on", "mode": "idle",
                                     "kwh_stored": 0.0, "power_w": 0,
                                     "capacity_kwh": cfg["capacity_kwh"]}))
    for kind, a, bnd, p in tariffs:
        db.add(Tariff(kind=kind, starts_min=a, ends_min=bnd, price=p))
    db.commit()
    return db


def test_battery_plan_arbitrage_g12d():
    """G12d: заряд у ночі 0.35, 4 правила (заряд/стоп/розряд/стоп), економія > 0."""
    db = _db(G12D_TARIFFS)
    plans = plan_battery_day(db, now=datetime(2026, 12, 4, 3, 0))
    assert len(plans) == 1
    p = plans[0]
    ids = {r.id for r in db.query(Rule).filter(Rule.origin == "optimizer").all()}
    for suffix in ("charge_on", "charge_off", "discharge_on", "discharge_off"):
        assert f"optimizer_battery_2026-12-04_{suffix}" in ids
    # вікно заряду — вночі (дешева смуга), розряд — з 18:00
    assert p.window_start.hour < 6
    assert p.expected_saving_pln > 0
    assert "η=0.92" in p.explanation, "втрати round-trip у поясненні"


def test_battery_no_arbitrage_flat_plan():
    """G11 однотарифний: заряд і вечір коштують однаково -> без плану."""
    db = _db(G11_TARIFFS)
    plans = plan_battery_day(db, now=datetime(2026, 12, 4, 3, 0))
    assert plans == []
    assert db.query(Rule).filter(Rule.origin == "optimizer").count() == 0


def test_battery_advance_past_peak():
    """Планування о 20:00 (пік минув) -> план на ЗАВТРА."""
    db = _db(G12D_TARIFFS)
    plan_battery_day(db, now=datetime(2026, 12, 4, 3, 0))
    db.query(Rule).delete()
    db.commit()
    plans = plan_battery_day(db, now=datetime(2026, 12, 4, 20, 0))
    ids = {r.id for r in db.query(Rule).filter(Rule.origin == "optimizer").all()}
    assert plans and all("2026-12-05" in i for i in ids)


G12D_SLOTS = [
    {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.35},
    {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.35},
    {"starts_min": 360, "ends_min": 600, "price_pln_kwh": 0.70},
    {"starts_min": 600, "ends_min": 1080, "price_pln_kwh": 0.95},
    {"starts_min": 1080, "ends_min": 1320, "price_pln_kwh": 0.70},
]


def test_simulate_battery_pure():
    """Чиста симуляція (пісочниця): заряд у ночі, база — вечір, економія > 0."""
    from app.optimizer.battery_planner import simulate_battery
    sim = simulate_battery(3.0, 0.92, 2500.0, 5.0, G12D_SLOTS)
    best = sim["best"]
    assert best is not None and best["hhmm"] < "06:00", "заряд у нічній смузі"
    assert sim["kwh"] == 3.26, "3.0 / η 0.92 = 3.26 кВт·год з урахуванням втрат"
    # вечір 18:00-21:00 у G12d — плече 0.70: база = 3.0 кВт·год × 0.70 = 2.10
    assert sim["baseline"]["cost_pln"] == 2.10
    assert sim["saved_pln"] > 0
    assert any("round-trip" in w for w in sim["why"])
    # limit_rel: пізніше 17:00 заряду нема -> шукає з-під нічного слоту лише до межі
    sim2 = simulate_battery(3.0, 0.92, 2500.0, 5.0, G12D_SLOTS, limit_rel=30)
    assert sim2["best"] is None or sim2["best"]["start_rel"] <= 30


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів батареї")


if __name__ == "__main__":
    main()
