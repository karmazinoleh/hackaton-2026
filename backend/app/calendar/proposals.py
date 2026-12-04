"""Пропозиції з календаря: подія сьогодні ввечері -> правило на конкретну дату.

LLM формулює пояснення (1 виклик); чернетка правила детерміністична.
Валідація — через rules/validator.py при прийнятті в UI.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..ai.schemas import CalendarProposalOut
from ..models import CalendarEvent, CalendarProposal
from ..rules.validator import fill_action_defaults


def build_proposal(db: Session, llm, now: datetime, event: CalendarEvent) -> CalendarProposal:
    date_str = event.starts_at.date().isoformat()
    hour = event.starts_at.hour
    draft = {
        "name": f"Вечір поза домом {date_str} ({event.title[:40]})",
        "type": "dynamic",
        "trigger": {"kind": "time", "cron": f"0 {max(hour - 5, 0)} * * *"},
        "conditions": [],
        "actions": [
            {"device": "plug_tv", "action": "turn_off", "params": {}},
            {"device": "light_living", "action": "turn_off", "params": {}},
            {"device": "heater_living", "action": "set_mode", "params": {"mode": "off"}},
            {"device": "boiler_bath", "action": "set_mode", "params": {"mode": "off"}},
        ],
        "context_guard": None,
        "explanation": f"Автопропозиція за подією «{event.title}».",
        "validity": {"date": date_str},
        "night_boost": {"cron": "0 23 * * *",
                        "action": {"device": "boiler_bath", "action": "set_mode",
                                   "params": {"mode": "boost"}}},
    }
    explanation = (f"Сьогодні о {event.starts_at.strftime('%H:%M')} «{event.title}» — "
                   "ввечері вас, схоже, не буде вдома. Вимкнути некритичну електроніку "
                   "й перенести нагрів бойлера на ніч (23:00, дешевий тариф)?")
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    if llm and llm.available:
        try:
            out: CalendarProposalOut = llm.generate_json(
                f"Подія календаря: «{event.title}» о {event.starts_at}. Сьогодні мешканців "
                "ввечері вдома не буде. Сформулюй коротку пропозицію (1-2 речення) "
                "вимкнути некритичні прилади та перенести нагрів води на ніч. "
                'Формат {"explanation":"...","rule":{...дзеркалить чернетку...}}\n'
                "Чернетка правила (не змінюй девайси): "
                + str({k: draft[k] for k in ("name", "type", "trigger", "actions")})
                + "\nЛише JSON.", CalendarProposalOut)
            explanation = out.explanation
        except Exception:
            pass
    p = CalendarProposal(event_id=event.id, explanation=explanation, proposed_rule=draft)
    db.add(p)
    db.commit()
    return p


def scan(db: Session, llm, now: datetime) -> list[int]:
    """Job 12:00: події без пропозицій на найближчі 24 год -> нові пропозиції."""
    created = []
    events = (db.query(CalendarEvent)
              .filter(CalendarEvent.starts_at >= now,
                      CalendarEvent.starts_at <= now + timedelta(hours=24)).all())
    for e in events:
        has = db.query(CalendarProposal).filter(CalendarProposal.event_id == e.id,
                                               CalendarProposal.status == "pending").first()
        if has:
            continue
        p = build_proposal(db, llm, now, e)
        created.append(p.id)
    return created
