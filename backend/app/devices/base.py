"""BaseDevice + декларативні capabilities.

Маніфест (class-level) — єдине джерело правди про девайс для ТРЬОХ споживачів:
  1) rules/validator.py — чи існують дія/параметри;
  2) фронтенд — які кнопки малювати на картці;
  3) ai/chat.py + ai/tools.py — що показувати LLM цьому користувачеві.

Новий тип девайса = один клас у devices/ з @register (див. скіл create-device).
"""
from datetime import datetime
from typing import ClassVar


class BaseDevice:
    type: ClassVar[str] = ""
    display: ClassVar[str] = ""
    sensitive: ClassVar[bool] = False   # двері/замки: потребують окремого permission
    manifest: ClassVar[dict] = {}       # {"state": {...}, "actions": {...}, "telemetry": [...]}

    def __init__(self, device_id: str, name: str, room_id: int,
                 config: dict, state: dict | None):
        self.device_id = device_id
        self.name = name
        self.room_id = room_id
        self.config: dict = config or {}
        self.state: dict = state if state else self.initial_state()
        self.dirty = False

    # --- життєвий цикл ---
    def initial_state(self) -> dict:
        raise NotImplementedError

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        raise NotImplementedError(f"unknown action: {action}")

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        """Фізика на кроці віртуального часу. Мутує self.state, ставить self.dirty."""

    # --- helpers для нащадків ---
    @classmethod
    def capability(cls) -> dict:
        return {"type": cls.type, "display": cls.display,
                "sensitive": cls.sensitive, **cls.manifest}

    def _set(self, **kv) -> None:
        self.state.update(kv)
        self.dirty = True
