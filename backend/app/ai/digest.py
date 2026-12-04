"""Дайджест дня — СТИСКАННЯ сирих подій ДО LLM (економія токенів).

Чистий Python/SQL: сесії активності, послідовності дій, totals.
Вихід ~1-2 КБ замість сотень рядків event_log.
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import EventLog, ResourceUsage


def build_digest(db: Session, day: datetime) -> dict:
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    events = (db.query(EventLog)
              .filter(EventLog.ts >= start, EventLog.ts < end,
                      EventLog.kind.in_(("action", "presence", "water_draw")))
              .order_by(EventLog.ts).all())

    actions: list[dict] = []
    for e in events:
        if e.kind == "action":
            actions.append({"t": e.ts.strftime("%H:%M"), "dev": e.device_id,
                            "act": e.payload.get("action"), "src": e.source})
        elif e.kind == "presence":
            actions.append({"t": e.ts.strftime("%H:%M"), "dev": e.device_id,
                            "act": f"presence_{e.payload.get('presence')}", "src": e.source})
        elif e.kind == "water_draw":
            actions.append({"t": e.ts.strftime("%H:%M"), "dev": e.device_id,
                            "act": f"shower_{e.payload.get('liters')}L", "src": e.source})

    usage = (db.query(ResourceUsage)
             .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                     ResourceUsage.device_id.is_(None))
             .all())
    kwh = [u for u in usage if u.kind == "kwh"]
    liters = [u for u in usage if u.kind == "liters"]
    water_rows = (db.query(ResourceUsage)
                  .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                          ResourceUsage.kind == "liters").all())

    # «забуті» прилади: увімкнені > 2 год без руху після 23:00
    forgotten = _find_forgotten(actions)

    return {
        "date": start.date().isoformat(),
        "weekday": start.weekday(),
        "total_kwh": round(sum(u.amount for u in kwh), 2),
        "total_cost_pln": round(sum(u.cost_pln for u in kwh), 2),
        "total_liters": round(sum(u.amount for u in water_rows), 1),
        "water_cost_pln": round(sum(u.cost_pln for u in water_rows), 2),
        "actions_count": len(actions),
        "actions": actions[:80],
        "forgotten_devices": forgotten,
    }


def _find_forgotten(actions: list[dict]) -> list[dict]:
    """Груба евристика для демо: пристрій включений і не вимкнений до кінця дня."""
    on: dict[str, dict] = {}
    forgotten = []
    for a in actions:
        if a["act"] in ("turn_on", "brew", "start_wash"):
            on[a["dev"]] = a
        elif a["act"] in ("turn_off",) and a["dev"] in on:
            del on[a["dev"]]
    for dev, a in on.items():
        forgotten.append({"device": dev, "since": a["t"]})
    return forgotten
