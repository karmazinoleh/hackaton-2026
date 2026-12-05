"""Смоук E2 Mode Builder (двигун у процесі; детермінована частина — 0 токенів).

A) propose_mode (робочий тиждень, 3 правила) -> пропозиція pending, ДІМ НЕ ЗМІНЕНО
B) accept -> правила origin='mode', активні, згруповані mode_id -> skip до 19:00
   понеділка -> executed (бойлер boost + світло on) БЕЗ жодного LLM-виклику
C) op:update існуючого правила режиму (23:00 -> 23:30) -> skip -> executed
D) одноразове правило з validity.date -> спрацювало лише у свою дату
E) галюцинація дії -> VALIDATION_FAILED, нічого не збережено
F) RBAC: Аліса + двері -> чесна відмова
G) (опційно, SMOKE_LLM=1) живий LLM: демо-промпт з чату -> пропозиція ->
   accept; ai.calls маємо тримати <= 3

Запуск: cd backend && .venv/bin/python scripts/smoke_mode_builder.py
        SMOKE_LLM=1 .venv/bin/python scripts/smoke_mode_builder.py   (живий ШІ)
"""
import asyncio
import os
from datetime import timedelta

os.environ.setdefault("SMARTHOME_DB", "smarthome_mode_smoke.db")  # до імпортів app

from app import seed as seed_mod                       # noqa: E402
from app.ai.tools import find_tool                     # noqa: E402
from app.db import SessionLocal, engine                # noqa: E402
from app.models import Base, Rule, RuleExecution, RuleProposal, User  # noqa: E402
from app.rules.proposals import apply_operations, validate_operations  # noqa: E402
from app.runtime import Runtime                       # noqa: E402

MONDAY_H12 = None  # задається в main() після старту Runtime


def fresh_db() -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_mod.seed_all(db)
    finally:
        db.close()


def last_exec(db, rule_id: str) -> RuleExecution | None:
    return (db.query(RuleExecution).filter(RuleExecution.rule_id == rule_id)
            .order_by(RuleExecution.id.desc()).first())


def fired_count(db, rule_id: str) -> int:
    return (db.query(RuleExecution)
            .filter(RuleExecution.rule_id == rule_id,
                    RuleExecution.status == "executed").count())


