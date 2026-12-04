"""Планувальник нагріву бойлера: найдешевше вікно до прогнозованого попиту.

Вихід компілюється в Mandatory-правило з validity={date} -> виконання
залишається детерміністичним; LLM тут НЕБУВАЄ.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Device, OptimizerPlan, Rule, SavingsLog, User
from ..simulator.tariffs import tariff_at
from .thermal import kwh_to_heat, minutes_to_heat

DEMAND_HOUR_WEEKDAY = 6   # ранковий попит гарячої води 06:30 (звича/дефолт)
DEMAND_MIN = 30
TARGET_C = 62.0


def plan_boiler(db: Session, now: datetime) -> OptimizerPlan | None:
    """План на НАСТУПНИЙ ранок (або сьогоднішній, якщо ранок ще попереду)."""
    dev = db.query(Device).get("boiler_bath")
    if not dev:
        return None
    state = dev.state
    vol = state.get("volume_l", 80)
    watts = 2000  # boost

    # дата наступного попиту
    demand_day = now.date()
    demand_dt = datetime.combine(demand_day, datetime.min.time()) \
        .replace(hour=DEMAND_HOUR_WEEKDAY, minute=DEMAND_MIN)
    if demand_dt <= now:
        demand_day += timedelta(days=1)
        demand_dt = datetime.combine(demand_day, datetime.min.time()) \
            .replace(hour=DEMAND_HOUR_WEEKDAY, minute=DEMAND_MIN)

    # скільки градусів не вистачає з урахуванням охолодження до вікна
    d_temp = max(TARGET_C - state.get("temp_c", 30.0), 5.0)
    heat_min = minutes_to_heat(vol, d_temp, watts)
    need_kwh = kwh_to_heat(vol, d_temp)

    # пошук найдешевшого вікна [demand-8h .. demand-heat-buffer], крок 15 хв
    best_price, best_start = None, None
    t = demand_dt - timedelta(hours=8)
    while t + timedelta(minutes=heat_min) <= demand_dt - timedelta(minutes=10):
        tr = tariff_at(db, "kwh", t)
        price = tr.price if tr else 0.85
        if best_price is None or price < best_price:
            best_price, best_start = price, t
        t += timedelta(minutes=15)
    if best_start is None:
        return None
    window_end = best_start + timedelta(minutes=heat_min)

    day_price = 0.85
    day_tr = tariff_at(db, "kwh", demand_dt - timedelta(minutes=30)) or None
    if day_tr:
        day_price = day_tr.price
    saved = round((day_price - best_price) * need_kwh, 2)
    explanation = (f"Бойлер увімкнеться о {best_start.strftime('%H:%M')} "
                   f"(тариф {best_price:.2f} PLN/кВт·год) на {int(heat_min)} хв "
                   f"і буде готовий до {window_end.strftime('%H:%M')}. "
                   f"Це заощадить ~{saved:.2f} PLN проти ранкового нагріву "
                   f"({day_price:.2f} PLN/кВт·год).")

    # прибираємо старий план на цю дату
    for r in db.query(Rule).filter(Rule.origin == "optimizer",
                                   Rule.validity.isnot(None)).all():
        if (r.validity or {}).get("date") == demand_day.isoformat():
            db.delete(r)
    db.query(OptimizerPlan).filter(
        OptimizerPlan.status == "planned",
        OptimizerPlan.window_start >= datetime.combine(demand_day, datetime.min.time()),
        OptimizerPlan.window_start <= demand_dt).update({"status": "skipped"})

    owner = db.query(User).filter(User.role == "owner").first()
    cron = f"{best_start.minute} {best_start.hour} * * *"
    rule = Rule(
        id=f"optimizer_boiler_{demand_day.isoformat()}",
        name=f"Оптимальний нагрів бойлера {demand_day.isoformat()}",
        type="mandatory", origin="optimizer", created_by=owner.id if owner else 1,
        trigger={"kind": "time", "cron": cron},
        actions=[{"device": "boiler_bath", "action": "set_mode",
                  "params": {"mode": "boost"}}],
        validity={"date": demand_day.isoformat()},
        explanation=explanation, priority=50)
    db.add(rule)
    plan = OptimizerPlan(ts=now, device_id="boiler_bath",
                         window_start=best_start, window_end=window_end,
                         expected_saving_pln=saved, status="planned",
                         explanation=explanation)
    db.add(plan)
    db.commit()
    return plan


def run_plan_job(now: datetime) -> OptimizerPlan | None:
    db: Session = SessionLocal()
    try:
        return plan_boiler(db, now)
    finally:
        db.close()
