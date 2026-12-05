"""Термічні девайси: бойлер та обігрівач — спільна термофізика."""
from datetime import datetime

from .base import BaseDevice
from .registry import register


class ThermalDevice(BaseDevice):
    """T' = T + heat_rate*dt  при нагріві (підступає до target асимптотично),
    T' = T - k*(T - ambient)*dt  охолодження (Newton)."""
    cool_k_per_h: float = 0.05  # 1/год

    def _thermal_tick(self, minutes: int, ambient_c: float) -> float:
        """Повертає спожиті Wh за крок і мутує температуру."""
        st = self.state
        heating = st["power"] == "on" and st["mode"] in ("eco", "boost") and st["temp_c"] < st["target_c"]
        watts = self.config["watts_" + st["mode"]] if heating else self.config.get("standby_w", 15) \
            if st["power"] == "on" else 0
        if heating:
            vol = self.config["volume_l"]
            # dT = P[Вт] * t[с] / (c[Дж/кг·K] * V[л])
            gain = watts * minutes * 60.0 / (4186.0 * vol)
            st["temp_c"] = min(st["target_c"], st["temp_c"] + gain)
        # охолодження завжди
        k = self.cool_k_per_h / 60 * minutes
        st["temp_c"] = ambient_c + (st["temp_c"] - ambient_c) * (1 - k)
        st["power_w"] = watts
        self.dirty = True
        return watts * minutes / 60.0

    def _draw_fluid(self, liters: float, ambient_c: float) -> None:
        """Забір гарячої води: об'єм заміщується холодною (зважене змішування)."""
        vol = self.config["volume_l"]
        st = self.state
        st["temp_c"] = (st["temp_c"] * max(vol - liters, 0) + ambient_c * liters) / vol
        self.dirty = True


@register
class Boiler(ThermalDevice):
    type = "boiler"
    display = "Boiler"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "mode": {"type": "enum", "values": ["eco", "boost", "off"], "label": "Mode"},
            "target_c": {"type": "number", "min": 30, "max": 85, "label": "Target temperature"},
            "temp_c": {"type": "number", "readonly": True, "label": "Temperature"},
            "power_w": {"type": "number", "readonly": True, "label": "Current power"},
            # E2: два незалежні дефолти (НЕ гріють бойлер при зміні).
            # R8: людський словник — «Keep warm» / «Ready to use», а не
            # standby/usage (internal-поля лишаються в API без змін)
            "standby_target_c": {"type": "number", "min": 30, "max": 85,
                                  "readonly": True, "label": "Keep warm"},
            "usage_target_c": {"type": "number", "min": 30, "max": 85,
                                "readonly": True, "label": "Ready to use"},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum", "values": ["eco", "boost", "off"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 30, "max": 85}}},
            # E2 Mode Builder: два незалежні дефолти (НЕ гріють бойлер при зміні).
            # ui_readonly: у картці девайса показуються як читабельні чипи —
            # це ДЕФОЛТИ для правил/ШІ, редагувати їх у картці не треба
            "set_standby_target": {"params": {"target_c": {"type": "number", "min": 30, "max": 85}},
                                    "ui_readonly": True},
            "set_usage_target": {"params": {"target_c": {"type": "number", "min": 30, "max": 85}},
                                  "ui_readonly": True},
            "turn_on": {"params": {}},
            "turn_off": {"params": {}},
        },
        "telemetry": ["temp_c", "power_w", "target_c", "standby_target_c",
                      "usage_target_c"],
        "settings": {
            "volume_l": {"type": "number", "min": 30, "max": 300, "label": "Об'єм, л"},
            "watts_eco": {"type": "number", "min": 300, "max": 3000,
                          "label": "Потужність eco, Вт"},
            "watts_boost": {"type": "number", "min": 300, "max": 3000,
                            "label": "Потужність boost, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
        },
        "defaults": {"config": {"volume_l": 80, "watts_eco": 800, "watts_boost": 2000,
                                 "standby_w": 15}},
    }

    def initial_state(self) -> dict:
        return {"power": "on", "mode": "eco", "target_c": 55, "temp_c": 32.0,
                "power_w": 0, "volume_l": self.config.get("volume_l", 80),
                "standby_target_c": 55, "usage_target_c": 65}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "set_mode":
            self._set(mode=params["mode"], power="on" if params["mode"] != "off" else "off")
        elif action == "set_target":
            self._set(target_c=float(params["target_c"]))
        elif action == "set_standby_target":
            # дефолт підтримання — НЕ гріє зараз: лише памʼятається для
            # стану спокою та правил «повернутись у норму»
            self._set(standby_target_c=float(params["target_c"]))
        elif action == "set_usage_target":
            # дефолт для нових правил ШІ (душ/посуд) — теж без негайного нагріву
            self._set(usage_target_c=float(params["target_c"]))
        elif action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._thermal_tick(minutes, ambient_c)

    def draw_hot_water(self, liters: float, ambient_c: float) -> None:
        self._draw_fluid(liters, ambient_c)


