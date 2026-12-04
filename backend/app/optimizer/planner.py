"""Планувальник нагріву бойлера: рішення НАЗАД від точки попиту.

Канонічний алгоритм — docs/FEATURES.md (E1):
  якір попиту -> дефіцит -> вікно кандидатів (15 хв) -> feasibility «доживе»
  -> min(вартість), при рівних цінах пізніший слот -> mandatory-правило.

simulate_slots — ЧИСТА функція (без БД): єдине джерело правди для планувальника
і пісочниці (POST /api/economy/planner/simulate). LLM тут НЕБУВАЄ.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..economy.core import price_at, slots_from_tariffs
from ..models import Device, OptimizerPlan, Rule, User
from .thermal import cooled, kwh_to_heat, minutes_to_heat

TARGET_C = 62.0        # ціль нагріву вночі (вище денної 55 -> запас на остигання)
COMFORT_C = 50.0       # поріг «доживе»: t°C на момент попиту
MIN_DELTA_C = 5.0      # менший дефіцит -> бойлер готовий, план не створюємо
AMBIENT_C = 20.0
HORIZON_H = 8          # наскільки назад від попиту шукаємо слоти
STEP_MIN = 15          # крок сітки кандидатів
BUFFER_MIN = 10        # нагрів мусить закінчитись щонайніні за 10 хв до попиту

# Якір попиту: прогнозований забір гарячої води, узгоджено зі сценаріями occupants.py
# (будень: душ 07:20, вихідний: душ 09:15). P2: усереднення water_draw з event_log.
DEMAND_ANCHORS = {"weekday": (7, 20), "weekend": (9, 15)}


def demand_anchor_for(day) -> tuple[int, int]:
    """(год, хв) якоря попиту для дати."""
    key = "weekend" if day.weekday() >= 5 else "weekday"
    return DEMAND_ANCHORS[key]


def demand_anchor(day) -> int:
    """Хвилина доби якоря попиту для дати."""
    hh, mm = demand_anchor_for(day)
    return hh * 60 + mm


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def simulate_slots(temp_c: float, target_c: float, volume_l: float, watts: float,
                   demand_min: int, slots: list[dict],
                   ambient_c: float = AMBIENT_C) -> dict:
    """Чисте рішення планувальника (без БД, без LLM).

    -> {candidates[], best|None, why[], inputs_trace, kwh, tau_min, explanation}
       кандидат: {start_min, hhmm, start_rel, price, kwh, cost_pln,
                  temp_at_demand, wait_h, feasible, reject_reason}
    """
    d_temp = target_c - temp_c
    inputs_trace = {
        "temp_c": f"стан бойлера: {temp_c:.1f}°C",
        "target_c": f"ціль нагріву: {target_c:.0f}°C",
        "demand_min": f"якір попиту: {_hhmm(demand_min)} (DEMAND_ANCHORS)",
        "slots": f"тарифні смуги плану: {len(slots)} шт.",
        "physics": (f"c=4.186 кДж/(л·K), η=0.98, охолодження k=0.05/год, "
                    f"поріг комфорту ≥{COMFORT_C:.0f}°C"),
        "heater": f"об'єм {volume_l:.0f} л, потужність {watts:.0f} Вт (конфіг девайса)",
    }

    if d_temp < MIN_DELTA_C:
        return {"candidates": [], "best": None, "kwh": 0.0, "tau_min": 0.0,
                "why": [f"Бойлер уже готовий: {temp_c:.1f}°C при цілі {target_c:.0f}°C — "
                        "«запасне» тепло не купуємо, воно витікає без споживача."],
                "inputs_trace": inputs_trace,
                "explanation": "План не потрібен: бойлер нагрітий."}

    kwh = kwh_to_heat(volume_l, d_temp)
    tau = minutes_to_heat(volume_l, d_temp, watts)

    # сітка кандидатів назад від попиту: нагрів встигає закінчитись >= BUFFER_MIN до якоря
    candidates = []
    start_rel = HORIZON_H * 60
    while start_rel >= tau + BUFFER_MIN:
        wait_h = (start_rel - tau) / 60.0
        minute = (demand_min - start_rel) % 1440
        price = price_at(slots, minute)
        temp_demand = cooled(target_c, ambient_c, wait_h)
        feasible = temp_demand >= COMFORT_C and price is not None
        if price is None:
            reason = "слот поза смугами плану"
        elif temp_demand < COMFORT_C:
            reason = f"остигне до {temp_demand:.1f}°C < {COMFORT_C:.0f}"
        else:
            reason = None
        candidates.append({
            "start_min": minute, "hhmm": _hhmm(minute), "start_rel": start_rel,
            "price": price, "kwh": round(kwh, 2),
            "cost_pln": round(price * kwh, 2) if price is not None else None,
            "temp_at_demand": round(temp_demand, 1), "wait_h": round(wait_h, 1),
            "feasible": feasible, "reject_reason": reason,
        })
        start_rel -= STEP_MIN

    feasible = [c for c in candidates if c["feasible"]]
    if not feasible:
        return {"candidates": candidates, "best": None, "kwh": round(kwh, 2),
                "tau_min": round(tau, 1),
                "why": [f"Жоден слот у вікні {HORIZON_H} год не «доживає» до попиту "
                        f"з порогом комфорту {COMFORT_C:.0f}°C — нагрів лишаємо ранковому boost."],
                "inputs_trace": inputs_trace,
                "explanation": "Придатного вікна нема: тепло остигне раніше за попит."}

    # мінімальна ВАРТІСТЬ (ціна × однакові кВт·год); при рівних цінах пізніший слот
    # (start_rel = хвилин до попиту, тож «пізніше» = менше start_rel)
    best = min(feasible, key=lambda c: (c["price"], c["start_rel"]))
    for c in feasible:
        if c is best:
            continue
        c["reject_reason"] = ("рівна ціна — пізніший слот виграє (менше втрат)"
                              if c["price"] == best["price"] else "дорожчий слот")

    why = [
        f"Ціна {best['price']:.2f} PLN/кВт·год — найдешевша серед {len(feasible)} придатних слотів.",
        f"Витрата {kwh:.2f} кВт·год: ΔT={d_temp:.0f}°C (зараз {temp_c:.0f}°C → ціль "
        f"{target_c:.0f}°C), об'єм {volume_l:.0f} л, нагрів ~{tau:.0f} хв потужністю {watts:.0f} Вт.",
        f"Старт о {best['hhmm']}; до попиту {_hhmm(demand_min)} вода остигне до "
        f"{best['temp_at_demand']:.1f}°C — вище порогу комфорту {COMFORT_C:.0f}°C.",
    ]
    priced = [c for c in candidates if c["price"] is not None]
    if priced:
        cheapest = min(priced, key=lambda c: c["price"])
        if cheapest is not best and cheapest["price"] < best["price"]:
            why.append(f"Найдешевший слот {cheapest['hhmm']} ({cheapest['price']:.2f}) "
                       f"відкинуто: {cheapest['reject_reason']}.")

    best_out = dict(best)
    best_out["why"] = why
    explanation = (f"Гріти о {best['hhmm']} ({best['price']:.2f} PLN/кВт·год) ~{tau:.0f} хв: "
                   f"до попиту {_hhmm(demand_min)} вода буде {best['temp_at_demand']:.1f}°C.")
    return {"candidates": candidates, "best": best_out, "why": why,
            "inputs_trace": inputs_trace, "kwh": round(kwh, 2),
            "tau_min": round(tau, 1), "explanation": explanation}


# ---------- продакшн-планувальник (тонка обгортка над simulate_slots) ----------

def _demand_dt(day):
    hh, mm = demand_anchor_for(day)
    dt = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)
    return dt, hh * 60 + mm


def _cleanup_day(db: Session, demand_day) -> None:
    iso = demand_day.isoformat()
    for r in db.query(Rule).filter(Rule.origin == "optimizer",
                                   Rule.validity.isnot(None)).all():
        if (r.validity or {}).get("date") == iso:
            db.delete(r)
    day0 = datetime.combine(demand_day, datetime.min.time())
    db.query(OptimizerPlan).filter(
        OptimizerPlan.status == "planned",
        OptimizerPlan.window_start >= day0,
        OptimizerPlan.window_start < day0 + timedelta(days=1)
    ).update({"status": "skipped"})


def plan_boiler(db: Session, now: datetime) -> OptimizerPlan | None:
    """План на НАСТУПНИЙ ранок (або сьогоднішній, якщо ранок ще попереду)."""
    dev = db.query(Device).get("boiler_bath")
    if not dev:
        return None
    state = dev.state
    vol = state.get("volume_l", 80)
    watts = 2000  # boost
    temp_c = state.get("temp_c", 30.0)

    demand_day = now.date()
    demand_dt, demand_min = _demand_dt(demand_day)
    if demand_dt <= now:
        demand_day += timedelta(days=1)
        demand_dt, demand_min = _demand_dt(demand_day)

    slots = slots_from_tariffs(db)
    sim = simulate_slots(temp_c, TARGET_C, vol, watts, demand_min, slots)
    best = sim["best"]

    _cleanup_day(db, demand_day)
    if best is None:
        db.commit()
        return None

    # база: що зробив би мешканець — ранковий boost просто перед попитом
    day_price = price_at(slots, (demand_min - 30) % 1440)
    if day_price is None:
        day_price = 0.85
    # симетрична база (однаковий kwh) — на однотарифному плані різниця = 0
    saved = round((day_price - best["price"]) * sim["kwh"], 2)
    if saved <= 0:
        # план не економить (напр., однотарифний G11) — не нав'язуємо, ранковий boost сам впорається
        db.commit()
        return None
    baseline = round(day_price * sim["kwh"], 2)

    best_start = demand_dt - timedelta(minutes=best["start_rel"])
    window_end = best_start + timedelta(minutes=sim["tau_min"])
    explanation = (sim["explanation"] +
                   f" Економія проти ранкового нагріву ({day_price:.2f} PLN/кВт·год, "
                   f"~{baseline:.2f} PLN): ~{saved:.2f} PLN.")

    owner = db.query(User).filter(User.role == "owner").first()
    cron = f"{best_start.minute} {best_start.hour} * * *"
    rule = Rule(
        id=f"optimizer_boiler_{demand_day.isoformat()}",
        name=f"Оптимальний нагрів бойлера {demand_day.isoformat()}",
        type="mandatory", origin="optimizer",
        created_by=owner.id if owner else 1,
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
