"""Доступ і безпека: розумний замок. sensitive=True -> окремий permission 'unlock'."""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class SmartLock(BaseDevice):
    type = "smart_lock"
    display = "Вхідні двері"
    sensitive = True

    manifest = {
        "state": {
            "lock": {"type": "enum", "values": ["locked", "unlocked"], "label": "Замок"},
            "door": {"type": "enum", "values": ["closed", "open"], "label": "Двері"},
        },
        "actions": {
            "lock": {"params": {}, "requires": "control"},
            "unlock": {"params": {}, "requires": "unlock"},  # гранулярний дозвіл!
        },
        "telemetry": ["lock", "door"],
    }

    def initial_state(self) -> dict:
        return {"lock": "locked", "door": "closed"}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "lock":
            self._set(lock="locked")
        elif action == "unlock":
            self._set(lock="unlocked", last_unlock=str(now))
        else:
            super().apply_action(action, params, now)
