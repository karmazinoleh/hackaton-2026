"""Юніт-тести метрик для сторінки Reports (E4): періодні тоталі, добовий
профіль, піки, заощадження, аналітика звич. In-memory SQLite, без LLM.
Порт з гілки e4-reports (1c56942), адаптовано під структуру main
(weekly_report тримає days[] і behavior з delta_pct=null).

Запуск:  cd backend && .venv/bin/python -m tests.test_reports
"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.metrics.collect import (daily_profile, peak_hour, period_totals,
                                 per_day_kwh, savings_summary, weekly_report)
from app.metrics.habits import habits_analytics
from app.models import (Base, EventLog, HabitProposal, ResourceUsage, Rule,
                        RuleExecution, SavingsLog, User)


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    return db


def _usage(db, ts, kwh, price=0.5, device=None):
    db.add(ResourceUsage(ts=ts, device_id=device, kind="kwh", amount=kwh,
                         cost_pln=round(kwh * price, 4), price=price))


def test_period_totals_ignores_per_device_rows():
    db = _db()
    d = datetime(2026, 12, 1, 3)
    _usage(db, d, 2.0)                        # тотал дому
    _usage(db, d, 2.0, device="boiler_bath")  # приманка: по-девайсний рядок
    db.commit()
    out = period_totals(db, d, d + timedelta(days=1))
    assert out["kwh"] == 2.0, "по-девайсні рядки не мусять потрапляти в тотал"
    assert out["cost_pln"] == 1.0


def test_per_day_series_buckets_by_date():
    db = _db()
    for day in (1, 2):
        _usage(db, datetime(2026, 12, day, 7), 0.5)
        _usage(db, datetime(2026, 12, day, 20), 1.0)
    db.commit()
    out = per_day_kwh(db, datetime(2026, 12, 1), datetime(2026, 12, 3))
    assert out == [{"date": "2026-12-01", "kwh": 1.5, "cost_pln": 0.75},
                   {"date": "2026-12-02", "kwh": 1.5, "cost_pln": 0.75}]


def test_daily_profile_aggregates_to_24_hours():
    db = _db()
    day = datetime(2026, 12, 1)
    for m in (0, 5, 10, 15, 20):          # 5-хв відліки години 3
        _usage(db, day + timedelta(hours=3, minutes=m), 0.1)
    _usage(db, day + timedelta(hours=19), 0.3)
    db.commit()
    prof = daily_profile(db, day)
    assert len(prof["hours"]) == 24
    by_h = {h["hour"]: h for h in prof["hours"]}
    assert round(by_h[3]["kwh"], 2) == 0.5, "5-хв відліки агрегуються в годинний крок"
    assert prof["peak_hour"] == 3
    assert prof["kwh_total"] == 0.8
    assert all(h["kwh"] == 0 for h in prof["hours"] if h["hour"] not in (3, 19))


def test_peak_hour_and_weekly_shift():
    db = _db()
    # цей тиждень: пік о 19; минулий: пік о 7
    for d in range(7):          # «минулий» тиждень: 24–30 листопада
        _usage(db, datetime(2026, 11, 24 + d, 7), 1.0)
        _usage(db, datetime(2026, 11, 24 + d, 19), 0.2)
    for d in range(7):          # «цей» тиждень: 1–7 грудня
        _usage(db, datetime(2026, 12, 1 + d, 19), 1.0)
        _usage(db, datetime(2026, 12, 1 + d, 7), 0.2)
    db.commit()
    assert peak_hour(db, datetime(2026, 12, 1), datetime(2026, 12, 8)) == 19
    assert peak_hour(db, datetime(2026, 11, 24), datetime(2026, 12, 1)) == 7

    rep = weekly_report(db, datetime(2026, 12, 8))
    assert rep["peak"]["this_week_h"] == 19
    assert rep["peak"]["prev_week_h"] == 7
    assert rep["peak"]["shift_h"] == 12, "пік зсунувся на 12 годин пізніше"
    # структура main не зламана: days[] для бар-графіків лишився
    assert len(rep["days"]) == 7
    assert rep["days"][6]["kwh"] == 1.2, "цей день: 1.0 (пік) + 0.2 (нічна)"


def test_savings_summary_totals_and_by_day():
    db = _db()
    db.add(SavingsLog(ts=datetime(2026, 12, 1, 4), what="Бойлер: нічне вікно",
                      saved_pln=2.0, saved_kwh=3.0, explanation="дешевий тариф"))
    db.add(SavingsLog(ts=datetime(2026, 12, 2, 4), what="Батарея: заряд",
                      saved_pln=0.5, saved_kwh=1.0, explanation="арбітраж"))
    db.commit()
    out = savings_summary(db, datetime(2026, 12, 1), datetime(2026, 12, 3))
    assert out["total_pln"] == 2.5
    assert out["total_kwh"] == 4.0
    assert out["by_day"] == [{"date": "2026-12-01", "saved_pln": 2.0},
                             {"date": "2026-12-02", "saved_pln": 0.5}]
    assert len(out["events"]) == 2 and out["events"][0]["what"].startswith("Батарея")


def test_habits_analytics_actions_water_and_rules():
    db = _db()
    db.add(User(id=1, name="oleh", display_name="Олег", role="owner"))
    now = datetime(2026, 12, 8, 12)   # вівторок
    mon = now - timedelta(days=1)     # понеділок — будень
    sun = now - timedelta(days=2)     # неділя — вихідний

    for ts in (mon, sun, sun):
        db.add(EventLog(ts=ts, device_id="light_living", kind="action",
                        payload={"action": "turn_on"}, source="user"))
    db.add(EventLog(ts=mon, device_id="boiler_bath", kind="water_draw",
                    payload={"liters": 40.0}, source="sim"))
    db.add(EventLog(ts=mon, device_id="presence_hall", kind="presence",
                    payload={"presence": "away"}, source="sim"))

    db.add(HabitProposal(created=mon, pattern={}, explanation="Світло ввечері",
                         confidence=0.8, source_days=["2026-12-05"],
                         suggested_rule={}, status="accepted", accepted_as="dynamic"))
    db.add(HabitProposal(created=mon, pattern={}, explanation="Прання вранці",
                         confidence=0.6, source_days=["2026-12-05"],
                         suggested_rule={}, status="rejected"))
    db.add(Rule(id="habit_light_evening", name="Світло ввечері", type="dynamic",
                origin="habit", created_by=1, trigger={"kind": "time", "cron": "0 19 * * *"}))
    db.add(RuleExecution(ts=mon, rule_id="habit_light_evening", status="executed"))
    db.add(RuleExecution(ts=sun, rule_id="habit_light_evening", status="skipped"))
    db.commit()

    out = habits_analytics(db, now, days=7)
    assert out["proposals"] == {"pending": 0, "accepted": 1, "rejected": 1}

    top = out["top_actions"][0]
    assert top["device"] == "light_living" and top["action"] == "turn_on"
    assert top["count"] == 3 and top["days"] == 2
    assert top["weekday"] == 1 and top["weekend"] == 2

    assert out["water_draws"] == {"count": 1, "liters": 40.0}
    assert out["presence"] == {"away": 1}

    rule = out["habit_rules"][0]
    assert rule["id"] == "habit_light_evening"
    assert rule["executed"] == 1 and rule["skipped"] == 1


def test_empty_windows_do_not_crash():
    db = _db()
    now = datetime(2026, 12, 8)
    assert period_totals(db, now, now + timedelta(days=1))["kwh"] == 0
    assert peak_hour(db, now, now + timedelta(days=1)) is None
    assert daily_profile(db, now)["peak_hour"] is None
    assert savings_summary(db, now, now + timedelta(days=1))["total_pln"] == 0
    assert habits_analytics(db, now)["top_actions"] == []


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів метрик")


if __name__ == "__main__":
    main()
