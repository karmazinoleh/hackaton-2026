"""Спільні хелпери слотів (без БД-логіки). Використовують планувальник, бенчмарк і API.

Слот — {"starts_min": int, "ends_min": int, "price" | "price_pln_kwh": float}.
Смуги плану МУСЯТЬ покривати 1440 хвилин без перерв і перекриттів
(перевіряється при сіді та при switch — див. FEATURES E1 «Камені»).
"""
from sqlalchemy.orm import Session

from ..models import ProviderPlan, Tariff


def _price(s: dict) -> float:
    return float(s.get("price", s.get("price_pln_kwh", 0.0)))


def price_at(slots: list[dict], minute: int) -> float | None:
    """Ціна за хвилиною доби. None -> хвилина не покрита смугами плану."""
    m = minute % 1440
    for s in slots:
        if s["starts_min"] <= m < s["ends_min"]:
            return _price(s)
    return None


def check_slots_cover(slots: list[dict]) -> list[str]:
    """Помилки покриття доби (1440 хв) людською мовою. Порожній список = все гаразд."""
    if not slots:
        return ["Tariff bands are not defined"]
    errors: list[str] = []
    cur = 0
    for s in sorted(slots, key=lambda x: x["starts_min"]):
        if s["starts_min"] > cur:
            errors.append(f"Gap from minute {cur} to {s['starts_min']} is not covered")
        elif s["starts_min"] < cur:
            errors.append(f"Tariff bands overlap at minute {s['starts_min']}")
        cur = max(cur, s["ends_min"])
    if cur < 1440:
        errors.append(f"Gap from minute {cur} to 1440 is not covered")
    if cur > 1440:
        errors.append("Tariff band extends beyond the day (ends_min > 1440)")
    return errors


def slots_from_tariffs(db: Session) -> list[dict]:
    """kwh-тарифи як слоти (для планувальника і дефолтів пісочниці)."""
    rows = db.query(Tariff).filter(Tariff.kind == "kwh").order_by(Tariff.starts_min).all()
    return [{"starts_min": r.starts_min, "ends_min": r.ends_min, "price": r.price}
            for r in rows]


def switch_provider_plan(db: Session, plan: ProviderPlan) -> str | None:
    """Застосувати план постачання: перезаписати ЛИШЕ kwh-тарифи його слотами
    (liters не чіпаємо) і позначити план поточним.

    Єдине ядро для REST /api/economy/switch і chat/MCP-тулів (без дублювань).
    EventLog/WS/replan — на боці викликів. Повертає імʼя попереднього плану
    (або None). НЕ комітить — коміт на боці виклику.
    """
    prev = db.query(ProviderPlan).filter(ProviderPlan.is_current.is_(True)).first()
    prev_name = prev.name if prev else None
    for t in db.query(Tariff).filter(Tariff.kind == "kwh").all():
        db.delete(t)
    for s in plan.slots:
        db.add(Tariff(kind="kwh", starts_min=s["starts_min"],
                      ends_min=s["ends_min"], price=s["price_pln_kwh"]))
    for p in db.query(ProviderPlan).all():
        p.is_current = (p.id == plan.id)
    return prev_name


def heating_cost_pln(start_abs_min: int, tau_min: float, watts: float,
                     slots: list[dict]) -> tuple[float | None, dict[float, float]]:
    """Чесна вартість нагрівного вікна: 5-хвилинні чанки ГЛОБАЛЬНОЇ сітки, ціна
    чанка на момент фіксу — дзеркало _flush_usage лічильника (engine.py), а не
    «ціна старту × все кВт·год» (яка брехала при перетині тарифної межі).

    start_abs_min — хвилина доби старту (можливо від'ємна: перехід доби).
    -> (cost_pln | None, {price: kWh}) — None, якщо вікно вийшло за покриття плану.
    """
    cost = 0.0
    breakdown: dict[float, float] = {}
    kwh_per_min = watts / 60.0 / 1000.0
    m = float(start_abs_min)
    remaining = float(tau_min)
    while remaining > 1e-9:
        nxt = (int(m // 5) + 1) * 5          # кінець поточного чанка сітки
        chunk = min(nxt - m, remaining)
        p = price_at(slots, nxt)              # ціна на момент фіксу чанка
        if p is None:
            return None, {}
        kwh = kwh_per_min * chunk
        cost += kwh * p
        breakdown[p] = breakdown.get(p, 0.0) + kwh
        m += chunk
        remaining -= chunk
    return round(cost, 2), breakdown
