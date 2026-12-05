"""Людські назви для сирих ідентифікаторів дому (R14).

Детерміновані шаблони тексту (fallback звича, підсумки дня, дайджест) не мають
показувати `light_bathroom.turn_off` — лише «Bathroom Light → Turn off».

Дзеркало фронтового `frontend/src/api/labels.ts` (паритет R8-словника):
LABELS тут ≡ ACTION_LABELS/VALUE_LABELS/PARAM_LABELS там. Нову дію/значення
додай в ОБОХ місцях; невідомі ідентифікатори повертаються як є — новий тип
девайса не ламає текст (правило №4 AGENTS.md).
"""
from sqlalchemy.orm import Session

from .models import Device

# ── словники (паритет із labels.ts) ──────────────────────────────

ACTION_LABELS: dict[str, str] = {
    "turn_on": "Turn on", "turn_off": "Turn off",
    "set_mode": "Mode", "set_target": "Target °C",
    # R8 словник бойлера: без термінів target/standby/usage
    "set_standby_target": "Keep warm °C", "set_usage_target": "Ready to use °C",
    "set_color": "Color", "set_brightness": "Brightness",
    "brew": "Brew", "start_wash": "Start wash",
    "lock": "Lock", "unlock": "Unlock",
    "play_music": "Play music", "play_movie": "Play movie",
    "play": "Play", "stop": "Stop", "pause": "Pause", "set_volume": "Volume",
    "charge": "Charge", "discharge": "Discharge", "idle": "Idle",
    "reset": "Reset",
}

VALUE_LABELS: dict[str, str] = {
    "on": "On", "off": "Off", "eco": "Eco", "boost": "Boost",
    "home": "Home", "away": "Away", "motion": "Motion", "clear": "Clear",
    "locked": "Locked", "unlocked": "Unlocked", "closed": "Closed", "open": "Open",
    "espresso": "Espresso", "cappuccino": "Cappuccino", "latte": "Latte",
    "cacao": "Cocoa", "tea": "Tea",
    "warm_gold": "Warm gold", "candle": "Candle", "white": "White", "red": "Red",
    "green": "Green", "blue": "Blue", "purple": "Purple", "pink": "Pink",
    "orange": "Orange", "teal": "Teal",
}

PARAM_LABELS: dict[str, str] = {
    "mode": "Mode", "target_c": "Target °C", "drink": "Drink", "minutes": "Minutes",
    "program_minutes": "Program", "color": "Color", "brightness": "Brightness",
    "volume": "Volume", "track": "Track", "title": "Title",
}


def action_label(name: str) -> str:
    """Лейбл дії з маніфеста-словника; невідома дія — як є."""
    return ACTION_LABELS.get(name, name)


def value_label(v) -> str:
    if v is None or v == "":
        return "—"
    return VALUE_LABELS.get(str(v), str(v))


def device_name(db: Session, device_id: str) -> str:
    """Display name девайса з БД; девайс зник -> сире id (не падаємо)."""
    if not device_id:
        return ""
    row = db.get(Device, device_id)
    return row.name if row and row.name else device_id


def params_human(params: dict | None) -> str:
    """«Mode: Off, Target °C: 55» — лейбли ключів і значень; порожньо -> ''."""
    if not params:
        return ""
    parts = [f"{PARAM_LABELS.get(k, k)}: {value_label(v)}"
             for k, v in params.items()]
    return ", ".join(parts)


def action_human(db: Session, device_id: str, action: str,
                 params: dict | None = None) -> str:
    """Одна дія людською: «Bathroom Light → Turn off: Mode: Off».

    Нюанс: set_mode має лейбл «Mode» і параметр mode — не дублюємо
    («→ Mode: Off», як на фронті), інакше виходить «Mode: Mode: Off»."""
    label = ACTION_LABELS.get(action, action)
    p = dict(params or {})
    if len(p) == 1 and PARAM_LABELS.get(next(iter(p)), next(iter(p))) == label:
        return f"{device_name(db, device_id)} → {label}: {value_label(p[next(iter(p))])}"
    s = f"{device_name(db, device_id)} → {label}"
    if p:
        s += f": {params_human(p)}"
    return s


def actions_human(db: Session, sequence) -> str:
    """Перелік дій (послідовність звича): «… → …» через кому."""
    seq = sequence or []
    return ", ".join(
        action_human(db, s.get("device", ""), s.get("action", ""),
                     s.get("params"))
        for s in seq)
