"""Дворівневий рушій правил — детерміністичне ядро (0 токенів на рутину).

Mandatory: тригер -> умови -> дії. Dynamic: + ContextGuard; при розбіжності
контексту рішення приймає AI-арбітр (єдине місце токенів у циклі правил).
"""
import asyncio
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (ArbitrationRequest, OptimizerPlan, QuickPrompt, ResourceUsage,
                      Rule, RuleExecution, SavingsLog, User)
from .conditions import eval_all, eval_condition
from .context import context_matches


def cron_matches(cron: str, now: datetime) -> bool:
    prev = croniter(cron, now + timedelta(minutes=1)).get_prev(datetime)
    return prev == now


class RulesEngine:
    def __init__(self, eng, hub, llm) -> None:
        self.eng = eng          # HomeEngine
        self.hub = hub
        self.llm = llm          # ai.llm.LLMClient | None
        self._delayed: list[tuple[datetime, str]] = []
        self._telemetry_last: dict[str, datetime] = {}

    # ---------- стан ----------
    def _get_state(self, device_id: str) -> dict:
        dev = self.eng.devices.get(device_id)
        return dict(dev.state) if dev else {}

    # ---------- головний цикл ----------
    async def on_minute(self, now: datetime, fast: bool) -> None:
        db: Session = SessionLocal()
        try:
            for rule in db.query(Rule).filter(Rule.is_active.is_(True)).all():
                if not self._valid_today(rule, now):
                    continue
                trig = rule.trigger or {}
                if trig.get("kind") == "time":
                    if cron_matches(trig.get("cron", "* * * * *"), now):
                        await self._fire(db, rule, now, fast)
                elif trig.get("kind") == "telemetry":
                    cond = {"device": trig.get("device"), "field": trig.get("field"),
                            "op": trig.get("op"), "value": trig.get("value")}
                    last = self._telemetry_last.get(rule.id)
                    if last and now - last < timedelta(minutes=10):
                        continue
                    if eval_condition(cond, self._get_state):
                        self._telemetry_last[rule.id] = now
                        await self._fire(db, rule, now, fast)
            # відкладені арбітром виконання
            due = [x for x in self._delayed if x[0] <= now]
            self._delayed = [x for x in self._delayed if x[0] > now]
            for t, rule_id in due:
                rule = db.query(Rule).get(rule_id)
                if rule and rule.is_active:
                    self._execute(db, rule, now, {"delayed_until": str(t)})
        finally:
            db.close()

    def _valid_today(self, rule: Rule, now: datetime) -> bool:
        v = rule.validity or {}
        d = v.get("date")
        return (not d) or d == now.date().isoformat()

    # ---------- спрацювання ----------
    async def _fire(self, db: Session, rule: Rule, now: datetime, fast: bool) -> None:
        if not eval_all(rule.conditions or [], self._get_state):
            self._log_exec(db, rule, now, "skipped", {"reason": "conditions"})
            return
        if rule.type == "dynamic" and rule.context_guard:
            ok, observed = context_matches(rule.context_guard, self._get_state)
            if not ok:
                await self._arbitrate(db, rule, rule.context_guard, observed, now, fast)
                return
        self._execute(db, rule, now, {})

    # ---------- виконання ----------
    def _execute(self, db: Session, rule: Rule, now: datetime, detail: dict) -> None:
        source = "optimizer" if rule.origin == "optimizer" else "rule"
        results = []
        for a in rule.actions or []:
            r = self.eng.do_action(a["device"], a["action"], a.get("params") or {},
                                   now, source=source)
            results.append({"device": a["device"], "action": a["action"], "state": r})
        self._log_exec(db, rule, now, "executed",
                       {**detail, "actions": [{"device": a["device"], "action": a["action"]}
                                              for a in rule.actions]})
        if rule.origin == "optimizer":
            self._log_optimizer_savings(db, rule, now)
        self.hub.broadcast_sync("rule_fired", {
            "rule_id": rule.id, "name": rule.name, "type": rule.type,
            "origin": rule.origin, "at": str(now), "results": results})

    def _log_exec(self, db: Session, rule: Rule, now: datetime,
                  status: str, detail: dict) -> None:
        db.add(RuleExecution(ts=now, rule_id=rule.id, status=status, detail=detail))
        db.commit()

    def _log_optimizer_savings(self, db: Session, rule: Rule, now: datetime) -> None:
        plan = (db.query(OptimizerPlan)
                .filter(OptimizerPlan.device_id == (rule.actions or [{}])[0].get("device"),
                        OptimizerPlan.status == "planned")
                .order_by(OptimizerPlan.id.desc()).first())
        if plan:
            plan.status = "done"
            db.add(SavingsLog(ts=now, device_id=plan.device_id,
                              what="Оптимізоване вікно нагріву",
                              saved_pln=plan.expected_saving_pln,
                              explanation=plan.explanation))
            db.commit()
            self.hub.broadcast_sync("savings", {
                "device_id": plan.device_id, "saved_pln": plan.expected_saving_pln,
                "explanation": plan.explanation, "at": str(now)})

    # ---------- арбітр ----------
    async def _arbitrate(self, db: Session, rule: Rule, guard: dict, observed: dict,
                         now: datetime, fast: bool) -> None:
        expected = {e.get("device"): e.get("value") for e in guard.get("expect", [])}
        req = ArbitrationRequest(ts=now, rule_id=rule.id,
                                 expected=expected, observed=observed)
        db.add(req)
        db.flush()
        self._log_exec(db, rule, now, "arbitrated", {"reason": "context_mismatch",
                                                     "expected": expected, "observed": observed})
        if fast or not self.llm or not self.llm.available:
            decision = "skip" if fast else "ask_user"
            reason = ("fast-forward промотування: без LLM" if fast
                      else "LLM недоступний: передаю рішення людині")
            options = None
            decided_by = "fallback"
        else:
            try:
                res = await asyncio.to_thread(
                    self.llm.arbiter_decide, rule.name, expected, observed, now)
                decision, reason = res.decision, res.reason
                options = [o.value for o in res.options] if res.options else None
                decided_by = "ai"
            except Exception:
                decision, reason, options = "ask_user", "LLM помилка: питаю людину", None
                decided_by = "fallback"
        req.decision, req.reason, req.decided_by, req.status = decision, reason, decided_by, "resolved"
        db.commit()
        self.hub.broadcast_sync("arbitration", {"rule_id": rule.id, "decision": decision,
                                                "reason": reason, "at": str(now)})
        self._apply_decision(db, req, rule, decision, reason, options, now)

    def _apply_decision(self, db: Session, req: ArbitrationRequest, rule: Rule,
                        decision: str, reason: str, options: list | None,
                        now: datetime) -> None:
        if decision == "execute":
            self._execute(db, rule, now, {"arbiter": reason})
        elif decision == "skip":
            self._log_exec(db, rule, now, "skipped", {"arbiter": reason})
        elif decision == "delay":
            m = 20
            self._delayed.append((now + timedelta(minutes=m), rule.id))
            self._log_exec(db, rule, now, "delayed", {"arbiter": reason, "minutes": m})
        elif decision == "ask_user":
            opts = options or ["execute", "skip", "delay"]
            labels = {"execute": "Виконати все одно", "skip": "Пропустити сьогодні",
                      "delay": "Перенести на 20 хв"}
            owner = db.query(User).filter(User.role == "owner").first()
            q = QuickPrompt(arbitration_id=req.id, user_id=owner.id if owner else 1,
                            question=(f"Правило «{rule.name}»: контекст суперечить типовій "
                                      f"поведінці. {reason} Виконати?"),
                            options=[{"label": labels.get(o, o), "value": o} for o in opts])
            db.add(q)
            db.commit()
            self.hub.broadcast_sync("quick_prompt", {
                "id": q.id, "question": q.question, "options": q.options})

    # ---------- відповідь користувача «в один клік» ----------
    def answer_prompt(self, db: Session, prompt: QuickPrompt, answer: str,
                      now: datetime) -> dict:
        prompt.answer, prompt.answered_at, prompt.status = answer, now, "answered"
        req = db.get(ArbitrationRequest, prompt.arbitration_id) if prompt.arbitration_id else None
        rule = db.query(Rule).get(req.rule_id) if req else None
        if rule:
            if answer == "execute":
                self._execute(db, rule, now, {"decided_by": "user"})
            elif answer == "skip":
                self._log_exec(db, rule, now, "skipped", {"decided_by": "user"})
            elif answer == "delay":
                self._delayed.append((now + timedelta(minutes=20), rule.id))
        if req:
            req.decision, req.decided_by, req.status = answer, "user", "resolved"
        db.commit()
        return {"ok": True, "answer": answer}
