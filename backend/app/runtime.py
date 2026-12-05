"""Runtime — композиційний корінь: збирає clock+bus+engine+rules+llm в один об'єкт.

app.state.rt доступний у роутерах і WS. Створюється в lifespan (main.py).
Віртуальний час/швидкість персистуються в sim_state (без «откату» часу при рестарті).
"""
import asyncio
import logging
from datetime import datetime

from .ai.llm import LLMClient
from .clock import VirtualClock
from .db import SessionLocal
from .events import EventBus
from .models import SimState
from .rules.engine import RulesEngine
from .simulator.engine import HomeEngine
from .ws import WSHub

log = logging.getLogger("runtime")


def _restore_clock() -> tuple[datetime, float]:
    db = SessionLocal()
    try:
        speed_row = db.get(SimState, "clock_speed")
        speed = float(speed_row.value) if speed_row else 60.0
        row = db.get(SimState, "clock_now")
        real = datetime.now().replace(second=0, microsecond=0)
        if row:
            try:
                saved = datetime.fromisoformat(row.value)
                if saved > real:
                    return saved, speed
            except ValueError:
                pass
        return real, speed
    finally:
        db.close()


class Runtime:
    def __init__(self) -> None:
        start, speed = _restore_clock()
        self.clock = VirtualClock(start=start)
        self.clock.set_speed(speed)
        self.bus = EventBus()
        self.hub = WSHub()
        self.llm = LLMClient()
        self.engine = HomeEngine(self.bus, self.hub)
        self.engine.load()
        self.rules = RulesEngine(self.engine, self.hub, self.llm)
        self.clock.subscribe(self._on_minute)
        self.jobs = None  # призначається main.py (Jobs(self))
        self.loop: asyncio.AbstractEventLoop | None = None  # chat/MCP sim-тули
        self.history_generating = False  # R13: йде offline-прогін generate_history

    async def _on_minute(self, now: datetime, fast: bool) -> None:
        self.engine.tick(now)                    # фізика + персист + WS
        await self.rules.on_minute(now, fast)    # детерміністичні правила
        if self.jobs:
            await self.jobs.on_minute(now, fast)  # AI/optimizer/calendar фонові задачі
        if now.minute % 10 == 0 and not self.engine.batch_mode:
            self.persist_clock()                 # дешевий чекпоінт часу (поза batch)

    def persist_clock(self) -> None:
        db = SessionLocal()
        try:
            db.merge(SimState(key="clock_now", value=self.clock.now().isoformat()))
            db.merge(SimState(key="clock_speed", value=str(self.clock.speed)))
            db.commit()
        finally:
            db.close()

    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.clock.start()
        log.info("runtime started; clock=%s speed=%s", self.clock.now(), self.clock.speed)
