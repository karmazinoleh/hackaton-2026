"""Тести кумулятивної економіки «Saved this week» (R1, issue #17).

Перевіряємо агрегат week_savings (тиждень + сьогоднішня дельта) напряму з
savings_log — без TestClient, in-memory SQLite, 0 токенів.

Запуск:  cd backend && .venv/bin/python -m tests.test_savings_summary
"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.metrics.collect import week_savings
from app.models import Base, SavingsLog


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    return db


def _log(db, ts: datetime, pln: float, kwh: float = 0.0, what: str = "Optimized") -> None:
    db.add(SavingsLog(ts=ts, device_id="boiler_bath", what=what,
                      saved_pln=pln, saved_kwh=kwh))
    db.commit()


def test_week_and_today_aggregate():
    db = _db()
    now = datetime(2026, 12, 5, 14, 30)
    _log(db, now - timedelta(days=6), 2.0, 1.0)      # у межах тижня
    _log(db, now - timedelta(days=8), 5.0)           # старше 7 діб — не рахується
    _log(db, now.replace(hour=9), 1.5, 0.5)          # сьогодні
    res = week_savings(db, now)
    assert res["week_pln"] == 3.5, "старі рядки (>7 діб) не мусять потрапляти в тиждень"
    assert res["week_kwh"] == 1.5
    assert res["today_pln"] == 1.5, "дельта сьогодні — від півночі віртуального дня"


def test_empty_log_zeroes():
    db = _db()
    res = week_savings(db, datetime(2026, 12, 5))
    assert res == {"week_pln": 0.0, "week_kwh": 0.0, "today_pln": 0.0}


if __name__ == "__main__":
    test_week_and_today_aggregate()
    test_empty_log_zeroes()
    print("OK: test_savings_summary")
