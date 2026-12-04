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
    _cleanup_day(db, day, prefix="optimizer_washer_", device_id=WASHER_ID)

    # найдешевше вікно, що вміщує прання до дедлайну
    best_cost, best_rel = None, None
    rel = HORIZON_H * 60
    while rel >= WASH_MINUTES + BUFFER_MIN:
        cost, _ = heating_cost_pln(deadline_min - rel, WASH_MINUTES, WASH_WATTS, slots)
        if cost is not None and (best_cost is None or cost < best_cost):
            best_cost, best_rel = cost, rel
        rel -= STEP_MIN
    if best_rel is None:
        db.commit()
        return []

    # база: звичка мешканців — прання о 10:30
    baseline_cost, _ = heating_cost_pln(HABIT_START[0] * 60 + HABIT_START[1],
                                       WASH_MINUTES, WASH_WATTS, slots)
    if baseline_cost is None:
        baseline_cost = best_cost  # смуги не покривають звичку — нічого не порівнювати
    saved = round(baseline_cost - best_cost, 2)
    if saved <= 0:
        db.commit()
        return []

    owner = db.query(User).filter(User.role == "owner").first()
    start = deadline_dt - timedelta(minutes=best_rel)
    end = start + timedelta(minutes=WASH_MINUTES)
    explanation = (f"Прання о {start.strftime('%H:%M')} ({WASH_MINUTES} хв × "
                   f"{WASH_WATTS} Вт, {best_cost:.2f} PLN) замість звичайного "
                   f"{HABIT_START[0]:02d}:{HABIT_START[1]:02d} (~{baseline_cost:.2f} PLN) — "
                   f"економія ~{saved:.2f} PLN; готове до {end.strftime('%H:%M')}.")

    db.add(Rule(
        id=f"optimizer_washer_{day.isoformat()}",
        name=f"Оптимальне прання {day.isoformat()}",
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
