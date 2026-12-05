"""Детермінована валідація JSON-маніфеста імпортованого типу девайса (N5, #44).

Свідомо окрема від ai/schemas.py: маніфест — це ДАНІ користувача, а не LLM
structured output. Помилки — людською мовою у errors[] (без винятків),
формат той самий, що ClassVar manifest у плагінах:

    {
      "type_id": "heat_curtain",
      "display": "Теплова завіса",
      "icon": "🔥",
      "physics": "generic_switch",          # generic_switch | generic_sensor
      "sensitive": false,
      "state":   {"power": {...}, "level": {...}},
      "actions": {"turn_on": {"params": {}}, "set_level": {"params": {"level": {...}}}},
      "telemetry": ["level"],
      "settings": {"watts_on": {...}},
      "defaults": {"config": {"watts_on": 2000}}
    }

Три рівні перевірок:
  1) форма: обов'язкові поля, типи полів state/params, межі enum/number;
  2) ідентичність: type_id не конфліктує з вбудованими та вже імпортованими;
  3) посилання actions→state: set_<field> мусить писати в ІСНУЮЧЕ поле state,
     telemetry/settings/defaults.config посилаються лише на наявні ключі.

Після валідації normalize() чесно доповнює маніфест generic-фізикою:
generic_switch отримує power/power_w + turn_on/turn_off + watts_on/standby_w
(фізика нової природи без коду не буває — і ми це не приховуємо).
"""
import re

FIELD_TYPES = ("enum", "number", "bool", "string")
PHYSICS_KINDS = ("generic_switch", "generic_sensor")
TYPE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")
ACTION_RE = re.compile(r"^set_[a-z][a-z0-9_]{0,31}$")
# дії, які generic-фізика вміє виконувати без коду
GENERIC_ACTIONS = ("turn_on", "turn_off")

WATTS_MIN, WATTS_MAX = 0, 15000


def _field_errors(spec, path: str, errors: list) -> None:
    """Схема одного поля (state/params/settings): тип + межі."""
    if not isinstance(spec, dict):
        errors.append(f"{path}: field schema must be a JSON object")
        return
    t = spec.get("type", "number")
    if t not in FIELD_TYPES:
        errors.append(f"{path}: type must be one of {list(FIELD_TYPES)}")
        return
    if t == "enum":
        values = spec.get("values")
        if not isinstance(values, list) or not values or \
                not all(isinstance(v, str) and v for v in values):
            errors.append(f"{path}: enum requires a non-empty 'values' list of strings")
        elif len(set(values)) != len(values):
            errors.append(f"{path}: enum values contain duplicates")
    if t == "number":
        mn, mx = spec.get("min"), spec.get("max")
        if mn is not None and not isinstance(mn, (int, float)):
            errors.append(f"{path}: 'min' must be a number")
        if mx is not None and not isinstance(mx, (int, float)):
            errors.append(f"{path}: 'max' must be a number")
        if isinstance(mn, (int, float)) and isinstance(mx, (int, float)) and mn >= mx:
            errors.append(f"{path}: 'min' ({mn}) must be less than 'max' ({mx})")


