"""Спільні хелпери слотів (без БД-логіки). Використовують планувальник, бенчмарк і API.

Слот — {"starts_min": int, "ends_min": int, "price" | "price_pln_kwh": float}.
Смуги плану МУСЯТЬ покривати 1440 хвилин без перерв і перекриттів
(перевіряється при сіді та при switch — див. FEATURES E1 «Камені»).
"""
from sqlalchemy.orm import Session

from ..models import Tariff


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
        return ["Смуги плану не задані"]
    errors: list[str] = []
    cur = 0
    for s in sorted(slots, key=lambda x: x["starts_min"]):
        if s["starts_min"] > cur:
            errors.append(f"Діра {cur}–{s['starts_min']} хв не покрита смугою")
        elif s["starts_min"] < cur:
            errors.append(f"Перекриття смуг на {s['starts_min']} хв")
        cur = max(cur, s["ends_min"])
    if cur < 1440:
        errors.append(f"Діра {cur}–1440 хв не покрита смугою")
    if cur > 1440:
        errors.append("Смуга виходить за межі доби (ends_min > 1440)")
    return errors


def slots_from_tariffs(db: Session) -> list[dict]:
    """kwh-тарифи як слоти (для планувальника і дефолтів пісочниці)."""
    rows = db.query(Tariff).filter(Tariff.kind == "kwh").order_by(Tariff.starts_min).all()
    return [{"starts_min": r.starts_min, "ends_min": r.ends_min, "price": r.price}
            for r in rows]
