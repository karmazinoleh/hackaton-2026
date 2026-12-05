"""Планувальник настроїв (R11): детерміністичний тик за віртуальним часом.

schedule = {"date": "YYYY-MM-DD", "time": "HH:MM", "last_fired": "YYYY-MM-DD"}
Кожна віртуальна хвилина: настрій із належним розкладом активується від
імені АВТОРА (created_by; дефолтні — від імені Owner) — той самий потік
validate_actions + RBAC, що й ручна активація. 0 токенів, LLM не участь.
last_fired гарантує одне спрацювання на дату (переживає рестарти, бо
спрацювання = «тепер >= запланований момент», а не рівність хвилин).
"""
import logging
import re
from datetime import datetime

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Mood, User

log = logging.getLogger("moods.scheduler")

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_schedule(value: dict | None, now: datetime) -> tuple[dict | None, list[str]]:
    """{'date','time'} -> нормалізований schedule або помилки людською мовою.

    Валідно: date у форматі YYYY-MM-DD, time HH:MM, момент НЕ в минулому
    (щодо віртуального часу). None/порожнє = розклад знято."""
    if value is None or value == {}:
        return None, []
    if not isinstance(value, dict):
        return None, ["schedule має бути обʼєктом {date, time}"]
    date = str(value.get("date") or "").strip()
    time = str(value.get("time") or "").strip()
    errors: list[str] = []
    try:
        fire_at = datetime.fromisoformat(f"{date}T{time or '00:00'}")
    except ValueError:
        errors.append("schedule: невалідна дата/час (потрібні 'YYYY-MM-DD' і 'HH:MM')")
        return None, errors
    m = _TIME_RE.match(time)
    if not m or not (0 <= int(m.group(1)) <= 23 and 0 <= int(m.group(2)) <= 59):
        errors.append("schedule.time: формат HH:MM")
    if fire_at < now.replace(second=0, microsecond=0):
        errors.append("schedule: не можна планувати в минулому (віртуальний час)")
    if errors:
        return None, errors
    return {"date": date, "time": f"{int(m.group(1)):02d}:{m.group(2)}"}, []


def tick(rt, now: datetime, db: Session | None = None) -> None:
    """Викликається щохвилини з Runtime._on_minute (поруч із правилами).

    db передається тестами (in-memory); у проді відкривається свій SessionLocal."""
    own_db = db is None
    db = db or SessionLocal()
    try:
        rows = db.query(Mood).filter(Mood.schedule.isnot(None)).all()
        for mood in rows:
            sc = mood.schedule or {}
            if mood.is_active or not sc.get("date") or not sc.get("time"):
                continue
            if sc.get("last_fired") == sc.get("date"):
                continue  # вже спрацював цього дня — ідемпотентність
            try:
                fire_at = datetime.fromisoformat(f"{sc['date']}T{sc['time']}")
            except ValueError:
                continue
            if now < fire_at:
                continue
            user = db.query(User).get(mood.created_by) if mood.created_by else None
            if user is None:
                user = db.query(User).filter(User.role == "owner").first()
            if user is None:
                log.warning("scheduled mood %s: немає автора/owner — скип", mood.id)
                continue
            # фіксуємо last_fired ДО активації — навіть якщо активація впаде,
            # настрій не почне «стріляти» щохвилини
            mood.schedule = {**sc, "last_fired": sc["date"]}
            db.commit()
            from . import service
            try:
                service.activate(db, rt, user, mood)
                rt.hub.broadcast_sync("mood_scheduled", {
                    "id": mood.id, "name": mood.name, "icon": mood.icon,
                    "status": "fired", "by": user.display_name,
                    "at": f"{sc['date']} {sc['time']}"})
            except Exception:
                db.rollback()
                log.exception("scheduled activation failed: mood %s", mood.id)
    finally:
        if own_db:
            db.close()
