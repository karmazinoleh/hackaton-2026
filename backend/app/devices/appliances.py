"""Дискретні побутові прилади: світло, розетка, кавоварка, пральна машина."""
from datetime import datetime, timedelta

from .base import BaseDevice
from .registry import register


COLORS = ["warm_gold", "candle", "white", "red", "green", "blue",
          "purple", "pink", "orange", "teal"]


@register
class Light(BaseDevice):
    type = "light"
    display = "Light"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "brightness": {"type": "number", "min": 0, "max": 100, "label": "Brightness"},
            "color": {"type": "enum", "values": COLORS, "label": "Color"},
            "power_w": {"type": "number", "readonly": True, "label": "Power draw"},
        },
        "actions": {
            "turn_on": {"params": {}},
            "turn_off": {"params": {}},
            "set_brightness": {"params": {"brightness": {"type": "number", "min": 1, "max": 100}}},
            "set_color": {"params": {"color": {"type": "enum", "values": COLORS}}},
        },
        "telemetry": ["power", "brightness", "color", "power_w"],
        "defaults": {"config": {"watts": 12}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "brightness": 80, "color": "warm_gold", "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        elif action == "set_brightness":
            self._set(brightness=float(params["brightness"]))
        elif action == "set_color":
            self._set(color=params["color"])
        else:
            super().apply_action(action, params, now)
        self._update_w()

    def _update_w(self) -> None:
        w = self.config.get("watts", 12) * (self.state["brightness"] / 100) \
            if self.state["power"] == "on" else 0
        self._set(power_w=w)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._update_w()


@register
class SmartPlug(BaseDevice):
    type = "smart_plug"
    display = "Smart Plug"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "power_w": {"type": "number", "readonly": True, "label": "Load"},
        },
        "actions": {"turn_on": {"params": {}}, "turn_off": {"params": {}}},
        "telemetry": ["power", "power_w"],
        "defaults": {"config": {"load_w": 40}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._set(power_w=self.config.get("load_w", 40) if self.state["power"] == "on" else 0)


DRINKS = ["espresso", "cappuccino", "latte", "cacao", "tea"]


@register
class CoffeeMachine(BaseDevice):
    type = "coffee"
    display = "Coffee Maker"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "brewing": {"type": "bool", "readonly": True, "label": "Brewing"},
            "drink": {"type": "string", "readonly": True, "label": "Drink"},
            "minutes_left": {"type": "number", "readonly": True, "label": "Minutes left"},
        },
        "actions": {"brew": {"params": {
                        "drink": {"type": "enum", "values": DRINKS, "default": "espresso"},
                        "minutes": {"type": "number", "min": 1, "max": 30, "default": 8}}},
                    "turn_off": {"params": {}}},
        "telemetry": ["brewing", "drink", "power_w"],
        "defaults": {"config": {"watts": 900, "default_minutes": 8}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "brewing": False, "drink": None, "minutes_left": 0,
                "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "brew":
            m = float(params.get("minutes", self.config.get("default_minutes", 8)))
            self._set(power="on", brewing=True, minutes_left=m,
                      drink=params.get("drink", "espresso"), brew_started=str(now))
        elif action == "turn_off":
            self._set(power="off", brewing=False, minutes_left=0)
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        if st["brewing"]:
            st["minutes_left"] = max(0.0, st["minutes_left"] - minutes)
            if st["minutes_left"] <= 0:
                self._set(brewing=False, power="off")
        self._set(power_w=self.config.get("watts", 900) if st["brewing"] else 0)


@register
class WashingMachine(BaseDevice):
    type = "washer"
    display = "Washing Machine"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "running": {"type": "bool", "readonly": True, "label": "Running"},
            "minutes_left": {"type": "number", "readonly": True, "label": "Minutes left"},
        },
        "actions": {"start_wash": {"params": {"program_minutes": {"type": "enum",
                                                                  "values": [60, 90, 120],
                                                                  "default": 90}}},
                    "turn_off": {"params": {}}},
        "telemetry": ["running", "power_w"],
        "defaults": {"config": {"watts": 500}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "running": False, "minutes_left": 0, "power_w": 0,
                "last_wash_date": None}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "start_wash":
            # гвард-дедуп (E5): оптимізатор і сценарій жильців не мусять
            # запускати друге прання того ж дня
            self._set(power="on", running=True, minutes_left=float(params["program_minutes"]),
                      last_wash_date=now.date().isoformat())
        elif action == "turn_off":
            self._set(power="off", running=False, minutes_left=0)
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        if st["running"]:
            st["minutes_left"] = max(0.0, st["minutes_left"] - minutes)
            if st["minutes_left"] <= 0:
                self._set(running=False, power="off")
        self._set(power_w=self.config.get("watts", 500) if st["running"] else 0)
