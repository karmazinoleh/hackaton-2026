"""Звіти для сторінки Reports (E4 + A5): мульті-періодне зведення збережень,
добовий профіль, тижневий звіт.

Ізольований фінансовий модуль: усі ендпоінти під `module:finance` read
(Аліса = 403 — демо-кейс RBAC, див. SPEC §13). Уся математика детермінована,
LLM тут нема. Порт з гілки e4-reports (1c56942) поверх поточної структури main.
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..db import get_db
from ..economy.core import slots_from_tariffs
from ..metrics.collect import (daily_profile, peak_hour, period_totals,
                               per_day_kwh, savings_summary, weekly_report)
from ..models import DailySummary, User
from ..security.deps import require_perm

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _forgotten(db, start: datetime, end: datetime) -> list[dict]:
    """Забуті прилади з дайджестів доб у вікні (людською мовою, без LLM)."""
    out = []
    rows = db.query(DailySummary).filter(
        DailySummary.date >= start.date().isoformat(),
        DailySummary.date <= end.date().isoformat()).all()
    for d in rows:
        for f in (d.digest or {}).get("forgotten_devices", []):
            out.append({"date": d.date, **f})
    return out


@router.get("/overview")
def overview(days: int = Query(7, ge=1, le=90), request: Request = None,
             user: User = Depends(require_perm("module:finance", "read")),
             db=Depends(get_db)):
    """Мульті-періодне зведення для сторінки Reports (день/тиждень/місяць):
    тотали, заощадження vs база «без системи», піки + зсув, по-денна серія,
    забуті прилади. Вікно календарне: від півночі (days-1) тому до зараз."""
    now = request.app.state.rt.clock.now()
    end = now
    start = (now.replace(hour=0, minute=0, second=0, microsecond=0)
             - timedelta(days=days - 1))
    prev_start = start - timedelta(days=days)

    actual = period_totals(db, start, end)
    prev = period_totals(db, prev_start, start)
    savings = savings_summary(db, start, end)

    # по-денна серія + заощадження того дня (для BarChart: вартість + збереження)
    series = per_day_kwh(db, start, end)
    saved_by_day = {d["date"]: d["saved_pln"] for d in savings["by_day"]}
    for row in series:
        row["saved_pln"] = round(saved_by_day.get(row["date"], 0.0), 2)

    p_now = peak_hour(db, start, end)
    p_prev = peak_hour(db, prev_start, start)

    return {
        "period": {"days": days, "from": start.date().isoformat(),
                   "to": end.date().isoformat()},
        "actual": actual, "prev": prev,
        "baseline_cost_pln": round(actual["cost_pln"] + savings["total_pln"], 2),
        "savings": savings,
        "peak": {"this_period_h": p_now, "prev_period_h": p_prev,
                 "shift_h": (p_now - p_prev)
                 if (p_now is not None and p_prev is not None) else None},
        "per_day": series,
        "forgotten_devices": _forgotten(db, start, end),
    }


@router.get("/profile")
def profile(date: str | None = None, request: Request = None,
            user: User = Depends(require_perm("module:finance", "read")),
            db=Depends(get_db)):
    """Добовий профіль споживання (24 годинні кроки, агрегат 5-хв відліків)
    + смуги поточного kwh-тарифу для підсвітки на графіку.
    date за замовчуванням = поточна віртуальна доба."""
    now = request.app.state.rt.clock.now()
    if date:
        try:
            day = datetime.strptime(date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                      "errors": ["date має бути у форматі YYYY-MM-DD"]})
    else:
        day = now.date()
    prof = daily_profile(db, datetime(day.year, day.month, day.day))
    return {"date": day.isoformat(),
            "price_bands": slots_from_tariffs(db),   # [{starts_min, ends_min, price}]
            **prof}


@router.get("/weekly")
def weekly(request: Request,
           user: User = Depends(require_perm("module:finance", "read")),
           db=Depends(get_db)):
    """Тижневий звіт факт vs база (перенесено з insights, шлях без змін)."""
    return weekly_report(db, request.app.state.rt.clock.now())
