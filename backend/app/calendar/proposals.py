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
        "name": f"Out for the Evening {date_str} ({event.title[:40]})",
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
        "explanation": f"Automatic proposal based on calendar event “{event.title}”.",
        "validity": {"date": date_str},
        "night_boost": {"cron": "0 23 * * *",
                        "action": {"device": "boiler_bath", "action": "set_mode",
                                   "params": {"mode": "boost"}}},
    }
    explanation = (f"Today at {event.starts_at.strftime('%H:%M')}: “{event.title}”. "
                   "You may be away this evening. Turn off non-essential devices and "
                   "shift boiler heating to the off-peak period at 23:00?")
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    tokens = 0
    if llm and llm.available:
        try:
            before = llm.tokens_est
            out: CalendarProposalOut = llm.generate_json(
                f"Calendar event: “{event.title}” at {event.starts_at}. The residents "
                "will be away this evening. Write a brief (1–2 sentence) proposal to "
                "turn off non-essential devices and shift water heating to off-peak hours. "
                'Format: {"explanation":"...","rule":{...must mirror the draft...}}\n'
                "Rule draft (do not change devices): "
                + str({k: draft[k] for k in ("name", "type", "trigger", "actions")})
                + "\nReturn JSON only.", CalendarProposalOut)
            explanation = out.explanation
            tokens = llm.tokens_est - before   # R15: ціна пояснення
        except Exception:
            pass
    p = CalendarProposal(event_id=event.id, explanation=explanation,
                         proposed_rule=draft, created=now, tokens=tokens)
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
