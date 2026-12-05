"""Юніт-тести бенчмарку планів (in-memory SQLite, без LLM). Див. FEATURES E1.

Запуск:  cd backend && .venv/bin/python -m tests.test_benchmark
"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.economy.benchmark import benchmark, plan_cost
from app.models import Base, ProviderPlan, ResourceUsage
from app.seed import seed_economy


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    return db


def _fact_rows(db, days: int = 2) -> None:
    """Профіль «як у демо-домі»: бойлер вночі, дрібниці в плече ранку/вечору.

    Тотал дому (device_id=None) + по-девайсні рядки-приманкою: бенчмарк мусить
    рахувати лише по тотальних рядах, інакше задвоєння.
    """
    day0 = datetime(2026, 12, 1)
    for d in range(days):
        for hour, amount in ((3, 3.0), (7, 0.2), (19, 0.3)):   # ніч/ранок/вечір
            ts = day0.replace(hour=hour) + timedelta(days=d)
            db.add(ResourceUsage(ts=ts, device_id=None, kind="kwh", amount=amount,
                                 cost_pln=round(amount * 0.5, 4), price=0.5))
            # приманка: той самий кВт·год по-девайсно
            db.add(ResourceUsage(ts=ts, device_id="boiler_bath", kind="kwh",
                                 amount=amount, cost_pln=round(amount * 0.5, 4),
                                 price=0.5))
    db.commit()


def test_benchmark_ranking_on_night_heavy_profile():
    db = _db()
    seed_economy(db)
    _fact_rows(db, days=2)
    res = benchmark(db, now=datetime(2026, 12, 3), days=2)

    # кВт·год тотал без задвоєння: (3.0+0.2+0.3) × 2 доби = 7.0
    assert res["kwh_total"] == 7.0, "по-девайсні рядки не мусять потрапляти в тотал"

    # поточний план за замовчуванням — G12d 3-зонний (дефолт з E2: планувальник
    # Mode Builder шукає найдешевші смуги); cost_pln у факті умовно 0.5 —
    # тому перевіряємо лише структуру та порядок
    assert res["current_plan"]["name"] == "G12d Three-Zone"

    ranking = res["ranking"]
    costs = [e["cost_pln"] for e in ranking]
    assert costs == sorted(costs), "рейтинг відсортований за зростанням вартості"

    by_name = {e["name"]: e for e in ranking}
    cur = by_name["G12d Three-Zone"]
    assert cur["delta_vs_current_pln"] == 0.0

    # нічно-важкий профіль: G12d (ніч 0.35, плечі 0.70) — НАЙДЕШЕВИШИЙ,
    # G12w день/ніч дорожчий (день 0.85), однотарифний 0.78 — ще дорожчий
    assert by_name["G12w Day/Night"]["cost_pln"] > cur["cost_pln"]
    assert by_name["G11 Single-Rate"]["cost_pln"] > cur["cost_pln"]
    assert by_name["G11 Single-Rate"]["delta_vs_current_pln"] > 0
    assert by_name["G11 Single-Rate"]["projected_monthly_pln"] > 0

    # абонплата пропорційна добам: 15 PLN × 2/30
    assert abs(cur["fee_pln"] - 15.0 * 2 / 30) < 0.01


def test_benchmark_empty_history():
    """Без історії: кВт·год нуль, рейтинг лишається (різниця лише в абонплаті)."""
    db = _db()
    seed_economy(db)
    res = benchmark(db, now=datetime(2026, 12, 3), days=7)
    assert res["kwh_total"] == 0
    assert len(res["ranking"]) == 3
    assert all(e["energy_cost_pln"] == 0.0 and e["kwh"] == 0 for e in res["ranking"])
    costs = [e["cost_pln"] for e in res["ranking"]]
    assert costs == sorted(costs)


def test_plan_cost_slot_pricing():
    db = _db()
    seed_economy(db)
    plans = db.query(ProviderPlan).order_by(ProviderPlan.id).all()
    p = plans[0]  # G12w
    rows = [
        ResourceUsage(ts=datetime(2026, 12, 1, 3), device_id=None, kind="kwh",
                       amount=1.0, cost_pln=0.45, price=0.45),   # ніч
        ResourceUsage(ts=datetime(2026, 12, 1, 14), device_id=None, kind="kwh",
                      amount=1.0, cost_pln=0.85, price=0.85),   # день
    ]
    out = plan_cost(rows, p, days=30)
    assert out["energy_cost_pln"] == 1.30          # 0.45 + 0.85
    assert out["fee_pln"] == 12.0                  # 30 діб -> повна абонплата
    assert out["cost_pln"] == 13.30


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів бенчмарку")


if __name__ == "__main__":
    main()
