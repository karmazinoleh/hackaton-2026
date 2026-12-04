"""Смоук пре-чеку динамічних правил (двигун у процесі, без LLM/сервера).

A) Будній день, мешканець нестандартно виходить о 18:50 (scenario/leave_early):
   о 18:55 пре-чек створює quick_prompt (0 токенів) -> користувач відповідає
   'skip' -> о 19:00 правило пропускається ЗА ВІДПОВІДЮ користувача.
B) Наступного дня так само, але БЕЗ відповіді -> о 19:00 застосовується
   замовчування on_no_answer=execute.
C) learn_guard на історії event_log: після 2 «нормальних» діб guard
   вивчається як presence=home (більшість семплів).
D) Fresh dynamic-правило у learning-режимі: 2 спрацювання пишуть
   context_snapshots -> guard піднімається автоматично (maybe_promote).

Успіх = усі ASSERТи пройдено і rt.llm.calls == 0 (жодного токена).
"""
import asyncio
import os
from datetime import datetime, timedelta

os.environ["SMARTHOME_DB"] = "smarthome_precheck_test.db"   # до імпортів app

from app import seed as seed_mod                # noqa: E402
from app.db import SessionLocal, engine          # noqa: E402
from app.models import Base, QuickPrompt, Rule, RuleExecution  # noqa: E402
from app.rules.learning import learn_guard       # noqa: E402
from app.runtime import Runtime                  # noqa: E402

MONDAY = datetime(2026, 12, 7, 17, 0)   # будній день


def fresh_db() -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_mod.seed_all(db)
    finally:
        db.close()


def last_exec(db, rule_id: str) -> RuleExecution:
    return (db.query(RuleExecution).filter(RuleExecution.rule_id == rule_id)
            .order_by(RuleExecution.id.desc()).first())


async def main() -> None:
    fresh_db()
    rt = Runtime()
    rt.jobs = None                       # фонові AI-задачі не потрібні
    rt.clock._now = MONDAY               # детермінований старт демо-часу
    db = SessionLocal()
    try:
        # ---- A: leave_early 18:50; відповідь 'skip' ----
        rt.engine.occupants.leave_early_on(MONDAY.date().isoformat(), 18 * 60 + 50)
        await rt.clock.skip_to(MONDAY.replace(hour=18, minute=54))  # fast: 18:50 presence->away
        await rt.clock._advance_minute()                            # 18:55, НЕ fast -> пре-чек
        q = (db.query(QuickPrompt)
             .filter(QuickPrompt.status == "pending").first())
        assert q and q.fire_at, "пре-чек мав створити quick_prompt з fire_at"
        assert q.fire_at.strftime("%H:%M") == "19:00", q.fire_at
        print(f"A1 пре-чек о 18:55: {q.question}")
        res = rt.rules.answer_prompt(db, q, "skip", rt.clock.now())
        assert res.get("applied_at"), "відповідь має бути відкладеною до 19:00"
        print(f"A2 відповідь 'skip' збережена, застосується о {res['applied_at']}")
        for _ in range(5):                                          # 18:56..19:00
            await rt.clock._advance_minute()
        ex = last_exec(db, "rule_light_evening")
        assert ex.status == "skipped" and ex.detail.get("precheck") == "user", \
            (ex.status, ex.detail)
        assert rt.engine.devices["light_living"].state["power"] == "off"
        print(f"A3 о 19:00 правило skipped за відповіддю користувача: {ex.detail}")

        # ---- B: наступного дня без відповіді -> замовчування execute ----
        tuesday = MONDAY + timedelta(days=1)
        rt.engine.occupants.leave_early_on(tuesday.date().isoformat(), 18 * 60 + 50)
        await rt.clock.skip_to(tuesday.replace(hour=18, minute=54))
        await rt.clock._advance_minute()                            # 18:55 -> пре-чек
        q2 = (db.query(QuickPrompt)
              .filter(QuickPrompt.status == "pending").first())
        assert q2, "другий пре-чек теж має створити prompt"
        print(f"B1 пре-чек: {q2.question}")
        for _ in range(5):                                          # до 19:00 без відповіді
            await rt.clock._advance_minute()
        ex2 = last_exec(db, "rule_light_evening")
        assert ex2.status == "executed" and ex2.detail.get("precheck") == "default", \
            (ex2.status, ex2.detail)
        assert rt.engine.devices["light_living"].state["power"] == "on"
        print(f"B2 без відповіді -> on_no_answer=execute: {ex2.detail}")

        # ---- C: learn_guard з історії (нормальні середа..субота) ----
        wed = MONDAY + timedelta(days=2)
        sat = MONDAY + timedelta(days=5)
        await rt.clock.skip_to(wed.replace(hour=20, minute=0))      # 19:00 спрацює в fast
        await rt.clock.skip_to(sat.replace(hour=20, minute=0))      # ще 3 нормальні доби
        rule = db.query(Rule).get("rule_light_evening")
        g = learn_guard(db, rule, rt.clock.now())
        # вікно: сб(сьогодні, 19:00 минув) + пт + чт + ср = 4 семпли presence=home
        # (пн/вт були днями відхилення і у вікно вже не входять)
        assert g["source"] == "learned" and g["expect"][0]["value"] == "home", g
        print(f"C1 learn_guard з event_log: presence={g['expect'][0]['value']} "
              f"(семплів: {g['samples']})")

        # ---- D: learning-режим -> снапшоти -> автозакріплення ----
        r = Rule(id="rule_test_learn", name="Тест learning", type="dynamic",
                 origin="user", created_by=1,
                 trigger={"kind": "time", "cron": "0 21 * * *"},
                 actions=[{"device": "light_kitchen", "action": "turn_on", "params": {}}],
                 context_guard={"expect": [], "source": "learning", "samples": 0,
                               "pre_check_min": 5, "on_no_answer": "execute"})
        db.add(r)
        db.commit()
        await rt.clock.skip_to(rt.clock.now() + timedelta(days=2))  # 2 спрацювання о 21:00
        db.expire_all()
        r2 = db.query(Rule).get("rule_test_learn")
        assert r2.context_guard["source"] == "learned", r2.context_guard
        assert r2.context_guard["expect"][0]["value"] == "home", r2.context_guard
        print(f"D1 learning -> закріплено автоматично: {r2.context_guard['expect']}")

        # ---- інваріант філософії: жодного LLM-виклику ----
        assert rt.llm.calls == 0, f"LLM викликів {rt.llm.calls} — мало бути 0"
        print("OK: весь пре-чек-ланцюжок = 0 LLM-викликів")
        print("SMOKE PRECHECK: PASS")
    finally:
        db.close()
        await rt.clock.stop()


if __name__ == "__main__":
    asyncio.run(main())
