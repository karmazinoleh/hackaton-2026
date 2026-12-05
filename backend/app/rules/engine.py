"""Дворівневий рушій правил — детерміністичне ядро (0 токенів на рутину).

Mandatory: тригер -> умови -> дії. Dynamic: + ContextGuard; при розбіжності
контексту рішення приймає AI-арбітр (єдине місце токенів у циклі правил).
"""
import asyncio
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import (ArbitrationRequest, ChatMessage, OptimizerPlan, QuickPrompt,
                      ResourceUsage, Rule, RuleExecution, SavingsLog, User)
from .conditions import eval_all, eval_condition
from .context import context_matches
from .learning import maybe_promote, record_snapshot

PROMPT_LABELS = {"execute": "Execute anyway", "skip": "Skip today",
                 "delay": "Delay by 20 min"}


def cron_matches(cron: str, now: datetime) -> bool:
    prev = croniter(cron, now + timedelta(minutes=1)).get_prev(datetime)
    return prev == now


_FIRE_MIN_CACHE: dict[str, set[int] | None] = {}


def fire_minutes_of_day(cron: str) -> set[int] | None:
    """Множина хвилин доби, у які cron може спрацювати (кеш за рядком cron).

    None — обчислити не вдалося/недоцільно («* * * * *») -> префільтр вимкнено.
    Рушій і так викликає cron_matches, тож це лише дешеве відсіювання 99% тіків
    у щохвилинному циклі (важливо для offline-прогону 30 діб, R13).
    """
    if cron in _FIRE_MIN_CACHE:
        return _FIRE_MIN_CACHE[cron]
    out: set[int] | None
    try:
        base = datetime(2026, 1, 1)
        it = croniter(cron, base)
        vals: set[int] = set()
        cur = it.get_next(datetime)
        scans = 0
        while scans < 4096 and cur < base + timedelta(days=31):
            scans += 1
            vals.add(cur.hour * 60 + cur.minute)
            if len(vals) > 288:      # надто «гаряче» правило — префільтр марний
                break
            cur = it.get_next(datetime)
        out = vals if 0 < len(vals) <= 288 else None
    except Exception:
        out = None
    if len(_FIRE_MIN_CACHE) > 256:
        _FIRE_MIN_CACHE.clear()
    _FIRE_MIN_CACHE[cron] = out
    return out


