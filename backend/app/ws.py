"""WebSocket hub: push у клієнти всього, що трапляється в домі."""
import asyncio
import json
from typing import Any

from fastapi import WebSocket


class WSHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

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
        """Публікація з синхронного контексту (EventBus) — безпечний fire-and-forget."""
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.broadcast(type_, data))
        except RuntimeError:
            pass
