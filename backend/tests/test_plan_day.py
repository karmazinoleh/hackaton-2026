"""Юніт-тести багато-якірного планувальника гарячої води (FEATURES E5).

Запуск:  cd backend && .venv/bin/python -m tests.test_plan_day
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import (Base, Device, OptimizerPlan, Room, Rule, Tariff, User)
from app.optimizer.planner import plan_boiler_day

G12W_TARIFFS = [
    ("kwh", 0, 360, 0.45), ("kwh", 360, 1320, 0.85), ("kwh", 1320, 1440, 0.45),
    ("liters", 0, 1440, 0.012),
]
# гіпотетичний план з дешевою пізньою післянею смугою (для вечірнього якоря)
CHEAP_PM_TARIFFS = [
    ("kwh", 0, 360, 0.45), ("kwh", 360, 900, 0.85), ("kwh", 900, 1140, 0.30),
    ("kwh", 1140, 1440, 0.45),
]


def _db(tariffs):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(Room(id=1, home_id=1, name="Bathroom"))
    db.add(Device(id="boiler_bath", room_id=1, type="boiler", name="Бойлер",
                  config={"volume_l": 80, "watts_boost": 2000},
                  state={"power": "on", "mode": "eco", "target_c": 55,
                         "temp_c": 32.0, "power_w": 0, "volume_l": 80}))
    for kind, a, b, p in tariffs:
        db.add(Tariff(kind=kind, starts_min=a, ends_min=b, price=p))
    db.commit()
    return db


def _rule_ids(db):
    return {r.id for r in db.query(Rule).filter(Rule.origin == "optimizer").all()}


def test_g12w_morning_only_evening_honest_no():
    """G12w: ранкове вікно вночі (економія) + вечірній якір чесно відмовляє
    (все вікно 11:45–19:35 у денній смузі 0.85 — змінювати нічого)."""
    db = _db(G12W_TARIFFS)
    plans = plan_boiler_day(db, now=datetime(2026, 12, 4, 3, 0))  # п'ятниця 03:00
    ids = _rule_ids(db)
    assert "optimizer_boiler_2026-12-04_am" in ids
    assert "optimizer_boiler_2026-12-04_pm" not in ids, "вечірній попит у тій самій смузі — не варто"
    assert len(plans) == 1
    # ранкове вікно в ночі, доставка 55 на 07:20
    p = plans[0]
    assert p.window_start.hour < 6
    assert p.expected_saving_pln > 0
    assert "water reaches 54.8" in p.explanation, "доставка запитаної 55°C (±0.25)"


def test_cheap_pm_slot_creates_evening_plan():
    """План з дешевою післянею (0.30 у 15:00–19:00): вечірній якір отримує
    СВОЄ вікно — механізм багато-якірності працює."""
    db = _db(CHEAP_PM_TARIFFS)
    plans = plan_boiler_day(db, now=datetime(2026, 12, 4, 3, 0))
    ids = _rule_ids(db)
    assert "optimizer_boiler_2026-12-04_am" in ids
    assert "optimizer_boiler_2026-12-04_pm" in ids
    assert len(plans) == 2
    pm = plans[1]  # плани повертаються в порядку якорів: am, pm
    # вікно вечірнього підігріву — у дешевій смузі (15:00–19:00)
    assert 15 <= pm.window_start.hour < 19
    assert pm.expected_saving_pln > 0
    # ланцюжок: вечірній план гріє від змішаної-after-душу температури, не від 32
    assert "water reaches 44.8" in pm.explanation, "доставка запитаної 45°C (±0.25)"


def test_day_advance_and_weekend():
    """П'ятниця 20:00 (обидва якорі минули) -> плани на СУБОТУ (душ 09:15)."""
    db = _db(G12W_TARIFFS)
    plans = plan_boiler_day(db, now=datetime(2026, 12, 4, 20, 0))
    ids = _rule_ids(db)
    assert "optimizer_boiler_2026-12-05_am" in ids, "субота: якір вихідного 09:15"
    assert all(pid.startswith("optimizer_boiler_2026-12-05") for pid in ids)
    assert plans[0].window_start.hour < 9  # вікно до 09:15


def test_midday_switch_plans_remaining_anchor():
    """Switch о 15:00: ранковий якір минув — планується лише вечірній (сьогодні)."""
    db = _db(CHEAP_PM_TARIFFS)
    plan_boiler_day(db, now=datetime(2026, 12, 4, 3, 0))   # плани на день
    plans2 = plan_boiler_day(db, now=datetime(2026, 12, 4, 15, 0))
    ids = _rule_ids(db)
    # am-план дня видалено (його якір минув), pm лишається
    assert "optimizer_boiler_2026-12-04_am" not in ids
    assert "optimizer_boiler_2026-12-04_pm" in ids


def test_boiler_ready_no_plans():
    """Бойлер уже на запитаній температурі -> нуль планів (без зайвих слотів)."""
    db = _db(G12W_TARIFFS)
    d = db.query(Device).get("boiler_bath")
    d.state = dict(d.state, temp_c=55.0)
    db.commit()
    plans = plan_boiler_day(db, now=datetime(2026, 12, 4, 3, 0))
    assert plans == [] and _rule_ids(db) == set()


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів багато-якірного планувальника")


if __name__ == "__main__":
    main()
