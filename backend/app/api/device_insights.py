"""Сторінка девайса (A3/фронт): відмічені події + план роботи на найближчі дні.

Детерміністично, 0 токенів. Джерела:
  події     — event_log (дії/водорозбори/присутність) + rule_executions
              (спрацювання правил, що торкаються девайса);
  план      — optimizer_plans (вікна нагріву/заряду/прання) + розгортання
              cron-тригерів активних правил на горизонт (croniter);
  зв'язки   — правила класифікуються: за часом (time-тригер) або від інших
              девайсів (телеметрія-тригер + умови/guard на інших девайсах).
"""
from datetime import datetime, timedelta

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..devices import REGISTRY
from ..economy.core import slots_from_tariffs, price_at
from ..models import (Device, EventLog, OptimizerPlan, ProviderPlan, Room,
                      Rule, RuleExecution, User)
from ..security.deps import get_current_user
from ..security.rbac import has_perm

router = APIRouter(prefix="/api", tags=["device-insights"])

MAX_FIRES = 200  # захист від аномального cron


def _rule_touches(rule: Rule, device_id: str) -> bool:
    tr = rule.trigger or {}
    if tr.get("device") == device_id:
        return True
    for section in ("actions", "conditions"):
        for item in getattr(rule, section) or []:
            if item.get("device") == device_id:
                return True
    for g in (rule.context_guard or {}).get("expect", []):
        if g.get("device") == device_id:
            return True
    return False


def _other_devices(rule: Rule, device_id: str, names: dict[str, str]) -> list[dict]:
    """Інші девайси, залучені у правило (тригер/умови/guard/дії) з ролями."""
    tr = rule.trigger or {}
    pairs: list[tuple[str | None, str]] = [(tr.get("device"), "тригер")]
    pairs += [(c.get("device"), "умова") for c in rule.conditions or []]
    pairs += [(g.get("device"), "guard") for g in (rule.context_guard or {}).get("expect", [])]
    pairs += [(a.get("device"), "дія") for a in rule.actions or []]
    out: list[dict] = []
    seen: set[str] = set()
    for dev_id, role in pairs:
        if not dev_id or dev_id == device_id or dev_id in seen:
            continue
        seen.add(dev_id)
        out.append({"id": dev_id, "name": names.get(dev_id, dev_id), "role": role})
    return out


def _dep_kind(rule: Rule) -> str:
    """time — за розкладом; telemetry — за показами девайса."""
    return "time" if (rule.trigger or {}).get("kind") == "time" else "telemetry"


def _hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def _event_label(kind: str, payload: dict, source: str) -> str:
    if kind == "action":
        action = payload.get("action", "?")
        params = payload.get("params") or {}
        ps = (", ".join(f"{k}={v}" for k, v in params.items())) if params else ""
        return f"Дія: {action}{(' · ' + ps) if ps else ''}"
    if kind == "water_draw":
        return f"Забір гарячої води: {payload.get('liters', '?')} л"
    if kind == "presence":
        return f"Присутність: {payload.get('presence', '?')}"
    if kind == "motion":
        return "Рух зафіксовано"
    if kind == "state":
        return "Зміна стану"
    return kind


_STATUS_LABELS = {
    "executed": "виконано",
    "skipped": "пропущено",
    "arbitrated": "арбітраж",
    "delayed": "відкладено",
    "precheck": "пре-чек (T−5)",
}


def _exec_label(status: str, detail: dict) -> str:
    base = _STATUS_LABELS.get(status, status)
    if status == "skipped" and detail.get("reason") == "conditions":
        return "Пропущено: умови не збіглися"
    if status == "delayed" and detail.get("delayed_until"):
        return f"Відкладено арбітром до {_hhmm(datetime.fromisoformat(str(detail['delayed_until'])))}"
    return base


def _rule_card(rule: Rule, device_id: str, names: dict[str, str]) -> dict:
    return {
        "id": rule.id, "name": rule.name, "type": rule.type, "origin": rule.origin,
        "priority": rule.priority, "is_active": rule.is_active,
        "explanation": rule.explanation,
        "trigger": rule.trigger, "conditions": rule.conditions,
        "actions": rule.actions, "guard": rule.context_guard,
        "validity": rule.validity, "dep": _dep_kind(rule),
        "others": _other_devices(rule, device_id, names),
    }


