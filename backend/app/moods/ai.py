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
        "Ти — генератор настроїв (moods) розумного дому. Настрій = набір слотів, "
        "що вмикаються одним кліком: світло + музика + напій + фільм.\n"
        f"Кімнати дому: {json.dumps(rooms, ensure_ascii=False)}\n"
        "Слоти і допустимі параметри:\n"
        f"- lights: color один із {json.dumps(colors)}, brightness 1..100, "
        "room — назва кімнати або порожньо (весь дім)\n"
        "- music: track (назва треку/плейлиста/жанру), volume 0..100\n"
        f"- drink: drink один із {json.dumps(drinks)}, minutes 1..30\n"
        "- movie: title (фільм/передача)\n"
        "Слоти можна пропускати — не кожен настрій вимагає всіх чотирьох.\n"
        f"Опис користувача: «{user_prompt}»\n"
        "Підбери слоти, що пасують опису (саме ТИ вибираєш кольори, треки, "
        "напій і фільм). Тексти для користувача — українською.\n"
        'Поверни ЛИШЕ JSON: {"name":"...","icon":"emoji","description":"...",'
        '"items":[{"slot":"lights","room":"Living Room","params":{"color":"warm_gold",'
        '"brightness":60}}, ...],"explanation":"чому саме так"}'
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
            warnings.append(f"слот {slot}: у домі немає девайсів типу "
                            f"«{REGISTRY[dtype].display}» — слот буде пропущено")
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
        "explanation": "LLM недоступний — чернетку зібрано детерміновано з "
                       "дефолтних настроїв за ключовими словами опису.",
    }
