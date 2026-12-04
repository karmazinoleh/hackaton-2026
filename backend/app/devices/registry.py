"""Registry плагінів девайсів. import app.devices -> автореєстрація всіх класів."""
from typing import Type

from ..models import Device
from .base import BaseDevice

REGISTRY: dict[str, Type[BaseDevice]] = {}


def register(cls: Type[BaseDevice]) -> Type[BaseDevice]:
    REGISTRY[cls.type] = cls
    return cls


def build(row: Device) -> BaseDevice:
    cls = REGISTRY.get(row.type)
    if cls is None:
        raise KeyError(f"device type not registered: {row.type}")
    return cls(row.id, row.name, row.room_id, row.config, row.state)


def manifests() -> dict:
    """Маніфести всіх зареєстрованих типів (для UI / валідатора / LLM-інструментів)."""
    return {t: {"type": t, "display": c.display, "sensitive": c.sensitive, **c.manifest}
            for t, c in REGISTRY.items()}
