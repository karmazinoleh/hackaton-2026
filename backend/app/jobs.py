"""Фонові задачі за ВІРТУАЛЬНИМ часом (LLM лише тут, не в циклі правил):

  03:00 щодня — планувальник бойлера (чиста математика, виконується і в fast)
  ЩОХВИЛИНИ  — access-ключі: самознищення прострочених (детерміновано, і в fast)
  кожні 10 хв — холодильник: мітимо прострочені продукти (детерміновано, і в fast)
  07:00/12:00/18:00 — AI-кухар: пропозиції страв на слот (скипається в fast)
  12:00 щодня — календар: sync .ics + пропозиції (скипається в fast-forward)
  23:00 щодня — дайджест, підсумок дня і майнер звич (скипається в fast-forward)
"""
import asyncio
from datetime import datetime

from .calendar import scan as calendar_scan
from .calendar.ics_reader import sync_ics
from .db import SessionLocal
from .ai.daily import make_daily_summary
from .ai.fridge_chef import SLOTS, generate_meals, slot_for
from .ai.miner import run_daily_mining
from .fridge import sweep_expiry
from .models import Device, HabitProposal
from .optimizer.planner import run_plan_job
from .security import keys as keys_sec


class Jobs:
    def __init__(self, rt) -> None:
        self.rt = rt
        self._done: set[tuple[str, str]] = set()

    async def on_minute(self, now: datetime, fast: bool) -> None:
        key = now.date().isoformat()
        if now.hour == 3 and (key, "optimizer") not in self._done:
            self._done.add((key, "optimizer"))
            await asyncio.to_thread(run_plan_job, now)
        # N3 (#32): вікно дії access-ключів — sweep щохвилини і в fast (sim
        # skip / generate_history чесно гинуть ключі). У fast — кожні 10 хв
        # (43k тіків 30-денного skip роблять кожнохвилинний DB-sweep дорогим:
        # CI 40.9s > поріг), expired_at при цьому фіксується ТОЧНОЮ межею
        # вікна (expire_due_keys) — момент смерті не зсувається.
        if fast:
            if now.minute % 10 == 0:
                self._key_sweep(now)
        else:
            await asyncio.to_thread(self._key_sweep, now)
        if now.minute % 10 == 0:   # терміни продуктів: детерміновано, і в fast
            await asyncio.to_thread(self._fridge_sweep, now)
        if fast:
            return  # під час промотування історії LLM-задач не запускаємо
        if now.hour == 12 and (key, "calendar") not in self._done:
            self._done.add((key, "calendar"))
            await self._calendar(now)
        if now.hour == 23 and (key, "daily") not in self._done:
            self._done.add((key, "daily"))
            await self._daily(now)
        await asyncio.to_thread(self._fridge_chef, now)

    def _key_sweep(self, now: datetime) -> None:
        """N3: самознищення прострочених access-ключів — ключ анульовано,
        живі key-сесії вмирають на наступному запиті (401 -> Login),
        власнику на Access оновлюється список (WS), подія пишеться в
        журнал рішень (R15, тип system)."""
        db = SessionLocal()
        try:
            expired = keys_sec.expire_due_keys(db, now)
            if expired:
                self.rt.hub.broadcast_sync("key_expired", {"keys": expired})
        finally:
            db.close()

    def _fridge_sweep(self, now: datetime) -> None:
        """Мітимо прострочені продукти; зміни -> WS-подія для UI-бейджів."""
        db = SessionLocal()
        try:
            expired = sweep_expiry(db, now)
            if expired:
                self.rt.hub.broadcast_sync("fridge_expiry",
                                           {"items": expired})
        finally:
            db.close()

    def _fridge_chef(self, now: datetime) -> None:
        """Авто-пропозиції страв: один раз на слот доби (07/12/18), лише для
        холодильників з увімкненим auto_suggest. LLM -> інакше fallback."""
        if now.hour not in SLOTS.values():
            return
        db = SessionLocal()
        try:
            fridges = db.query(Device).filter(Device.type == "smart_fridge").all()
            for row in fridges:
                cfg = row.config or {}
                if not cfg.get("auto_suggest", True):
                    continue
                if slot_for(now) not in SLOTS:   # нічний snack не автогенеруємо
                    continue
                k = (row.id, now.date().isoformat(), slot_for(now))
                if k in self._done:
                    continue
                self._done.add(k)
                if row.id not in self.rt.engine.devices:
                    continue
                inv = generate_meals(db, self.rt.llm, row.id, now)
                self.rt.hub.broadcast_sync("fridge_meals",
                                           {"device_id": row.id, "count": len(inv)})
        finally:
            db.close()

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
