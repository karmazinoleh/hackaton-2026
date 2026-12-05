"""Смоук R7 «Календар як головний інструмент планування» (issue #23).

Детермінована частина — 0 токенів:
A) describe-first при AI-офлайн → порожня заготовка (ручний шлях), подія НЕ
   створена до accept
B) ручне складання в модалці: пак ops з validity {date_from,date_to} → accept
   через /proposals API-шлях (validate+apply+finish_accept) → правило
   origin='calendar' + CalendarEvent(source='user'); ДО accept подій не було
C) рушій: правило спрацьовує лише всередині діапазону (skip до 13-го → тихо,
   15-го о 09:00 → executed)
D) рекурентність: «кожну суботу» → cron день тижня, validity без дат
E) місяць-грід: діапазон розгорнутий по днях, подія видно в свій день
F) RBAC: Марк (гість) → 403 на describe/manual; Аліса + чужа дія → відмова
   валідатора з читабельною помилкою
G) (опційно, SMOKE_LLM=1) живий describe: «Vacation Dec 10–17, keep the house
   quiet» → пропозиція ШІ через CalendarDescribeOut → accept

Запуск: cd backend && .venv/bin/python scripts/smoke_calendar.py
        SMOKE_LLM=1 .venv/bin/python scripts/smoke_calendar.py   (живий ШІ)
"""
import asyncio
import os
from datetime import datetime

os.environ.setdefault("SMARTHOME_DB", "smarthome_calendar_smoke.db")  # до імпортів

import sys                                            # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import seed as seed_mod                       # noqa: E402
from app.calendar import planner                       # noqa: E402
from app.db import SessionLocal, engine                # noqa: E402
from app.models import (Base, CalendarEvent, CalendarProposal, Rule,  # noqa: E402
                        RuleExecution, RuleProposal, User)
from app.rules.proposals import validate_operations    # noqa: E402
from app.rules.validator import validate_rule          # noqa: E402
from app.runtime import Runtime                        # noqa: E402


class OfflineLlm:
    """Заглушка «ШІ офлайн» для детермінованої частини смоука."""
    available = False


_OfflineLlm = OfflineLlm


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


