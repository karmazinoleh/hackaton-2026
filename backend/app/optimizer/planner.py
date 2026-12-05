"""Планувальник нагріву бойлера: рішення НАЗАД від точки попиту.

Канонічний алгоритм — docs/FEATURES.md (E1):
  якір попиту -> запитана t°C НА МОМЕНТ ПОПИТУ -> вікно кандидатів (15 хв)
  -> компенсація остигання (heat_end <= 85°C, бісекція)
  -> чесна ціна (інтеграл по 5-хв чанках, як лічильник)
  -> min вартість, при рівних — пізніший слот -> mandatory-правило.

simulate_slots — ЧИСТА функція (без БД): єдине джерело правди для планувальника
і пісочниці (POST /api/economy/planner/simulate). LLM тут НЕБУВАЄ.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..economy.core import heating_cost_pln, price_at, slots_from_tariffs
from ..models import Device, OptimizerPlan, Rule, User
from .thermal import cooled, heat_with_cooling

# Продакшн-ціль: запитана t°C НА МОМЕНТ ранкового душу (після змішування з
# холодною ~37-40°C у душі — комфортно). Раніше семантика була «t°C кінця
# нагріву» 62°C — див. FEATURES E1 «Компенсація остигання».
DEMAND_TARGET_C = 55.0
BOILER_MAX_C = 85.0       # фізична стеля (маніфест + safety-правило >85 -> off)
COMFORT_C = 50.0          # історичний поріг: нижня межа «доживе» (для звітів)
MIN_DELTA_C = 5.0         # менший дефіцит -> бойлер готовий, план не створюємо
AMBIENT_C = 20.0
COOL_K_PER_H = 0.05       # дзеркало ThermalDevice.cool_k_per_h
HORIZON_H = 8             # наскільки назад від попиту шукаємо слоти
STEP_MIN = 15             # крок сітки кандидатів
BUFFER_MIN = 10           # нагрів мусить закінчитись щонайменше за 10 хв до попиту

# Розклад попиту гарячої води на добу (клас будень/вихідний). Кожен якір — окрема
# точка попиту зі своєю цільовою t°C та об'ємом забору. Планувальник генерує
# правило НА КОЖЕН якір; ланцюжок станів: після забору вода змішується з холодною,
# далі остигає до наступного вікна. P2: якорі з event_log (середні water_draw).
DEMAND_SCHEDULE = {
    "weekday": [
        {"key": "am", "at": (7, 20), "liters": 40, "target_c": 55.0},   # ранковий душ
        {"key": "pm", "at": (19, 45), "liters": 15, "target_c": 45.0},  # посуд/умивання
    ],
    "weekend": [
        {"key": "am", "at": (9, 15), "liters": 40, "target_c": 55.0},
        {"key": "pm", "at": (19, 45), "liters": 15, "target_c": 45.0},
    ],
}


def _anchors_of(day) -> list[dict]:
    return DEMAND_SCHEDULE["weekend" if day.weekday() >= 5 else "weekday"]


def demand_anchor_for(day) -> tuple[int, int]:
    """(год, хв) ПЕРШОГО якоря попиту для дати (зворотна сумісність)."""
    return _anchors_of(day)[0]["at"]


def demand_anchor(day) -> int:
    """Хвилина доби ПЕРШОГО якоря попиту для дати."""
    hh, mm = demand_anchor_for(day)
    return hh * 60 + mm


def _hhmm(minute: float) -> str:
    m = int(round(minute)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _delivered(temp_c: float, heat_end: float, ambient_c: float, volume_l: float,
               watts: float, start_rel: int) -> tuple[float, float, float]:
    """Скільки t°C буде на момент попиту, якщо закінчити нагрів на heat_end
    (τ — по дзеркалу фізики, чекання — що лишилось). -> (t°C на попит, τ, кВт·год)."""
    tau, kwh = heat_with_cooling(temp_c, heat_end, ambient_c, volume_l, watts,
                                 cool_k_per_h=COOL_K_PER_H)
    wait_h = max((start_rel - tau) / 60.0, 0.0)
    return cooled(heat_end, ambient_c, wait_h, COOL_K_PER_H), tau, kwh


def _solve_heat_end(temp_c: float, demand_target_c: float, ambient_c: float,
                    volume_l: float, watts: float, start_rel: int
                    ) -> tuple[float | None, float, float, float | None]:
    """Компенсація остигання для слота: знайти heat_end, щоб на момент попиту
    була ЗАПИТАНА t°C. delivered(heat_end) монотонна -> бісекція на [target, 85].

    -> (heat_end_c | None, tau, kwh, reject_reason | None)
    """
    tau0, kwh0 = heat_with_cooling(temp_c, demand_target_c, ambient_c, volume_l,
                                   watts, cool_k_per_h=COOL_K_PER_H)
    if start_rel - tau0 < BUFFER_MIN:
        return None, tau0, kwh0, "Not enough time to heat before demand"

    # навіть зі стелею не дотягнемо?
    delivered_max, tau_max, kwh_max = _delivered(temp_c, BOILER_MAX_C, ambient_c,
                                                 volume_l, watts, start_rel)
    if delivered_max < demand_target_c - 0.25:
        return None, tau_max, kwh_max, (
            f"Even heating to the maximum {BOILER_MAX_C:.0f}°C cools to "
            f"{delivered_max:.1f}°C, below the {demand_target_c:.0f}°C target")

    lo, hi = demand_target_c, BOILER_MAX_C
    d_lo, tau, kwh = _delivered(temp_c, lo, ambient_c, volume_l, watts, start_rel)
    if d_lo >= demand_target_c - 0.25:
        return lo, tau, kwh, None      # компенсація не потрібна (слот близько)
    for _ in range(24):
        mid = (lo + hi) / 2.0
        d, t_mid, k_mid = _delivered(temp_c, mid, ambient_c, volume_l, watts, start_rel)
        if d >= demand_target_c - 0.25:
            hi, tau, kwh = mid, t_mid, k_mid
        else:
            lo = mid
    return hi, tau, kwh, None


def simulate_slots(temp_c: float, target_c: float, volume_l: float, watts: float,
                   demand_min: int, slots: list[dict],
                   ambient_c: float = AMBIENT_C) -> dict:
    """Чисте рішення планувальника (без БД, без LLM).

    target_c = ЗАПИТАНА температура на момент попиту (не кінця нагріву!):
    для кожного слота рахується heat_end_c <= 85°C з компенсацією остигання,
    а вартість — інтегралом ціни по 5-хв чанках нагрівного вікна (як лічильник).

    -> {candidates[], best|None, why[], inputs_trace, kwh, tau_min, explanation}
       кандидат: {start_min, hhmm, start_rel, price, heat_end_c, kwh, cost_pln,
                  temp_at_demand, wait_h, feasible, reject_reason, price_breakdown}
    """
    inputs_trace = {
        "temp_c": f"Current boiler temperature: {temp_c:.1f}°C",
        "target_c": f"Requested temperature at demand: {target_c:.0f}°C",
        "demand_min": f"Demand anchor: {_hhmm(demand_min)} (DEMAND_ANCHORS)",
        "slots": f"Tariff bands: {len(slots)}",
        "physics": (f"Heating limit {BOILER_MAX_C:.0f}°C, Newton cooling "
                    f"k={COOL_K_PER_H}/hour, device tick mirrored minute by minute"),
        "heater": f"Volume {volume_l:.0f} L, power {watts:.0f} W (device config)",
    }

    if target_c > BOILER_MAX_C:
        return {"candidates": [], "best": None, "kwh": 0.0, "tau_min": 0.0,
                "why": [f"Requested temperature {target_c:.0f}°C exceeds the boiler's "
                        f"physical maximum of {BOILER_MAX_C:.0f}°C."],
                "inputs_trace": inputs_trace,
                "explanation": "The requested temperature exceeds the physical maximum of 85°C."}

    if target_c - temp_c < MIN_DELTA_C:
        return {"candidates": [], "best": None, "kwh": 0.0, "tau_min": 0.0,
                "why": [f"The boiler is already close to the requested temperature "
                        f"({temp_c:.1f}°C vs {target_c:.0f}°C). Avoid heating extra water "
                        "that would cool without being used."],
                "inputs_trace": inputs_trace,
                "explanation": "No plan needed: the boiler is already hot enough."}

    candidates = []
    for start_rel in range(HORIZON_H * 60, 0, -STEP_MIN):
        minute = (demand_min - start_rel) % 1440
        price = price_at(slots, minute)
        heat_end, tau, kwh, reason = _solve_heat_end(
            temp_c, target_c, ambient_c, volume_l, watts, start_rel)
        wait_h = max((start_rel - tau) / 60.0, 0.0)
        cost, breakdown = (None, {})
        if reason is None and price is not None:
            cost, breakdown = heating_cost_pln(demand_min - start_rel, tau, watts, slots)
            if cost is None:
                reason = "Heating window falls outside the tariff bands"
        if reason is None and price is None:
            reason = "Start time is outside the tariff bands"
        # показова t°C на момент попиту: для відкинутих — що вдалося б у кращому випадку
        temp_show = (cooled(heat_end, ambient_c, wait_h, COOL_K_PER_H)
                     if heat_end is not None else None)
        if reason is None:
            temp_show = cooled(heat_end, ambient_c, wait_h, COOL_K_PER_H)
            if temp_show < target_c - 0.25:
                reason = f"Only {temp_show:.1f}°C is reachable"
        candidates.append({
            "start_min": minute, "hhmm": _hhmm(minute), "start_rel": start_rel,
            "price": price, "heat_end_c": (round(heat_end, 1)
                                           if heat_end is not None else None),
            "kwh": round(kwh, 2),
            "cost_pln": cost,
            "temp_at_demand": (round(temp_show, 1) if temp_show is not None else None),
            "wait_h": round(wait_h, 1),
            "feasible": reason is None,
            "reject_reason": reason,
            "price_breakdown": [{"price": p, "kwh": round(v, 2)}
                                for p, v in sorted(breakdown.items())],
        })

    feasible = [c for c in candidates if c["feasible"]]
    if not feasible:
        return {"candidates": candidates, "best": None, "kwh": 0.0, "tau_min": 0.0,
                "why": ["No slot in the available window reaches the requested temperature: "
                        f"{_reject_summary(candidates)}"],
                "inputs_trace": inputs_trace,
                "explanation": "No feasible window was found. See the rejection reasons."}

    # мінімальна чесна ВАРТІСТЬ; при рівних — пізніший слот (менше втрат на чекання)
    best = min(feasible, key=lambda c: (c["cost_pln"], c["start_rel"]))
    for c in feasible:
        if c is best:
            continue
        c["reject_reason"] = ("Same cost — later slot selected (less heat loss)"
                              if c["cost_pln"] == best["cost_pln"] else "More expensive slot")

    why = [
        f"Cost of {best['cost_pln']:.2f} PLN is the lowest among {len(feasible)} "
        f"feasible slots (price × kWh, including tariff boundary crossings).",
    ]
    start_m = (demand_min - best["start_rel"]) % 1440
    end_m = (demand_min - best["start_rel"] + best["kwh"] * 60000.0 / watts) % 1440
    if len(best["price_breakdown"]) > 1:
        parts = " + ".join(f"{b['kwh']:.2f} kWh at {b['price']:.2f}"
                           for b in best["price_breakdown"])
        why.append(f"Heating from {_hhmm(start_m)} to {_hhmm(end_m)} crosses tariff "
                   f"bands: {parts}.")
    else:
        why.append(f"The entire heating window {_hhmm(start_m)}–{_hhmm(end_m)} is "
                   f"within one tariff band at {best['price']:.2f} PLN/kWh.")
    why.append(
        f"Cooling compensation: heating ends at {best['heat_end_c']:.1f}°C to deliver "
        f"{target_c:.0f}°C at {_hhmm(demand_min)} (estimated {best['temp_at_demand']:.1f}°C).")
    cheaper = [c for c in candidates if not c["feasible"]
               and c["price"] is not None and c["price"] < best["price"]]
    if cheaper:
        ch = min(cheaper, key=lambda c: c["price"])
        why.append(f"Cheaper slot {ch['hhmm']} ({ch['price']:.2f}) was rejected: "
                   f"{ch['reject_reason']}.")

    best_out = dict(best)
    best_out["tau_min"] = round(best["kwh"] * 60000.0 / watts, 1)
    best_out["why"] = why

    # база (контрфакт, E5-прозорість): boost просто перед попитом — ті самі
    # чесні чанки; ЕКОНОМІЯ = база − план (виграємо ціною, не кількістю)
    tau_base, _ = heat_with_cooling(temp_c, target_c, ambient_c, volume_l, watts,
                                     cool_k_per_h=COOL_K_PER_H)
    baseline_cost, _ = heating_cost_pln(demand_min - 30, tau_base, watts, slots)
    saved_pln = (round(baseline_cost - best["cost_pln"], 2)
                 if baseline_cost is not None else None)
    if baseline_cost is not None:
        why.insert(0, f"Cost: baseline (heat just before demand) ~{baseline_cost:.2f} PLN "
                      f"vs plan {best['cost_pln']:.2f} PLN — saving ~{saved_pln:.2f} PLN.")

    explanation = (f"Heat at {best['hhmm']} to {best['heat_end_c']:.0f}°C "
                   f"(~{best_out['tau_min']:.0f} min, {best['kwh']:.2f} kWh): "
                   f"water reaches {best['temp_at_demand']:.1f}°C by demand at "
                   f"{_hhmm(demand_min)}.")
    return {"candidates": candidates, "best": best_out, "why": why,
            "inputs_trace": inputs_trace, "kwh": best["kwh"],
            "tau_min": best_out["tau_min"], "explanation": explanation,
            "baseline": ({"label": "Heat just before demand",
                          "cost_pln": baseline_cost} if baseline_cost is not None else None),
            "saved_pln": saved_pln}


def _reject_summary(candidates: list[dict]) -> str:
    """Коротка статистика відсіювань для пояснення."""
    counts: dict[str, int] = {}
    for c in candidates:
        r = c["reject_reason"] or ""
        key = ("Not enough time" if "Not enough time" in r else
               "Below target at maximum heat" if "maximum" in r else
               "Outside tariff bands" if "bands" in r else "Other")
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{k}: {v}" for k, v in counts.items()) or "—"


# ---------- продакшн-планувальник (тонка обгортка над simulate_slots) ----------

def _anchor_dt(day, anchor: dict) -> datetime:
    hh, mm = anchor["at"]
    return datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)


def _cleanup_day(db: Session, demand_day, prefix: str = "optimizer_boiler_",
                 device_id: str = "boiler_bath") -> None:
    """Прибрати СВОЇ (за prefix) старі плани/правила оптимізатора на дату."""
    iso = demand_day.isoformat()
    for r in db.query(Rule).filter(Rule.origin == "optimizer",
                                   Rule.validity.isnot(None)).all():
        if (r.validity or {}).get("date") == iso and r.id.startswith(prefix):
            db.delete(r)
    day0 = datetime.combine(demand_day, datetime.min.time())
    db.query(OptimizerPlan).filter(
        OptimizerPlan.status == "planned",
        OptimizerPlan.device_id == device_id,
        OptimizerPlan.window_start >= day0,
        OptimizerPlan.window_start < day0 + timedelta(days=1)
    ).update({"status": "skipped"})


def plan_boiler_day(db: Session, now: datetime) -> list[OptimizerPlan]:
    """Плани на КОЖЕН якір попиту гарячої води (душ + посуд; FEATURES E5).

    Ланцюжок станів: після виконання якора вода змішується з холодною
    (забір L літрів) і остигає до наступного вікна. Якір без економії ->
    чесне «не варто», без правила.
    """
    dev = db.query(Device).get("boiler_bath")
    if not dev:
        return []
    state = dev.state
    vol = state.get("volume_l", 80)
    watts = 2000  # boost

    day = now.date()
    anchors = [{"dt": _anchor_dt(day, a), **a} for a in _anchors_of(day)]
    upcoming = [a for a in anchors if a["dt"] > now]
    if not upcoming:
        day += timedelta(days=1)
        anchors = [{"dt": _anchor_dt(day, a), **a} for a in _anchors_of(day)]
        upcoming = anchors

    slots = slots_from_tariffs(db)
    _cleanup_day(db, day)

    owner = db.query(User).filter(User.role == "owner").first()
    temp_eff = state.get("temp_c", 30.0)
    plans: list[OptimizerPlan] = []

    for i, anchor in enumerate(upcoming):
        demand_min = anchor["dt"].hour * 60 + anchor["dt"].minute
        sim = simulate_slots(temp_eff, anchor["target_c"], vol, watts,
                             demand_min, slots)
        best = sim["best"]

        if best is not None:
            # база: що зробив би мешканець — boost просто перед якорем
            tau_base, kwh_base = heat_with_cooling(temp_eff, anchor["target_c"],
                                                   AMBIENT_C, vol, watts,
                                                   cool_k_per_h=COOL_K_PER_H)
            baseline_cost, _ = heating_cost_pln(demand_min - 30, tau_base, watts, slots)
            if baseline_cost is None:
                baseline_cost = round(kwh_base * max(
                    (s.get("price", s.get("price_pln_kwh", 0.0)) for s in slots),
                    default=0.85), 2)
            saved = round(baseline_cost - best["cost_pln"], 2)
            if saved > 0:
                best_start = anchor["dt"] - timedelta(minutes=best["start_rel"])
                window_end = best_start + timedelta(minutes=best["tau_min"])
                explanation = (sim["explanation"] +
                 f" Heating just before demand would cost "
                 f"~{baseline_cost:.2f} PLN (τ≈{tau_base:.0f} min) — "
                 f"saving ~{saved:.2f} PLN.")
                cron = f"{best_start.minute} {best_start.hour} * * *"
                db.add(Rule(
                    id=f"optimizer_boiler_{day.isoformat()}_{anchor['key']}",
                    name=(f"Optimized boiler heating {day.isoformat()} "
                          f"({anchor['key']})"),
                    type="mandatory", origin="optimizer",
                    created_by=owner.id if owner else 1,
                    trigger={"kind": "time", "cron": cron},
                    actions=[
                        {"device": "boiler_bath", "action": "set_target",
                         "params": {"target_c": best["heat_end_c"]}},
                        {"device": "boiler_bath", "action": "set_mode",
                         "params": {"mode": "boost"}},
                    ],
                    validity={"date": day.isoformat()},
                    explanation=explanation, priority=50))
                plan = OptimizerPlan(ts=now, device_id="boiler_bath",
                                      window_start=best_start, window_end=window_end,
                                      expected_saving_pln=saved, status="planned",
                                      explanation=explanation)
                db.add(plan)
                plans.append(plan)

        # ланцюжок стану до наступного якоря: забір змішує з холодною, потім остигання
        delivered = best["temp_at_demand"] if best is not None else anchor["target_c"]
        liters = anchor["liters"]
        temp_after_draw = ((delivered * max(vol - liters, 0)
                            + AMBIENT_C * liters) / vol)
        if i + 1 < len(upcoming):
            hours = (upcoming[i + 1]["dt"] - anchor["dt"]).total_seconds() / 3600.0
            temp_eff = cooled(temp_after_draw, AMBIENT_C, hours, COOL_K_PER_H)

    db.commit()
    return plans


def plan_boiler(db: Session, now: datetime) -> OptimizerPlan | None:
    """Сумісність: перший план доби (або None)."""
    plans = plan_boiler_day(db, now)
    return plans[0] if plans else None


def run_all_planners(db: Session, now: datetime) -> list[OptimizerPlan]:
    """03:00-оркестрація: усі плановані навантаження (бойлер + батарея + пральна).
    Кожен планувальник незалежний: збій/відсутність одного не ламає інших."""
    import importlib
    plans = plan_boiler_day(db, now)
    for mod_name, fn_name in (("battery_planner", "plan_battery_day"),
                              ("washer_planner", "plan_washer_day")):
        try:
            mod = importlib.import_module(f".{mod_name}", package=__package__)
            plans += getattr(mod, fn_name)(db, now)
        except Exception:  # noqa: BLE001 — планувальники незалежні
            continue
    return plans


def run_plan_job(now: datetime) -> list[OptimizerPlan]:
    db: Session = SessionLocal()
    try:
        return run_all_planners(db, now)
    finally:
        db.close()