class RulesEngine:
    def __init__(self, eng, hub, llm) -> None:
        self.eng = eng          # HomeEngine
        self.hub = hub
        self.llm = llm          # ai.llm.LLMClient | None
        self._delayed: list[tuple[datetime, str]] = []
        self._telemetry_last: dict[str, datetime] = {}
        # R13: кеш активних правил на час batch-прогону історії (правила не
        # змінюються посеред синхронного офлайн-прогону; скидається end_batch)
        self._batch_rules: list[Rule] | None = None

    def end_batch(self) -> None:
        self._batch_rules = None

    # ---------- стан ----------
    def _get_state(self, device_id: str) -> dict:
        dev = self.eng.devices.get(device_id)
        return dict(dev.state) if dev else {}

    # ---------- головний цикл ----------
    async def on_minute(self, now: datetime, fast: bool) -> None:
        batch = getattr(self.eng, "batch_mode", False)
        rules = self._batch_rules if batch else None
        if rules is None:
            s = SessionLocal()
            try:
                rules = s.query(Rule).filter(Rule.is_active.is_(True)).all()
            finally:
                s.close()
            if batch:
                self._batch_rules = rules
        db: Session | None = None if batch else SessionLocal()
        try:
            for rule in rules:
                if not self._valid_today(rule, now):
                    continue
                trig = rule.trigger or {}
                if trig.get("kind") == "time":
                    cron = trig.get("cron", "* * * * *")
                    allowed = fire_minutes_of_day(cron)
                    mod = now.hour * 60 + now.minute
                    if allowed is not None and mod not in allowed:
                        # дешевий префільтр: cron тут точно не спрацює. Хвилину
                        # пре-чеку (T−lead) треба лишати — dynamic-правило
                        # запитує користувача за lead хв до спрацювання.
                        keep = False
                        if not fast:
                            g = rule.context_guard or {}
                            if g.get("expect"):
                                try:
                                    lead = int(g.get("pre_check_min", 5))
                                except (TypeError, ValueError):
                                    lead = 5
                                keep = (mod + lead) in allowed
                        if not keep:
                            continue
                    if cron_matches(cron, now):
                        await self._fire(db, rule, now, fast)
                    elif not fast:
                        # пре-чек: за N хв до спрацювання dynamic-правила
                        self._precheck(db, rule, now)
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
                rule = db.get(Rule, rule_id)
                if rule and rule.is_active:
                    self._execute(db, rule, now, {"delayed_until": str(t)})
        finally:
            if db is not None:
                db.close()

    def _valid_today(self, rule: Rule, now: datetime) -> bool:
        v = rule.validity or {}
        d = v.get("date")
        return (not d) or d == now.date().isoformat()

    # ---------- спрацювання ----------
    async def _fire(self, db: Session | None, rule: Rule, now: datetime,
                    fast: bool) -> None:
        own = db is None
        if own:
            db = SessionLocal()
        try:
            await self._fire_in(db, rule, now, fast)
        finally:
            if own:
                db.close()

    async def _fire_in(self, db: Session, rule: Rule, now: datetime,
                       fast: bool) -> None:
        if not eval_all(rule.conditions or [], self._get_state):
            self._log_exec(db, rule, now, "skipped", {"reason": "conditions"})
            return
        if rule.type == "dynamic":
            # 1) якщо був пре-чек (T-5) — застосувати відповідь/замовчування
            pre = await self._resolve_precheck(db, rule, now)
            if pre == "handled":
                return
            # 2) звичайний ContextGuard (другий рубіж: зміни між T-5 і T)
            if rule.context_guard:
                ok, observed = context_matches(rule.context_guard, self._get_state)
                if not ok:
                    await self._arbitrate(db, rule, rule.context_guard, observed, now, fast)
                    return
        self._execute(db, rule, now, {})

    # ---------- пре-чек динамічних правил (T-5, детермінований, 0 токенів) ----------
    def _precheck(self, db: Session | None, rule: Rule, now: datetime) -> None:
        """За pre_check_min хв до time-спрацювання: контекст типовий?

        Збіг -> тихо (правило спрацює саме). Розбіжність -> запитання
        користувачу ЗАРАЗ (quick_prompt + чат), відповідь застосовується о T.
        """
        own = db is None
        if own:
            db = SessionLocal()
        try:
            self._precheck_in(db, rule, now)
        finally:
            if own:
                db.close()

    def _precheck_in(self, db: Session, rule: Rule, now: datetime) -> None:
        guard = rule.context_guard or {}
        if not (guard.get("expect") or []):
            return  # learning-правило або без guard — пре-чек нема чого робити
        lead = guard.get("pre_check_min", 5)
        try:
            lead = int(lead)
        except (TypeError, ValueError):
            lead = 5
        fire_at = now + timedelta(minutes=lead)
        if not cron_matches((rule.trigger or {}).get("cron", ""), fire_at):
            return
        ok, observed = context_matches(guard, self._get_state)
        if ok:
            return
        # дедуплікація: запит на це спрацювання вже створено
        dup = (db.query(QuickPrompt)
               .join(ArbitrationRequest,
                     QuickPrompt.arbitration_id == ArbitrationRequest.id)
               .filter(ArbitrationRequest.rule_id == rule.id,
                       QuickPrompt.fire_at == fire_at,
                       QuickPrompt.status.in_(("pending", "answered"))).first())
        if dup:
            return
        expected = {e.get("device"): e.get("value") for e in guard.get("expect", [])}
        req = ArbitrationRequest(ts=now, rule_id=rule.id,
                                 expected=expected, observed=observed,
                                 status="pending")
        db.add(req)
        db.flush()
        self._log_exec(db, rule, now, "precheck",
                       {"expected": expected, "observed": observed,
                        "fire_at": str(fire_at)})
        ask_uid = rule.created_by or 1
        exp_s = ", ".join(f"{k}={v}" for k, v in expected.items())
        obs_s = ", ".join(f"{k}={v}" for k, v in observed.items())
        question = (f"Rule “{rule.name}” is scheduled for {fire_at.strftime('%H:%M')}. "
                    f"The usual context ({exp_s}) differs from the current context "
                    f"({obs_s}). Execute anyway?")
        opts = ["execute", "skip", "delay"]
        q = QuickPrompt(arbitration_id=req.id, user_id=ask_uid, question=question,
                        options=[{"label": PROMPT_LABELS[o], "value": o} for o in opts],
                        fire_at=fire_at)
        db.add(q)
        # дзеркалимо питання в чат, щоб воно було видно в історії
        db.add(ChatMessage(user_id=ask_uid, ts=now, role="assistant",
                           content=question))
        db.commit()
        self.hub.broadcast_sync("quick_prompt", {
            "id": q.id, "question": q.question, "options": q.options,
            "rule_id": rule.id, "fire_at": str(fire_at)})

    # ---------- застосування пре-чек рішення у момент спрацювання ----------
    async def _resolve_precheck(self, db: Session, rule: Rule,
                                now: datetime) -> str | None:
        """None — пре-чеку не було; 'handled' — рішення застосовано;
        'fallthrough' — рішення 'arbitrate' -> далі йде звичайний арбітраж."""
        q = (db.query(QuickPrompt)
             .join(ArbitrationRequest,
                   QuickPrompt.arbitration_id == ArbitrationRequest.id)
             .filter(ArbitrationRequest.rule_id == rule.id,
                     QuickPrompt.fire_at.isnot(None),
                     QuickPrompt.fire_at <= now,
                     QuickPrompt.status.in_(("pending", "answered")))
             .order_by(QuickPrompt.id.desc()).first())
        if not q:
            return None
        req = db.get(ArbitrationRequest, q.arbitration_id) if q.arbitration_id else None
        decision = q.answer or (rule.context_guard or {}).get("on_no_answer", "execute")
        who = "user" if q.answer else "default"
        detail = {"precheck": who, "answer": q.answer}
        q.status = "consumed"
        if req:
            req.decision, req.decided_by, req.status = decision, who, "resolved"
        db.commit()
        if decision == "execute":
            self._execute(db, rule, now, detail)
        elif decision == "skip":
            self._log_exec(db, rule, now, "skipped", detail)
        elif decision == "delay":
            self._delayed.append((now + timedelta(minutes=20), rule.id))
            self._log_exec(db, rule, now, "delayed", detail)
        elif decision == "arbitrate":
            return "fallthrough"      # продовжити до ContextGuard -> LLM-арбітр
        self.hub.broadcast_sync("precheck_resolved", {
            "rule_id": rule.id, "decision": decision, "decided_by": who,
            "at": str(now)})
        return "handled"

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
        # «пам'ять» dynamic-правила: фіксуємо контекст спрацювання
        if rule.type == "dynamic" and (rule.context_guard or {}).get("source") == "learning":
            record_snapshot(db, rule, now,
                            {"presence_hall": self._get_state("presence_hall").get("presence")})
            maybe_promote(db, rule)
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
                              what="Optimized heating window",
                              saved_pln=plan.expected_saving_pln,
                              explanation=plan.explanation))
            db.commit()
            # R1: у подію вшито свіжий кумулятивний агрегат — фронт оновлює
            # картку «Saved this week» миттєво, без refetch.
            from ..metrics.collect import week_savings
            self.hub.broadcast_sync("savings", {
                "device_id": plan.device_id, "saved_pln": plan.expected_saving_pln,
                "explanation": plan.explanation, "at": str(now),
                **week_savings(db, now)})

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
            reason = ("Fast-forward mode: LLM skipped" if fast
                      else "LLM unavailable: asking the user")
            options = None
            decided_by = "fallback"
        else:
            try:
                before = self.llm.tokens_est
                res = await asyncio.to_thread(
                    self.llm.arbiter_decide, rule.name, expected, observed, now)
                req.tokens = self.llm.tokens_est - before   # R15: ціна рішення
                decision, reason = res.decision, res.reason
                options = [o.value for o in res.options] if res.options else None
                decided_by = "ai"
            except Exception:
                decision, reason, options = "ask_user", "LLM error: asking the user", None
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
            owner = db.query(User).filter(User.role == "owner").first()
            q = QuickPrompt(arbitration_id=req.id, user_id=owner.id if owner else 1,
                            question=(f"Rule “{rule.name}”: the context differs from its "
                                      f"usual pattern. {reason} Execute?"),
                            options=[{"label": PROMPT_LABELS.get(o, o), "value": o} for o in opts])
            db.add(q)
            db.commit()
            self.hub.broadcast_sync("quick_prompt", {
                "id": q.id, "question": q.question, "options": q.options})

    # ---------- відповідь користувача «в один клік» ----------
    def answer_prompt(self, db: Session, prompt: QuickPrompt, answer: str,
                      now: datetime) -> dict:
        # пре-чек (T-5): відповідь лише ЗАПАМ'ЯТОВУЄТЬСЯ; рушій застосує її
        # о T (fire_at). Виконати «негайно» означало б спрацювати раніше розкладу.
        if prompt.fire_at and prompt.fire_at > now:
            prompt.answer, prompt.answered_at, prompt.status = answer, now, "answered"
            db.commit()
            return {"ok": True, "answer": answer, "applied_at": str(prompt.fire_at)}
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
