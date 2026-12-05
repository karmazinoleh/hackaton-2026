"""Підсумок дня (1 LLM-виклик/добу на дайджесті ~1КБ; fallback — шаблон)."""
from datetime import datetime

from sqlalchemy.orm import Session

from ..models import DailySummary
from ..humanize import device_name
from ..prefs import use_llm_descriptions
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
    # гейт налаштувань дому: вимкнено -> одразу детермінований шаблон (0 токенів)
    if llm and llm.available and use_llm_descriptions(db):
        try:
            out: DailySummaryText = llm.generate_json(
                "Smart home daily digest (JSON):\n" + str(digest) +
                "\nWrite a brief (3–5 sentence) summary for the resident in English, "
                'mentioning key events, costs, and devices left on. Format: {"text":"..."}\n'
                "Return JSON only.", DailySummaryText)
            row.summary_text = out.text
        except Exception:
            row.summary_text = _fallback_text(digest, db)
        row.tokens_spent = llm.tokens_est if llm else 0
    else:
        row.summary_text = _fallback_text(digest, db)
    db.commit()
    return row


def _fallback_text(d: dict, db: Session | None = None) -> str:
    # R14: забуті прилади людськими назвами (display name з БД), не сирі id
    if db is not None:
        forgotten = ", ".join(device_name(db, f["device"])
                              for f in d.get("forgotten_devices", [])) \
            or "none detected"
    else:
        forgotten = ", ".join(f["device"]
                              for f in d.get("forgotten_devices", [])) \
            or "none detected"
    return (f"Day {d['date']}: {d['actions_count']} events, "
            f"energy use {d['total_kwh']} kWh ({d['total_cost_pln']} PLN), "
            f"water use {d['total_liters']} L. Devices left on: {forgotten}.")
