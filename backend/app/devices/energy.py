"""Домашня батарея (E5): накопичення електроенергії.

Реальний кейс Польщі: батарея + фотовольтаїка. Втрати зберігання — round-trip
η (сталі, НЕ залежать від часу, на відміну від Ньютона у бойлера) — тому
планувати батарею ПРОСТІШЕ: знайти найдешевше вікно заряду до вечірнього піку.

Розряд має відʼємний power_w -> рушій нетто-ряху зменшує імпорт дому:
гроші на лічильнику реальні (див. engine._flush_usage).
"""
from datetime import datetime

from .base import BaseDevice
from .registry import register


@register
class Battery(BaseDevice):
    type = "battery"
    display = "Home Battery"

    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"], "label": "Power"},
            "mode": {"type": "enum", "values": ["charge", "discharge", "idle"], "label": "Mode"},
            "kwh_stored": {"type": "number", "min": 0, "max": 5, "readonly": True,
                            "label": "Energy stored"},
            "power_w": {"type": "number", "readonly": True, "label": "Current power"},
        },
        "actions": {
            "set_mode": {"params": {"mode": {"type": "enum",
                                             "values": ["charge", "discharge", "idle"]}}},
            "turn_off": {"params": {}},
        },
        "telemetry": ["kwh_stored", "power_w"],
        "settings": {
            "capacity_kwh": {"type": "number", "min": 1, "max": 20,
                             "label": "Ємність, кВт·год"},
            "charge_w": {"type": "number", "min": 500, "max": 5000,
                         "label": "Потужність заряду, Вт"},
            "discharge_w": {"type": "number", "min": 500, "max": 5000,
                            "label": "Потужність розряду, Вт"},
            "eta_round": {"type": "number", "min": 0.5, "max": 1.0,
                          "label": "ККД round-trip"},
        },
        "defaults": {"config": {"capacity_kwh": 5.0, "charge_w": 2500.0,
                                 "discharge_w": 1500.0, "eta_round": 0.92}},
        # контракт для планувальника (FEATURES E5): сталі втрати η замість Ньютона
        "planner": {"demand_kind": "battery", "eta_round": 0.92},
    }

    def initial_state(self) -> dict:
        return {"power": "on", "mode": "idle", "kwh_stored": 0.0, "power_w": 0,
                "capacity_kwh": self.config.get("capacity_kwh", 5.0)}

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "set_mode":
            self._set(mode=params["mode"],
                      power="on" if params["mode"] != "idle" else "off")
        elif action == "turn_off":
            self._set(power="off", mode="idle")
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        cap = self.config.get("capacity_kwh", 5.0)
        eta = self.config.get("eta_round", 0.92)
        charge_w = self.config.get("charge_w", 2500.0)
        discharge_w = self.config.get("discharge_w", 1500.0)

        if st["power"] == "on" and st["mode"] == "charge" and st["kwh_stored"] < cap:
            gain = charge_w * minutes / 60.0 / 1000.0 * eta
            st["kwh_stored"] = min(cap, st["kwh_stored"] + gain)
            self._set(power_w=charge_w if st["kwh_stored"] < cap else 0)
        elif st["power"] == "on" and st["mode"] == "discharge" and st["kwh_stored"] > 0:
            drain = discharge_w * minutes / 60.0 / 1000.0
            st["kwh_stored"] = max(0.0, st["kwh_stored"] - drain)
            if st["kwh_stored"] <= 0:
                self._set(mode="idle", power="off", power_w=0)
            else:
                self._set(power_w=-discharge_w)   # відʼємний: нетто для лічильника
        else:
            self._set(power_w=0)
