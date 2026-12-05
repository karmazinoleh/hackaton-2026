"""Доступ і безпека: розумний замок. sensitive=True -> окремий permission 'unlock'."""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class SmartLock(BaseDevice):
    """Вхідні двері. sensitive=True -> unlock потребує окремого permission.
    auto_relock_min > 0: через N хвилин після unlock двері самі замикаються
    (безпека; фізика тиха — EventLog лише для дискретних дій)."""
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
        "settings": {"auto_relock_min": {"type": "number", "min": 0, "max": 60,
                                         "label": "Авто-замикання через, хв (0=вимк)"}},
        "defaults": {"config": {"auto_relock_min": 0}},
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

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        n = self.config.get("auto_relock_min", 0)
        if not n or st["lock"] != "unlocked" or not st.get("last_unlock"):
            return
        try:
            last = datetime.fromisoformat(st["last_unlock"])
        except ValueError:
            return
        if (now - last).total_seconds() / 60.0 >= n:
            self._set(lock="locked")   # двері самі зачинились


@register
class Curtain(BaseDevice):
    """Штори: позиція 0-100% пливне до цілі зі сталою швидкістю — рух видно
    у WS-телеметрії по хвилинах, мотор їсть енергію лише під час руху."""
    type = "curtain"
    display = "Штори"

    manifest = {
        "state": {
            "position": {"type": "number", "min": 0, "max": 100, "readonly": True,
                         "label": "Позиція"},
            "target_position": {"type": "number", "min": 0, "max": 100, "label": "Ціль"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "open": {"params": {}},
            "close": {"params": {}},
            "set_position": {"params": {"position": {"type": "number", "min": 0, "max": 100}}},
        },
        "telemetry": ["position"],
        "settings": {
            "speed_pct_per_min": {"type": "number", "min": 1, "max": 60,
                                  "label": "Швидкість руху, %/хв"},
            "motor_w": {"type": "number", "min": 1, "max": 100,
                        "label": "Потужність мотора, Вт"},
        },
        "defaults": {"config": {"speed_pct_per_min": 12, "motor_w": 15}},
    }

    def initial_state(self) -> dict:
        return {"position": 0.0, "target_position": 0.0, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "open":
            self._set(target_position=100.0)
        elif action == "close":
            self._set(target_position=0.0)
        elif action == "set_position":
            self._set(target_position=float(params["position"]))
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        delta = st["target_position"] - st["position"]
        if abs(delta) < 0.01:
            self._set(power_w=0)
            return
        step = min(abs(delta), self.config["speed_pct_per_min"] * minutes) \
            * (1 if delta > 0 else -1)
        self._set(position=round(st["position"] + step, 1),
                  power_w=self.config["motor_w"])


@register
class GarageDoor(BaseDevice):
    """Гаражні двері: sensitive=True, обидві дії вимагають гранулярне право
    'unlock' — гість/учасник без права отримає 403 і в API, і в чаті.
    auto_close_min > 0: через N хвилин відчинені двері самі закриваються."""
    type = "garage_door"
    display = "Гаражні двері"
    sensitive = True

    manifest = {
        "state": {"door": {"type": "enum", "values": ["closed", "open"], "label": "Двері"},
                  "last_change": {"type": "string", "readonly": True}},
        "actions": {
            "open_door": {"params": {}, "requires": "unlock"},
            "close_door": {"params": {}, "requires": "unlock"},
        },
        "telemetry": ["door"],
        "settings": {"auto_close_min": {"type": "number", "min": 0, "max": 240,
                                        "label": "Авто-закриття через, хв (0=вимк)"}},
        "defaults": {"config": {"auto_close_min": 0}},
    }

    def initial_state(self) -> dict:
        return {"door": "closed", "last_change": ""}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "open_door":
            self._set(door="open", last_change=str(now))
        elif action == "close_door":
            self._set(door="closed", last_change=str(now))
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        n = self.config.get("auto_close_min", 0)
        if not n or st["door"] != "open" or not st.get("last_change"):
            return
        try:
            last = datetime.fromisoformat(st["last_change"])
        except ValueError:
            return
        if (now - last).total_seconds() / 60.0 >= n:
            self._set(door="closed", last_change=str(now))
