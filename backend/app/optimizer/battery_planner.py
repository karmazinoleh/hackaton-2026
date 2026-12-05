"""Планувальник домашньої батареї (FEATURES E5).

Арбітраж вічірнього піку: заряд у найдешевшому вікні до 18:00, розряд покриває
вечірнє споживання -> нетто імпорт на лічильнику зменшується.

На відміну від бойлера, втрати зберігання — сталі (round-trip η, НЕ залежать
від часу), тож бісекція/компенсація не потрібні: просто найдешевше вікно,
яке вміщує заряд. Чесна ціна — ті самі 5-хв чанки лічильника.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..economy.core import heating_cost_pln, slots_from_tariffs
from ..models import Device, OptimizerPlan, Rule, User
from .planner import _cleanup_day

EVENING_PEAK = (18, 0)     # якір: початок вечірнього піку (розряд)
EVENING_END = (21, 0)      # кінець вікна розряду
FORECAST_EVENING_KWH = 0.8  # прогноз вечірнього споживання дому (ТВ+світло+дрібниці)
HORIZON_H = 20             # втрати η НЕ залежать від часу -> вікно може бути будь-де за добу
STEP_MIN = 15
BUFFER_MIN = 10
BATTERY_ID = "battery_home"


def simulate_battery(forecast_kwh: float, eta_round: float, charge_w: float,
                     capacity_kwh: float, slots: list[dict],
                     peak_min: int = EVENING_PEAK[0] * 60,
                     evening_hours: int = 3,
                     limit_rel: float | None = None) -> dict:
    """ЧИСТА симуляція арбітражу батареї (без БД) — пісочниця і планувальник.

    Втрати зберігання сталі (η round-trip, не Ньютон) -> горизонт = вся доба,
    бісекція не потрібна. limit_rel (продакшн) = «не раніше зараз».
    -> {candidates[], best, baseline, saved_pln, why[], ...}
    """
    kwh_charge = min(forecast_kwh / eta_round, capacity_kwh)
    tau = kwh_charge * 60.0 * 1000.0 / charge_w
    inputs_trace = {
        "forecast_kwh": f"Evening usage forecast: {forecast_kwh:.1f} kWh",
        "eta_round": f"Round-trip η={eta_round:.2f} (fixed losses, time-independent)",
        "charge_w": f"Charging power: {charge_w:.0f} W (device config)",
        "capacity_kwh": f"Capacity: {capacity_kwh:.1f} kWh (device config)",
        "slots": f"Tariff bands: {len(slots)}",
        "peak": f"Evening peak at {_hhmm(peak_min)}, discharge duration {evening_hours} h",
    }

    candidates = []
    best_cost, best_rel, best_bd = None, None, None
    rel = min(HORIZON_H * 60, limit_rel) if limit_rel is not None else HORIZON_H * 60
    while rel >= tau + BUFFER_MIN:
        start_min = (peak_min - rel) % 1440
        cost, bd = heating_cost_pln(peak_min - rel, tau, charge_w, slots)
        candidates.append({
            "start_min": start_min, "hhmm": _hhmm(start_min), "start_rel": rel,
            "kwh": round(kwh_charge, 2), "cost_pln": cost,
            "tau_min": round(tau, 1),
            "feasible": cost is not None,
            "reject_reason": (None if cost is not None else "Outside the tariff bands"),
            "price_breakdown": [{"price": p, "kwh": round(v, 2)}
                                 for p, v in sorted(bd.items())],
        })
        if cost is not None and (best_cost is None or cost <= best_cost):
            best_cost, best_rel, best_bd = cost, rel, bd
        rel -= STEP_MIN

    if best_rel is None:
        return {"candidates": candidates, "best": None, "kwh": round(kwh_charge, 2),
                "tau_min": round(tau, 1), "baseline": None, "saved_pln": None,
                "why": ["Tariff bands do not cover the charging window."],
                "inputs_trace": inputs_trace,
                "explanation": "Charging is not possible: tariff bands are incomplete."}

    best = next(c for c in candidates if c["start_rel"] == best_rel)
    for c in candidates:
        if c["feasible"] and c is not best:
            c["reject_reason"] = ("Same cost — later slot selected"
                                  if c["cost_pln"] == best["cost_pln"]
                                  else "More expensive slot")

    # база: без батареї вечір купується напросто
    avg_w = forecast_kwh / evening_hours * 1000.0
    baseline_cost, _ = heating_cost_pln(peak_min, evening_hours * 60, avg_w, slots)
    saved_pln = (round(baseline_cost - best_cost, 2)
                 if baseline_cost is not None else None)

    parts = " + ".join(f"{b['kwh']:.2f} kWh at {b['price']:.2f}"
                       for b in best["price_breakdown"])
    why = []
    if saved_pln is not None:
        why.append(f"Cost: baseline (evening usage from grid) ~{baseline_cost:.2f} PLN vs "
                   f"charging at {best_cost:.2f} PLN — saving ~{saved_pln:.2f} PLN.")
    why.append(f"Charge {kwh_charge:.2f} kWh at {best['hhmm']} ({parts}); "
               f"round-trip losses η={eta_round:.2f} are included in the charge amount.")
    why.append(f"Discharge from {_hhmm(peak_min)} offsets ~{forecast_kwh:.1f} kWh "
                f"of evening peak demand and reduces net grid usage.")

    best_out = dict(best)
    best_out["why"] = why
    explanation = (f"Charge at {best['hhmm']} ({best_cost:.2f} PLN); discharge "
                   f"from {_hhmm(peak_min)} covers the evening peak.")
    return {"candidates": candidates, "best": best_out, "why": why,
            "inputs_trace": inputs_trace, "kwh": round(kwh_charge, 2),
            "tau_min": round(tau, 1),
            "baseline": ({"label": f"Evening peak from grid ({evening_hours} h)",
                          "cost_pln": baseline_cost}
                         if baseline_cost is not None else None),
            "saved_pln": saved_pln, "explanation": explanation}


def _hhmm(minute: float) -> str:
    m = int(round(minute)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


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

    slots = slots_from_tariffs(db)
    if not slots:
        return []
    sim = simulate_battery(FORECAST_EVENING_KWH, eta, charge_w, cap, slots,
                          peak_min=peak_min,
                          evening_hours=EVENING_END[0] - EVENING_PEAK[0],
                          limit_rel=(peak_dt - now).total_seconds() / 60.0)
    best = sim["best"]

    _cleanup_day(db, day, prefix="optimizer_battery_", device_id=BATTERY_ID)
    if best is None or not sim["saved_pln"] or sim["saved_pln"] <= 0:
        # арбітраж не виграє (напр., однотарифний план) — не нав'язуємо
        db.commit()
        return []

    saved = sim["saved_pln"]
    baseline_cost = sim["baseline"]["cost_pln"]
    owner = db.query(User).filter(User.role == "owner").first()
    charge_start = peak_dt - timedelta(minutes=best["start_rel"])
    charge_end = charge_start + timedelta(minutes=best["tau_min"])
    discharge_start = peak_dt
    discharge_end = peak_dt.replace(hour=EVENING_END[0], minute=EVENING_END[1])
    explanation = (f"{sim['explanation']} Round-trip losses η={eta:.2f} are included "
                   f"in the charge amount. Compared with buying evening usage from "
                   f"the grid (~{baseline_cost:.2f} PLN), this saves ~{saved:.2f} PLN.")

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

    _rule("charge_on", charge_start, {"mode": "charge"}, "Battery charge")
    _rule("charge_off", charge_end, {"mode": "idle"}, "Battery charging complete")
    _rule("discharge_on", discharge_start, {"mode": "discharge"}, "Battery peak discharge")
    _rule("discharge_off", discharge_end, {"mode": "idle"}, "Battery discharge complete")

    plan = OptimizerPlan(ts=now, device_id=BATTERY_ID,
                         window_start=charge_start, window_end=discharge_end,
                         expected_saving_pln=saved, status="planned",
                         explanation=explanation)
    db.add(plan)
    db.commit()
    return [plan]
