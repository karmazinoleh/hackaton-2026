"""Тарифи. Вікна у хвилинах доби; сінгл-запит по kind."""
from datetime import datetime

from sqlalchemy.orm import Session

from ..models import Tariff


def minute_of_day(now: datetime) -> int:
    return now.hour * 60 + now.minute


def tariff_at(db: Session, kind: str, now: datetime) -> Tariff | None:
    m = minute_of_day(now)
    return (db.query(Tariff)
            .filter(Tariff.kind == kind,
                    Tariff.starts_min <= m,
                    Tariff.ends_min > m)
            .first())
