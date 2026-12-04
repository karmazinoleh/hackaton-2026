"""Фонові задачі за ВІРТУАЛЬНИМ часом (LLM лише тут, не в циклі правил):

  03:00 щодня — планувальник бойлера (чиста математика, виконується і в fast)
  12:00 щодня — календар: sync .ics + пропозиції (скипається в fast-forward)
  23:00 щодня — дайджест, підсумок дня і майнер звич (скипається в fast-forward)
"""
import asyncio
from datetime import datetime

from .calendar import scan as calendar_scan
from .calendar.ics_reader import sync_ics
from .db import SessionLocal
from .ai.daily import make_daily_summary
from .ai.miner import run_daily_mining
from .models import HabitProposal
from .optimizer.planner import run_plan_job


class Jobs:
    def __init__(self, rt) -> None:
        self.rt = rt
        self._done: set[tuple[str, str]] = set()

    async def on_minute(self, now: datetime, fast: bool) -> None:
        key = now.date().isoformat()
        if now.hour == 3 and (key, "optimizer") not in self._done:
            self._done.add((key, "optimizer"))
            await asyncio.to_thread(run_plan_job, now)
        if fast:
            return  # під час промотування історії LLM-задач не запускаємо
        if now.hour == 12 and (key, "calendar") not in self._done:
            self._done.add((key, "calendar"))
            await self._calendar(now)
        if now.hour == 23 and (key, "daily") not in self._done:
            self._done.add((key, "daily"))
            await self._daily(now)

    async def _daily(self, now: datetime) -> None:
        db = SessionLocal()
        try:
            await asyncio.to_thread(make_daily_summary, db, self.rt.llm, now)
            await asyncio.to_thread(run_daily_mining, db, self.rt.llm, now)
            pending = db.query(HabitProposal).filter_by(status="pending").count()
            self.rt.hub.broadcast_sync("habits_ready", {"pending": pending})
        finally:
            db.close()

    async def _calendar(self, now: datetime) -> None:
        db = SessionLocal()
        try:
            sync_ics(db, now)
            created = await asyncio.to_thread(calendar_scan, db, self.rt.llm, now)
            if created:
                self.rt.hub.broadcast_sync("calendar_proposals", {"ids": created})
        finally:
            db.close()

    def run_daily_now(self, now: datetime) -> None:
        """Примусовий запуск вечірнього job (кнопка в UI/демо)."""
        self._done.discard((now.date().isoformat(), "daily"))
        self._done.discard((now.date().isoformat(), "optimizer"))
        self._done.discard((now.date().isoformat(), "calendar"))
