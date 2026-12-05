"""Сенсори та лічильники. Стан мутує симулятор/occupants (не користувач через actions)."""
import math
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class MotionSensor(BaseDevice):
    """Датчик руху. Події ставить рушій/occupants (mark_motion), але девелопер
    може натиснути «рух» вручну (action trigger) і налаштувати, скільки
    тримати стан «motion» до авто-очищення (hold_min)."""
    type = "motion_sensor"
    display = "Motion Sensor"

    manifest = {
        "state": {"state": {"type": "enum", "values": ["motion", "clear"], "readonly": True,
                            "label": "State"},
                  "last_motion": {"type": "string", "readonly": True, "label": "Last motion"}},
        "actions": {"trigger": {"params": {}}},
        "telemetry": ["state"],
        "settings": {"hold_min": {"type": "number", "min": 1, "max": 30,
                                  "label": "Тримати «рух», хв"}},
        "defaults": {"config": {"hold_min": 5}},
    }

    def initial_state(self) -> dict:
        return {"state": "clear", "last_motion": ""}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "trigger":
            self.mark_motion(now)
        else:
            super().apply_action(action, params, now)

    def mark_motion(self, now: datetime) -> None:
        if self.state["state"] != "motion":
            self._set(state="motion")
        self._set(last_motion=str(now), dirty=True)

    def mark_clear(self, now: datetime) -> None:
        if self.state["state"] != "clear":
            self._set(state="clear")

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        # авто-очищення через hold_min (config; 0/нема стану — не чіпаємо)
        st = self.state
        if st["state"] == "motion" and st.get("last_motion"):
            try:
                last = datetime.fromisoformat(st["last_motion"])
            except ValueError:
                return
            if (now - last).total_seconds() / 60.0 >= self.config.get("hold_min", 5):
                self._set(state="clear")


@register
class PresenceSensor(BaseDevice):
    """Датчик присутності (гео-фенс). Основний стан ставить симулятор, але
    мешканець/девелопер може вручну позначити себе вдома/не вдома —
    наприклад, для тесту dynamic-правил без сценаріїв."""
    type = "presence_sensor"
    display = "Presence Sensor"

    manifest = {
        "state": {"presence": {"type": "enum", "values": ["home", "away"], "readonly": True,
                               "label": "Presence"}},
        "actions": {"mark_home": {"params": {}}, "mark_away": {"params": {}}},
        "telemetry": ["presence"],
    }

    def initial_state(self) -> dict:
        return {"presence": "home"}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "mark_home":
            self.set_presence("home", now)
        elif action == "mark_away":
            self.set_presence("away", now)
        else:
            super().apply_action(action, params, now)

    def set_presence(self, value: str, now: datetime) -> None:
        if self.state["presence"] != value:
            self._set(presence=value)


@register
class WindowSensor(BaseDevice):
    """РОЗУМНЕ ВІКНО (A7): не лише датчик — привід з відкриттям/закриттям,
    керованим з API/чату/правил, + авто-закриття через auto_close_min
    (0 = вимкнено). Симулятор як і раніше може ставити стан через set_open."""
    type = "window_sensor"
    display = "Розумне вікно"

    manifest = {
        "state": {"open": {"type": "bool", "label": "Open"},
                  "last_change": {"type": "string", "readonly": True}},
        "actions": {"open": {"params": {}}, "close": {"params": {}}},
        "telemetry": ["open"],
        "settings": {"auto_close_min": {"type": "number", "min": 0, "max": 240,
                                        "label": "Авто-закриття через, хв (0=вимк)"}},
        "defaults": {"config": {"auto_close_min": 0}},
    }

    def initial_state(self) -> dict:
        return {"open": False, "last_change": ""}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "open":
            self.set_open(True, now)
        elif action == "close":
            self.set_open(False, now)
        else:
            super().apply_action(action, params, now)

    def set_open(self, value: bool, now: datetime | None = None) -> None:
        if self.state["open"] != value or not self.state.get("last_change"):
            self._set(open=value, last_change=str(now) if now else "")

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        n = self.config.get("auto_close_min", 0)
        if not st["open"] or not n or not st.get("last_change"):
            return
        try:
            last = datetime.fromisoformat(st["last_change"])
        except ValueError:
            return
        if (now - last).total_seconds() / 60.0 >= n:
            # безпека/економія: вікно саме зачиняється (фізика тиха, як і раніше)
            self._set(open=False, last_change=str(now))


