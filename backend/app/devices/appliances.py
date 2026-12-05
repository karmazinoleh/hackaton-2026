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
        "settings": {"watts": {"type": "number", "min": 1, "max": 100,
                                "label": "Потужність лампи, Вт"}},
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
        "settings": {"load_w": {"type": "number", "min": 1, "max": 3000,
                                 "label": "Навантаження розетки, Вт"}},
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
        "settings": {
            "watts": {"type": "number", "min": 300, "max": 2000,
                      "label": "Потужність, Вт"},
            "default_minutes": {"type": "number", "min": 1, "max": 30,
                                "label": "Стандартне заварювання, хв"},
        },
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
        "settings": {"watts": {"type": "number", "min": 100, "max": 2000,
                                "label": "Потужність прання, Вт"}},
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


@register
class Kettle(BaseDevice):
    """Чайник: нагрів води до 100°C з АВТО-вимкненням при кипінні.
    2000 Вт / 1.7 л: +17°C/хв -> від 20°C до кипіння ≈ 5 хв (як у житті)."""
    type = "kettle"
    display = "Чайник"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "temp_c": {"type": "number", "readonly": True, "label": "Вода"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {"turn_on": {"params": {}}, "turn_off": {"params": {}}},
        "telemetry": ["temp_c", "power_w"],
        "settings": {
            "volume_l": {"type": "number", "min": 0.2, "max": 2.0, "label": "Об'єм, л"},
            "watts": {"type": "number", "min": 500, "max": 3000, "label": "Потужність, Вт"},
        },
        "defaults": {"config": {"volume_l": 1.7, "watts": 2000}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "temp_c": 20.0, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        if st["power"] == "on":
            gain = self.config["watts"] * minutes * 60.0 / (4186.0 * self.config["volume_l"])
            st["temp_c"] = min(100.0, st["temp_c"] + gain)
            if st["temp_c"] >= 100.0:
                self._set(power="off")   # кипіння завершено — чесне авто-вимкнення
        else:
            k = 0.15 / 60 * minutes   # маленька маса — остигає швидко
            st["temp_c"] = ambient_c + (st["temp_c"] - ambient_c) * (1 - k)
        st["power_w"] = self.config["watts"] if st["power"] == "on" else 0
        self.dirty = True


@register
class TV(BaseDevice):
    """Телевізор: у вимкненому стані їсть standby-Вт («вампір») — видно у
    лічильнику та звіті забутих приладів."""
    type = "tv"
    display = "Телевізор"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "channel": {"type": "enum", "values": ["news", "sport", "movie", "music"],
                        "label": "Канал"},
            "volume": {"type": "number", "min": 0, "max": 100, "label": "Гучність"},
            "power_w": {"type": "number", "readonly": True, "label": "Споживає"},
        },
        "actions": {
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
            "set_channel": {"params": {"channel": {"type": "enum",
                                                    "values": ["news", "sport", "movie", "music"]}}},
            "set_volume": {"params": {"volume": {"type": "number", "min": 0, "max": 100}}},
        },
        "telemetry": ["power", "power_w"],
        "settings": {
            "watts_on": {"type": "number", "min": 20, "max": 500,
                         "label": "Споживання у роботі, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 20,
                          "label": "Standby («вампір»), Вт"},
        },
        "defaults": {"config": {"watts_on": 110, "standby_w": 5}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "channel": "news", "volume": 30,
                "power_w": 5}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        elif action == "set_channel":
            self._set(channel=params["channel"])
        elif action == "set_volume":
            self._set(volume=float(params["volume"]))
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        self._set(power_w=self.config["watts_on"] if st["power"] == "on"
                  else self.config["standby_w"])


@register
class RobotVacuum(BaseDevice):
    """Робот-пилосос: прибирання (хвилини), повернення на базу при розряді,
    заряджання на док-станції."""
    type = "robot_vacuum"
    display = "Робот-пилосос"

    manifest = {
        "state": {
            "state": {"type": "enum", "values": ["docked", "cleaning", "returning"],
                      "readonly": True, "label": "Статус"},
            "battery_pct": {"type": "number", "min": 0, "max": 100, "readonly": True,
                            "label": "Батарея"},
            "minutes_left": {"type": "number", "readonly": True, "label": "Лишилось"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "start_cleaning": {"params": {"minutes": {"type": "number", "min": 10,
                                                       "max": 120, "default": 45}}},
            "dock": {"params": {}},
        },
        "telemetry": ["state", "battery_pct", "power_w"],
        "settings": {
            "watts_clean": {"type": "number", "min": 20, "max": 200,
                            "label": "Потужність прибирання, Вт"},
            "drain_pct_per_min": {"type": "number", "min": 0.2, "max": 5,
                                  "label": "Розряд батареї, %/хв"},
            "charge_pct_per_min": {"type": "number", "min": 0.5, "max": 10,
                                   "label": "Заряд на базі, %/хв"},
        },
        "defaults": {"config": {"watts_clean": 55, "drain_pct_per_min": 1.0,
                                  "charge_pct_per_min": 2.0}},
    }

    def initial_state(self) -> dict:
        return {"state": "docked", "battery_pct": 100.0, "minutes_left": 0, "power_w": 2}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "start_cleaning":
            self._set(state="cleaning", minutes_left=float(params["minutes"]))
        elif action == "dock":
            if self.state["state"] == "cleaning":
                self._set(state="returning", minutes_left=2.0)
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        drain = self.config["drain_pct_per_min"]
        if st["state"] == "cleaning":
            st["minutes_left"] = max(0.0, st["minutes_left"] - minutes)
            st["battery_pct"] = max(0.0, st["battery_pct"] - drain * minutes)
            if st["minutes_left"] <= 0 or st["battery_pct"] <= 15:
                self._set(state="returning", minutes_left=2.0)
            self._set(power_w=self.config["watts_clean"])
        elif st["state"] == "returning":
            st["minutes_left"] = max(0.0, st["minutes_left"] - minutes)
            st["battery_pct"] = max(0.0, st["battery_pct"] - drain * 0.5 * minutes)
            if st["minutes_left"] <= 0:
                self._set(state="docked")
            self._set(power_w=self.config["watts_clean"] * 0.5)
        else:  # docked
            if st["battery_pct"] < 100:
                st["battery_pct"] = min(100.0, st["battery_pct"]
                                         + self.config["charge_pct_per_min"] * minutes)
                self._set(power_w=20)   # заряджання на базі
            else:
                self._set(power_w=2)    # база у черговому режимі
        self.dirty = True


@register
class Humidifier(BaseDevice):
    """Зволожувач: тратить воду з бака; порожній бак -> чесне авто-вимкнення."""
    type = "humidifier"
    display = "Зволожувач"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "target_humidity": {"type": "number", "min": 30, "max": 70,
                                "label": "Ціль"},
            "water_pct": {"type": "number", "min": 0, "max": 100, "readonly": True,
                          "label": "Вода"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
            "set_target": {"params": {"target_humidity": {"type": "number", "min": 30,
                                                            "max": 70}}},
            "refill": {"params": {}},
        },
        "telemetry": ["water_pct", "power_w"],
        "settings": {
            "watts": {"type": "number", "min": 10, "max": 200, "label": "Потужність, Вт"},
            "drain_pct_per_h": {"type": "number", "min": 1, "max": 30,
                                "label": "Витрата води, %/год"},
        },
        "defaults": {"config": {"watts": 30, "drain_pct_per_h": 6.0}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "target_humidity": 50, "water_pct": 100.0, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        elif action == "set_target":
            self._set(target_humidity=float(params["target_humidity"]))
        elif action == "refill":
            self._set(water_pct=100.0)
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        if st["power"] == "on":
            if st["water_pct"] <= 0:
                self._set(power="off")   # бак порожній
            else:
                st["water_pct"] = max(0.0, st["water_pct"]
                                       - self.config["drain_pct_per_h"] / 60 * minutes)
                if st["water_pct"] <= 0:
                    self._set(power="off", water_pct=0.0)
        self._set(power_w=self.config["watts"] if st["power"] == "on" else 0)


@register
class Dishwasher(BaseDevice):
    """Посудомийка: як пральна — програми, зворотний відлік, авто-вимкнення."""
    type = "dishwasher"
    display = "Посудомийка"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "running": {"type": "bool", "readonly": True, "label": "Працює"},
            "minutes_left": {"type": "number", "readonly": True, "label": "Лишилось"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {"start_wash": {"params": {"program_minutes": {"type": "enum",
                                                                  "values": [50, 90, 120],
                                                                  "default": 90}}},
                    "turn_off": {"params": {}}},
        "telemetry": ["running", "power_w"],
        "settings": {"watts": {"type": "number", "min": 100, "max": 2000,
                                "label": "Потужність миття, Вт"}},
        "defaults": {"config": {"watts": 800}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "running": False, "minutes_left": 0, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "start_wash":
            self._set(power="on", running=True,
                      minutes_left=float(params["program_minutes"]))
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
        self._set(power_w=self.config["watts"] if st["running"] else 0)
