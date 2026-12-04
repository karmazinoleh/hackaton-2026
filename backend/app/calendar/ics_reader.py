"""Читання .ics (мок для демо; Google/Apple Calendar дають той самий формат)."""
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from ..models import CalendarEvent

ICS_PATH = Path(__file__).resolve().parent.parent.parent / "demo" / "mock_calendar.ics"


def sync_ics(db: Session, now: datetime) -> int:
    """Вставляє нові події на найближчі 14 днів; повертає кількість доданих."""
    if not ICS_PATH.exists():
        return 0
    try:
        from icalendar import Calendar
    except ImportError:
        return 0
    with open(ICS_PATH, "rb") as f:
        cal = Calendar.from_ical(f.read())
    added = 0
    for comp in cal.walk("VEVENT"):
        start = comp.get("DTSTART").dt
        if hasattr(start, "hour"):
            s = datetime(start.year, start.month, start.day, start.hour, start.minute)
        else:
            s = datetime(start.year, start.month, start.day, 12, 0)
        dur = comp.get("DURATION")
        hours = 2
        if dur:
            try:
                hours = max(1, int(timedelta(days=dur.days, seconds=dur.seconds).total_seconds() // 3600))
            except Exception:
                pass
        if s < now - timedelta(days=1) or s > now + timedelta(days=14):
            continue
        dup = (db.query(CalendarEvent)
               .filter(CalendarEvent.title == str(comp.get("SUMMARY")),
                       CalendarEvent.starts_at == s).first())
        if dup:
            continue
        db.add(CalendarEvent(title=str(comp.get("SUMMARY")), starts_at=s,
                             ends_at=s + timedelta(hours=hours), source="ics"))
        added += 1
    db.commit()
    return added
