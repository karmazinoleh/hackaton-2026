"""Тести N5 (issue #44): імпорт типу девайса через JSON-маніфест.

Три рівні механізму:
  1) детермінована валідація маніфеста (manifest_schema) — форма,
     дублікати type_id, посилання actions→state;
  2) generic-фізика (GenericDevice: switch/sensor) + динамічна реєстрація
     (make_dynamic_class/load_imported) — усі споживачі бачать тип одразу;
  3) інвентар: підключення/переміщення (коментар #44 — фізичний переїзд
     відбивається в кімнатах)/відключення інстансів + валідатор правил
     працює з імпортованим типом БЕЗ змін.

Запуск:  cd backend && .venv/bin/python -m tests.test_device_types
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.devices import REGISTRY, build, manifests
from app.devices.base import validate_config_updates
from app.devices.inventory import (InventoryError, create_device, move_device,
                                   remove_device)
from app.devices.manifest_schema import normalize, validate_manifest
from app.devices.registry import load_imported, make_dynamic_class, remove_dynamic
from app.models import (Base, Device, DeviceType, Permission, Room, Rule, User)
from app.rules.validator import validate_rule

NOW = datetime(2026, 12, 5, 12, 0)

# валідний маніфест «Теплова завіса над дверима» — приклад з issue #44
HEAT_CURTAIN = {
    "type_id": "heat_curtain",
    "display": "Heat curtain",
    "icon": "🔥",
    "physics": "generic_switch",
    "state": {
        "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
        "level": {"type": "number", "min": 1, "max": 3, "label": "Heat level"},
    },
    "actions": {
        "set_level": {"params": {"level": {"type": "number", "min": 1, "max": 3}}},
    },
    "telemetry": ["level"],
    "defaults": {"config": {}},
}


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(User(id=3, name="mark", display_name="Марк", role="guest"))
    db.add(Permission(user_id=1, resource="*", actions=["*"]))
    db.add(Room(id=1, home_id=1, name="Hallway"))
    db.add(Room(id=2, home_id=1, name="Bedroom"))
    db.commit()
    return db


# ---------- 1) валідація маніфеста ----------

def test_valid_switch_manifest_normalizes():
    clean, errors = validate_manifest(HEAT_CURTAIN, taken_ids=set())
    assert errors == [], errors
    # normalize чесно доповнив generic-фізикою:
    assert clean["state"]["power"]["values"] == ["on", "off"]
    assert "power_w" in clean["state"]
    assert "turn_on" in clean["actions"] and "turn_off" in clean["actions"]
    assert clean["settings"]["watts_on"]["max"] == 15000
    assert clean["defaults"]["config"]["watts_on"] == 100.0


def test_valid_sensor_manifest():
    clean, errors = validate_manifest({
        "type_id": "co2_basement", "display": "CO₂ basement",
        "physics": "generic_sensor",
        "state": {"co2_ppm": {"type": "number", "min": 0, "max": 5000,
                              "readonly": True, "label": "CO₂ ppm"}},
        "actions": {"set_co2_ppm": {"params": {"co2_ppm": {"type": "number",
                                                          "min": 0, "max": 5000}}}},
        "telemetry": ["co2_ppm"],
    }, taken_ids=set())
    assert errors == [], errors
    # сенсор НЕ отримує power/turn_on — фізика інша
    assert "power" not in clean["state"] and "turn_on" not in clean["actions"]


def test_duplicate_type_id_rejected():
    # дублікат вбудованого типу
    clean, errors = validate_manifest({**HEAT_CURTAIN, "type_id": "light"},
                                      taken_ids={"light"})
    assert clean is None and any("already exists" in e for e in errors)
    # дублікат вже імпортованого
    clean, errors = validate_manifest(HEAT_CURTAIN, taken_ids={"heat_curtain"})
    assert clean is None and any("already exists" in e for e in errors)


def test_missing_or_bad_required_fields():
    cases = [
        ({}, "type_id"),                                # порожній маніфест
        ({**HEAT_CURTAIN, "type_id": "1bad"}, "type_id"),
        ({**HEAT_CURTAIN, "display": ""}, "display"),
        ({**HEAT_CURTAIN, "physics": "real_magic"}, "physics"),
        ({**HEAT_CURTAIN, "state": {}}, "state"),
        ({**HEAT_CURTAIN, "actions": {}}, "actions"),
    ]
    for manifest, field in cases:
        clean, errors = validate_manifest(manifest, taken_ids=set())
        assert clean is None and any(e.startswith(field) for e in errors), \
            (field, errors)


def test_action_to_state_reference():
    """set_<field> без відповідного поля state → людська помилка."""
    bad = {**HEAT_CURTAIN, "actions": {"set_speed": {
        "params": {"speed": {"type": "number", "min": 0, "max": 10}}}}}
    _, errors = validate_manifest(bad, taken_ids=set())
    assert any("state.speed" in e for e in errors), errors
    # невідома дія для generic-фізики
    bad2 = {**HEAT_CURTAIN, "actions": {"grill": {"params": {}}}}
    _, errors = validate_manifest(bad2, taken_ids=set())
    assert any("generic devices support" in e for e in errors), errors


def test_field_schema_errors():
    _, errors = validate_manifest({**HEAT_CURTAIN, "state": {
        "mode": {"type": "enum", "values": []}}}, taken_ids=set())
    assert any("enum requires" in e for e in errors), errors
    _, errors = validate_manifest({**HEAT_CURTAIN, "state": {
        "t": {"type": "number", "min": 5, "max": 1}}}, taken_ids=set())
    assert any("'min'" in e for e in errors), errors
    _, errors = validate_manifest({**HEAT_CURTAIN,
                                  "telemetry": ["nope"]}, taken_ids=set())
    assert any("'nope'" in e for e in errors), errors
    _, errors = validate_manifest({**HEAT_CURTAIN, "defaults": {
        "config": {"watts_on": 1, "unknown_key": 2}}}, taken_ids=set())
    assert any("unknown_key" in e for e in errors), errors


# ---------- 2) generic-фізика + динамічна реєстрація ----------

def _cls(db=None):
    row = DeviceType(type_id="heat_curtain", display="Heat curtain", icon="🔥",
                     physics="generic_switch", manifest=HEAT_CURTAIN)
    clean, _ = validate_manifest(row.manifest, taken_ids={"x"})
    row.manifest = clean
    return make_dynamic_class(row)


def test_generic_switch_physics():
    cls = _cls()
    dev = cls("heat_hall", "Heat curtain", 1,
              dict(cls.manifest["defaults"]["config"]), None)
    assert dev.state["power"] == "off" and dev.state["power_w"] == 0.0
    dev.apply_action("turn_on", {}, NOW)
    assert dev.state["power"] == "on"
    assert dev.state["power_w"] == 100.0, "watts_on дефолт"
    dev.apply_action("set_level", {"level": 2}, NOW)
    assert dev.state["level"] == 2.0
    dev.apply_action("set_level", {"level": 99}, NOW)
    assert dev.state["level"] == 3.0, "кламп по max зі схеми поля"
    dev.apply_action("turn_off", {}, NOW)
    dev.tick(NOW, 1, 20.0)
    assert dev.state["power_w"] == 0.0


def test_generic_sensor_static():
    row = DeviceType(type_id="co2_basement", display="CO₂", icon="🧪",
                     physics="generic_sensor", manifest=None)
    clean, _ = validate_manifest({
        "type_id": "co2_basement", "display": "CO₂", "physics": "generic_sensor",
        "state": {"co2_ppm": {"type": "number", "min": 0, "max": 5000,
                              "readonly": True}},
        "actions": {"set_co2_ppm": {"params": {"co2_ppm": {"type": "number",
                                                            "min": 0, "max": 5000}}}},
        "telemetry": ["co2_ppm"]}, taken_ids=set())
    row.manifest = clean
    cls = make_dynamic_class(row)
    dev = cls("co2_base", "CO₂ basement", 1, {}, None)
    assert dev.state["co2_ppm"] == 0.0
    dev.apply_action("set_co2_ppm", {"co2_ppm": 800}, NOW)
    dev.tick(NOW, 60, 20.0)
    assert dev.state["co2_ppm"] == 800.0, "сенсор-заглушка: значення статичне"


def test_registry_and_load_imported():
    db = _db()
    clean, _ = validate_manifest(HEAT_CURTAIN, taken_ids={"x"})
    db.add(DeviceType(type_id="heat_curtain", display="Heat curtain", icon="🔥",
                      physics="generic_switch", manifest=clean,
                      source="import", created_by=1, created_at=NOW))
    db.commit()
    n = load_imported(db)
    assert n == 1 and "heat_curtain" in REGISTRY
    # усі споживачі бачать тип так само, як вбудований:
    assert "heat_curtain" in manifests()
    assert REGISTRY["heat_curtain"].capability()["actions"]["turn_on"]["params"] == {}
    # вбудований тип не перетирається повторним load
    load_imported(db)
    assert REGISTRY["light"].__name__ != "heat_curtain"
    assert remove_dynamic("heat_curtain") is True
    assert remove_dynamic("light") is False, "вбудовані недоторканні"


# ---------- 3) інвентар: підключення / переїзд / відключення ----------

def test_create_move_remove_device():
    db = _db()
    row = create_device(db, "light", "Test lamp", 1, NOW)
    assert row.config, "конфіг з defaults маніфеста"
    ev = db.query(Device).get(row.id)
    assert ev.type == "light"
    # дублікат id
    try:
        create_device(db, "light", "Test lamp", 1, NOW, device_id=row.id)
        raise AssertionError("мало бути 409")
    except InventoryError as e:
        assert e.status == 409
    # фізичний переїзд (коментар #44): кімната змінюється + EventLog kind=move
    moved, old = move_device(db, row.id, 2, NOW)
    assert moved.room_id == 2 and old == 1
    from app.models import EventLog
    logs = db.query(EventLog).filter(EventLog.device_id == row.id).all()
    assert any(e.kind == "create" for e in logs)
    assert any(e.kind == "move" and e.payload.get("from_room") == 1
               and e.payload.get("to_room") == 2 for e in logs)
    # відключення: активне правило блокує
    db.add(Rule(id="r1", home_id=1, name="Lamp off", type="mandatory",
                origin="user", created_by=1,
                trigger={"kind": "time", "cron": "0 23 * * *"},
                actions=[{"device": row.id, "action": "turn_off", "params": {}}]))
    db.commit()
    try:
        remove_device(db, row.id, NOW)
        raise AssertionError("мало бути 409: правило посилається")
    except InventoryError as e:
        assert "r1" in e.message
    db.query(Rule).get("r1").is_active = False
    db.commit()
    removed = remove_device(db, row.id, NOW)
    assert removed.id == row.id
    assert db.query(Device).get(row.id) is None


def test_move_to_same_room_rejected():
    db = _db()
    row = create_device(db, "light", "Lamp", 1, NOW)
    try:
        move_device(db, row.id, 1, NOW)
        raise AssertionError("мало бути 400: вже в цій кімнаті")
    except InventoryError as e:
        assert e.status == 400


# ---------- 4) правила з імпортованим типом — валідатор без змін ----------

def test_validator_accepts_imported_type():
    db = _db()
    clean, _ = validate_manifest(HEAT_CURTAIN, taken_ids={"x"})
    db.add(DeviceType(type_id="heat_curtain", display="Heat curtain", icon="🔥",
                      physics="generic_switch", manifest=clean, source="import",
                      created_by=1, created_at=NOW))
    db.commit()
    load_imported(db)
    row = create_device(db, "heat_curtain", "Door heat curtain", 1, NOW)
    owner = db.get(User, 1)
    rule = {"name": "Curtain on at morning", "type": "mandatory",
            "trigger": {"kind": "time", "cron": "0 7 * * *"},
            "actions": [{"device": row.id, "action": "turn_on", "params": {}}]}
    ok, errors = validate_rule(db, rule, owner)
    assert ok, errors
    # невідома дія відсікається валідатором так само, як для вбудованих
    bad = {"name": "Bad", "type": "mandatory",
           "trigger": {"kind": "time", "cron": "0 7 * * *"},
           "actions": [{"device": row.id, "action": "grill", "params": {}}]}
    ok2, errors2 = validate_rule(db, bad, owner)
    assert not ok2 and any("not available" in e for e in errors2), errors2
    # RBAC: гість без прав на хол отримує помилку валідатора
    guest = db.get(User, 3)
    ok3, errors3 = validate_rule(db, rule, guest)
    assert not ok3 and any("RBAC" in e for e in errors3), errors3


def test_settings_validate_on_imported():
    """⚙-кастомізація (A9) працює і для імпортованих: validate_config_updates
    читає ту саму секцію settings."""
    cls = _cls()
    clean, errors = validate_config_updates(cls.manifest,
                                            {"watts_on": 2000, "standby_w": 5})
    assert errors == [] and clean["watts_on"] == 2000.0
    _, errors = validate_config_updates(cls.manifest, {"watts_on": "сміття"})
    assert errors


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів імпорту типів девайсів (N5)")


if __name__ == "__main__":
    main()