@router.get("/devices/{device_id}/insights")
def device_insights(device_id: str, request: Request, days: int = 3,
                    events_limit: int = 80,
                    user: User = Depends(get_current_user), db=Depends(get_db)):
    row = db.get(Device, device_id)
    if not row:
        raise HTTPException(404, f"Девайс '{device_id}' не знайдено")
    # RBAC: читання подій/плану = право 'read' на девайс (кімнатний дозвіл покриває)
    if not has_perm(db, user.id, f"device:{device_id}", "read"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не має права "
                                 f"'read' на '{device_id}'")
    rt = request.app.state.rt
    now = rt.clock.now()
    horizon = now + timedelta(days=max(1, min(days, 7)))
    names = {d.id: d.name for d in db.query(Device).all()}
    room = db.get(Room, row.room_id)
    cap = REGISTRY[row.type].capability() if row.type in REGISTRY else {}

    rules = [r for r in db.query(Rule).all() if _rule_touches(r, device_id)]
    rule_by_id = {r.id: r for r in rules}
    active = [r for r in rules if r.is_active]

    # ---------- відмічені події (мержимо event_log + rule_executions) ----------
    logs = (db.query(EventLog).filter(EventLog.device_id == device_id)
            .order_by(EventLog.ts.desc(), EventLog.id.desc())
            .limit(events_limit).all())
    events: list[dict] = []
    for lg in logs:
        events.append({
            "ts": lg.ts, "kind": "log", "log_kind": lg.kind, "source": lg.source,
            "payload": lg.payload or {},
            "label": _event_label(lg.kind, lg.payload or {}, lg.source),
            "dep": None,
        })
    if rule_by_id:
        execs = (db.query(RuleExecution)
                 .filter(RuleExecution.rule_id.in_(list(rule_by_id.keys())))
                 .order_by(RuleExecution.ts.desc(), RuleExecution.id.desc())
                 .limit(events_limit).all())
        for ex in execs:
            r = rule_by_id[ex.rule_id]
            events.append({
                "ts": ex.ts, "kind": "rule", "log_kind": ex.status,
                "source": "rule", "payload": ex.detail or {},
                "rule_id": r.id, "rule_name": r.name, "rule_type": r.type,
                "rule_origin": r.origin, "status": ex.status,
                "label": f"Правило «{r.name}» — {_exec_label(ex.status, ex.detail or {})}",
                "dep": _dep_kind(r),
            })
    events.sort(key=lambda e: (e["ts"] or now), reverse=True)
    events = events[:events_limit]

    # ---------- план роботи: вікна оптимізатора ----------
    windows = []
    for p in (db.query(OptimizerPlan)
              .filter(OptimizerPlan.device_id == device_id,
                      OptimizerPlan.status == "planned",
                      OptimizerPlan.window_end >= now)
              .order_by(OptimizerPlan.window_start).limit(40).all()):
        windows.append({
            "start": p.window_start, "end": p.window_end,
            "saving_pln": p.expected_saving_pln, "explanation": p.explanation,
            "title": "Вікно оптимізатора",
        })

    # ---------- план роботи: розгортання cron-тригерів активних правил ----------
    fires: list[dict] = []
    for r in active:
        trig = r.trigger or {}
        if trig.get("kind") != "time" or not trig.get("cron"):
            continue
        validity_date = (r.validity or {}).get("date")
        try:
            it = croniter(trig["cron"], now + timedelta(seconds=1))
            t = it.get_next(datetime)
            while t <= horizon and len(fires) < MAX_FIRES:
                if not validity_date or t.date().isoformat() == validity_date:
                    fires.append({
                        "at": t, "rule_id": r.id, "name": r.name,
                        "type": r.type, "origin": r.origin,
                        "explanation": r.explanation,
                        "actions": r.actions or [],
                        "one_off": bool(validity_date),
                    })
                t = it.get_next(datetime)
        except (KeyError, ValueError):
            continue  # аномальний cron не ламає сторінку
    fires.sort(key=lambda f: f["at"])

    return {
        "now": now,
        "device": {"id": row.id, "name": row.name, "type": row.type,
                   "room": room.name if room else "", "state": dict(row.state or {}),
                   "capability": cap},
        "events": events,
        "windows": windows,
        "fires": fires,
        "rules": [_rule_card(r, device_id, names) for r in rules],
    }


# ---------- денна симуляція: цінові зони + термо-крива дня ----------

