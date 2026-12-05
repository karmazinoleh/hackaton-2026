"""R7: календар як головний інструмент планування.

GET  /api/calendar/grid?month=YYYY-MM     — місяць-грід: події (усі джерела,
                                            діапазони розгортаються по днях)
                                            + оверайди дня (правила з validity)
POST /api/calendar/describe {description} — describe-first: опис події → ШІ
                                            (structured output) → RuleProposal
                                            (kind='calendar') → модалка
POST /api/calendar/manual {title}         — ручна порожня заготовка (без LLM)

Плюс legacy-ендпоінти .ics-пропозицій (тепер із явним RBAC і WS-пушами):
GET  /api/calendar/events · GET /api/calendar/proposals
POST /api/calendar/proposals/{pid}/accept|reject

RBAC мутацій: module:rules/create_rule (owner + member; гість Марк → 403).
Валідатор далі перевіряє права автора на КОЖНУ дію пакета.
"""
import calendar as pycal
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..calendar.planner import blank_manual_proposal, describe_proposal
from ..db import get_db
from ..models import CalendarEvent, CalendarProposal, Rule, User
from ..rules.proposals import apply_operations, validate_operations
from ..rules.validator import fill_action_defaults, validate_rule
from ..security.deps import get_current_user, require_perm
from ..security.rbac import has_perm

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


def _require_rules_perm(db: Session, user: User) -> None:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not "
                                 "have permission to plan events / manage rules.")


# ---------- місяць-грід ----------

def _rule_days(rule: Rule, month_days: list[str]) -> list[str]:
    """Дні місяця, які покриває validity правила (date | date_from..date_to)."""
    v = rule.validity or {}
    if v.get("date"):
        return [v["date"]] if v["date"] in month_days else []
    dfrom, dto = v.get("date_from"), v.get("date_to")
    if dfrom or dto:
        lo = dfrom or month_days[0]
        hi = dto or month_days[-1]
        return [d for d in month_days if lo <= d <= hi]
    return []


@router.get("/grid")
def grid(request: Request, month: str | None = None, db=Depends(get_db)):
    """Події + оверайди одного місяця одним запитом (клієнт не збирає сам)."""
    now = request.app.state.rt.clock.now()
    m = month or now.strftime("%Y-%m")
    try:
        first = datetime.strptime(m + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, "month must look like YYYY-MM")
    ndays = pycal.monthrange(first.year, first.month)[1]
    month_days = [(first + timedelta(days=i)).date().isoformat()
                  for i in range(ndays)]
    window_start = first
    window_end = first + timedelta(days=ndays)

    events = (db.query(CalendarEvent)
              .filter(CalendarEvent.ends_at >= window_start,
                      CalendarEvent.starts_at < window_end)
              .order_by(CalendarEvent.starts_at).all())
    ev_days: dict[str, list] = {d: [] for d in month_days}
    for e in events:
        cur = e.starts_at
        while cur <= e.ends_at and cur < window_end:
            key = cur.date().isoformat()
            if key in ev_days:
                ev_days[key].append({"id": e.id, "title": e.title,
                                     "starts_at": str(e.starts_at),
                                     "ends_at": str(e.ends_at),
                                     "source": e.source})
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)

    rules = (db.query(Rule).filter(Rule.is_active.is_(True),
                                   Rule.validity.isnot(None)).all())
    ov_days: dict[str, list] = {d: [] for d in month_days}
    for r in rules:
        days = _rule_days(r, month_days)
        brief = {"id": r.id, "name": r.name, "origin": r.origin, "type": r.type,
                 "trigger": r.trigger, "actions": r.actions, "validity": r.validity,
                 "explanation": r.explanation}
        for d in days:
            ov_days[d].append(brief)

    return {"month": m, "days": {d: {"events": ev_days[d], "overrides": ov_days[d]}
                                 for d in month_days}}


# ---------- describe-first / manual (R7) ----------

class DescribeIn(BaseModel):
    description: str


@router.post("/describe")
def describe(body: DescribeIn, request: Request,
             user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    text = (body.description or "").strip()
    if not text:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["description cannot be empty"]})
    p = describe_proposal(db, request.app.state.rt, user, text)
    return {"ok": True, "proposal_id": p.id, "kind": p.kind, "ai": bool(p.operations)}


class ManualIn(BaseModel):
    title: str


@router.post("/manual")
def manual(body: ManualIn, request: Request,
           user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["title cannot be empty"]})
    p = blank_manual_proposal(db, request.app.state.rt, user, title)
    return {"ok": True, "proposal_id": p.id, "kind": p.kind}


# ---------- події (.ics + user) і legacy-пропозиції ----------

@router.get("/events")
def calendar_events(db=Depends(get_db)):
    rows = db.query(CalendarEvent).order_by(CalendarEvent.starts_at).limit(60).all()
    return [{"id": e.id, "title": e.title, "starts_at": e.starts_at,
             "ends_at": e.ends_at, "source": e.source} for e in rows]


@router.get("/proposals")
def calendar_proposals(db=Depends(get_db)):
    rows = (db.query(CalendarProposal)
            .order_by(CalendarProposal.id.desc()).limit(20).all())
    return [{"id": p.id, "explanation": p.explanation, "proposed_rule": p.proposed_rule,
             "status": p.status, "event_id": p.event_id} for p in rows]


@router.post("/proposals/{pid}/accept")
def accept_calendar(pid: int, request: Request,
                    user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    p = db.get(CalendarProposal, pid)
    if not p or p.status != "pending":
        raise HTTPException(404, "proposal not pending")
    draft = dict(p.proposed_rule)
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    ok, errors = validate_rule(db, draft, user)
    if not ok:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    import re, time
    rid = re.sub(r"[^a-z0-9]+", "_", draft["name"].lower()).strip("_")[:40] or "cal"
    rule = Rule(id=f"cal_{rid}_{int(time.time() * 1000) % 100000}",
                name=draft["name"], type=draft.get("type", "dynamic"),
                origin="calendar", created_by=user.id,
                trigger=draft.get("trigger", {}), conditions=[],
                actions=draft.get("actions", []), context_guard=None,
                validity=draft.get("validity"), explanation=draft.get("explanation", ""))
    db.add(rule)
    p.status = "accepted"
    db.commit()
    rt = request.app.state.rt
    rt.hub.broadcast_sync("rule_created",
                          {"id": rule.id, "name": rule.name, "origin": "calendar",
                           "by": user.display_name})
    return {"ok": True, "rule_id": rule.id}


@router.post("/proposals/{pid}/reject")
def reject_calendar(pid: int, request: Request,
                    user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    p = db.get(CalendarProposal, pid)
    if p:
        p.status = "rejected"
        db.commit()
        request.app.state.rt.hub.broadcast_sync(
            "calendar_changed", {"reason": "proposal_rejected", "proposal_id": p.id})
    return {"ok": True}
