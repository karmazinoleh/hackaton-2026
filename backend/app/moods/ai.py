"""AI-генерація настрою: опис природною мовою -> чернетка (MoodDraft).

LLM — тільки через ai/llm.py. Відмова LLM -> детермінований fallback:
пресет за ключовими словами (presets.preset_by_keywords) — фіча чесно
деградує, а не падає. Чернетка НЕ пишеться в БД: користувач підтверджує
через POST /api/moods (origin="ai")."""
import json

from sqlalchemy.orm import Session

from ..ai.schemas import MoodDraft
from ..devices import REGISTRY
from ..models import Room
from .presets import preset_by_keywords
from .service import SLOTS, validate_items


def build_prompt(db: Session, user_prompt: str) -> str:
    rooms = [r.name for r in db.query(Room).all()]
    light = REGISTRY["light"].manifest
    coffee = REGISTRY["coffee"].manifest
    colors = light["state"]["color"]["values"]
    drinks = coffee["actions"]["brew"]["params"]["drink"]["values"]
    return (
        "You create moods for a smart home. A mood is a set of slots activated "
        "with one click: lights, music, drink, and movie.\n"
        f"Home rooms: {json.dumps(rooms, ensure_ascii=False)}\n"
        "Slots and allowed parameters:\n"
        f"- lights: color must be one of {json.dumps(colors)}, brightness 1..100, "
        "room is a room name or an empty string for the whole home\n"
        "- music: track (track, playlist, or genre), volume 0..100\n"
        f"- drink: drink must be one of {json.dumps(drinks)}, minutes 1..30\n"
        "- movie: title (movie or show)\n"
        "Slots are optional; not every mood needs all four.\n"
        f"User's description: “{user_prompt}”\n"
        "Choose slots that fit the description, including colors, tracks, drinks, "
        "and movies. All user-facing text must be in English.\n"
        'Return JSON ONLY: {"name":"...","icon":"emoji","description":"...",'
        '"items":[{"slot":"lights","room":"Living Room","params":{"color":"warm_gold",'
        '"brightness":60}}, ...],"explanation":"briefly explain the choices"}'
    )


def draft_to_payload(draft: MoodDraft) -> dict:
    """MoodDraft -> тіло, готове для POST /api/moods."""
    return {
        "name": draft.name, "icon": draft.icon or "✨",
        "description": draft.description, "origin": "ai",
        "items": [{"slot": it.slot, "room_hint": it.room or "", "params": it.params}
                  for it in draft.items],
    }


def validate_draft(db: Session, draft: MoodDraft) -> tuple[bool, list[str], list[str]]:
    """Структурна валіна чернетки: (ok, errors, warnings).

    warnings — слоти, що НЕ знайдуть девайсів у цьому домі (чернетку можна
    зберегти — слот просто пропуститься при активації)."""
    items = [{"slot": it.slot, "room_hint": it.room or "", "params": it.params}
             for it in draft.items]
    ok, errors = validate_items(db, items)
    warnings: list[str] = []
    # слоти без відповідних девайсів у домі — попереджуємо одразу
    from ..models import Device
    for slot, dtype in SLOTS.items():
        used = any(it.slot == slot for it in draft.items)
        if used and not db.query(Device).filter(Device.type == dtype).first():
            warnings.append(f"Slot {slot}: no {REGISTRY[dtype].display} device is "
                            "available in this home; the slot will be skipped.")
    return ok, errors, warnings


def fallback(user_prompt: str) -> dict:
    """LLM недоступний -> чернетка з дефолтних настроїв за ключовими словами."""
    p = preset_by_keywords(user_prompt)
    return {
        "source": "fallback",
        "ok": True,
        "errors": [],
        "warnings": [],
        "draft": {
            "name": p["name"], "icon": p["icon"], "description": p["description"],
            "origin": "ai",
            "items": [{"slot": it["slot"], "room_hint": it.get("room_hint", ""),
                       "params": it.get("params", {})} for it in p["items"]],
        },
        "explanation": "The LLM is unavailable. This draft was selected deterministically "
                       "from the default moods using description keywords.",
    }
