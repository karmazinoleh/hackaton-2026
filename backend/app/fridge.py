"""Домен розумного холодильника (A6): каталог продуктів + інвентар + терміни.

Сканер живе НА САМОМУ холодильнику (фізичний QR) — бекенд отримує вже
готовий код через POST /api/fridge/{id}/scan. Каталог мапить QR -> продукт
з терміном придатності; конкретний екземпляр у fridge_inventory має
expires_at = added_at + shelf_life_days.

Все детерміноване: жодного LLM тут (кухар — в app/ai/fridge_chef.py).
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from .models import EventLog, FoodItem, FridgeInventory

# ---------- каталог демо-продуктів (QR-коди для фізичного сканера) ----------
FOOD_CATALOG: list[dict] = [
    {"code": "smarthome:food:milk", "name": "Молоко", "category": "dairy",
     "shelf_life_days": 7},
    {"code": "smarthome:food:kefir", "name": "Кефір", "category": "dairy",
     "shelf_life_days": 10},
    {"code": "smarthome:food:cheese", "name": "Сир твердий", "category": "dairy",
     "shelf_life_days": 30},
    {"code": "smarthome:food:cream", "name": "Сметана", "category": "dairy",
     "shelf_life_days": 14},
    {"code": "smarthome:food:butter", "name": "Вершкове масло", "category": "dairy",
     "shelf_life_days": 30},
    {"code": "smarthome:food:yogurt", "name": "Йогурт", "category": "dairy",
     "shelf_life_days": 10},
    {"code": "smarthome:food:eggs", "name": "Яйця", "category": "eggs",
     "shelf_life_days": 25},
    {"code": "smarthome:food:chicken", "name": "Куриця (філе)", "category": "meat",
     "shelf_life_days": 3},
    {"code": "smarthome:food:sausage", "name": "Ковбаса", "category": "meat",
     "shelf_life_days": 12},
    {"code": "smarthome:food:salmon", "name": "Лосось (стейк)", "category": "fish",
     "shelf_life_days": 2},
    {"code": "smarthome:food:tuna", "name": "Тунець (консерва)", "category": "fish",
     "shelf_life_days": 365},
    {"code": "smarthome:food:tomato", "name": "Помідори", "category": "veg",
     "shelf_life_days": 8},
    {"code": "smarthome:food:cucumber", "name": "Огірки", "category": "veg",
     "shelf_life_days": 9},
    {"code": "smarthome:food:lettuce", "name": "Листовий салат", "category": "veg",
     "shelf_life_days": 4},
    {"code": "smarthome:food:pepper", "name": "Перець болгарський", "category": "veg",
     "shelf_life_days": 10},
    {"code": "smarthome:food:potato", "name": "Картопля", "category": "veg",
     "shelf_life_days": 30},
    {"code": "smarthome:food:carrot", "name": "Морква", "category": "veg",
     "shelf_life_days": 25},
    {"code": "smarthome:food:onion", "name": "Цибуля", "category": "veg",
     "shelf_life_days": 30},
    {"code": "smarthome:food:apple", "name": "Яблука", "category": "fruit",
     "shelf_life_days": 20},
    {"code": "smarthome:food:banana", "name": "Банани", "category": "fruit",
     "shelf_life_days": 5},
    {"code": "smarthome:food:berries", "name": "Ягоди", "category": "fruit",
     "shelf_life_days": 3},
    {"code": "smarthome:food:bread", "name": "Хліб", "category": "bakery",
     "shelf_life_days": 4},
    {"code": "smarthome:food:rice", "name": "Рис (варений)", "category": "grain",
     "shelf_life_days": 4},
    {"code": "smarthome:food:pasta", "name": "Паста (варена)", "category": "grain",
     "shelf_life_days": 4},
    {"code": "smarthome:food:oatmeal", "name": "Вівсянка", "category": "grain",
     "shelf_life_days": 180},
    {"code": "smarthome:food:juice", "name": "Сік яблучний", "category": "drink",
     "shelf_life_days": 14},
]


def seed_food(db: Session) -> None:
    """Ідемпотентно: каталог продуктів (викликається з lifespan навіть на
    існуючій БД — інвентар без каталогу безглуздий)."""
    if db.query(FoodItem).first() is not None:
        return
    for f in FOOD_CATALOG:
        db.add(FoodItem(**f))
    db.commit()


# ---------- скан / видалення ----------

def scan_item(db: Session, device_id: str, code: str, qty: float,
              now: datetime, source: str = "user") -> dict:
    """QR-скан: код -> каталог -> активний запис інвентарю.
    Повторний скан того ж коду = дозакладка (qty додається, термін лишається
    найранішим з наявних). Невідомий код -> KeyError (API поверне 422)."""
    food = db.query(FoodItem).get(code)
    if not food:
        raise KeyError(code)
    qty = max(0.0, float(qty))
    row = (db.query(FridgeInventory)
            .filter(FridgeInventory.device_id == device_id,
                    FridgeInventory.food_code == code,
                    FridgeInventory.status == "active").first())
    if row:
        row.qty += qty
        row.expires_at = min(row.expires_at, now + timedelta(days=food.shelf_life_days))
    else:
        row = FridgeInventory(device_id=device_id, food_code=code, qty=qty,
                              added_at=now, status="active",
                              expires_at=now + timedelta(days=food.shelf_life_days))
        db.add(row)
    db.add(EventLog(ts=now, device_id=device_id, kind="scan",
                    payload={"code": code, "name": food.name, "qty": qty},
                    source=source))
    db.commit()
    return _inventory_row(db, row, now)


def remove_item(db: Session, device_id: str, code: str, qty: float | None,
                status: str, now: datetime, source: str = "user") -> dict:
    """Забрати продукт: повністю (qty=None) або частково; status = consumed|discarded."""
    if status not in ("consumed", "discarded"):
        raise ValueError("status musi бути consumed | discarded")
    row = (db.query(FridgeInventory)
            .filter(FridgeInventory.device_id == device_id,
                    FridgeInventory.food_code == code,
                    FridgeInventory.status == "active").first())
    if not row:
        raise KeyError(code)
    food = db.query(FoodItem).get(code)
    if qty is None or qty >= row.qty:
        row.qty = 0.0
        row.status = status
    else:
        row.qty -= max(0.0, float(qty))
    db.add(EventLog(ts=now, device_id=device_id, kind="remove_item",
                    payload={"code": code, "name": food.name if food else code,
                             "qty": qty, "status": status},
                    source=source))
    db.commit()
    return _inventory_row(db, row, now)


# ---------- інвентар / терміни ----------

def sweep_expiry(db: Session, now: datetime) -> list[dict]:
    """Мітимо прострочені продукти (детерміновано, викликається щохвилини-10
    з jobs + перед кожним GET inventory). Повертає щойно прострочені."""
    stale = (db.query(FridgeInventory)
             .filter(FridgeInventory.status == "active",
                     FridgeInventory.expires_at < now).all())
    out = []
    for row in stale:
        row.status = "expired"
        out.append(_inventory_row(db, row, now))
    if out:
        db.add(EventLog(ts=now, device_id=out[0]["device_id"], kind="expiry",
                        payload={"expired": [i["name"] for i in out]},
                        source="system"))
        db.commit()
    return out


def _inventory_row(db: Session, row: FridgeInventory, now: datetime) -> dict:
    food = db.query(FoodItem).get(row.food_code)
    days_left = (row.expires_at - now).total_seconds() / 86400.0
    return {
        "id": row.id, "device_id": row.device_id, "code": row.food_code,
        "name": food.name if food else row.food_code,
        "category": food.category if food else "",
        "qty": round(row.qty, 2),
        "added_at": row.added_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "expires_at_hhmm": row.expires_at.strftime("%d.%m %H:%M"),
        "days_left": round(days_left, 1),
        "expires_soon": 0 <= days_left <= 2.0,
        "status": row.status,
    }


def inventory(db: Session, device_id: str, now: datetime,
              include_history: bool = False) -> list[dict]:
    """Активний інвентар (опційно + історія consumed/discarded/expired)."""
    sweep_expiry(db, now)
    q = (db.query(FridgeInventory)
         .filter(FridgeInventory.device_id == device_id))
    if not include_history:
        q = q.filter(FridgeInventory.status == "active")
    return [_inventory_row(db, r, now)
            for r in q.order_by(FridgeInventory.expires_at).all()]


def compact_inventory(db: Session, device_id: str, now: datetime) -> dict:
    """Стислий контекст для LLM-кухаря: що є + скільки лишилося до кінця терміну."""
    items = inventory(db, device_id, now)
    lines = [f"{i['name']} ({i['category']}, x{i['qty']:g}, "
             f"термін: {i['days_left']:+.1f} дн"
             f"{' — ШВИДКО ПСУЄТЬСЯ' if i['expires_soon'] else ''})"
             for i in items]
    return {"items": items, "lines": lines,
            "expiring": [i["name"] for i in items if i["expires_soon"]]}
