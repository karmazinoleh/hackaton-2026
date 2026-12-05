"""Планувальник пральної машини (FEATURES E5): зсуваємий вантаж.

Deadline-scheduling БЕЗ теплової моделі: прання 90 хв × 500 Вт у вихідний
о 10:30 (пік) -> найдешевше вікно до полудня. Гвард-дедуп: якщо оптимізатор
уже виправ — сценарій жильців не запускає друге (остання миля в occupants.py
перевіряє last_wash_date, патерн як у boiler_boost).
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..economy.core import heating_cost_pln, slots_from_tariffs
from ..models import Device, OptimizerPlan, Rule, User
from .planner import _cleanup_day

WASHER_ID = "washer_bath"
WASH_MINUTES = 90          # програма прання
WASH_WATTS = 500
DEADLINE = (12, 0)         # якір: «прання готове до полудня»
HABIT_START = (10, 30)    # що робить мешканець без оптимізатора (occupants.py)
HORIZON_H = 8
STEP_MIN = 15
BUFFER_MIN = 10


def _hhmm(minute: float) -> str:
    m = int(round(minute)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def simulate_washer(wash_minutes: float, wash_watts: float, deadline_min: int,
                    habit_min: int, slots: list[dict]) -> dict:
    """ЧИСТА симуляція зсуву прання (без БД) — пісочниця і планувальник.

    Зсуваємий вантаж: нульова модель втрат — просто найдешевше вікно, що
    вміщує програму до дедлайну; база = звичка мешканців (HABIT_START).
    """
    inputs_trace = {
        "wash": f"Cycle: {wash_minutes:.0f} min × {wash_watts:.0f} W",
        "deadline": f"Deadline: ready by {_hhmm(deadline_min)}",
        "habit": f"Baseline: usual resident start at {_hhmm(habit_min)} (occupants.py)",
        "slots": f"Tariff bands: {len(slots)}",
    }

    candidates = []
    best_cost, best_rel = None, None
    rel = HORIZON_H * 60
    while rel >= wash_minutes + BUFFER_MIN:
        start_min = (deadline_min - rel) % 1440
        cost, bd = heating_cost_pln(deadline_min - rel, wash_minutes, wash_watts, slots)
        candidates.append({
            "start_min": start_min, "hhmm": _hhmm(start_min), "start_rel": rel,
            "kwh": round(wash_watts * wash_minutes / 60.0 / 1000.0, 2),
            "cost_pln": cost, "tau_min": wash_minutes,
            "feasible": cost is not None,
            "reject_reason": (None if cost is not None else "Outside the tariff bands"),
            "price_breakdown": [{"price": p, "kwh": round(v, 2)}
                                 for p, v in sorted(bd.items())],
        })
        if cost is not None and (best_cost is None or cost <= best_cost):
            best_cost, best_rel = cost, rel
        rel -= STEP_MIN

    if best_rel is None:
        return {"candidates": candidates, "best": None,
                "kwh": round(wash_watts * wash_minutes / 60.0 / 1000.0, 2),
                "tau_min": wash_minutes, "baseline": None, "saved_pln": None,
                "why": ["Tariff bands do not cover the washing window."],
                "inputs_trace": inputs_trace,
                "explanation": "Washing is not possible: tariff bands are incomplete."}

    best = next(c for c in candidates if c["start_rel"] == best_rel)
    for c in candidates:
        if c["feasible"] and c is not best:
            c["reject_reason"] = ("Same cost — later slot selected"
                                  if c["cost_pln"] == best["cost_pln"]
                                  else "More expensive slot")

    baseline_cost, _ = heating_cost_pln(habit_min, wash_minutes, wash_watts, slots)
    saved_pln = (round(baseline_cost - best_cost, 2)
                 if baseline_cost is not None else None)

    parts = " + ".join(f"{b['kwh']:.2f} kWh at {b['price']:.2f}"
                       for b in best["price_breakdown"])
    why = []
    if saved_pln is not None:
        why.append(f"Cost: baseline (usual start {_hhmm(habit_min)}) ~{baseline_cost:.2f} PLN "
                   f"vs {_hhmm(best['start_min'])} at {best_cost:.2f} PLN — "
                   f"saving ~{saved_pln:.2f} PLN.")
    why.append(f"Wash at {best['hhmm']} ({parts}), ready by "
               f"{_hhmm((best['start_min'] + wash_minutes) % 1440)}, before the "
               f"{_hhmm(deadline_min)} deadline.")

    best_out = dict(best)
    best_out["why"] = why
    explanation = (f"Wash at {best['hhmm']} ({best_cost:.2f} PLN) instead of the usual "
                   f"{_hhmm(habit_min)} (~{baseline_cost:.2f} PLN).")
    return {"candidates": candidates, "best": best_out, "why": why,
            "inputs_trace": inputs_trace,
            "kwh": round(wash_watts * wash_minutes / 60.0 / 1000.0, 2),
            "tau_min": wash_minutes,
            "baseline": ({"label": f"Usual wash at {_hhmm(habit_min)}",
                          "cost_pln": baseline_cost}
                         if baseline_cost is not None else None),
            "saved_pln": saved_pln, "explanation": explanation}


def plan_washer_day(db: Session, now: datetime) -> list[OptimizerPlan]:
    dev = db.query(Device).get(WASHER_ID)
    if not dev:
        return []
    day = now.date()
    if day.weekday() < 5:
        return []  # прання — сценарій вихідного (occupants WEEKEND)
    deadline_dt = datetime.combine(day, datetime.min.time()).replace(
        hour=DEADLINE[0], minute=DEADLINE[1])
    if deadline_dt <= now:
        db.commit()
        return []
    deadline_min = DEADLINE[0] * 60 + DEADLINE[1]

    slots = slots_from_tariffs(db)
    if not slots:
        return []
    sim = simulate_washer(WASH_MINUTES, WASH_WATTS, deadline_min,
                          HABIT_START[0] * 60 + HABIT_START[1], slots)
    best = sim["best"]
    _cleanup_day(db, day, prefix="optimizer_washer_", device_id=WASHER_ID)
    if best is None or not sim["saved_pln"] or sim["saved_pln"] <= 0:
        db.commit()
        return []

    saved = sim["saved_pln"]
    baseline_cost = sim["baseline"]["cost_pln"]
    owner = db.query(User).filter(User.role == "owner").first()
    start = deadline_dt - timedelta(minutes=best["start_rel"])
    end = start + timedelta(minutes=WASH_MINUTES)
    explanation = (f"Wash at {start.strftime('%H:%M')} ({best['cost_pln']:.2f} PLN) "
                   f"instead of the usual {HABIT_START[0]:02d}:{HABIT_START[1]:02d} "
                   f"(~{baseline_cost:.2f} PLN) — saving ~{saved:.2f} PLN; "
                   f"ready by {end.strftime('%H:%M')}.")

    db.add(Rule(
        id=f"optimizer_washer_{day.isoformat()}",
        name=f"Optimized wash {day.isoformat()}",
        type="mandatory", origin="optimizer",
        created_by=owner.id if owner else 1,
        trigger={"kind": "time", "cron": f"{start.minute} {start.hour} * * *"},
        actions=[{"device": WASHER_ID, "action": "start_wash",
                  "params": {"program_minutes": WASH_MINUTES}}],
        validity={"date": day.isoformat()},
        explanation=explanation, priority=50))
    plan = OptimizerPlan(ts=now, device_id=WASHER_ID,
                         window_start=start, window_end=end,
                         expected_saving_pln=saved, status="planned",
                         explanation=explanation)
    db.add(plan)
    db.commit()
    return [plan]