@register
class TempSensor(BaseDevice):
    """Датчик температури. Калібрування offset_c (налаштовується девелопером
    для демо/тестів) поверх ambient."""
    type = "temp_sensor"
    display = "Temperature Sensor"

    manifest = {
        "state": {"temp_c": {"type": "number", "readonly": True, "label": "Temperature"}},
        "actions": {},
        "telemetry": ["temp_c"],
        "settings": {"offset_c": {"type": "number", "min": -5, "max": 5,
                                  "label": "Калібрування, °C"}},
        "defaults": {"config": {"offset_c": 0.0}},
    }

    def initial_state(self) -> dict:
        return {"temp_c": 21.0}

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        target = ambient_c + self.config.get("offset_c", 0.0)
        if abs(self.state["temp_c"] - target) > 0.01:
            self._set(temp_c=round(target, 2))


@register
class EnergyMeter(BaseDevice):
    type = "energy_meter"
    display = "Energy Meter"

    manifest = {
        "state": {"total_kwh": {"type": "number", "readonly": True, "label": "Total energy"},
                  "current_w": {"type": "number", "readonly": True, "label": "Current power"}},
        "actions": {"reset": {"params": {}}},
        "telemetry": ["total_kwh", "current_w"],
        "settings": {"factor_pct": {"type": "number", "min": -10, "max": 10,
                                     "label": "Калібрування показань, %"}},
        "defaults": {"config": {"factor_pct": 0.0}},
    }

    def initial_state(self) -> dict:
        return {"total_kwh": 0.0, "current_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "reset":   # девелоперська утиліта: обнулити показник
            self._set(total_kwh=0.0, current_w=0)
        else:
            super().apply_action(action, params, now)

    def add_kwh(self, kwh: float, current_w: float) -> None:
        k = 1.0 + self.config.get("factor_pct", 0.0) / 100.0
        self._set(total_kwh=round(self.state["total_kwh"] + kwh * k, 4),
                  current_w=round(current_w))


@register
class WaterMeter(BaseDevice):
    type = "water_meter"
    display = "Water Meter"

    manifest = {
        "state": {"total_liters": {"type": "number", "readonly": True, "label": "Total water"}},
        "actions": {"reset": {"params": {}}},
        "telemetry": ["total_liters"],
        "settings": {"factor_pct": {"type": "number", "min": -10, "max": 10,
                                    "label": "Калібрування показань, %"}},
        "defaults": {"config": {"factor_pct": 0.0}},
    }

    def initial_state(self) -> dict:
        return {"total_liters": 0.0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "reset":
            self._set(total_liters=0.0)
        else:
            super().apply_action(action, params, now)

    def add_liters(self, liters: float) -> None:
        k = 1.0 + self.config.get("factor_pct", 0.0) / 100.0
        self._set(total_liters=round(self.state["total_liters"] + liters * k, 2))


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
        "settings": {"ambient_humidity": {"type": "number", "min": 20, "max": 80,
                                           "label": "Базова вологість, %"}},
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
    ~900 ppm о 21:00, ранковий мінімум ~500 ppm о 09:00. Базова лінія і
    амплітуда налаштовуються (демо/калібрування)."""
    type = "air_quality_sensor"
    display = "Якість повітря (CO₂)"

    manifest = {
        "state": {"co2_ppm": {"type": "number", "readonly": True, "label": "CO₂"}},
        "actions": {},
        "telemetry": ["co2_ppm"],
        "settings": {
            "baseline_ppm": {"type": "number", "min": 300, "max": 800,
                             "label": "Базова лінія, ppm"},
            "amplitude_ppm": {"type": "number", "min": 0, "max": 800,
                              "label": "Амплітуда піку, ppm"},
        },
        "defaults": {"config": {"baseline_ppm": 500.0, "amplitude_ppm": 400.0}},
    }

    def initial_state(self) -> dict:
        return {"co2_ppm": 500.0}

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        h = now.hour + now.minute / 60
        base = self.config.get("baseline_ppm", 500.0)
        amp = self.config.get("amplitude_ppm", 400.0)
        # максимум, коли (h-9)/24*2π = π -> ПІК о 21:00 (вечір удома).
        # FIX: стара формула -cos((h-21)...) давала мінімум о 21:00 —
        # крива була перевернута відносно задокументованої поведінки.
        phase = -math.cos((h - 9) / 24 * 2 * math.pi)
        target = base + amp * max(0.0, phase) ** 2
        k = 0.3 / 60 * minutes
        cur = self.state["co2_ppm"]
        self._set(co2_ppm=round(target + (cur - target) * (1 - k)))