COOL_K_MIN = 0.05 / 60.0     # дзеркало ThermalDevice.cool_k_per_h
CP_WATER = 4186.0            # Дж/кг·K — дзеркало _thermal_tick
AMBIENT_BASE, AMBIENT_AMP = 20.5, 2.5   # дзеркало simulator.engine


def _ambient_at(day0: datetime, minute: int) -> float:
    import math
    return AMBIENT_BASE + AMBIENT_AMP * math.sin(
        2 * math.pi * (minute - 240) / 1440.0)


def _cond_true(cond: dict, state: dict) -> bool:
    """Мінімальне дзеркало rules.conditions.eval_condition (для self-телеметрії)."""
    from ..rules.conditions import eval_condition
    return eval_condition(cond, lambda _id: state)


def _apply_rule_actions(sim_state: dict, actions: list[dict], device_id: str) -> list[dict]:
    """Дії правила над цим девайсом у симуляції -> список людських змін."""
    changed: list[dict] = []
    for a in actions or []:
        if a.get("device") != device_id:
            continue
        act, p = a.get("action"), a.get("params") or {}
        if act == "set_mode":
            mode = str(p.get("mode", "eco"))
            sim_state["mode"] = mode
            sim_state["power"] = "off" if mode == "off" else "on"
            changed.append({"what": "mode", "value": mode})
        elif act == "set_target":
            sim_state["target_c"] = float(p.get("target_c", sim_state.get("target_c", 55)))
            changed.append({"what": "target_c", "value": sim_state["target_c"]})
        elif act == "turn_on":
            sim_state["power"] = "on"
            changed.append({"what": "power", "value": "on"})
        elif act == "turn_off":
            sim_state["power"] = "off"
            changed.append({"what": "power", "value": "off"})
        # set_standby_target / set_usage_target — дефолти, нагрів не змінюють
    return changed


