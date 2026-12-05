"""Сенсори та лічильники. Стан мутує симулятор/occupants (не користувач через actions)."""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class MotionSensor(BaseDevice):
    type = "motion_sensor"
    display = "Motion Sensor"

    manifest = {
        "state": {"state": {"type": "enum", "values": ["motion", "clear"], "readonly": True,
                            "label": "State"},
                  "last_motion": {"type": "string", "readonly": True, "label": "Last motion"}},
        "actions": {},
        "telemetry": ["state"],
    }

    def initial_state(self) -> dict:
        return {"state": "clear", "last_motion": ""}

    def mark_motion(self, now: datetime) -> None:
        if self.state["state"] != "motion":
            self._set(state="motion")
        self._set(last_motion=str(now), dirty=True)

    def mark_clear(self, now: datetime) -> None:
        if self.state["state"] != "clear":
            self._set(state="clear")


@register
class PresenceSensor(BaseDevice):
    type = "presence_sensor"
    display = "Presence Sensor"

    manifest = {
        "state": {"presence": {"type": "enum", "values": ["home", "away"], "readonly": True,
                               "label": "Presence"}},
        "actions": {},
        "telemetry": ["presence"],
    }

    def initial_state(self) -> dict:
        return {"presence": "home"}

    def set_presence(self, value: str, now: datetime) -> None:
        if self.state["presence"] != value:
            self._set(presence=value)


@register
class WindowSensor(BaseDevice):
    type = "window_sensor"
    display = "Window Sensor"

    manifest = {
        "state": {"open": {"type": "bool", "readonly": True, "label": "Open"}},
        "actions": {},
        "telemetry": ["open"],
    }

    def initial_state(self) -> dict:
        return {"open": False}

    def set_open(self, value: bool) -> None:
        if self.state["open"] != value:
            self._set(open=value)


@register
class TempSensor(BaseDevice):
    type = "temp_sensor"
    display = "Temperature Sensor"

    manifest = {
        "state": {"temp_c": {"type": "number", "readonly": True, "label": "Temperature"}},
        "actions": {},
        "telemetry": ["temp_c"],
    }

    def initial_state(self) -> dict:
        return {"temp_c": 21.0}

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        if abs(self.state["temp_c"] - ambient_c) > 0.01:
            self._set(temp_c=round(ambient_c, 2))


@register
class EnergyMeter(BaseDevice):
    type = "energy_meter"
    display = "Energy Meter"

    manifest = {
        "state": {"total_kwh": {"type": "number", "readonly": True, "label": "Total energy"},
                  "current_w": {"type": "number", "readonly": True, "label": "Current power"}},
        "actions": {},
        "telemetry": ["total_kwh", "current_w"],
    }

    def initial_state(self) -> dict:
        return {"total_kwh": 0.0, "current_w": 0}

    def add_kwh(self, kwh: float, current_w: float) -> None:
        self._set(total_kwh=round(self.state["total_kwh"] + kwh, 4), current_w=round(current_w))


@register
class WaterMeter(BaseDevice):
    type = "water_meter"
    display = "Water Meter"

    manifest = {
        "state": {"total_liters": {"type": "number", "readonly": True, "label": "Total water"}},
        "actions": {},
        "telemetry": ["total_liters"],
    }

    def initial_state(self) -> dict:
        return {"total_liters": 0.0}

    def add_liters(self, liters: float) -> None:
        self._set(total_liters=round(self.state["total_liters"] + liters, 2))
