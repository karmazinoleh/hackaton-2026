"""WebSocket hub: push у клієнти всього, що трапляється в домі."""
import asyncio
import json
from typing import Any

from fastapi import WebSocket


class WSHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        self._loop = asyncio.get_running_loop()  # для broadcast_sync з тредпулу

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
        """Публікація з ЛЮБОГО контексту: event-loop потік або тредпул синхронних
        роутів (FastAPI). Досі get_running_loop() у тредпулу кидав RuntimeError
        і події ТИХО губились (напр. device_state з /devices/{id}/action,
        mood_changed з /moods/{id}/activate) — тепер луп захоплюється в
        connect() і планується потокобезпечно."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(lambda: loop.create_task(self.broadcast(type_, data)))
        except RuntimeError:
            pass  # луп уже закривається (shutdown) — клієнтів більше нема