async def main() -> None:
    fresh_db()
    rt = Runtime()
    rt.jobs = None                      # фонові AI-задачі не потрібні
    from datetime import datetime
    monday = datetime(2026, 12, 7, 12, 0)          # будній день
    rt.clock._now = monday
    propose = find_tool("propose_mode")["handler"]
    db = SessionLocal()
    oleg, alisa = db.get(User, 1), db.get(User, 2)
    try:
        # ---- A: пропозиція тижневого режиму -> pending, дім не змінено ----
        ops = [
            {"op": "create", "rule": {
                "name": "Вечірня тепла вода", "type": "mandatory",
                "trigger": {"kind": "time", "cron": "0 19 * * 1-5"},
                "actions": [{"device": "boiler_bath", "action": "set_mode",
                             "params": {"mode": "boost"}}]}},
            {"op": "create", "rule": {
                "name": "Затишне світло", "type": "mandatory",
                "trigger": {"kind": "time", "cron": "0 19 * * 1-5"},
                "actions": [{"device": "light_living", "action": "turn_on"}]}},
            {"op": "create", "rule": {
                "name": "Світло вимкнути", "type": "mandatory",
                "trigger": {"kind": "time", "cron": "0 23 * * 1-5"},
                "actions": [{"device": "light_living", "action": "turn_off"}]}},
        ]
        rules_before = db.query(Rule).count()
        res = propose(db, oleg, rt,
                      {"name": "Робочий тиждень",
                       "explanation": "душ і затишок після роботи",
                       "operations": ops})
        assert res.get("ok"), res
        p = db.get(RuleProposal, res["proposal_id"])
        assert p.status == "pending" and p.kind == "mode"
        assert db.query(Rule).count() == rules_before, "дім змінився ДО accept!"
        print(f"A1 пропозиція pending (id={p.id}), правил у БД як було: "
              f"{rules_before}")

        # ---- B: accept -> режим активний -> спрацювало о 19:00 без ШІ ----
        ok, errors, norm = validate_operations(db, oleg, p.operations)
        assert ok, errors
        applied = apply_operations(db, rt, oleg, p.name, norm)
        ids = {c["name"]: c["id"] for c in applied["created"]}
        rules = db.query(Rule).filter(Rule.mode == applied["mode_id"]).all()
        assert len(rules) == 3 and all(r.is_active and r.origin == "mode"
                                       for r in rules)
        print(f"B1 режим активний: mode_id={applied['mode_id']}, 3 правила")
        await rt.clock.skip_to(monday.replace(hour=18, minute=59))
        await rt.clock._advance_minute()                      # 19:00
        assert fired_count(db, ids["Вечірня тепла вода"]) == 1
        assert fired_count(db, ids["Затишне світло"]) == 1
        assert rt.engine.devices["light_living"].state["power"] == "on"
        print("B2 о 19:00: бойлер boost + світло on (0 токенів)")

        # ---- C: op:update існуючого правила режиму 23:00 -> 23:30 ----
        ops2 = [{"op": "update", "rule_id": ids["Світло вимкнути"],
                 "changes": {"trigger": {"kind": "time", "cron": "30 23 * * 1-5"}}}]
        res2 = propose(db, oleg, rt, {"name": "Пізніше лягати",
                                      "operations": ops2})
        assert res2.get("ok"), res2
        p2 = db.get(RuleProposal, res2["proposal_id"])
        ok, errors, norm = validate_operations(db, oleg, p2.operations)
        assert ok, errors
        apply_operations(db, rt, oleg, p2.name, norm)
        db.refresh(db.get(Rule, ids["Світло вимкнути"]))
        off = db.get(Rule, ids["Світло вимкнути"])
        assert off.trigger["cron"] == "30 23 * * 1-5"
        await rt.clock.skip_to(monday.replace(hour=23, minute=29))
        await rt.clock._advance_minute()                     # 23:30
        assert fired_count(db, ids["Світло вимкнути"]) == 1
        assert rt.engine.devices["light_living"].state["power"] == "off"
        print("C1 op:update 23:00->23:30, о 23:30 світло off — executed")

        # ---- D: одноразове правило з validity.date ----
        tuesday = (monday + timedelta(days=1)).date().isoformat()
        ops3 = [{"op": "create", "rule": {
            "name": "Ранковий душ у вівторок", "type": "mandatory",
            "trigger": {"kind": "time", "cron": "0 8 * * 2"},
            "validity": {"date": tuesday},
            "actions": [{"device": "boiler_bath", "action": "set_mode",
                         "params": {"mode": "boost"}}]}}]
        res3 = propose(db, oleg, rt, {"name": "Вівторок", "operations": ops3})
        p3 = db.get(RuleProposal, res3["proposal_id"])
        ok, _, norm = validate_operations(db, oleg, p3.operations)
        applied3 = apply_operations(db, rt, oleg, "Вівторок", norm)
        one_shot = applied3["created"][0]["id"]
        await rt.clock.skip_to((monday + timedelta(days=1)).replace(hour=8, minute=0))
        assert fired_count(db, one_shot) == 1, "у свою дату правило не спрацювало"
        await rt.clock.skip_to((monday + timedelta(days=2)).replace(hour=8, minute=0))
        assert fired_count(db, one_shot) == 1, "одноразове правило спрацювало вдруге!"
        print(f"D1 validity.date={tuesday}: спрацювало РІВНО один раз")

        # ---- E: галюцинація дії ----
        bad = propose(db, oleg, rt, {"name": "X", "operations": [
            {"op": "create", "rule": {
                "name": "Танець", "type": "mandatory",
                "trigger": {"kind": "time", "cron": "0 3 * * *"},
                "actions": [{"device": "boiler_bath", "action": "dance"}]}}]})
        assert bad.get("error") == "VALIDATION_FAILED" and bad["errors"], bad
        print(f"E1 галюцинація відсічена: {bad['errors'][0]}")

        # ---- F: RBAC Аліса + двері ----
        denied = propose(db, alisa, rt, {"name": "Двері", "operations": [
            {"op": "create", "rule": {
                "name": "Відчинити вдень", "type": "mandatory",
                "trigger": {"kind": "time", "cron": "0 10 * * *"},
                "actions": [{"device": "smart_lock_door", "action": "unlock"}]}}]})
        assert denied.get("error") == "VALIDATION_FAILED"
        assert any("RBAC" in e for e in denied["errors"]), denied
        print(f"F1 Аліса + двері = відмова: "
              f"{[e for e in denied['errors'] if 'RBAC' in e][0]}")

        # ---- інваріант: детермінована частина = 0 LLM-викликів ----
        assert rt.llm.calls == 0, f"LLM викликів {rt.llm.calls} — мало бути 0"
        print("OK: увесь mode-ланцюжок = 0 LLM-викликів")

        # ---- G (опційно): живий LLM через чат ----
        if os.environ.get("SMOKE_LLM") == "1" and rt.llm.available:
            from app.ai.chat import chat_reply
            last_pid = p3.id                       # все, що було до чату — прийнято
            calls0 = rt.llm.calls
            out = await chat_reply(db, oleg, rt,
                                   "З пн по пт я на роботі з 9 до 18, ввечері "
                                   "о 19:00 грій бойлер і вмикай світло у вітальні, "
                                   "а о 23:00 все вимикай")
            print(f"G1 чат-відповідь: {out['reply'][:120]}…")
            print(f"G   tool_log: {[t['tool'] for t in out['tool_log']]}")
            pending = (db.query(RuleProposal)
                       .filter(RuleProposal.status == "pending",
                               RuleProposal.id > last_pid)
                       .order_by(RuleProposal.id.desc()).first())
            if not pending:
                # LLM міг не відповісти (сервіс, cooldown) — чесно про це кажемо,
                # детермінована частина смоку вже зелена
                print(f"G2 SKIP: живий LLM не дав пропозиції "
                      f"(errors={rt.llm.errors}) — перевір `opencode service status`")
            else:
                ok, errors, norm = validate_operations(db, oleg, pending.operations)
                assert ok, errors
                apply_operations(db, rt, oleg, pending.name, norm)
                assert rt.llm.calls - calls0 <= 3, \
                    f"токен-бюджет: {rt.llm.calls - calls0} LLM-викликів (>3)"
                n = len(pending.operations)
                print(f"G2 accept: режим «{pending.name}» активний "
                      f"({n} операцій), LLM-викликів: {rt.llm.calls - calls0} (<=3)")
        else:
            print("G пропущено (SMOKE_LLM!=1 або ШІ офлайн) — детермінована "
                  "деградація, дім працює")

        print("SMOKE MODE BUILDER: PASS")
    finally:
        db.close()
        await rt.clock.stop()


if __name__ == "__main__":
    asyncio.run(main())