@register
class ClimateHeater(ThermalDevice):
    type = "heater"
    display = "Heater"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "mode": {"type": "enum", "values": ["eco", "boost", "off"], "label": "Mode"},
            "target_c": {"type": "number", "min": 16, "max": 28, "label": "Target temperature"},
            "temp_c": {"type": "number", "readonly": True, "label": "Temperature"},
            "power_w": {"type": "number", "readonly": True, "label": "Current power"},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum", "values": ["eco", "boost", "off"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 16, "max": 28}}},
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
        },
        "telemetry": ["temp_c", "power_w"],
        "settings": {
            "volume_l": {"type": "number", "min": 10, "max": 300, "label": "Об'єм, л"},
            "watts_eco": {"type": "number", "min": 100, "max": 2000,
                          "label": "Потужність eco, Вт"},
            "watts_boost": {"type": "number", "min": 100, "max": 2000,
                            "label": "Потужність boost, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
        },
        "defaults": {"config": {"volume_l": 120, "watts_eco": 750, "watts_boost": 1500,
                                 "standby_w": 5}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "mode": "off", "target_c": 22, "temp_c": 20.5, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        Boiler.apply_action(self, action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._thermal_tick(minutes, ambient_c)


@register
class Thermostat(ThermalDevice):
    """Кімнатний термостат з ГІСТЕРЕЗИСОМ (як у реальних): нагрів вмикається при
    temp <= target - delta, вимикається при досягненні target -> у телеметрії
    видно чесні цикли увімк/вимк замість безперервного підходу до цілі."""
    type = "thermostat"
    display = "Термостат кімнати"
    hyst_delta_c: float = 0.5

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "mode": {"type": "enum", "values": ["eco", "boost", "off"], "label": "Режим"},
            "target_c": {"type": "number", "min": 16, "max": 28, "label": "Ціль"},
            "temp_c": {"type": "number", "readonly": True, "label": "Температура"},
            "heating": {"type": "bool", "readonly": True, "label": "Нагрів"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum", "values": ["eco", "boost", "off"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 16, "max": 28}}},
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
        },
        "telemetry": ["temp_c", "heating", "power_w"],
        "settings": {
            "volume_l": {"type": "number", "min": 10, "max": 300, "label": "Об'єм, л"},
            "watts_eco": {"type": "number", "min": 100, "max": 2000,
                          "label": "Потужність eco, Вт"},
            "watts_boost": {"type": "number", "min": 100, "max": 2000,
                            "label": "Потужність boost, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
        },
        "defaults": {"config": {"volume_l": 90, "watts_eco": 600, "watts_boost": 1200,
                                  "standby_w": 2}},
    }

    def initial_state(self) -> dict:
        return {"power": "on", "mode": "eco", "target_c": 21, "temp_c": 20.0,
                "heating": False, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        Boiler.apply_action(self, action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        heating = bool(st.get("heating"))
        watts = 0
        if st["power"] == "on" and st["mode"] in ("eco", "boost"):
            target = float(st["target_c"])
            if not heating and st["temp_c"] <= target - self.hyst_delta_c:
                heating = True
            elif heating and st["temp_c"] >= target:
                heating = False
            if heating:
                watts = self.config["watts_" + st["mode"]]
                gain = watts * minutes * 60.0 / (4186.0 * self.config["volume_l"])
                st["temp_c"] = min(target, st["temp_c"] + gain)
            else:
                watts = self.config.get("standby_w", 2)
            if bool(st.get("heating")) != heating:
                self._set(heating=heating)
        elif heating:
            self._set(heating=False)
        # охолодження Ньютона — завжди
        k = self.cool_k_per_h / 60 * minutes
        st["temp_c"] = ambient_c + (st["temp_c"] - ambient_c) * (1 - k)
        st["power_w"] = watts
        self.dirty = True


@register
class AirConditioner(BaseDevice):
    """Кондиціонер — єдиний девайс, що ОХОЛОДЖУЄ нижче ambient (своя повітряна
    маса прагне до target). Компресор у паузі / FAN / standby — різні Вт."""
    type = "ac"
    display = "Кондиціонер"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "mode": {"type": "enum", "values": ["cool", "fan", "off"], "label": "Режим"},
            "target_c": {"type": "number", "min": 16, "max": 28, "label": "Ціль"},
            "temp_c": {"type": "number", "readonly": True, "label": "Температура"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum", "values": ["cool", "fan", "off"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 16, "max": 28}}},
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
        },
        "telemetry": ["temp_c", "power_w"],
        "settings": {
            "watts_cool": {"type": "number", "min": 100, "max": 3000,
                           "label": "Потужність охолодження, Вт"},
            "watts_fan": {"type": "number", "min": 10, "max": 300,
                          "label": "Потужність вентиляції, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
        },
        "defaults": {"config": {"watts_cool": 900, "watts_fan": 60, "standby_w": 3}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "mode": "off", "target_c": 22, "temp_c": 22.0, "power_w": 3}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "set_mode":
            self._set(mode=params["mode"],
                      power="on" if params["mode"] != "off" else "off")
        elif action == "set_target":
            self._set(target_c=float(params["target_c"]))
        elif action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state

        def drift(k_per_h: float) -> float:
            k = k_per_h / 60 * minutes
            return ambient_c + (st["temp_c"] - ambient_c) * (1 - k)

        if st["power"] == "off":
            watts = self.config.get("standby_w", 3)   # «вампір» у standby
            st["temp_c"] = drift(0.3)
        elif st["mode"] == "fan":
            watts = self.config.get("watts_fan", 60)
            st["temp_c"] = drift(0.3)
        elif st["mode"] == "cool":
            if st["temp_c"] > st["target_c"]:
                watts = self.config.get("watts_cool", 900)
                # експоненційне зближення до цілі (0.8/год)
                k = 0.8 / 60 * minutes
                st["temp_c"] = st["target_c"] + (st["temp_c"] - st["target_c"]) * (1 - k)
            else:
                watts = 40   # компресор у паузі
                st["temp_c"] = drift(0.1)
        else:
            watts = self.config.get("standby_w", 3)
        st["power_w"] = watts
        self.dirty = True


@register
class FloorHeating(ThermalDevice):
    """Тепла підлога: велика теплова інерція бетонної плити — мала потужність,
    великий «об'єм», повільне охолодження. Реагує годинами, не хвилинами."""
    type = "floor_heating"
    display = "Тепла підлога"
    cool_k_per_h: float = 0.03

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "mode": {"type": "enum", "values": ["eco", "boost", "off"], "label": "Режим"},
            "target_c": {"type": "number", "min": 18, "max": 28, "label": "Ціль"},
            "temp_c": {"type": "number", "readonly": True, "label": "Температура"},
            "power_w": {"type": "number", "readonly": True},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum", "values": ["eco", "boost", "off"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 18, "max": 28}}},
            "turn_on": {"params": {}}, "turn_off": {"params": {}},
        },
        "telemetry": ["temp_c", "power_w"],
        "settings": {
            "volume_l": {"type": "number", "min": 100, "max": 2000,
                         "label": "Теплова інерція (екв. об'єм), л"},
            "watts_eco": {"type": "number", "min": 100, "max": 1500,
                          "label": "Потужність eco, Вт"},
            "watts_boost": {"type": "number", "min": 100, "max": 1500,
                            "label": "Потужність boost, Вт"},
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
        },
        "defaults": {"config": {"volume_l": 800, "watts_eco": 400, "watts_boost": 700,
                                  "standby_w": 2}},
    }

    def initial_state(self) -> dict:
        return {"power": "off", "mode": "off", "target_c": 23, "temp_c": 20.0, "power_w": 0}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        Boiler.apply_action(self, action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        self._thermal_tick(minutes, ambient_c)
