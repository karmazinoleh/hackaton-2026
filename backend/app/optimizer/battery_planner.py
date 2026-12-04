"""Планувальник домашньої батареї (FEATURES E5).

Арбітраж вічірнього піку: заряд у найдешевшому вікні до 18:00, розряд покриває
вечірнє споживання -> нетто імпорт на лічильнику зменшується.

На відміну від бойлера, втрати зберігання — сталі (round-trip η, НЕ залежать
від часу), тож бісекція/компенсація не потрібні: просто найдешевше вікно,
яке вміщує заряд. Чесна ціна — ті самі 5-хв чанки лічильника.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..economy.core import heating_cost_pln, price_at, slots_from_tariffs
from ..models import Device, OptimizerPlan, Rule, User
from .planner import _cleanup_day

EVENING_PEAK = (18, 0)     # якір: початок вечірнього піку (розряд)
EVENING_END = (21, 0)      # кінець вікна розряду
FORECAST_EVENING_KWH = 0.8  # прогноз вечірнього споживання дому (ТВ+світло+дрібниці)
HORIZON_H = 20             # втрати η НЕ залежать від часу -> вікно може бути будь-де за добу
STEP_MIN = 15
BUFFER_MIN = 10
BATTERY_ID = "battery_home"


def plan_battery_day(db: Session, now: datetime) -> list[OptimizerPlan]:
    dev = db.query(Device).get(BATTERY_ID)
    if not dev:
        return []
    cfg = dev.config
    charge_w = cfg.get("charge_w", 2500.0)
    eta = cfg.get("eta_round", 0.92)
    cap = cfg.get("capacity_kwh", 5.0)

    # наступний вечірній пік, що попереду
    day = now.date()
    peak_dt = datetime.combine(day, datetime.min.time()).replace(
        hour=EVENING_PEAK[0], minute=EVENING_PEAK[1])
    if peak_dt <= now:
        day += timedelta(days=1)
        peak_dt = datetime.combine(day, datetime.min.time()).replace(
            hour=EVENING_PEAK[0], minute=EVENING_PEAK[1])
    peak_min = EVENING_PEAK[0] * 60 + EVENING_PEAK[1]

    # скільки треба зарядити: покрити вечір з урахуванням втрат round-trip
    kwh_charge = min(FORECAST_EVENING_KWH / eta, cap)
    tau = kwh_charge * 60.0 * 1000.0 / charge_w

    slots = slots_from_tariffs(db)
    if not slots:
        return []
    _cleanup_day(db, day, prefix="optimizer_battery_", device_id=BATTERY_ID)

    # найдешевше вікно заряду: ЛЮБИЙ слот від зараз до піку (втрати сталі);
    # чесна чанкова ціна, при рівних — пізніший слот (менше циклів чекання)
    minutes_to_peak = (peak_dt - now).total_seconds() / 60.0
    best_cost, best_rel, best_bd = None, None, None
    rel = min(HORIZON_H * 60, minutes_to_peak)
    while rel >= tau + BUFFER_MIN:
        cost, bd = heating_cost_pln(peak_min - rel, tau, charge_w, slots)
        if cost is not None and (best_cost is None or cost <= best_cost):
            best_cost, best_rel, best_bd = cost, rel, bd
        rel -= STEP_MIN
    if best_rel is None:
        db.commit()
        return []

    # база: без батареї вечірнє споживання купується по смугах вечора
    hours = (EVENING_END[0] - EVENING_PEAK[0])
    avg_w = FORECAST_EVENING_KWH / hours * 1000.0
    baseline_cost, _ = heating_cost_pln(peak_min, hours * 60, avg_w, slots)
    if baseline_cost is None:
        baseline_cost = round(FORECAST_EVENING_KWH * (price_at(slots, peak_min) or 0.85), 2)
    saved = round(baseline_cost - best_cost, 2)
    if saved <= 0:
        # арбітраж не виграє (напр., однотарифний план) — не нав'язуємо
        db.commit()
        return []

    owner = db.query(User).filter(User.role == "owner").first()
    charge_start = peak_dt - timedelta(minutes=best_rel)
    charge_end = charge_start + timedelta(minutes=tau)
    discharge_start = peak_dt
    discharge_end = peak_dt.replace(hour=EVENING_END[0], minute=EVENING_END[1])
    parts = " + ".join(f"{k:.2f} кВт·год по {p:.2f}" for p, k in sorted(best_bd.items()))
    explanation = (f"Заряд {kwh_charge:.2f} кВт·год о {charge_start.strftime('%H:%M')} "
                  f"({parts}; втрати round-trip η={eta:.2f} враховано), розряд "
                  f"{discharge_start.strftime('%H:%M')}–{discharge_end.strftime('%H:%M')} "
                  f"покриє ~{FORECAST_EVENING_KWH:.1f} кВт·год вечірнього піку. "
                  f"Проти покупки вечора напросто (~{baseline_cost:.2f} PLN) — "
                  f"економія ~{saved:.2f} PLN.")

    def _rule(suffix: str, at: datetime, params: dict, name: str) -> None:
        db.add(Rule(
            id=f"optimizer_battery_{day.isoformat()}_{suffix}",
            name=f"{name} {day.isoformat()}",
            type="mandatory", origin="optimizer",
            created_by=owner.id if owner else 1,
            trigger={"kind": "time", "cron": f"{at.minute} {at.hour} * * *"},
            actions=[{"device": BATTERY_ID, "action": "set_mode", "params": params}],
            validity={"date": day.isoformat()},
            explanation=explanation, priority=50))

    _rule("charge_on", charge_start, {"mode": "charge"}, "Заряд батареї")
    _rule("charge_off", charge_end, {"mode": "idle"}, "Кінець заряду батареї")
    _rule("discharge_on", discharge_start, {"mode": "discharge"}, "Розряд батареї у пік")
    _rule("discharge_off", discharge_end, {"mode": "idle"}, "Кінець розряду батареї")

    plan = OptimizerPlan(ts=now, device_id=BATTERY_ID,
                         window_start=charge_start, window_end=discharge_end,
                         expected_saving_pln=saved, status="planned",
                         explanation=explanation)
    db.add(plan)
    db.commit()
    return [plan]
