"""Аналітика звич: детермінований зріз поведінки мешканців (0 токенів).

Джерела: event_log (дії / водорозбір / присутність), habit_proposals та
правила origin='habit' з їх виконаннями. Нема фінансів — доступно всім
(як решта habits-ендпоінтів). Використовується сторінкою Reports (E4/A2).
Порт з гілки e4-reports (1c56942).
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import EventLog, HabitProposal, Rule, RuleExecution


def habits_analytics(db: Session, now: datetime, days: int = 14) -> dict:
    """Звіт про поведінку за вікном: топ-дії, будні vs вихідні, водорозбір,
    присутність, доля пропозицій звич, живі правила зі звич і їх прогони."""
    days = max(1, min(days, 60))
    start = now - timedelta(days=days)

    # --- топ-дії: девайс + дія → скільки разів, у скількох добах, будні/вихідні
    events = (db.query(EventLog)
              .filter(EventLog.ts >= start, EventLog.ts < now,
                      EventLog.kind == "action").all())
    acc: dict[tuple, dict] = {}
    for e in events:
        key = (e.device_id, (e.payload or {}).get("action", "?"))
        a = acc.setdefault(key, {"count": 0, "days": set(),
                                 "weekday": 0, "weekend": 0})
        a["count"] += 1
        a["days"].add(e.ts.date().isoformat())
        a["weekend" if e.ts.weekday() >= 5 else "weekday"] += 1
    top_actions = sorted(
        ({"device": k[0], "action": k[1], "count": a["count"],
          "days": len(a["days"]), "weekday": a["weekday"], "weekend": a["weekend"]}
         for k, a in acc.items()),
        key=lambda x: x["count"], reverse=True)[:8]

    # --- водорозбір (сира поведінка для звич і оптимізатора)
    draws = (db.query(EventLog)
             .filter(EventLog.ts >= start, EventLog.ts < now,
                     EventLog.kind == "water_draw").all())
    water = {"count": len(draws),
             "liters": round(sum((e.payload or {}).get("liters", 0.0)
                                 for e in draws), 1)}

    # --- присутність: скільки переходів home/away
    presence_rows = (db.query(EventLog)
                     .filter(EventLog.ts >= start, EventLog.ts < now,
                             EventLog.kind == "presence").all())
    presence: dict[str, int] = {}
    for e in presence_rows:
        v = (e.payload or {}).get("presence", "?")
        presence[v] = presence.get(v, 0) + 1

    # --- пропозиції звич: скільки прийнято/відхилено/очікує рішення
    proposals = {"pending": 0, "accepted": 0, "rejected": 0}
    for p in db.query(HabitProposal).all():
        proposals[p.status] = proposals.get(p.status, 0) + 1

    # --- скільки правил живе зі звич і скільки разів вони спрацювали
    habit_rules = []
    for r in db.query(Rule).filter(Rule.origin == "habit").all():
        ex = (db.query(RuleExecution)
              .filter(RuleExecution.rule_id == r.id,
                      RuleExecution.ts >= start).all())
        st: dict[str, int] = {}
        for x in ex:
            st[x.status] = st.get(x.status, 0) + 1
        executed = st.get("executed", 0)
        habit_rules.append({"id": r.id, "name": r.name, "type": r.type,
                            "is_active": r.is_active,
                            "executed": executed,
                            "skipped": st.get("skipped", 0),
                            "other": len(ex) - executed - st.get("skipped", 0)})

    return {"window_days": days,
            "period": {"from": start.date().isoformat(), "to": now.date().isoformat()},
            "top_actions": top_actions,
            "water_draws": water, "presence": presence,
            "proposals": proposals, "habit_rules": habit_rules}