@router.get("/devices/{device_id}/day")
def device_day(device_id: str, request: Request, date: str | None = None,
               user: User = Depends(get_current_user), db=Depends(get_db)):
    """Один день для сторінки девайса (графік у стилі playground):
    цінові зони плану постачання, спрацювання правил цього дня, вікна
    оптимізатора і — для термо-девайсів — симуляція температури по хвилинах
    (дзеркало ThermalDevice._thermal_tick + забори води з DEMAND_SCHEDULE).

    Детерміністично, 0 токенів. Для майбутніх днів стартова t°C = дефолт
    підтримання (standby_target_c/target_c); для сьогодні — поточна t°C.
    """
    row = db.get(Device, device_id)
    if not row:
        raise HTTPException(404, f"Device '{device_id}' not found")
    if not has_perm(db, user.id, f"device:{device_id}", "read"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 f"permission 'read' for '{device_id}'")
    rt = request.app.state.rt
    now = rt.clock.now()
    from datetime import time as dtime, timedelta

    try:
        day = (datetime.strptime(date, "%Y-%m-%d").date() if date else now.date())
    except ValueError:
        raise HTTPException(422, "date must be YYYY-MM-DD")
    day0 = datetime.combine(day, dtime.min)
    is_today = day == now.date()

    # цінові зони: поточний план постачання (як у пісочниці), фолбек — тарифи
    plan = db.query(ProviderPlan).filter(ProviderPlan.is_current.is_(True)).first()
    bands = ([{"starts_min": s["starts_min"], "ends_min": s["ends_min"],
               "price": s.get("price_pln_kwh", s.get("price", 0.85))}
              for s in (plan.slots or [])] if plan else None) \
        or slots_from_tariffs(db)

    # правила дня: активні, time-тригер, validity порожня або == date
    from croniter import croniter
    day_rules = [r for r in db.query(Rule).filter(Rule.is_active.is_(True)).all()
                 if _rule_touches(r, device_id)
                 and (r.trigger or {}).get("kind") == "time"
                 and (not (r.validity or {}).get("date")
                      or (r.validity or {}).get("date") == day.isoformat())]
    # self-телеметрія (напр. безпека бойлера >85 -> off) — теж у симуляції
    self_tele = [r for r in db.query(Rule).filter(Rule.is_active.is_(True)).all()
                 if (r.trigger or {}).get("kind") == "telemetry"
                 and (r.trigger or {}).get("device") == device_id]

    firings: list[dict] = []
    for r in day_rules:
        try:
            it = croniter(r.trigger["cron"], day0 - timedelta(minutes=1))
            t = it.get_next(datetime)
            while t < day0 + timedelta(days=1):
                firings.append({"min": t.hour * 60 + t.minute, "rule_id": r.id,
                                "name": r.name, "type": r.type, "origin": r.origin,
                                "actions": r.actions or []})
                t = it.get_next(datetime)
        except (KeyError, ValueError):
            continue
    firings.sort(key=lambda f: f["min"])
    firings_by_min: dict[int, list[dict]] = {}
    for f in firings:
        firings_by_min.setdefault(f["min"], []).append(f)

    # вікна оптимізатора, що перетинають день
    windows: list[dict] = []
    for p in (db.query(OptimizerPlan)
              .filter(OptimizerPlan.device_id == device_id,
                      OptimizerPlan.status == "planned",
                      OptimizerPlan.window_end >= day0,
                      OptimizerPlan.window_start < day0 + timedelta(days=1))
              .order_by(OptimizerPlan.window_start).all()):
        s = p.window_start if p.window_start >= day0 else day0
        e = p.window_end if p.window_end < day0 + timedelta(days=1) else day0 + timedelta(days=1)
        windows.append({"start_min": (s - day0).total_seconds() // 60,
                        "end_min": (e - day0).total_seconds() // 60,
                        "saving_pln": p.expected_saving_pln,
                        "explanation": p.explanation})

    out = {"date": day.isoformat(), "is_today": is_today, "bands": bands,
           "firings": firings, "windows": windows, "thermal": False,
           "series": None, "draws": [], "heating_windows": [],
           "initial_temp_c": None, "target_c": None}

    if row.type not in ("boiler", "heater"):
        return out

    # ---------- хвилинна симуляція термо-фізики ----------
    live = rt.engine.devices.get(device_id)
    st = dict(live.state) if live else dict(row.state or {})
    vol = float((row.config or {}).get("volume_l", 80))
    watts_by_mode = {"eco": float((row.config or {}).get("watts_eco", 800)),
                     "boost": float((row.config or {}).get("watts_boost", 2000))}

    sim_state = {"power": st.get("power", "on"), "mode": st.get("mode", "eco"),
                 "target_c": float(st.get("target_c", 55))}
    temp = float(st.get("temp_c", 32.0)) if is_today \
        else float(st.get("standby_target_c") or st.get("target_c", 55))
    out["initial_temp_c"], out["target_c"] = round(temp, 2), sim_state["target_c"]

    from ..optimizer.planner import _anchors_of
    anchors = [{"min": hh * 60 + mm, "liters": a["liters"]}
               for a in _anchors_of(day) for hh, mm in [a["at"]]] \
        if row.type == "boiler" else []
    anchors_by_min = {a["min"]: a["liters"] for a in anchors}

    # демо-оверайди користувача (кнопка на графіку): що-якщо забір води о HH:MM
    demo_draws: list[dict] = []
    demo_map = getattr(rt, "demo_draws", None)
    if demo_map and device_id in demo_map:
        for d in demo_map[device_id]:
            anchors_by_min[d["min"]] = d["liters"]
            demo_draws.append(d)
    demo_mins = {d["min"] for d in demo_draws}

    series: list[dict] = [{"min": 0, "temp_c": round(temp, 2)}]
    draws: list[dict] = []
    heating_windows: list[dict] = []
    heat_start: int | None = None
    tele_last: dict[str, int] = {}

    for m in range(1440):
        # 1) спрацювання правил на цю хвилину
        fired = firings_by_min.get(m, [])
        for f in fired:
            changed = _apply_rule_actions(sim_state, f["actions"], device_id)
            if changed:
                f["changed"] = changed
        # 2) self-телеметрія з cooldown 10 хв (дзеркало рушія)
        for r in self_tele:
            trig = r.trigger or {}
            last = tele_last.get(r.id, -10**9)
            if m - last < 10:
                continue
            cond = {"device": device_id, "field": trig.get("field"),
                    "op": trig.get("op"), "value": trig.get("value")}
            if _cond_true(cond, {**sim_state, "temp_c": temp}):
                tele_last[r.id] = m
                changed = _apply_rule_actions(sim_state, r.actions or [], device_id)
                if changed:
                    firings.append({"min": m, "rule_id": r.id, "name": r.name,
                                    "type": r.type, "origin": r.origin,
                                    "actions": r.actions or [],
                                    "changed": changed, "telemetry": True})
        # 3) забір гарячої води (якір попиту / демо-оверайд користувача)
        liters = anchors_by_min.get(m)
        if liters:
            temp = (temp * max(vol - liters, 0) + _ambient_at(day0, m) * liters) / vol
            draws.append({"min": m, "liters": liters, "demo": m in demo_mins})
        # 4) фізика: нагрів з клампом по target + охолодження Ньютона
        heating = (sim_state["power"] == "on" and sim_state["mode"] in ("eco", "boost")
                   and temp < sim_state["target_c"])
        watts = watts_by_mode.get(sim_state["mode"], 0.0) if heating else \
            (float((row.config or {}).get("standby_w", 15))
             if sim_state["power"] == "on" and row.type == "boiler" else 0.0)
        old_t = temp
        if heating:
            temp = min(sim_state["target_c"],
                       temp + watts * 60.0 / (CP_WATER * vol))
        deficit = sim_state["target_c"] - old_t
        # вікно нагріву = відновлення після провалу (дефіцит > 1°C):
        # мікро-підтримання eco біля target не рахуємо, щоб не заливати день
        if heating and heat_start is None and deficit > 1.0:
            heat_start = m
        if heat_start is not None and (not heating or deficit <= 0.1):
            heating_windows.append({"start_min": heat_start, "end_min": m})
            heat_start = None
        temp = _ambient_at(day0, m) + (temp - _ambient_at(day0, m)) * (1 - COOL_K_MIN)
        if m % 5 == 0:
            series.append({"min": m, "temp_c": round(temp, 2)})
    if heat_start is not None:
        heating_windows.append({"start_min": heat_start, "end_min": 1440})

    firings.sort(key=lambda f: f["min"])
    out.update({"thermal": True, "series": series, "draws": draws,
                "heating_windows": heating_windows})
    return out


