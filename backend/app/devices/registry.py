"""Registry плагінів девайсів. import app.devices -> автореєстрація всіх класів.

N5 (#44): REGISTRY поповнюється і ДИНАМІЧНИМИ типами — класами, згенерованими
з JSON-маніфестів у таблиці device_types (load_imported на старті + після
кожного import). Споживачі (рушій, валідатор, чат, UI) читають їх так само,
бо в динамічного класа маніфест — той самий ClassVar.
"""
from typing import Type

from sqlalchemy.orm import Session

from ..models import Device, DeviceType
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


# ---------- динамічні (імпортовані) типи — N5 ----------

def make_dynamic_class(row: DeviceType) -> Type[BaseDevice]:
    """Згенерувати клас з маніфеста з БД: звичайний нащадок GenericDevice
    з ClassVar type/display/sensitive/manifest — усі споживачі працюють
    без змін. Вбудовані типи не перетираються."""
    from .generic import GenericDevice
    cls = type(row.type_id, (GenericDevice,), {
        "type": row.type_id,
        "display": row.display,
        "sensitive": row.sensitive,
        "manifest": row.manifest or {},
        "physics": row.physics,
        "icon": row.icon,
        "dynamic": True,
    })
    REGISTRY[row.type_id] = cls
    return cls


def load_imported(db: Session) -> int:
    """Зареєструвати всі імпортовані типи з БД (lifespan до старту рушія,
    щоб engine.load побачив їхні інстанси). Повертає кількість."""
    n = 0
    for row in db.query(DeviceType).all():
        if row.type_id in REGISTRY and not getattr(REGISTRY[row.type_id], "dynamic", False):
            continue          # вбудований тип завжди виграє — сід не перетираємо
        make_dynamic_class(row)
        n += 1
    return n


def remove_dynamic(type_id: str) -> bool:
    """Вивантажити імпортований тип (лише динамічні; вбудовані недоторканні)."""
    cls = REGISTRY.get(type_id)
    if cls is not None and getattr(cls, "dynamic", False):
        del REGISTRY[type_id]
        return True
    return False
