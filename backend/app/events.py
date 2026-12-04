"""In-process шина подій + типи подій."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


@dataclass
class Event:
    ts: datetime
    kind: str                       # device_action | device_state | rule_fired | arbitration | savings | system
    device_id: str | None = None
    payload: dict = field(default_factory=dict)
    source: str = "system"          # user | rule | sim | optimizer | ai | system


Subscriber = Callable[[Event], None]


class EventBus:
    def __init__(self) -> None:
        self._subs: list[Subscriber] = []

    def subscribe(self, fn: Subscriber) -> None:
        self._subs.append(fn)

    def publish(self, event: Event) -> None:
        for fn in list(self._subs):
            try:
                fn(event)
            except Exception:
                pass  # шина ніколи не ламає ядра

    def device_action(self, ts: datetime, device_id: str, action: str,
                      params: dict, source: str, result: dict[str, Any] | None = None) -> Event:
        ev = Event(ts=ts, kind="device_action", device_id=device_id,
                   payload={"action": action, "params": params, "result": result or {}},
                   source=source)
        self.publish(ev)
        return ev
