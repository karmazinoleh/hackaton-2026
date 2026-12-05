"""Оператори умов за типом поля маніфеста (frontend «= > <» і бекенд-валідатор).

Для числових полів доступні всі опи (eq/ne/gt/lt/gte/lte/in); для
string/enum/bool порівняння >,<,≥,≤ заборонені. Оператори зберігаються у
внутрішньому форматі контракту SPEC §6 (eq/gt/…), UI показує символи.

Запуск:  cd backend && .venv/bin/python -m tests.test_ops_by_field_type
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Device, Permission, Room, User
from app.rules.validator import validate_rule


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Room(id=1, home_id=1, name="Kitchen"))
    db.add(Device(id="coffee_kitchen", room_id=1, type="coffee",
                  name="Coffee Maker", config={}, state={}))
    owner = User(id=1, name="owner", display_name="Owner", role="owner")
    db.add(owner)
    db.add(Permission(user_id=1, resource="*", actions=["*"]))
    db.commit()
    return db, owner


def _rule(trigger=None, conditions=None, guard=None):
    return {
        "name": "t", "type": "dynamic",
        "trigger": trigger or {"kind": "time", "cron": "0 9 * * 1-5"},
        "conditions": conditions or [],
        "actions": [{"device": "coffee_kitchen", "action": "turn_off", "params": {}}],
        "context_guard": guard,
    }


def test_numeric_field_allows_all_ops():
    db, user = _db()
    ok, errs = validate_rule(db, _rule(conditions=[
        {"device": "coffee_kitchen", "field": "minutes_left", "op": "gt", "value": 5},
        {"device": "coffee_kitchen", "field": "minutes_left", "op": "lte", "value": 10},
    ]), user)
    assert ok, errs


def test_string_field_rejects_gt():
    """Для string-поля 'drink' порівняння '>' неможливе — ні в умовах, ні в guard."""
    db, user = _db()
    ok, errs = validate_rule(db, _rule(conditions=[
        {"device": "coffee_kitchen", "field": "drink", "op": "gt", "value": "latte"},
    ]), user)
    assert not ok and any("'gt'" in e and "drink" in e for e in errs), errs

    ok, errs = validate_rule(db, _rule(guard={"expect": [
        {"device": "coffee_kitchen", "field": "drink", "op": "gte", "value": "x"},
    ]}), user)
    assert not ok and any("'gte'" in e and "drink" in e for e in errs), errs


def test_string_field_allows_eq_ne_in():
    db, user = _db()
    ok, errs = validate_rule(db, _rule(
        conditions=[{"device": "coffee_kitchen", "field": "drink", "op": "eq", "value": "espresso"}],
        guard={"expect": [{"device": "coffee_kitchen", "field": "power", "op": "ne", "value": "off"}]},
    ), user)
    assert ok, errs


def test_telemetry_trigger_op_checked():
    """Телеметричний тригер перевіряється тим самим правилом типів."""
    db, user = _db()
    trig = {"kind": "telemetry", "device": "coffee_kitchen",
            "field": "drink", "op": "gt", "value": "x"}
    ok, errs = validate_rule(db, _rule(trigger=trig), user)
    assert not ok and any("'gt'" in e and "drink" in e for e in errs), errs
    trig2 = {"kind": "telemetry", "device": "coffee_kitchen",
             "field": "minutes_left", "op": "gte", "value": 3}
    ok, errs = validate_rule(db, _rule(trigger=trig2), user)
    assert ok, errs


def test_unknown_op_rejected():
    db, user = _db()
    ok, errs = validate_rule(db, _rule(conditions=[
        {"device": "coffee_kitchen", "field": "drink", "op": "zz", "value": "x"},
    ]), user)
    assert not ok and any("op is invalid" in e for e in errs), errs


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів операторів за типом поля")


if __name__ == "__main__":
    main()
