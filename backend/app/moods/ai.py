"""AI-генерація настрою: опис природною мовою -> чернетка (MoodDraft).

LLM — тільки через ai/llm.py. Відмова LLM -> детермінований fallback:
пресет за ключовими словами (presets.preset_by_keywords) — фіча чесно
деградує, а не падає. Чернетка НЕ пишеться в БД: користувач підтверджує
через POST /api/moods (origin="ai")."""
import json
from datetime import datetime

from sqlalchemy.orm import Session

from ..ai.schemas import MoodDraft
from ..devices import REGISTRY
from ..models import Room
from .presets import preset_by_keywords
from .service import SLOTS, validate_items


def build_prompt(db: Session, user_prompt: str, now=None) -> str:
    rooms = [r.name for r in db.query(Room).all()]
    light = REGISTRY["light"].manifest
    coffee = REGISTRY["coffee"].manifest
    colors = light["state"]["color"]["values"]
    drinks = coffee["actions"]["brew"]["params"]["drink"]["values"]
    # R11: модель МОЖЕ вибрати конкретні девайси слотів (або лишити авто)
    from ..models import Device
    slot_types = {"lights": "light", "music": "speaker",
                  "drink": "coffee", "movie": "tv"}
    rooms_all = db.query(Room).all()
    room_by_id = {r.id: r.name for r in rooms_all}
    devs = [{"id": d.id, "name": d.name, "type": d.type,
             "room": room_by_id.get(d.room_id, "")}
            for d in db.query(Device)
            .filter(Device.type.in_(set(slot_types.values()))).all()]
    today = (now or datetime.now())
    return (
        "Ти — генератор настроїв (moods) розумного дому. Настрій = набір слотів, "
        "що вмикаються одним кліком: світло + музика + напій + фільм.\n"
        f"Сьогодні в домі: {today.strftime('%Y-%m-%d')} "
        f"({today.strftime('%A')}). Дати свят рахуй від цієї дати.\n"
        f"Кімнати дому: {json.dumps(rooms, ensure_ascii=False)}\n"
        f"Девайси слотів (можна вибрати конкретні через devices=[id]): "
        f"{json.dumps(devs, ensure_ascii=False)}\n"
        "Слоти і допустимі параметри:\n"
        f"- lights: color один із {json.dumps(colors)}, brightness 1..100, "
        "room — назва кімнати або порожньо (весь дім); devices — id світла/світлодіодів\n"
        "- music: track (назва треку/плейлиста/жанру), volume 0..100, devices — id колонки\n"
        f"- drink: drink один із {json.dumps(drinks)}, minutes 1..30, "
        "devices — id кавоварки\n"
        "- movie: title (фільм/передача), devices — id ТВ\n"
        "Слоти можна пропускати — не кожен настрій вимагає всіх чотирьох.\n"
        f"Опис користувача: «{user_prompt}»\n"
        "Підбери слоти, що пасують опису (саме ТИ вибираєш кольори, треки, "
        "напій і фільм). Тексти для користувача — українською.\n"
        "ПЛАНУВАННЯ НА СВЯТО: якщо користувач хоче настрій на конкретне свято "
        "або дату («на Різдво», «до Нового року», «у день народження N-го»), "
        "заповни schedule: {\"date\": \"YYYY-MM-DD\", \"time\": \"HH:MM\"} — "
        "настрій увімкнеться сам у цей момент (вечірнє свято ≈ 18:00-20:00, "
        "ранкове ≈ 08:00). Якщо дату не названо — schedule не задавай.\n"
        'Поверни ЛИШЕ JSON: {"name":"...","icon":"emoji","description":"...",'
        '"items":[{"slot":"lights","room":"Living Room","params":{"color":"warm_gold",'
        '"brightness":60},"devices":[]}, ...],"explanation":"чому саме так",'
        '"schedule":null}'
    )


def draft_to_payload(draft: MoodDraft) -> dict:
    """MoodDraft -> тіло, готове для POST /api/moods."""
    payload = {
        "name": draft.name, "icon": draft.icon or "✨",
        "description": draft.description, "origin": "ai",
        "items": [{"slot": it.slot, "room_hint": it.room or "",
                   "params": it.params, "devices": it.devices}
                  for it in draft.items],
    }
    if draft.schedule:
        payload["schedule"] = draft.schedule.model_dump()
    return payload


def validate_draft(db: Session, draft: MoodDraft) -> tuple[bool, list[str], list[str]]:
    """Структурна валіна чернетки: (ok, errors, warnings).

    warnings — слоти, що НЕ знайдуть девайсів у цьому домі (чернетку можна
    зберегти — слот просто пропуститься при активації)."""
    items = [{"slot": it.slot, "room_hint": it.room or "", "params": it.params,
              "devices": it.devices} for it in draft.items]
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
                       "params": it.get("params", {}), "devices": []} for it in p["items"]],
        },
        "explanation": "LLM недоступний — чернетку зібрано детерміновано з "
                       "дефолтних настроїв за ключовими словами опису.",
    }
