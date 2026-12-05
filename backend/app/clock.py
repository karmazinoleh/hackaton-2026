"""Віртуальний годинник — серце демо.

Фіксований крок = 1 віртуальна хвилина (детермінізм фізики та правил).
speed = віртуальних секунд за реальну секунду (60 => 1 vmin/сек).
skip_to() проганяє хвилини без очікування; fast=True під час skip
пришвидшує ігнорування LLM-задач (дайджести/календар), але НЕ правил.
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

log = logging.getLogger("clock")

MinuteCallback = Callable[[datetime, bool], Awaitable[None]]


class VirtualClock:
    def __init__(self, start: datetime | None = None):
        self._now = (start or datetime.now().replace(second=0, microsecond=0))
        self.speed = 1.0
        self.fast = False  # True під час skip_to / generate_history
        self._subs: list[MinuteCallback] = []
        self._acc = 0.0  # накопичені віртуальні секунди
        self._task: asyncio.Task | None = None

    # --- час ---
    def now(self) -> datetime:
        return self._now

    def set_speed(self, speed: float) -> None:
        self.speed = max(0.0, float(speed))

    def subscribe(self, cb: MinuteCallback) -> None:
        self._subs.append(cb)

    # --- прогін хвилин без очікування ---
    async def skip_to(self, target: datetime,
                      max_ticks: int = 60 * 24 * 8) -> None:
        self.fast = True
        steps = 0
        try:
            # ліміт за замовчуванням 8 діб (захист від зіпсованого target);
            # generate_history (R13) піднімає його до 30+ діб
            while self._now < target and steps < max_ticks:
                await self._advance_minute()
                steps += 1
                if steps % 25 == 0:
                    await asyncio.sleep(0)  # не блокуємо event loop під час промотування
        finally:
            self.fast = False

    async def skip_minutes(self, minutes: int) -> None:
        await self.skip_to(self._now + timedelta(minutes=minutes))

    # --- головний цикл ---
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        TICK = 0.25  # реальні секунди між тіками
        last = asyncio.get_event_loop().time()
        try:
            while True:
                await asyncio.sleep(TICK)
                t = asyncio.get_event_loop().time()
                self._acc += (t - last) * self.speed
                last = t
                while self._acc >= 60:
                    self._acc -= 60
                    await self._advance_minute()
        except asyncio.CancelledError:
            raise

    async def _advance_minute(self) -> None:
        self._now += timedelta(minutes=1)
        for cb in list(self._subs):
            try:
                await cb(self._now, self.fast)
            except Exception:
                log.exception("minute callback failed")
