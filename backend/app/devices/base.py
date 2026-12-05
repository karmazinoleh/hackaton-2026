"""BaseDevice + декларативні capabilities.

Маніфест (class-level) — єдине джерело правди про девайс для ТРЬОХ споживачів:
  1) rules/validator.py — чи існують дія/параметри;
  2) фронтенд — які кнопки малювати на картці;
  3) ai/chat.py + ai/tools.py — що показувати LLM цьому користувачеві.

Новий тип девайса = один клас у devices/ з @register (див. скіл create-device).
"""
from datetime import datetime
from typing import ClassVar


def validate_config_updates(manifest: dict, updates: dict) -> tuple[dict, list[str]]:
    """Валідація змін config за секцією 'settings' маніфесту (єдине джерело
    правди, як і для actions). Повертає (чисті оновлення, errors[]).
    Викликати перед записом у Device.config."""
    schema = manifest.get("settings") or {}
    clean: dict = {}
    errors: list[str] = []
    for key, value in updates.items():
        sch = schema.get(key)
        if sch is None:
            errors.append(f"{key}: невідоме налаштування для цього типу девайса")
            continue
        t = sch.get("type", "number")
        try:
            if t == "number":
                v = float(value)
                if "min" in sch and v < sch["min"]:
                    errors.append(f"{key}: мінімум {sch['min']}")
                elif "max" in sch and v > sch["max"]:
                    errors.append(f"{key}: максимум {sch['max']}")
                else:
                    clean[key] = v
            elif t == "enum":
                s = str(value)
                if s not in sch.get("values", []):
                    errors.append(f"{key}: дозволено {sch.get('values')}")
                else:
                    clean[key] = s
            elif t == "bool":
                if not isinstance(value, bool):
                    errors.append(f"{key}: очікується true/false")
                else:
                    clean[key] = value
            else:
                errors.append(f"{key}: непідтримуваний тип '{t}'")
        except (TypeError, ValueError):
            errors.append(f"{key}: очікується число")
    return clean, errors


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
