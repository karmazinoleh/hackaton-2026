"""AI-кухар розумного холодильника (A6): пропозиції страв за інвентарем.

LLM — тільки тут і тільки за запитом/слотом (не в критичному шляху):
контекст стислий (продукти + дні до кінця терміну + слот доби + дієта) ->
generate_json(MealsOut). Відмова LLM -> ДЕТЕРМІНІРОВАНИЙ fallback: шаблонна
книга рецептів, зіставлена з категоріями інвентарю (працює завжди, 0 токенів).
time_of_day НЕ падає з неба: слот рахуємо за rt.clock.now().
"""
import logging
from datetime import datetime

from sqlalchemy.orm import Session

from ..fridge import compact_inventory
from ..models import Device, MealProposal
from .llm import LLMClient
from .schemas import MealsOut

log = logging.getLogger("fridge_chef")

# ---------- слоти доби (детерміновано за віртуальним часом) ----------
SLOTS = {"breakfast": 7, "lunch": 12, "dinner": 18}   # години авто-пропозицій

SLOT_LABELS = {"breakfast": "Сніданок", "lunch": "Обід",
               "dinner": "Вечеря", "snack": "Перекус"}

VEGAN_FORBIDDEN = {"meat", "fish", "dairy", "eggs"}
VEGETARIAN_FORBIDDEN = {"meat", "fish"}


def slot_for(now: datetime) -> str:
    h = now.hour
    if 5 <= h < 11:
        return "breakfast"
    if 11 <= h < 16:
        return "lunch"
    if 16 <= h < 22:
        return "dinner"
    return "snack"


# ---------- детермінована книга рецептів (fallback без LLM) ----------
# need: категорії, кожна з яких має бути в інвентарі хоча б одним активним
# продуктом. Дієта відсіює рецепти за забороненими категоріями.
RECIPES: list[dict] = [
    {"title": "Сирники зі сметаною", "time": ["breakfast"], "vegan": False,
     "need": ["eggs", "dairy"],
     "ingredients": ["Яйця", "Сир/творог", "Сметана", "Трохи борошна"]},
    {"title": "Омлет з помідорами", "time": ["breakfast"], "vegan": False,
     "need": ["eggs", "veg"],
     "ingredients": ["Яйця", "Помідори", "Зелень"]},
    {"title": "Вівсянка з яблуком", "time": ["breakfast"], "vegan": True,
     "need": ["grain", "fruit"],
     "ingredients": ["Вівсянка", "Яблуко", "Трохи кориці"]},
    {"title": "Тости з твердим сиром", "time": ["breakfast", "snack"],
     "vegan": False, "need": ["bakery", "dairy"],
     "ingredients": ["Хліб", "Сир", "Вершкове масло"]},
    {"title": "Картопляне пюре з курицею", "time": ["lunch", "dinner"],
     "vegan": False, "need": ["veg", "meat"],
     "ingredients": ["Картопля", "Куриця", "Морква"]},
    {"title": "Паста з тунцем", "time": ["lunch", "dinner"], "vegan": False,
     "need": ["grain", "fish"],
     "ingredients": ["Паста", "Тунець", "Цибуля"]},
    {"title": "Салат з лососем", "time": ["lunch", "dinner"], "vegan": False,
     "need": ["fish", "veg"],
     "ingredients": ["Лосось", "Листовий салат", "Огірки"]},
    {"title": "Овочевий суп", "time": ["lunch"], "vegan": True,
     "need": ["veg"],
     "ingredients": ["Картопля", "Морква", "Цибуля", "Перець"]},
    {"title": "Куриця з рисом", "time": ["dinner"], "vegan": False,
     "need": ["meat", "grain"],
     "ingredients": ["Куриця", "Рис", "Овочі до смаку"]},
    {"title": "Паста з сиром і томатами", "time": ["dinner"], "vegan": False,
     "need": ["grain", "dairy", "veg"],
     "ingredients": ["Паста", "Сир", "Помідори"]},
    {"title": "Йогурт з ягодами", "time": ["snack"], "vegan": False,
     "need": ["dairy", "fruit"],
     "ingredients": ["Йогурт", "Ягоди"]},
    {"title": "Бутерброд з ковбасою", "time": ["snack"], "vegan": False,
     "need": ["bakery", "meat"],
     "ingredients": ["Хліб", "Ковбаса", "Огірки"]},
    {"title": "Фруктовий салат", "time": ["snack"], "vegan": True,
     "need": ["fruit"],
     "ingredients": ["Яблуко", "Банан", "Ягоди"]},
]

PROMPT_TMPL = (
    "Ти — кухар розумного холодильника. За продуктами, що зараз у холодильнику, "
    "запропонуй страви на {slot_label} ({slot}).\n\n"
    "Продукти в холодильнику:\n{items}\n\n"
    "Правила:\n"
    "- використовуй СПРАВЖНІ наявні продукти; продукти з позначкою "
    "«ШВИДКО ПСУЄТЬСЯ» — у пріоритеті (uses_expiring_soon=true);\n"
    "- дієта користувача: {diet};\n"
    "- бракуючі дрібниці (спеції, борошно) — у missing, це підказка для покупок;\n"
    "- пояснення — 1-2 речення українською, чому саме ця страва зараз.\n\n"
    'Формат: {{"meals":[{{"title":"...","ingredients":["..."],'
    '"missing":["..."],"explanation":"...","uses_expiring_soon":false}}]}}\n'
    "Лише JSON, без пояснень навколо."
)


