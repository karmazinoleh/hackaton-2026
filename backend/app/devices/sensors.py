"""Сенсори та лічильники. Стан мутує симулятор/occupants (не користувач через actions)."""
import math
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class MotionSensor(BaseDevice):
    type = "motion_sensor"
    display = "Датчик руху"

    manifest = {
        "state": {"state": {"type": "enum", "values": ["motion", "clear"], "readonly": True},
                  "last_motion": {"type": "string", "readonly": True}},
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
    display = "Датчик присутності"

    manifest = {
        "state": {"presence": {"type": "enum", "values": ["home", "away"], "readonly": True}},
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
    display = "Датчик вікна"

    manifest = {
        "state": {"open": {"type": "bool", "readonly": True}},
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
    display = "Датчик температури"

    manifest = {
        "state": {"temp_c": {"type": "number", "readonly": True}},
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
    display = "Лічильник електроенергії"

    manifest = {
        "state": {"total_kwh": {"type": "number", "readonly": True},
                  "current_w": {"type": "number", "readonly": True}},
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
    display = "Лічильник води"

    manifest = {
        "state": {"total_liters": {"type": "number", "readonly": True}},
        "actions": {},
        "telemetry": ["total_liters"],
    }

    def initial_state(self) -> dict:
        return {"total_liters": 0.0}

    def add_liters(self, liters: float) -> None:
        self._set(total_liters=round(self.state["total_liters"] + liters, 2))


@register
class HumiditySensor(BaseDevice):
    """Датчик вологості: пливе до «оточуючої» вологості конфігу + легка добова
    хвиля (ніч вологіша). Детермінований — жодного random."""
    type = "humidity_sensor"
    display = "Датчик вологості"

    manifest = {
        "state": {"humidity_pct": {"type": "number", "readonly": True, "label": "Вологість"}},
        "actions": {},
        "telemetry": ["humidity_pct"],
    }

    def initial_state(self) -> dict:
        return {"humidity_pct": 45.0}

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        ambient_h = self.config.get("ambient_humidity", 45.0)
        # добова хвиля: максимум о 04:00 (+3%), мінімум о 16:00 (-3%)
        wave = 3.0 * -math.cos((now.hour + now.minute / 60 - 4) / 24 * 2 * math.pi)
        target = ambient_h + wave
        k = 0.15 / 60 * minutes
        h = self.state["humidity_pct"]
        self._set(humidity_pct=round(target + (h - target) * (1 - k), 1))


@register
class AirQualitySensor(BaseDevice):
    """CO₂-датчик: детермінована добова крива зайнятості — вечірній пік
    ~900 ppm о 21:00, ранковий мінімум ~500 ppm о 09:00."""
    type = "air_quality_sensor"
    display = "Якість повітря (CO₂)"

    manifest = {
        "state": {"co2_ppm": {"type": "number", "readonly": True, "label": "CO₂"}},
        "actions": {},
        "telemetry": ["co2_ppm"],
    }

    def initial_state(self) -> dict:
        return {"co2_ppm": 500.0}

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        h = now.hour + now.minute / 60
        # -cos дає максимум, коли (h-21)/24*2π = 0 -> пік о 21:00
        phase = -math.cos((h - 21) / 24 * 2 * math.pi)
        target = 500.0 + 400.0 * max(0.0, phase) ** 2
        k = 0.3 / 60 * minutes
        cur = self.state["co2_ppm"]
        self._set(co2_ppm=round(target + (cur - target) * (1 - k)))
