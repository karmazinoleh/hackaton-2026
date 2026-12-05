"""Метрики: періодні тоталі, добовий профіль, заощадження, тижневий звіт (факт vs база).

Усе детерміноване (0 токенів): агрегати поверх resource_usage / savings_log /
daily_summaries. Джерело для сторінки Reports (E4 + A5) — див. FEATURES.md.
Порт з гілки e4-reports (1c56942) поверх поточної структури main.
"""
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import DailySummary, ResourceUsage, SavingsLog


def period_totals(db: Session, start: datetime, end: datetime) -> dict:
    """Тотали дому за довільне вікно (день/тиждень/місяць). кВт·год — ЛИШЕ
    загальнодомові рядки (device_id=None; движок пише і по-девайсні —
    їх сума задвоювала б). Вода — по-девайсні (рядка тоталу нема)."""
    kwh = (db.query(func.sum(ResourceUsage.amount), func.sum(ResourceUsage.cost_pln))
           .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                   ResourceUsage.kind == "kwh",
                   ResourceUsage.device_id.is_(None)).one())
    water = (db.query(func.sum(ResourceUsage.amount), func.sum(ResourceUsage.cost_pln))
             .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                     ResourceUsage.kind == "liters").one())
    return {"kwh": round(kwh[0] or 0.0, 2),
            "cost_pln": round(kwh[1] or 0.0, 2),
            "liters": round(water[0] or 0.0, 1),
            "water_cost_pln": round(water[1] or 0.0, 2)}


def week_savings(db: Session, now: datetime) -> dict:
    """Кумулятивні заощадження за 7 діб + сьогоднішня дельта (віртуальний час).
    Агрегат напряму з savings_log — відновлюється після рестарту з БД."""
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = day0 - timedelta(days=7)
    rows = db.query(SavingsLog).filter(SavingsLog.ts >= week0).all()
    return {"week_pln": round(sum(r.saved_pln for r in rows), 2),
            "week_kwh": round(sum(r.saved_kwh for r in rows), 2),
            "today_pln": round(sum(r.saved_pln for r in rows if r.ts >= day0), 2)}


def daily_totals(db: Session, start: datetime, end: datetime) -> dict:
    """Зворотно-сумісний аліас (старе імʼя тижневого звіту)."""
    return period_totals(db, start, end)


def per_day_kwh(db: Session, start: datetime, end: datetime) -> list[dict]:
    """По-денна серія кВт·год/PLN (тотал дому) — для BarChart сторінки Reports."""
    rows = (db.query(ResourceUsage.ts, ResourceUsage.amount, ResourceUsage.cost_pln)
            .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                    ResourceUsage.kind == "kwh",
                    ResourceUsage.device_id.is_(None)).all())
    acc: dict[str, dict] = {}
    for ts, amount, cost in rows:
        d = ts.date().isoformat()
        a = acc.setdefault(d, {"kwh": 0.0, "cost_pln": 0.0})
        a["kwh"] += amount
        a["cost_pln"] += cost
    return [{"date": d, "kwh": round(a["kwh"], 2), "cost_pln": round(a["cost_pln"], 2)}
            for d, a in sorted(acc.items())]


def daily_profile(db: Session, day_start: datetime) -> dict:
    """Добовий профіль споживання: 5-хв відліки → 24 годинні кроки.
    E4 AC: агрегований ендпоінт, НЕ сирі 5-хв рядки."""
    end = day_start + timedelta(days=1)
    rows = (db.query(ResourceUsage)
            .filter(ResourceUsage.ts >= day_start, ResourceUsage.ts < end,
                    ResourceUsage.kind == "kwh",
                    ResourceUsage.device_id.is_(None)).all())
    hours = [{"hour": h, "kwh": 0.0, "cost_pln": 0.0} for h in range(24)]
    for r in rows:
        h = hours[r.ts.hour]
        h["kwh"] += r.amount
        h["cost_pln"] += r.cost_pln
    for h in hours:
        h["kwh"] = round(h["kwh"], 3)
        h["cost_pln"] = round(h["cost_pln"], 2)
    peak = max(hours, key=lambda x: x["kwh"])
    return {"hours": hours,
            "peak_hour": peak["hour"] if peak["kwh"] > 0 else None,
            "kwh_total": round(sum(h["kwh"] for h in hours), 2)}


def peak_hour(db: Session, start: datetime, end: datetime) -> int | None:
    """Година максимуму споживання у вікні (None — даних нема). E4: peak_shift."""
    rows = (db.query(ResourceUsage.ts, ResourceUsage.amount)
            .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                    ResourceUsage.kind == "kwh",
                    ResourceUsage.device_id.is_(None)).all())
    if not rows:
        return None
    acc: dict[int, float] = {}
    for ts, amount in rows:
        acc[ts.hour] = acc.get(ts.hour, 0.0) + amount
    return max(acc, key=acc.get)


