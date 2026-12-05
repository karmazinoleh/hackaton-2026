"""Звича, аналітика поведінки, календар, статистика ШІ. Фінансові звіти — у api/reports.py (ізольований module:finance)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from datetime import timedelta

from ..db import get_db
from ..metrics.habits import habits_analytics
from ..models import (ArbitrationRequest, CalendarProposal, DailySummary,
                      HabitProposal, QuickPrompt, Rule, RuleProposal,
                      SavingsLog, User)
from ..metrics.collect import week_savings
from ..rules.validator import validate_rule
from ..security.deps import get_current_user, require_perm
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
    from ..prefs import use_llm_descriptions
    return {"days": [{"date": r.date, "text": r.summary_text} for r in rows],
            "llm_descriptions": use_llm_descriptions(db),
            "ai_stats": rt.llm.stats() if rt else {}}


@router.post("/habits/run-daily",
             dependencies=[Depends(require_perm("module:sim", "control"))])
async def run_daily(request: Request, db=Depends(get_db)):
    """Демо-кнопка: прогнати весь AI-день (дайджест + звича + оптимізатор + календар).

    Фіча симуляції/демо (issue #50): у звичайному режимі AI-день запускається
    сам раз на добу (23:00 віртуального часу, app/jobs.py), тому форс-прогін
    вимагає право module:sim — саме ним захищені решта демо-ендпоінтів.
    """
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


@router.get("/habits/analytics")
def habits_analytics_ep(days: int = 14, request: Request = None,
                        db=Depends(get_db)):
    """Аналітика поведінки мешканців (детерміновано, 0 токенів) для сторінки
    Reports. НЕ фінанси — доступно всім, як решта habits-ендпоінтів."""
    rt = request.app.state.rt if request else None
    now = rt.clock.now() if rt else None
    if now is None:
        from datetime import datetime as _dt
        now = _dt.now()
    out = habits_analytics(db, now, days=days)
    out["ai_stats"] = rt.llm.stats() if rt else {}
    return out


@router.get("/savings/summary")
def savings_summary(request: Request,
                    user: User = Depends(require_perm("module:finance", "read")),
                    db=Depends(get_db)):
    """Кумулятивна економіка «Saved this week» (R1): агрегат savings_log з БД
    (відновлюється після рестарту) + перспектива місяця + стрічка подій."""
    now = request.app.state.rt.clock.now()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month0 = day0 - timedelta(days=30)
    summary = week_savings(db, now)

    # перспектива місяця: факт за 30 діб + чесна проекція, якщо даних менше
    month_rows = db.query(SavingsLog).filter(SavingsLog.ts >= month0).all()
    month_pln = round(sum(r.saved_pln for r in month_rows), 2)
    data_days = len({r.ts.date() for r in month_rows})
    projection = round(month_pln / data_days * 30, 2) if data_days else 0.0

    recent = (db.query(SavingsLog).order_by(SavingsLog.id.desc()).limit(8).all())
    return {**summary,
            "month_pln": month_pln, "month_projection_pln": projection,
            "data_days": data_days,
            "events": [{"ts": r.ts, "device_id": r.device_id, "what": r.what,
                        "saved_pln": r.saved_pln, "saved_kwh": r.saved_kwh,
                        "explanation": r.explanation} for r in recent]}


@router.get("/reports/ai-decisions")
def ai_decisions(request: Request, days: int = 7, type: str | None = None,
                 user: User = Depends(require_perm("module:ai", "read")),
                 db=Depends(get_db)):
    """R15: лічильник рішень ШІ + журнал усіх рішень за період.

    Окремий perm module:ai (не finance): прозорість ШІ відкрита мешканцю
    (Аліса 200), гість — 403. Токени — per-рішення (дельта llm.tokens_est)."""
    if days < 1 or days > 30:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["days must be between 1 and 30"]})
    if type is not None and type not in ("arbitrator", "proposal", "generation",
                                         "system"):
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["type must be one of: "
                                             "arbitrator, proposal, generation, "
                                             "system"]})
    from ..ai.decisions import collect
    return collect(db, request.app.state.rt.clock.now(), days=days, kind=type)


# ---------- Decision Trace Inspector (N2) ----------

def _prompt_answer(db, arbitration_id: int) -> str | None:
    q = (db.query(QuickPrompt)
         .filter(QuickPrompt.arbitration_id == arbitration_id,
                 QuickPrompt.status.in_(("answered", "consumed")))
         .order_by(QuickPrompt.id.desc()).first())
    return q.answer if q else None


@router.get("/arbitrations/{aid}")
def arbitration_detail(aid: int, request: Request,
                       user: User = Depends(require_perm("module:ai", "read")),
                       db=Depends(get_db)):
    """Повний слід рішення для картки «Чому AI так вирішив?»:
    сигнали → міркування → дія → ціна.

    Відкривається кліком по arbitrator-рядку журналу R15
    (/reports/ai-decisions → ref_id). RBAC module:ai — як у самого журналу
    R15: прозорість ШІ відкрита мешканцю, гість — 403."""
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
        "tokens": x.tokens, "cost_usd": x.cost_usd,
        "quick_prompt": ({"id": q.id, "question": q.question, "options": q.options,
                          "answer": q.answer, "fire_at": q.fire_at} if q else None),
    }


@router.get("/reports/proposal-detail")
def proposal_detail(subtype: str, ref_id: int, request: Request,
                    user: User = Depends(require_perm("module:ai", "read")),
                    db=Depends(get_db)):
    """Деталі PROPOSAL-рядка журналу R15 (клік по рядку → картка пропозиції).

    У журналі три джерела типу proposal — розрізняються полем subtype:
      chat:{kind}   → rule_proposals (Mode Builder / подія з чату)
      habit         → habit_proposals (майнер звич)
      calendar      → calendar_proposals (.ics-оверайди)
    RBAC module:ai — як у самого журналу R15."""
    not_found = HTTPException(404, {"error": "NOT_FOUND",
                                    "errors": ["Proposal record not found."]})
    if subtype.startswith("chat:"):
        p = db.get(RuleProposal, ref_id)
        if not p:
            raise not_found
        return {"source": "chat", "id": p.id, "ts": p.created,
                "name": p.name, "kind": p.kind, "explanation": p.explanation,
                "operations": p.operations or [], "status": p.status,
                "tokens": p.tokens}
    if subtype == "habit":
        p = db.get(HabitProposal, ref_id)
        if not p:
            raise not_found
        return {"source": "habit", "id": p.id, "ts": p.created,
                "explanation": p.explanation, "pattern": p.pattern,
                "confidence": p.confidence, "streak": _streak_of(p),
                "day_class": p.day_class,
                "source_days": p.source_days or [],
                "suggested_rule": p.suggested_rule,
                "accepted_as": p.accepted_as, "status": p.status,
                "tokens": p.tokens}
    if subtype == "calendar":
        p = db.get(CalendarProposal, ref_id)
        if not p:
            raise not_found
        return {"source": "calendar", "id": p.id, "ts": p.created,
                "explanation": p.explanation,
                "proposed_rule": p.proposed_rule or {}, "status": p.status,
                "tokens": p.tokens}
    raise HTTPException(422, {"error": "VALIDATION_FAILED",
                              "errors": ["subtype must be chat:<kind>, habit "
                                         "or calendar"]})


# ---------- календар ----------
# R7: календарні ендпоінти (грід, describe-first, manual, accept/reject)
# переїхали в app/api/calendar.py — там і місяць-грід, і явний RBAC мутацій.
