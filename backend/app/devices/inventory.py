"""Інвентар девайсів (N5, #44): підключення/переміщення/відключення інстансів.

Спільне ядро для REST (api/devices.py, api/device_types.py) і чат-тула
move_device — фізичне переміщення девайса між кімнатами відбивається
в застосунку одразу (issue-коментарій #44).

RBAC викликає САМ (у кожного входу своя політика, ядро не лізе в права):
  create  → control на цільову кімнату;
  move    → control на девайс І на цільову кімнату;
  remove  → owner або control на девайс (правило, що посилається, блокує).
"""
import re
import time

from sqlalchemy.orm import Session

from ..models import Device, EventLog, Room
from . import REGISTRY, build


class InventoryError(Exception):
    """Помилка людською мовою (API переводить у 4xx, чат — у error-рядок)."""

    def __init__(self, status: int, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.errors = errors or []


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:32] or "device"
    return f"{s}_{int(time.time() * 1000) % 100000}"


def create_device(db: Session, type_id: str, name: str, room_id: int,
                  now, source: str = "user", device_id: str | None = None) -> Device:
    """Підключити девайс відомого типу (вбудованого або імпортованого):
    тип → назва → кімната → готово. Живе додається рушією caller'ом."""
    cls = REGISTRY.get(type_id)
    if cls is None:
        raise InventoryError(404, f"unknown device type '{type_id}' — see GET /api/device-types")
    if not (name or "").strip():
        raise InventoryError(422, "VALIDATION_FAILED",
                             ["name: required (human-readable device name)"])
    name = name.strip()
    if len(name) > 64:
        raise InventoryError(422, "VALIDATION_FAILED", ["name: max 64 characters"])
    room = db.get(Room, room_id)
    if room is None:
        raise InventoryError(404, f"room {room_id} does not exist")
    dev_id = device_id or _slug(name)
    if db.query(Device).get(dev_id):
        raise InventoryError(409, f"device id '{dev_id}' already exists")
    defaults = (cls.manifest.get("defaults", {}) or {}).get("config", {})
    row = Device(id=dev_id, room_id=room_id, type=type_id, name=name,
                config=dict(defaults), state={})
    db.add(row)
    db.add(EventLog(ts=now, device_id=dev_id, kind="create",
                    payload={"type": type_id, "name": name, "room_id": room_id},
                    source=source))
    db.commit()
    return row


def move_device(db: Session, device_id: str, to_room: int | Room,
                now, source: str = "user") -> tuple[Device, int]:
    """Зафіксувати фізичне переміщення: девайс «переїжджає» в іншу кімнату
    в застосунку (EventLog kind=move + WS device_moved у caller'а)."""
    row = db.query(Device).get(device_id)
    if row is None:
        raise InventoryError(404, f"device '{device_id}' does not exist")
    room = to_room if isinstance(to_room, Room) else db.get(Room, to_room)
    if room is None:
        raise InventoryError(404, f"room {to_room} does not exist")
    if room.id == row.room_id:
        raise InventoryError(400, f"'{row.name}' is already in {room.name}")
    old_room = row.room_id
    row.room_id = room.id
    db.add(EventLog(ts=now, device_id=device_id, kind="move",
                    payload={"from_room": old_room, "to_room": room.id,
                             "to_room_name": room.name},
                    source=source))
    db.commit()
    return row, old_room


def remove_device(db: Session, device_id: str, now,
                  source: str = "user") -> Device:
    """Відключити девайс від дому. Блокується (409), якщо на нього посилаються
    АКТИВНІ правила — щоб рушій не дивився у порожнечу."""
    from ..models import Rule
    row = db.query(Device).get(device_id)
    if row is None:
        raise InventoryError(404, f"device '{device_id}' does not exist")
    refs = []
    for r in db.query(Rule).filter(Rule.is_active.is_(True)).all():
        nodes = list(r.actions or []) + list(r.conditions or [])
        trig = r.trigger or {}
        if trig.get("device") == device_id:
            refs.append(r.id)
            continue
        if any((n or {}).get("device") == device_id for n in nodes):
            refs.append(r.id)
    if refs:
        raise InventoryError(409, f"'{row.name}' is used by active rules: "
                                  f"{', '.join(refs)} — deactivate or delete them first")
    db.delete(row)
    db.add(EventLog(ts=now, device_id=device_id, kind="remove",
                    payload={"name": row.name, "type": row.type,
                             "room_id": row.room_id},
                    source=source))
    db.commit()
    return row


def engine_attach(engine, row: Device) -> None:
    """Додати живий інстанс у рушій (після create)."""
    engine.devices[row.id] = build(row)


def engine_detach(engine, device_id: str) -> None:
    engine.devices.pop(device_id, None)