def savings_summary(db: Session, start: datetime, end: datetime) -> dict:
    """Заощадження у вікні: тотал + по-денна серія + події з поясненнями."""
    rows = db.query(SavingsLog).filter(SavingsLog.ts >= start,
                                       SavingsLog.ts < end).all()
    by_day: dict[str, float] = {}
    total_pln = total_kwh = 0.0
    for s in rows:
        total_pln += s.saved_pln
        total_kwh += s.saved_kwh
        d = s.ts.date().isoformat()
        by_day[d] = by_day.get(d, 0.0) + s.saved_pln
    events = sorted(rows, key=lambda s: s.ts, reverse=True)[:30]
    return {"total_pln": round(total_pln, 2),
            "total_kwh": round(total_kwh, 2),
            "by_day": [{"date": d, "saved_pln": round(v, 2)}
                       for d, v in sorted(by_day.items())],
            "events": [{"ts": str(s.ts), "what": s.what, "pln": s.saved_pln,
                        "kwh": s.saved_kwh, "why": s.explanation} for s in events]}


def weekly_report(db: Session, now: datetime) -> dict:
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=7)
    prev = start - timedelta(days=7)

    actual = daily_totals(db, start, end)
    prev_week = daily_totals(db, prev, start)

    savings = db.query(SavingsLog).filter(SavingsLog.ts >= start).all()
    saved_pln = round(sum(s.saved_pln for s in savings), 2)
    saved_kwh = round(sum(s.saved_kwh for s in savings), 2)

    # база «без оптимізації»: фактична вартість + те, що заощадив оптимізатор
    baseline_cost = round(actual["cost_pln"] + saved_pln, 2)

    # поведінкова аналітика: топ девайсів за зміною кВт·год тиждень-до-тижня
    def per_device(s, e):
        rows = (db.query(ResourceUsage)
                .filter(ResourceUsage.ts >= s, ResourceUsage.ts < e,
                        ResourceUsage.device_id.isnot(None),
                        ResourceUsage.kind == "kwh").all())
        acc: dict[str, float] = {}
        for r in rows:
            acc[r.device_id] = acc.get(r.device_id, 0.0) + r.amount
        return acc
    cur_dev, prev_dev = per_device(start, end), per_device(prev, start)
    behavior = []
    for dev in sorted(set(cur_dev) | set(prev_dev)):
        c, p = cur_dev.get(dev, 0.0), prev_dev.get(dev, 0.0)
        if c + p == 0:
            continue
        if p > 0:
            delta: float | None = round(((c - p) / p) * 100, 1)
        elif c > 0:
            delta = None  # минулого тижня даних немає — дельта не має сенсу
        else:
            delta = 0.0
        behavior.append({"device": dev, "this_week_kwh": round(c, 2),
                         "prev_week_kwh": round(p, 2), "delta_pct": delta})
    behavior.sort(key=lambda x: abs(x["delta_pct"] or 0), reverse=True)

    forgotten = []
    for d in db.query(DailySummary).filter(DailySummary.date >= start.date().isoformat()).all():
        for f in (d.digest or {}).get("forgotten_devices", []):
            forgotten.append({"date": d.date, **f})

    # E4: зсув пікового споживання тиждень-до-тижня (AC: peak.shift_h)
    p_now, p_prev = peak_hour(db, start, end), peak_hour(db, prev, start)
    peak = {"this_week_h": p_now, "prev_week_h": p_prev,
            "shift_h": (p_now - p_prev)
            if (p_now is not None and p_prev is not None) else None}

    # по-денний розріз для бар-графіків у Reports: kWh/вартість факту
    # + те, що оптимізатор заощадив саме цього дня (baseline дня = факт + saved)
    days = []
    for i in range(7):
        d0 = start + timedelta(days=i)
        d1 = d0 + timedelta(days=1)
        tot = daily_totals(db, d0, d1)
        saved_day = round(sum(s.saved_pln for s in savings if d0 <= s.ts < d1), 2)
        days.append({"date": d0.date().isoformat(), "kwh": tot["kwh"],
                     "cost_pln": tot["cost_pln"], "saved_pln": saved_day})

    return {
        "period": {"from": start.date().isoformat(), "to": end.date().isoformat()},
        "actual": actual, "baseline_cost_pln": baseline_cost,
        "saved_pln": saved_pln, "saved_kwh": saved_kwh,
        "savings_events": [{"at": str(s.ts), "what": s.what, "pln": s.saved_pln,
                            "why": s.explanation} for s in savings],
        "behavior": behavior[:8], "forgotten_devices": forgotten,
        "week_over_week": {"kwh_prev": prev_week["kwh"], "kwh_now": actual["kwh"]},
        "peak": peak,
        "days": days,
    }
