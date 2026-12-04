"""Підсумок дня (1 LLM-виклик/добу на дайджесті ~1КБ; fallback — шаблон)."""
from datetime import datetime

from sqlalchemy.orm import Session

from ..models import DailySummary
from .digest import build_digest
from .schemas import DailySummaryText


def make_daily_summary(db: Session, llm, now: datetime) -> DailySummary:
    digest = build_digest(db, now)
    date_str = now.date().isoformat()
    row = db.query(DailySummary).filter(DailySummary.date == date_str).first()
    if not row:
        row = DailySummary(date=date_str, created=now, digest=digest)
        db.add(row)
        db.flush()
    row.digest = digest
    if llm and llm.available:
        try:
            out: DailySummaryText = llm.generate_json(
                "Зведення дня розумного дому (JSON):\n" + str(digest) +
                "\nНапиши короткий (3-5 речень) підсумок дня для мешканця українською, "
                'згадавши головні події, витрати і забуті прилади. Формат {"text":"..."}\n'
                "Лише JSON.", DailySummaryText)
            row.summary_text = out.text
        except Exception:
            row.summary_text = _fallback_text(digest)
        row.tokens_spent = llm.tokens_est if llm else 0
    else:
        row.summary_text = _fallback_text(digest)
    db.commit()
    return row


def _fallback_text(d: dict) -> str:
    forgotten = ", ".join(f["device"] for f in d.get("forgotten_devices", [])) or "не виявлено"
    return (f"День {d['date']}: {d['actions_count']} подій, "
            f"споживання {d['total_kwh']} кВт·год ({d['total_cost_pln']} PLN), "
            f"вода {d['total_liters']} л. Забуті прилади: {forgotten}.")
