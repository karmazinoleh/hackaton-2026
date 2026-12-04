"""Тести планувальника пральної машини (E5): зсуваємий вантаж + гвард-дедуп.

Запуск:  cd backend && .venv/bin/python -m tests.test_washer
"""
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.devices import REGISTRY
from app.models import Base, Device, OptimizerPlan, Room, Rule, Tariff, User
from app.optimizer.washer_planner import plan_washer_day

G12W_TARIFFS = [
    ("kwh", 0, 360, 0.45), ("kwh", 360, 1320, 0.85), ("kwh", 1320, 1440, 0.45),
]
G11_TARIFFS = [("kwh", 0, 1440, 0.78)]


def _db(tariffs):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id=1, name="oleg", display_name="Олег", role="owner"))
    db.add(Room(id=1, home_id=1, name="Bathroom"))
    cfg = dict(REGISTRY["washer"].manifest["defaults"]["config"])
    db.add(Device(id="washer_bath", room_id=1, type="washer", name="Пральна",
                  config=cfg, state={"power": "off", "running": False,
                                     "minutes_left": 0, "power_w": 0,
                                     "last_wash_date": None}))
    for kind, a, b, p in tariffs:
        db.add(Tariff(kind=kind, starts_min=a, ends_min=b, price=p))
    db.commit()
    return db


def test_washer_moves_to_night_slot():
    """Субота 03:00, G12w: прання з 10:30 (0.85) -> нічний слот (0.45)."""
    db = _db(G12W_TARIFFS)
    plans = plan_washer_day(db, now=datetime(2026, 12, 5, 3, 0))  # субота
    assert len(plans) == 1
    p = plans[0]
    rule = db.query(Rule).filter(Rule.id == "optimizer_washer_2026-12-05").one()
    assert rule.actions[0]["action"] == "start_wash"
    # вікно до дедлайну 12:00, старт у ночі
    assert p.window_start.hour < 6 and p.window_end.hour <= 12
    assert p.expected_saving_pln > 0
    assert "замість звичайного 10:30" in p.explanation


def test_washer_weekday_skip():
    """Будень: прання — сценарій вихідного, планувальник мовчить."""
    db = _db(G12W_TARIFFS)
    plans = plan_washer_day(db, now=datetime(2026, 12, 4, 3, 0))  # п'ятниця
    assert plans == []
    assert db.query(Rule).filter(Rule.origin == "optimizer").count() == 0


def test_washer_flat_no_gain():
    """Однотарифний: зсув не економить -> без плану."""
    db = _db(G11_TARIFFS)
    plans = plan_washer_day(db, now=datetime(2026, 12, 5, 3, 0))
    assert plans == []


def test_washer_deadline_passed():
    """Субота 12:30 (дедлайн минув) -> без плану."""
    db = _db(G12W_TARIFFS)
    plans = plan_washer_day(db, now=datetime(2026, 12, 5, 12, 30))
    assert plans == []


def test_washer_dedup_guard():
    """Гвард: start_wash ставить last_wash_date; сценарій не запускає друге."""
    cls = REGISTRY["washer"]
    w = cls("washer_bath", "Пральна", 1, dict(cls.manifest["defaults"]["config"]), None)
    now = datetime(2026, 12, 5, 4, 30)
    w.apply_action("start_wash", {"program_minutes": 90}, now)   # оптимізатор
    assert w.state["last_wash_date"] == "2026-12-05"
    assert w.state["running"] is True
    w.tick(now.replace(minute=31), 90, 20.0)                      # програма пройшла
    assert w.state["running"] is False and w.state["power"] == "off"
    # occupants-гвард: той самий день -> skip (перевіряємо умову гварда напряму)
    assert w.state.get("last_wash_date") == "2026-12-05"


G12W_SLOTS = [
    {"starts_min": 1320, "ends_min": 1440, "price_pln_kwh": 0.45},
    {"starts_min": 0, "ends_min": 360, "price_pln_kwh": 0.45},
    {"starts_min": 360, "ends_min": 1320, "price_pln_kwh": 0.85},
]


def test_simulate_washer_pure():
    """Чиста симуляція (пісочниця): нічний слот проти звички 10:30."""
    from app.optimizer.washer_planner import simulate_washer
    sim = simulate_washer(90, 500.0, 12 * 60, 10 * 60 + 30, G12W_SLOTS)
    best = sim["best"]
    assert best is not None and best["hhmm"] < "06:00", "прання у ночі"
    assert sim["baseline"]["label"].startswith("звичне")
    assert sim["baseline"]["cost_pln"] == 0.64   # 0.75 кВт·год × 0.85
    assert sim["saved_pln"] > 0
    assert any("економія" in w for w in sim["why"])
    # звичка глибоко в ночі -> зсув не дає нічого
    sim2 = simulate_washer(90, 500.0, 12 * 60, 3 * 60, G12W_SLOTS)
    assert sim2["saved_pln"] == 0
    # а звичка «на межі» (05:00) чесно платить за перетин 06:00 — і це видно
    sim3 = simulate_washer(90, 500.0, 12 * 60, 5 * 60, G12W_SLOTS)
    assert sim3["saved_pln"] > 0


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів пральної")


if __name__ == "__main__":
    main()
