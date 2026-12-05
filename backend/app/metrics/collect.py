"""Метрики: добові тоталі (для Reports) і тижневий звіт (факт vs база)."""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import DailySummary, ResourceUsage, SavingsLog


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
    # кВт·год: ТОТАЛ дому (device_id=None; движок пише і по-девайсні рядки —
    # сумування всіх рядків задвоювало б споживання); вода — по-девайсні
    kwh_rows = (db.query(ResourceUsage)
                .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                        ResourceUsage.kind == "kwh",
                        ResourceUsage.device_id.is_(None)).all())
    water_rows = (db.query(ResourceUsage)
                  .filter(ResourceUsage.ts >= start, ResourceUsage.ts < end,
                          ResourceUsage.kind == "liters").all())
    return {"kwh": round(sum(r.amount for r in kwh_rows), 2),
            "cost_pln": round(sum(r.cost_pln for r in kwh_rows), 2),
            "liters": round(sum(r.amount for r in water_rows), 1),
            "water_cost_pln": round(sum(r.cost_pln for r in water_rows), 2)}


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

    # поведінкова аналітика: топ девайсів за зміною кВт·год тиждень-до-тижжень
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
        "days": days,
    }