def _diet_filter(diet: str) -> set[str]:
    if diet == "vegan":
        return VEGAN_FORBIDDEN
    if diet == "vegetarian":
        return VEGETARIAN_FORBIDDEN
    return set()


def draft_meals(items: list[dict], slot: str, diet: str,
                limit: int) -> list[dict]:
    """Детермінований fallback: рецепти, чиї need-категорії покриті
    інвентарем і які не порушують дієту. Пріоритет — страви, що врятують
    продукти з малим терміном."""
    have = {i["category"] for i in items}
    expiring_cats = {i["category"] for i in items if i["expires_soon"]}
    forbidden = _diet_filter(diet)

    ok = []
    for r in RECIPES:
        if slot not in r["time"]:
            continue
        if any(cat in forbidden for cat in r["need"]):
            continue
        if all(cat in have for cat in r["need"]):
            score = sum(1 for c in r["need"] if c in expiring_cats)
            ok.append((score, r))
    ok.sort(key=lambda tr: -tr[0])   # спершу ті, що гасять «скоро зіпсується»

    out = []
    for score, r in ok[:limit]:
        out.append({"title": r["title"], "ingredients": r["ingredients"],
                    "missing": [],
                    "explanation": ("Пріоритет: використовує продукти, термін яких "
                                    "мине найшвидше." if score > 0 else
                                    "Усі основні продукти вже в холодильнику."),
                    "uses_expiring_soon": score > 0})
    return out


def _llm_meals(llm: LLMClient, lines: list[str], slot: str,
               diet: str, limit: int) -> list[dict] | None:
    if not llm.available:
        return None
    body = "\n".join(f"- {l}" for l in lines) or "- (порожньо)"
    prompt = PROMPT_TMPL.format(slot_label=SLOT_LABELS[slot], slot=slot,
                                items=body, diet=diet or "без обмежень")
    try:
        res: MealsOut = llm.generate_json(prompt, MealsOut)
    except Exception as e:
        log.warning("fridge_chef LLM недоступний -> fallback: %s", e)
        return None
    meals = res.model_dump()["meals"][:limit]
    return meals or None


def generate_meals(db: Session, llm: LLMClient, device_id: str,
                   now: datetime) -> list[dict]:
    """Головний вхід: зібрати контекст -> LLM або fallback -> персист у
    meal_proposals (один слот = один набір, старий заміщується)."""
    row = db.query(Device).get(device_id)
    cfg = (row.config if row else {}) or {}
    slot = slot_for(now)
    diet = cfg.get("diet", "none")
    limit = int(cfg.get("proposals_per_slot", 3))

    ctx = compact_inventory(db, device_id, now)
    items = ctx["items"]
    if not items:
        _replace(db, device_id, now, slot, [])
        return []

    meals = _llm_meals(llm, ctx["lines"], slot, diet, limit)
    source = "llm"
    if meals is None:
        meals = draft_meals(items, slot, diet, limit)
        source = "draft"

    # час доби НЕ від моделі: слот детермінований
    for m in meals:
        m["time_of_day"] = slot
        m["source"] = source
    _replace(db, device_id, now, slot, meals)
    return get_meals(db, device_id, now, slot)


def _replace(db: Session, device_id: str, now: datetime, slot: str,
             meals: list[dict]) -> None:
    date = now.date().isoformat()
    (db.query(MealProposal)
     .filter(MealProposal.device_id == device_id,
             MealProposal.slot_date == date,
             MealProposal.time_of_day == slot).delete())
    for m in meals:
        db.add(MealProposal(device_id=device_id, slot_date=date,
                            time_of_day=slot, title=m["title"],
                            ingredients=m.get("ingredients", []),
                            missing=m.get("missing", []),
                            explanation=m.get("explanation", ""),
                            uses_expiring_soon=bool(m.get("uses_expiring_soon")),
                            source=m.get("source", "draft"), created=now))
    db.commit()


def get_meals(db: Session, device_id: str, now: datetime,
              slot: str | None = None) -> list[dict]:
    """Збережені пропозиції на сьогодні (опційно лише поточний слот)."""
    q = (db.query(MealProposal)
         .filter(MealProposal.device_id == device_id,
                 MealProposal.slot_date == now.date().isoformat()))
    if slot:
        q = q.filter(MealProposal.time_of_day == slot)
    out = []
    for m in q.order_by(MealProposal.created).all():
        out.append({"id": m.id, "time_of_day": m.time_of_day,
                    "title": m.title, "ingredients": m.ingredients,
                    "missing": m.missing, "explanation": m.explanation,
                    "uses_expiring_soon": m.uses_expiring_soon,
                    "source": m.source, "created": m.created.isoformat()})
    return out
