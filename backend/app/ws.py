"""WebSocket hub: push у клієнти всього, що трапляється в домі."""
import asyncio
import json
from typing import Any

from fastapi import WebSocket


class WSHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Головний event loop сервера — викликати з lifespan (main.py).
        Потрібен для публікації з threadpool-потоків (sync-хендлери, jobs)."""
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, type_: str, data: dict[str, Any]) -> None:
        if not self._clients:
            return
        msg = json.dumps({"type": type_, "data": data}, default=str, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    def broadcast_sync(self, type_: str, data: dict[str, Any]) -> None:
        """Публікація з будь-якого контексту: з event loop -> create_task,
        з threadpool-потоку (sync-хендлери, jobs) -> run_coroutine_threadsafe
        у головний loop. Раніше події з потоків ТИХО губились."""
        try:
            loop = asyncio.get_running_loop()
            self._loop = loop   # кеш: хтось із async-контексту оновить посилання
            loop.create_task(self.broadcast(type_, data))
        except RuntimeError:
            if self._loop is not None and self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self.broadcast(type_, data),
                                                 self._loop)
            # сервер ще не стартував -> тихо ігноруємо (як було)
