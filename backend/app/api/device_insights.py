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
from sqlalchemy.orm import Session

from ..db import get_db
from ..devices import REGISTRY
from ..models import Device, EventLog, OptimizerPlan, Room, Rule, RuleExecution, User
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
