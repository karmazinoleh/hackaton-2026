"""Автозакріплення ContextGuard динамічних правил — «пам'ять» про типовий контекст.

Два джерела, обидва детерміновані (0 токенів LLM):
  1) event_log — значення presence_hall у момент тригера за останні LEARN_DAYS
     діб (що ЗВИЧАЙНО відбувається о цій годині);
  2) context_snapshots — пряме спостереження при виконанні learning-правила
     (якщо історії ще нема).

Вікно — 3 доби назад плюс МИНУЛИЙ сьогоднішній спуск (о 20:00 сьогоднішній
19:00 — вже історія). Рішення строгою більшістю (понад половина семплів);
нічию або < MIN_SAMPLES узгоджених — чесне «даних мало» -> learning-режим:
правило виконується як звичайно, кожне спрацювання пише снапшот у
context_snapshots, після накопичення guard піднімається автоматично
(maybe_promote).
"""
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy.orm import Session

from ..models import ContextSnapshot, EventLog, Rule

LEARN_DAYS = 3            # вікно навчання (доби)
MIN_SAMPLES = 2           # мінімум семплів для висновку
PRECHECK_DEFAULT_MIN = 5   # за скільки хвилин до спрацювання робити пре-чек
PRESENCE_DEVICE = "presence_hall"


def _fire_times(rule: Rule, now: datetime, days: int) -> list[datetime]:
    """Минулі часи спрацювання time-правила: сьогодні (якщо спуск уже був)
    + попередні N діб (перший спуск cron у добі)."""
    out: list[datetime] = []
    cron = (rule.trigger or {}).get("cron", "")
    for d in range(0, days + 1):
        day = (now - timedelta(days=d)).replace(hour=0, minute=0,
                                               second=0, microsecond=0)
        try:
            t = croniter(cron, day).get_next(datetime)
        except Exception:
            break
        if t.date() == day.date() and t <= now:
            out.append(t)
    return out


def _presence_at(db: Session, dt: datetime) -> str | None:
    """Стан присутності у момент dt — остання presence-подія до нього."""
    row = (db.query(EventLog)
           .filter(EventLog.device_id == PRESENCE_DEVICE,
                   EventLog.kind == "presence",
                   EventLog.ts <= dt)
           .order_by(EventLog.ts.desc()).first())
    return (row.payload or {}).get("presence") if row else None


def _guard_from_samples(samples: list[str], base: dict) -> dict:
    """Строга більшість семплів -> guard; інакше learning-режим."""
    if len(samples) >= MIN_SAMPLES:
        value = max(set(samples), key=samples.count)
        if samples.count(value) * 2 > len(samples):
            return {**base, "source": "learned", "samples": len(samples),
                    "expect": [{"device": PRESENCE_DEVICE, "field": "presence",
                                "op": "eq", "value": value}]}
    return {**base, "source": "learning", "samples": len(samples), "expect": []}


def _guard_base() -> dict:
    return {"pre_check_min": PRECHECK_DEFAULT_MIN, "on_no_answer": "execute"}


def learn_guard(db: Session, rule: Rule, now: datetime) -> dict:
    """Будує context_guard для dynamic-правила з історії дому.

    Викликається при: створенні dynamic-правила без явного guard,
    перемиканні mandatory -> dynamic, POST /api/rules/{id}/learn-guard.
    Вивчений guard повертається одразу; інакше — learning-режим (снапшоти).
    """
    base = _guard_base()
    if (rule.trigger or {}).get("kind") != "time":
        # для телеметрія-тригерів «типовий контекст о годині X» не визначений
        return {**base, "source": "learning", "samples": 0, "expect": []}
    samples = [v for v in (_presence_at(db, t)
                           for t in _fire_times(rule, now, LEARN_DAYS)) if v]
    return _guard_from_samples(samples, base)


def record_snapshot(db: Session, rule: Rule, now: datetime, observed: dict) -> None:
    """Фіксує, що відбувалось у момент спрацювання (learning + аудит)."""
    db.add(ContextSnapshot(ts=now, rule_id=rule.id, observed=observed))
    db.commit()


def maybe_promote(db: Session, rule: Rule) -> None:
    """Після кожного спрацювання learning-правила: чи вже можна закріпити guard?"""
    if (rule.context_guard or {}).get("source") != "learning":
        return
    rows = (db.query(ContextSnapshot)
            .filter(ContextSnapshot.rule_id == rule.id)
            .order_by(ContextSnapshot.ts.desc())
            .limit(LEARN_DAYS).all())
    samples = [v for v in ((r.observed or {}).get(PRESENCE_DEVICE) for r in rows) if v]
    guard = _guard_from_samples(samples, _guard_base())
    if guard["source"] == "learned":
        rule.context_guard = guard
        db.commit()
