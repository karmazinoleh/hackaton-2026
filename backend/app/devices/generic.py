"""GenericDevice — тип, імпортований через JSON-маніфест (N5, #44).

Клас генерується registry.make_dynamic_class з ClassVar-маніфестом з БД,
тому ВСІ споживачі (рушій, валідатор, план, чат-тулзи, фронт) читають його
так само, як вбудовані плагіни — жодних змін у споживачах.

Фізика — чесні заглушки з базових міксинів (без коду нової природи не буває,
і маніфест це прямо каже через physics):
  generic_switch  — power on/off; power_w = watts_on | standby_w; set_<field>;
  generic_sensor — значення статичні, змінюються лише set_<field> (телеметрія
                   для правил/арбітру доступна одразу).
"""
from datetime import datetime

from .base import BaseDevice


class GenericDevice(BaseDevice):
    # позначка для registry: клас згенеровано з БД, його можна вивантажити
    dynamic: bool = True
    physics: str = "generic_switch"
    icon: str = "🔌"

    # ---------- життєвий цикл ----------

    def initial_state(self) -> dict:
        """Початковий стан зі схеми state: enum → перше значення (power → off),
        number → min|0, bool → False, string → ''. readonly-поля теж
        ініціалізуються (power_w = 0), щоб телеметрія була консистентною."""
        out = {}
        for key, spec in (self.manifest.get("state") or {}).items():
            t = (spec or {}).get("type", "number")
            if t == "enum":
                values = (spec or {}).get("values") or ["off"]
                out[key] = "off" if key == "power" and "off" in values else values[0]
            elif t == "number":
                out[key] = float((spec or {}).get("min") or 0)
            elif t == "bool":
                out[key] = False
            else:
                out[key] = ""
        return out

    def _clamp(self, field: str, value):
        """Обрізати значення за схемою поля (захист від сміття поза валідатором).
        Невалідне enum-значення → None (дія тихо не застосується: контекстні
        шляхи — API/валідатор/чат — відкидають його з людською помилкою раніше)."""
        spec = (self.manifest.get("state") or {}).get(field) or {}
        t = spec.get("type", "number")
        if t == "number":
            try:
                v = float(value)
            except (TypeError, ValueError):
                return None
            if "min" in spec:
                v = max(v, spec["min"])
            if "max" in spec:
                v = min(v, spec["max"])
            return v
        if t == "bool":
            return value if isinstance(value, bool) else None
        if t == "enum":
            return value if value in (spec.get("values") or []) else None
        return str(value)[:128]

    def _watts(self) -> float:
        return float(self.config.get("watts_on", 100.0)) \
            if self.state.get("power") == "on" \
            else float(self.config.get("standby_w", 0.0))

    def apply_action(self, action: str, params: dict, now: datetime) -> None:
        if action == "turn_on":
            self._set(power="on")
            if "power_w" in self.state:
                self._set(power_w=self._watts())
        elif action == "turn_off":
            self._set(power="off")
            if "power_w" in self.state:
                self._set(power_w=self._watts())
        elif action.startswith("set_"):
            field = action[4:]
            if field in (self.manifest.get("state") or {}):
                v = self._clamp(field, params.get(field))
                if v is not None:
                    self._set(**{field: v})
        else:
            super().apply_action(action, params, now)

    def tick(self, now: datetime, minutes: int, ambient_c: float) -> None:
        """generic_switch: тримає power_w відповідно до живлення; більше фізики
        нема — і це чесно (manifest.physics = generic_switch).
        generic_sensor: значення статичні — тік нічого не рухає."""
        if self.physics != "generic_switch" or "power_w" not in self.state:
            return
        w = self._watts()
        if self.state.get("power_w") != w:
            self._set(power_w=w)
