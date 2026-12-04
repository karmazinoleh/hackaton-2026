"""Бенчмарк планів постачання: перерахунок ФАКТУ (resource_usage) під кожен план.

Рішень про нагрів НЕ приймає (це планувальник — optimizer/planner.py).
Чиста математика, без LLM. Див. FEATURES E1 «Два РІЗНІ розрахунки».

ВАЖЛИВО: у resource_usage кВт·год пишуться і по-девайсні рядки, і тотал дому
(device_id=None). Бенчмарк рахує лише по тотальних рядах — інакше задвоєння.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import ProviderPlan, ResourceUsage
from .core import price_at


def _max_price(slots: list[dict]) -> float:
    return max(float(s.get("price", s.get("price_pln_kwh", 0.0))) for s in slots)


def plan_cost(rows: list[ResourceUsage], plan: ProviderPlan, days: float) -> dict:
    """Фактичні кВт·год (тотал дому) під слоти ПЛАНУ + пропорційна абонплата."""
    slots = plan.slots
    cost = sum(r.amount * (price_at(slots, r.ts.hour * 60 + r.ts.minute)
                           or _max_price(slots)) for r in rows)
    kwh = sum(r.amount for r in rows)
    fee = plan.monthly_fee_pln * (days / 30.0)
    return {"plan_id": plan.id, "name": plan.name, "provider": plan.provider,
            "monthly_fee_pln": plan.monthly_fee_pln, "is_current": plan.is_current,
            "kwh": round(kwh, 2), "energy_cost_pln": round(cost, 2),
            "fee_pln": round(fee, 2), "cost_pln": round(cost + fee, 2)}


def benchmark(db: Session, now: datetime, days: int = 7) -> dict:
    """Рейтинг планів на фактичному споживанні за останні `days` діб."""
    days = max(1, min(days, 30))
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    rows = (db.query(ResourceUsage)
            .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                    ResourceUsage.kind == "kwh",
                    ResourceUsage.device_id.is_(None))  # тотал дому, без задвоєння
            .all())

    plans = db.query(ProviderPlan).order_by(ProviderPlan.id).all()
    entries = [plan_cost(rows, p, days) for p in plans]
    current = next((e for e in entries if e["is_current"]), None)

    actual_cost = round(sum(r.cost_pln for r in rows), 2)
    sanity_diff = (round(abs(current["energy_cost_pln"] - actual_cost), 2)
                   if current else None)

    for e in entries:
        if current and e is not current:
            delta = round(e["cost_pln"] - current["cost_pln"], 2)
            e["delta_vs_current_pln"] = delta
            e["delta_pct"] = (round(delta / current["cost_pln"] * 100, 1)
                              if current["cost_pln"] else 0.0)
            e["projected_monthly_pln"] = round(delta * (30.0 / days), 2)
        else:
            e["delta_vs_current_pln"] = 0.0
            e["delta_pct"] = 0.0
            e["projected_monthly_pln"] = 0.0

    entries.sort(key=lambda e: e["cost_pln"])
    return {
        "period": {"from": start.date().isoformat(), "to": end.date().isoformat(),
                   "days": days},
        "kwh_total": round(sum(r.amount for r in rows), 2),
        "current_plan": ({k: current[k] for k in
                          ("plan_id", "name", "provider", "monthly_fee_pln")}
                         if current else None),
        # саніті: поточний план рахується з тих самих тарифів, що й лічильник
        "sanity": {"actual_cost_pln": actual_cost,
                   "current_plan_energy_cost_pln": (current["energy_cost_pln"]
                                                     if current else None),
                   "diff_pln": sanity_diff},
        "ranking": entries,
    }