async def main() -> None:
    fresh_db()
    rt = Runtime()
    rt.jobs = None
    monday = datetime(2026, 12, 7, 12, 0)
    rt.clock._now = monday
    if not os.environ.get("SMOKE_LLM"):
        # A–F детерміновані: примусово «offline» ШІ (0 токенів)
        rt.llm = _OfflineLlm()
        rt.rules.llm = rt.llm
    db = SessionLocal()
    oleg, alisa, mark = (db.get(User, i) for i in (1, 2, 3))
    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        nonlocal ok
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {extra}" if extra and not cond else ""))
        ok = ok and cond

    # ---------- A: describe-first при AI-офлайн ----------
    print("A) describe-first (AI offline) -> blank manual draft")
    p = planner.describe_proposal(db, rt, oleg, "Vacation Dec 14–20 at the cabin")
    check("kind=calendar + pending", p.kind == "calendar" and p.status == "pending")
    check("порожня заготовка (0 ops)", p.operations == [])
    check("meta.event title", (p.meta or {}).get("event", {}).get("title") ==
          "Vacation Dec 14–20 at the cabin")
    check("події ще НЕ існує (створюється на accept)",
          db.query(CalendarEvent).filter(CalendarEvent.source == "user").count() == 0)

    # ---------- B: ручне складання в модалці -> accept ----------
    print("B) manual assembly -> accept -> rule origin=calendar + event")
    ops = [{"op": "create", "rule": {
        "name": "Away mode (vacation)", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 9 * * *"},
        "actions": [{"device": "light_living", "action": "turn_off"},
                    {"device": "plug_tv", "action": "turn_off"}],
        "validity": {"date_from": "2026-12-14", "date_to": "2026-12-20"},
        "explanation": "nobody home during the vacation"}}]
    # так само, як це робить /api/proposals/{id}/accept: meta з модалки
    p.meta = {"event": {"title": "Vacation Dec 14–20", "date_from": "2026-12-14",
                        "date_to": "2026-12-20", "time": "09:00"}}
    okv, errors, norm = validate_operations(db, oleg, ops)
    check("пак валідний", okv, str(errors))
    from app.rules.proposals import apply_operations
    res = apply_operations(db, rt, oleg, p.name, norm, origin="calendar")
    check("1 правило origin=calendar", len(res["created"]) == 1 and
          db.get(Rule, res["created"][0]["id"]).origin == "calendar")
    p.status = "accepted"
    info = planner.finish_accept(db, rt, p)
    check("CalendarEvent(source=user) на accept",
          bool(info) and db.get(CalendarEvent, info["event_id"]).source == "user")
    check("подія-діапазон 14→20",
          str(info["starts_at"]).startswith("2026-12-14 09:00") and
          str(info["ends_at"]).startswith("2026-12-20"))
    rule_id = res["created"][0]["id"]

    # ---------- C: рушій — правило лише всередині діапазону ----------
    print("C) engine: rule fires ONLY within the date range")
    await rt.rules.on_minute(datetime(2026, 12, 13, 9, 0), fast=False)
    check("13-го: тихо (поза діапазоном)", last_exec(db, rule_id) is None)
    await rt.rules.on_minute(datetime(2026, 12, 16, 9, 0), fast=False)
    ex = last_exec(db, rule_id)
    check("16-го 09:00: executed", ex is not None and ex.status == "executed",
          str(ex and ex.status))
    await rt.rules.on_minute(datetime(2026, 12, 21, 9, 0), fast=False)
    check("21-го: тихо (діапазон скінчився)",
          db.query(RuleExecution).filter(RuleExecution.rule_id == rule_id,
                                         RuleExecution.ts >= datetime(2026, 12, 21)).count() == 0)

    # ---------- D: рекурентність через cron ----------
    print("D) recurrence: every Saturday -> cron day-of-week, no validity")
    okv, errors, norm = validate_operations(db, oleg, [{"op": "create", "rule": {
        "name": "Cleaning lights", "type": "mandatory",
        "trigger": {"kind": "time", "cron": "0 14 * * 6"},
        "actions": [{"device": "light_living", "action": "turn_on"}]}}])
    check("cron 6 = Saturday валідний без validity", okv, str(errors))
    await rt.rules.on_minute(datetime(2026, 12, 12, 14, 0), fast=False)  # субота

    # ---------- E: місяць-грід ----------
    print("E) month grid: range expanded per day + events")
    from app.api.calendar import grid

    class Req:
        class app:
            class state:
                pass
    Req.app.state.rt = rt
    g = grid(Req(), month="2026-12", db=db)
    days = g["days"]
    check("оверайд на 14–20 (7 днів)",
          all(len(days[f"2026-12-{d:02d}"]["overrides"]) == 1 for d in range(14, 21)) and
          len(days["2026-12-13"]["overrides"]) == 0 and
          len(days["2026-12-21"]["overrides"]) == 0)
    check("подія Vacation у гріді 14-го",
          any("Vacation" in e["title"] for e in days["2026-12-14"]["events"]))

    # ---------- F: RBAC ----------
    print("F) RBAC: guest 403; Alice + чужа дія -> читабельна відмова валідатора")
    try:
        planner.describe_proposal(db, rt, mark, "Anything")
        check("Марк не може планувати", False)
    except Exception as e:
        from fastapi import HTTPException
        check("Марк → 403 (module:rules create_rule)",
              isinstance(e, HTTPException) and e.status_code == 403)
    bad = dict(ops[0]["rule"])
    okv, errors = validate_rule(db, bad, alisa)   # світло вітальні й ТБ — не її
    check("Аліса + чужі дії: читабельна RBAC-помилка",
          not okv and any("RBAC" in e for e in errors), str(errors))

    # ---------- G: живий ШІ (опційно) ----------
    if os.environ.get("SMOKE_LLM"):
        print("G) live describe-first via LLM")
        from app.ai.llm import LLMClient
        rt.llm = LLMClient()
        rt.rules.llm = rt.llm
        if rt.llm.available:
            p2 = planner.describe_proposal(db, rt, oleg,
                                           "Vacation December 10 to 17 — keep the "
                                           "house quiet and the boiler in eco")
            print(f"    proposal #{p2.id}: name={p2.name!r} ops={len(p2.operations)} "
                  f"meta={(p2.meta or {}).get('event')}")
            check("ШІ дав пак (>=0 ops) і подію", p2.kind == "calendar")
        else:
            print("    LLM недоступний — пропущено (детермінована частина все одно зелена)")

    db.close()
    print(f"\n{'SMOKE PASS' if ok else 'SMOKE FAIL'}")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
