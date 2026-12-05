"""Звича, звіти, календар, статистика ШІ. Фінансові ендпоінти ізольовані RBAC."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import get_db
from ..models import (ArbitrationRequest, CalendarEvent, CalendarProposal,
                      DailySummary, HabitProposal, QuickPrompt, Rule,
                      SavingsLog, User)
from ..metrics.collect import weekly_report
from ..rules.validator import validate_rule
from ..security.deps import get_current_user, require_perm
from ..security.rbac import has_perm

router = APIRouter(prefix="/api", tags=["insights"])


# ---------- звича ----------

def _streak_of(p: HabitProposal) -> int:
    """Суворий streak (дні ПОСПІЛЬ) — з патерну майнера; legacy-рядки
    без нього -> кількість спостережених днів."""
    if isinstance(p.pattern, dict) and isinstance(p.pattern.get("streak"), int):
        return p.pattern["streak"]
    return len(p.source_days) if isinstance(p.source_days, list) else 0


@router.get("/habits/proposals")
def proposals(db=Depends(get_db)):
    rows = (db.query(HabitProposal).order_by(HabitProposal.id.desc()).limit(30).all())
    return [{"id": p.id, "pattern": p.pattern, "explanation": p.explanation,
             "confidence": p.confidence, "source_days": p.source_days,
             "streak": _streak_of(p),
             "day_class": p.day_class, "pattern_key": p.pattern_key,
             "suggested_rule": p.suggested_rule, "status": p.status,
             "accepted_as": p.accepted_as, "created": p.created} for p in rows]


class AcceptIn(BaseModel):
    as_type: str  # mandatory | dynamic


@router.post("/habits/proposals/{pid}/accept")
def accept(pid: int, body: AcceptIn, request: Request,
           user: User = Depends(get_current_user), db=Depends(get_db)):
    p = db.get(HabitProposal, pid)
    if not p or p.status != "pending":
        raise HTTPException(404, "proposal not pending")
    from ..rules.validator import fill_action_defaults
    draft = dict(p.suggested_rule)
    draft["type"] = body.as_type
    if body.as_type == "mandatory":
        draft["context_guard"] = None
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    ok, errors = validate_rule(db, draft, user)
    if not ok:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    import re, time
    rid = re.sub(r"[^a-z0-9]+", "_", draft["name"].lower()).strip("_")[:40] or "habit"
    rule = Rule(id=f"habit_{rid}_{int(time.time() * 1000) % 100000}",
                name=draft["name"], type=draft["type"], origin="habit",
                created_by=user.id, trigger=draft.get("trigger", {}),
                conditions=draft.get("conditions", []), actions=draft.get("actions", []),
                context_guard=draft.get("context_guard"),
                explanation=draft.get("explanation", ""))
    db.add(rule)
    p.status, p.accepted_as = "accepted", body.as_type
    db.commit()
    request.app.state.rt.hub.broadcast_sync("rule_created",
                                            {"id": rule.id, "name": rule.name,
                                             "origin": "habit"})
    return {"ok": True, "rule_id": rule.id}


@router.post("/habits/proposals/{pid}/reject")
def reject(pid: int, request: Request,
           user: User = Depends(require_perm("module:rules", "create_rule")),
           db=Depends(get_db)):
    # відхиляти пропозиції можуть ті, хто може їх приймати (створювати правила);
    # гість Марк отримає 403 — див. RBAC-перевертень у демо
    p = db.get(HabitProposal, pid)
    if p:
        p.status = "rejected"
        # кулдаун 7 діб рахуємо за ВІРТУАЛЬНИМ часом (правило №5 AGENTS.md)
        p.rejected_at = request.app.state.rt.clock.now()
        db.commit()
    return {"ok": True}


@router.get("/habits/summaries")
def summaries(days: int = 7, request: Request = None, db=Depends(get_db)):
    rt = request.app.state.rt if request else None
    rows = (db.query(DailySummary).order_by(DailySummary.date.desc())
            .limit(days).all())
    return {"days": [{"date": r.date, "text": r.summary_text} for r in rows],
            "ai_stats": rt.llm.stats() if rt else {}}


@router.post("/habits/run-daily")
async def run_daily(request: Request, db=Depends(get_db)):
    """Демо-кнопка: прогнати весь AI-день (дайджест + звича + оптимізатор + календар)."""
    import asyncio
    from ..ai.daily import make_daily_summary
    from ..ai.miner import run_daily_mining
    from ..calendar import scan as calendar_scan
    from ..calendar.ics_reader import sync_ics
    from ..optimizer.planner import run_plan_job
    rt = request.app.state.rt
    now = rt.clock.now()
    await asyncio.to_thread(run_plan_job, now)
    await asyncio.to_thread(make_daily_summary, db, rt.llm, now)
    await asyncio.to_thread(run_daily_mining, db, rt.llm, now)
    sync_ics(db, now)
    await asyncio.to_thread(calendar_scan, db, rt.llm, now)
    rt.jobs.run_daily_now(now)
    return {"ok": True}


# ---------- фінанси (ізольований модуль) ----------

@router.get("/savings")
def savings(user: User = Depends(require_perm("module:finance", "read")),
            db=Depends(get_db)):
    rows = db.query(SavingsLog).order_by(SavingsLog.id.desc()).limit(50).all()
    return {"total_pln": round(sum(r.saved_pln for r in rows), 2),
            "events": [{"ts": r.ts, "device_id": r.device_id, "what": r.what,
                        "saved_pln": r.saved_pln, "saved_kwh": r.saved_kwh,
                        "explanation": r.explanation} for r in rows]}


@router.get("/reports/weekly")
def weekly(request: Request,
           user: User = Depends(require_perm("module:finance", "read")),
           db=Depends(get_db)):
    return weekly_report(db, request.app.state.rt.clock.now())


# ---------- Decision Trace Inspector (N2, фундамент журналу R15) ----------

def _prompt_answer(db, arbitration_id: int) -> str | None:
    q = (db.query(QuickPrompt)
         .filter(QuickPrompt.arbitration_id == arbitration_id,
                 QuickPrompt.status.in_(("answered", "consumed")))
         .order_by(QuickPrompt.id.desc()).first())
    return q.answer if q else None


@router.get("/arbitrations")
def arbitrations(limit: int = 50,
                 user: User = Depends(require_perm("module:finance", "read")),
                 db=Depends(get_db)):
    """Журнал рішень ШІ-арбітра (картка відкривається по кліку з рядка).

    RBAC — як у Reports (module:finance): журнал живе на сторінці звітів.
    """
    rows = (db.query(ArbitrationRequest)
            .order_by(ArbitrationRequest.id.desc())
            .limit(max(1, min(limit, 200))).all())
    rules = {r.id: r for r in (db.query(Rule)
              .filter(Rule.id.in_({x.rule_id for x in rows})).all())} if rows else {}
    return {"items": [{
        "id": x.id, "ts": x.ts, "rule_id": x.rule_id,
        "rule_name": rules[x.rule_id].name if x.rule_id in rules else x.rule_id,
        "rule_type": rules[x.rule_id].type if x.rule_id in rules else "?",
        "decision": x.decision, "decided_by": x.decided_by,
        "status": x.status, "reason": x.reason,
        "tokens_est": x.tokens_est, "cost_usd": x.cost_usd,
        "answer": _prompt_answer(db, x.id),
    } for x in rows]}


@router.get("/arbitrations/{aid}")
def arbitration_detail(aid: int, request: Request,
                       user: User = Depends(require_perm("module:finance", "read")),
                       db=Depends(get_db)):
    """Повний слід рішення для картки «Чому AI так вирішив?»:
    сигнали → міркування → дія → ціна."""
    x = db.get(ArbitrationRequest, aid)
    if not x:
        raise HTTPException(404, {"error": "NOT_FOUND",
                                  "errors": ["Arbitration record not found."]})
    rule = db.query(Rule).get(x.rule_id)
    q = (db.query(QuickPrompt)
         .filter(QuickPrompt.arbitration_id == x.id)
         .order_by(QuickPrompt.id.desc()).first())
    return {
        "id": x.id, "ts": x.ts,
        "rule": ({"id": rule.id, "name": rule.name, "type": rule.type,
                  "origin": rule.origin, "actions": rule.actions} if rule else None),
        "expected": x.expected, "observed": x.observed,
        "inputs": x.inputs, "decision": x.decision,
        "decided_by": x.decided_by, "status": x.status,
        "reason": x.reason, "reasoning": x.reasoning,
        "tokens_est": x.tokens_est, "cost_usd": x.cost_usd,
        "quick_prompt": ({"id": q.id, "question": q.question, "options": q.options,
                          "answer": q.answer, "fire_at": q.fire_at} if q else None),
    }


# ---------- календар ----------

@router.get("/calendar/events")
def calendar_events(db=Depends(get_db)):
    rows = db.query(CalendarEvent).order_by(CalendarEvent.starts_at).limit(30).all()
    return [{"id": e.id, "title": e.title, "starts_at": e.starts_at,
             "ends_at": e.ends_at} for e in rows]


@router.get("/calendar/proposals")
def calendar_proposals(db=Depends(get_db)):
    rows = (db.query(CalendarProposal)
            .order_by(CalendarProposal.id.desc()).limit(20).all())
    return [{"id": p.id, "explanation": p.explanation, "proposed_rule": p.proposed_rule,
             "status": p.status, "event_id": p.event_id} for p in rows]


@router.post("/calendar/proposals/{pid}/accept")
def accept_calendar(pid: int, request: Request,
                    user: User = Depends(get_current_user), db=Depends(get_db)):
    p = db.get(CalendarProposal, pid)
    if not p or p.status != "pending":
        raise HTTPException(404, "proposal not pending")
    from ..rules.validator import fill_action_defaults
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
    return {"ok": True, "rule_id": rule.id}


@router.post("/calendar/proposals/{pid}/reject")
def reject_calendar(pid: int, db=Depends(get_db)):
    p = db.get(CalendarProposal, pid)
    if p:
        p.status = "rejected"
        db.commit()
    return {"ok": True}
