"""Кухонна техніка: розумний холодильник (A6).

Фізика: компресор з гістерезисом тримає цільову t°C (звичайний 4°C);
відчинені двері -> швидкий приплив тепла + додаткове навантаження;
mode=eco -> ціль зсувається вгору (менше циклів), vacation -> 14°C (мінімум).
Терміни придатності продуктів — у БД (app/fridge.py), девайс лише фізика.
"""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class SmartFridge(BaseDevice):
    type = "smart_fridge"
    display = "Розумний холодильник"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Живлення"},
            "mode": {"type": "enum", "values": ["normal", "eco", "vacation"],
                     "label": "Режим"},
            "target_c": {"type": "number", "min": 1, "max": 10, "label": "Цільова t°C"},
            "temp_c": {"type": "number", "readonly": True, "label": "Температура"},
            "door": {"type": "enum", "values": ["closed", "open"], "label": "Двері"},
            "door_minutes": {"type": "number", "readonly": True,
                             "label": "Двері відчинені, хв"},
            "power_w": {"type": "number", "readonly": True, "label": "Потужність зараз"},
        },
        "actions": {
            "turn_on": {"params": {}},
            "turn_off": {"params": {}},
            "set_mode": {"params": {"mode": {"type": "enum",
                                             "values": ["normal", "eco", "vacation"]}}},
            "set_target": {"params": {"target_c": {"type": "number", "min": 1, "max": 10}}},
            "door_open": {"params": {}},
            "door_close": {"params": {}},
        },
        "telemetry": ["temp_c", "door", "door_minutes", "power_w"],
        # налаштування, які користувач може міняти (PATCH /devices/{id}/config):
        # фізика + фічі AI-кухаря (дієта, авто-пропозиції) в одному місці
        "settings": {
            "watts_cool": {"type": "number", "min": 50, "max": 400,
                           "label": "Потужність компресора, Вт"},
            "eco_offset_c": {"type": "number", "min": 0, "max": 4,
                             "label": "Eco: зсув цільової t°C"},
            "vacation_target_c": {"type": "number", "min": 8, "max": 16,
                                  "label": "Vacation: цільова t°C"},
            "door_alarm_min": {"type": "number", "min": 1, "max": 30,
                              "label": "Тривога дверей, хв"},
            "diet": {"type": "enum", "values": ["none", "vegetarian", "vegan"],
                     "label": "Харчування"},
            "auto_suggest": {"type": "bool", "label": "Авто-пропозиції страв"},
            "proposals_per_slot": {"type": "number", "min": 1, "max": 5,
                                   "label": "Страв на один слот доби"},
            # dev-level тюнінг фізики: усі ключі defaults.config відкриті
            "standby_w": {"type": "number", "min": 0, "max": 50,
                          "label": "Чергове споживання, Вт"},
            "k_cool_per_h": {"type": "number", "min": 0.5, "max": 10,
                             "label": "Швидкість охолодження, 1/год"},
            "k_gain_closed_per_h": {"type": "number", "min": 0.1, "max": 2,
                                    "label": "Теплообмін (зачинені), 1/год"},
            "k_gain_open_per_h": {"type": "number", "min": 1, "max": 20,
                                  "label": "Теплообмін (відчинені), 1/год"},
            "door_extra_w": {"type": "number", "min": 0, "max": 300,
                             "label": "Надрив компресора при дверях, Вт"},
        },
        "defaults": {"config": {
            "watts_cool": 150.0, "eco_offset_c": 2.0, "vacation_target_c": 14.0,
            "door_alarm_min": 10.0, "k_cool_per_h": 4.0,
            "k_gain_closed_per_h": 0.35, "k_gain_open_per_h": 8.0,
            "door_extra_w": 120.0, "standby_w": 8.0,
            "diet": "none", "auto_suggest": True, "proposals_per_slot": 3,
        }},
    }

    def initial_state(self) -> dict:
        return {"power": "on", "mode": "normal", "target_c": 4.0, "temp_c": 4.0,
                "door": "closed", "door_minutes": 0.0, "power_w": 8}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
        elif action == "turn_off":
            self._set(power="off")
        elif action == "set_mode":
            self._set(mode=params["mode"])
        elif action == "set_target":
            self._set(target_c=float(params["target_c"]))
        elif action == "door_open":
            self._set(door="open")
        elif action == "door_close":
            self._set(door="closed", door_minutes=0.0)
        else:
            super().apply_action(action, params, now)

    # ефективна цільова температура з урахуванням режиму
    def _eff_target(self) -> float:
        st, cfg = self.state, self.config
        if st["mode"] == "eco":
            return st["target_c"] + cfg.get("eco_offset_c", 2.0)
        if st["mode"] == "vacation":
            return cfg.get("vacation_target_c", 14.0)
        return st["target_c"]

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st, cfg = self.state, self.config
        # рахуємо, скільки двері відчинені (телеметрія для правил/тривоги)
        if st["door"] == "open":
            st["door_minutes"] = st.get("door_minutes", 0.0) + minutes
        else:
            st["door_minutes"] = 0.0

        if st["power"] == "off":
            st["temp_c"] = ambient_c + (st["temp_c"] - ambient_c) \
                * (1 - 0.05 / 60 * minutes)
            self._set(power_w=0)
            return

        target = self._eff_target()
        hyst = 0.5
        # компресор: вмикається вище target+hyst, вимикається нижче target-hyst
        cooling = st["temp_c"] > target + hyst

        if cooling:
            k = cfg.get("k_cool_per_h", 4.0) / 60 * minutes
            st["temp_c"] = target + (st["temp_c"] - target) * (1 - k)
            watts = cfg.get("watts_cool", 150.0)
        else:
            watts = cfg.get("standby_w", 8.0)

        # приплив тепла ззовні (Ньютон до ambient): відчинені двері пропускають
        k_gain = cfg.get("k_gain_open_per_h" if st["door"] == "open"
                         else "k_gain_closed_per_h")
        kk = k_gain / 60 * minutes
        st["temp_c"] = ambient_c + (st["temp_c"] - ambient_c) * (1 - kk)
        if st["door"] == "open":
            watts += cfg.get("door_extra_w", 120.0)   # компресор надривається
        st["power_w"] = watts
        self.dirty = True
