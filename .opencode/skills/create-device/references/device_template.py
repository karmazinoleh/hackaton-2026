"""Шаблон класу девайса (копіюй і адаптуй). Див. create-device/SKILL.md."""
from datetime import datetime

from ..base import BaseDevice
from ..registry import register


@register
class Kettle(BaseDevice):                      # 1) @register реєструє тип
    type = "kettle"                            # 2) унікальний тип-рядок
    display = "Чайник"                         #    назва для UI/LLM
    # sensitive = True                         #    для замків/дверей

    # 3) МАНІФЕСТ — контракт для валідатора, UI і чату (єдине джерело правди)
    manifest = {
        "state": {
            "power": {"type": "enum", "values": ["on", "off"]},
            "boiling": {"type": "bool", "readonly": True},
            "temp_c": {"type": "number", "readonly": True},
        },
        "actions": {
            "boil": {"params": {"minutes": {"type": "number", "min": 1, "max": 20}}},
            "turn_off": {"params": {}},
        },
        "telemetry": ["boiling", "temp_c", "power_w"],
        "defaults": {"config": {"watts": 2200}},   # конфіг за замовчуванням (сід може перевизначити)
    }

    # 4) початковий стан (викликається Registry.build для нового девайса)
    def initial_state(self) -> dict:
        return {"power": "off", "boiling": False, "temp_c": 20.0, "power_w": 0}

    # 5) дії: валідацію параметрів робить validator.py за маніфестом
    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "boil":
            self._set(power="on", boiling=True,
                      minutes_left=float(params.get("minutes", 4)))
        elif action == "turn_off":
            self._set(power="off", boiling=False, minutes_left=0.0)
        else:
            super().apply_action(action, params, now)   # завжди fallback

    # 6) фізика на кожну віртуальну хвилину: мутуй state через self._set
    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        st = self.state
        if st["boiling"]:
            st["temp_c"] = min(100.0, st["temp_c"] + 2.0 * minutes)
            st["minutes_left"] = max(0.0, st.get("minutes_left", 0) - minutes)
            if st["minutes_left"] <= 0 or st["temp_c"] >= 100.0:
                self._set(boiling=False, power="off")
        self._set(power_w=self.config.get("watts", 2200) if st["boiling"] else 0)

# 7) Не забудь: import у devices/__init__.py (якщо новий файл) + рядок у seed.py:
#    add_device("plug_kettle", "kitchen", "kettle", "Чайник", {"watts": 2000})
# 8) Перевірка: див. блок «Перевірка» у SKILL.md