def validate_manifest(data, taken_ids: set[str]) -> tuple[dict, list[str]]:
    """Головний вхід: сирий JSON -> (нормалізований маніфест | None, errors[]).

    taken_ids = вбудовані (REGISTRY) + вже імпортовані type_id — дублікати
    відкидаються зрозумілою помилкою."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return None, ["manifest: a JSON object is expected"]

    type_id = str(data.get("type_id") or data.get("type") or "").strip()
    if not type_id:
        errors.append("type_id: required (unique device type identifier, e.g. 'heat_curtain')")
    elif not TYPE_ID_RE.match(type_id):
        errors.append("type_id: lowercase letters/digits/underscore, 3-32 chars, "
                      "starting with a letter")
    elif type_id in taken_ids:
        errors.append(f"type_id: '{type_id}' already exists — import a new type "
                      f"under a different id")

    physics = data.get("physics", "generic_switch")
    if physics not in PHYSICS_KINDS:
        errors.append(f"physics: must be one of {list(PHYSICS_KINDS)} "
                      f"(got '{physics}') — honest generic physics; real physics "
                      f"requires a plugin file")

    display = str(data.get("display") or "").strip()
    if not display:
        errors.append("display: required human-readable name (e.g. 'Heat curtain')")
    if len(display) > 64:
        errors.append("display: max 64 characters")

    icon = str(data.get("icon") or "🔌")
    if len(icon) > 16:
        errors.append("icon: max 16 characters")

    sensitive = data.get("sensitive", False)
    if not isinstance(sensitive, bool):
        errors.append("sensitive: must be true or false")

    # ---------- state ----------
    state = data.get("state")
    if not isinstance(state, dict) or not state:
        errors.append("state: required non-empty object with field schemas")
        state = {}
    else:
        for key, spec in state.items():
            if not re.match(r"^[a-z][a-z0-9_]{0,31}$", str(key)):
                errors.append(f"state.{key}: field name must be a lowercase identifier")
                continue
            _field_errors(spec, f"state.{key}", errors)

    # ---------- actions ----------
    actions = data.get("actions")
    if not isinstance(actions, dict) or not actions:
        errors.append("actions: required non-empty object "
                      "(at least turn_on/turn_off or set_<field>)")
        actions = {}
    else:
        for name, spec in actions.items():
            if name in GENERIC_ACTIONS:
                if not isinstance(spec, dict) or spec.get("params"):
                    errors.append(f"actions.{name}: no parameters expected")
                continue
            if not ACTION_RE.match(str(name)):
                errors.append(f"actions.{name}: generic devices support turn_on, "
                              f"turn_off and set_<state_field> only")
                continue
            # set_<field>: посилання action -> state
            field = name[4:]
            if field not in state:
                errors.append(f"actions.{name}: writes to state.{field}, "
                              f"but that field is not declared in 'state'")
                continue
            params = (spec or {}).get("params") if isinstance(spec, dict) else None
            if not isinstance(params, dict) or set(params) != {field}:
                errors.append(f"actions.{name}: params must be exactly "
                              f"{{{field}: <field schema>}}")
                continue
            ftype = (state[field] or {}).get("type", "number")
            if params[field].get("type", ftype) != ftype:
                errors.append(f"actions.{name}: param type must match "
                              f"state.{field} type '{ftype}'")
            _field_errors(params[field], f"actions.{name}.params.{field}", errors)

    if physics == "generic_switch" and \
            not ({*GENERIC_ACTIONS} & set(actions)) and not errors:
        # normalize() додасть turn_on/turn_off автоматично — але якщо
        # користувач явно хотів switch без жодної дії, це запах
        if not any(ACTION_RE.match(a) for a in actions):
            errors.append("actions: a switch needs at least one control action "
                          "(turn_on/turn_off will be added automatically, but an "
                          "empty action list suggests a mistake)")

    # ---------- telemetry / settings / defaults ----------
    telemetry = data.get("telemetry", [])
    if not isinstance(telemetry, list):
        errors.append("telemetry: must be a list of state field names")
    else:
        for key in telemetry:
            if key not in state:
                errors.append(f"telemetry: '{key}' is not declared in 'state'")

    settings = data.get("settings") or {}
    if not isinstance(settings, dict):
        errors.append("settings: must be an object with field schemas")
        settings = {}
    else:
        for key, spec in settings.items():
            _field_errors(spec, f"settings.{key}", errors)

    defaults = (data.get("defaults") or {}).get("config") or {}
    if not isinstance(defaults, dict):
        errors.append("defaults.config: must be an object with setting values")
        defaults = {}
    else:
        for key in defaults:
            if key not in settings:
                errors.append(f"defaults.config.{key}: not declared in 'settings'")

    if errors:
        return None, errors

    clean = {
        "type_id": type_id,
        "display": display,
        "icon": icon,
        "physics": physics,
        "sensitive": sensitive,
        "state": state,
        "actions": actions,
        "telemetry": [k for k in telemetry if k in state],
        "settings": settings,
        "defaults": {"config": defaults},
        # честна фізика: маркуємо, щоб UI/LLM не обіцяли того, чого нема
        "imported": True,
    }
    return normalize(clean), []


def normalize(manifest: dict) -> dict:
    """Доповнити валідний маніфест generic-фізикою (idempotent):
    - generic_switch: power enum + power_w readonly + turn_on/turn_off +
      settings watts_on/standby_w з дефолтами;
    - generic_sensor: нічого не додає (значення статичні до set_<field>)."""
    if manifest.get("physics") != "generic_switch":
        return manifest
    state = manifest["state"]
    if "power" not in state:
        state["power"] = {"type": "enum", "values": ["on", "off"], "label": "Power"}
    if "power_w" not in state:
        state["power_w"] = {"type": "number", "readonly": True, "label": "Power now, W"}
    actions = manifest["actions"]
    actions.setdefault("turn_on", {"params": {}})
    actions.setdefault("turn_off", {"params": {}})
    settings = manifest.setdefault("settings", {})
    if "watts_on" not in settings:
        settings["watts_on"] = {"type": "number", "min": WATTS_MIN, "max": WATTS_MAX,
                                 "label": "Power draw when on, W"}
    if "standby_w" not in settings:
        settings["standby_w"] = {"type": "number", "min": WATTS_MIN, "max": 500,
                                  "label": "Standby power, W"}
    cfg = manifest.setdefault("defaults", {}).setdefault("config", {})
    cfg.setdefault("watts_on", 100.0)
    cfg.setdefault("standby_w", 0.0)
    return manifest