# ---------- демо-оверайди забору води (кнопки на графіку бойлера) ----------

def _demo_draw_list(rt, device_id: str) -> list[dict]:
    if not hasattr(rt, "demo_draws"):
        rt.demo_draws = {}          # in-memory: демо-інструмент, чиститься рестартом
    return rt.demo_draws.setdefault(device_id, [])


class DemoDrawsIn(BaseModel):
    items: list[dict]  # [{time: "HH:MM", liters: float}]


@router.post("/devices/{device_id}/demo-draws")
def set_demo_draws(device_id: str, body: DemoDrawsIn, request: Request,
                   user: User = Depends(get_current_user), db=Depends(get_db)):
    """Демо-інструмент для графіка бойлера: задати список «що-якщо» заборів
    води (замінює попередній). Це ОВЕРЕЙД ГРАФІКА — реальний стан/лічильники
    не чіпаються. RBAC: control на девайс."""
    row = db.get(Device, device_id)
    if not row:
        raise HTTPException(404, f"Device '{device_id}' not found")
    if not has_perm(db, user.id, f"device:{device_id}", "control"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 f"permission 'control' for '{device_id}'")
    rt = request.app.state.rt
    items: list[dict] = []
    for raw in (body.items or [])[:12]:
        try:
            hh, mm = str(raw.get("time", "")).split(":")
            minute = int(hh) * 60 + int(mm)
            liters = float(raw.get("liters", 0))
        except (ValueError, AttributeError):
            raise HTTPException(422, "Each item must be {time: 'HH:MM', liters: number}")
        if not (0 <= minute < 1440):
            raise HTTPException(422, "time must be within one day (00:00–23:59)")
        if not (0 < liters <= 500):
            raise HTTPException(422, "liters must be 1–500")
        items.append({"min": minute, "liters": liters})
    lst = _demo_draw_list(rt, device_id)
    lst[:] = items
    return {"ok": True, "items": items}


@router.delete("/devices/{device_id}/demo-draws")
def clear_demo_draws(device_id: str, request: Request,
                     user: User = Depends(get_current_user), db=Depends(get_db)):
    row = db.get(Device, device_id)
    if not row:
        raise HTTPException(404, f"Device '{device_id}' not found")
    if not has_perm(db, user.id, f"device:{device_id}", "control"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 f"permission 'control' for '{device_id}'")
    rt = request.app.state.rt
    _demo_draw_list(rt, device_id).clear()
    return {"ok": True, "items": []}
