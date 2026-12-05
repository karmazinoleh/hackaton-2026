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
    {"code": "smarthome:food:milk", "name": "Milk", "category": "dairy",
     "shelf_life_days": 7},
    {"code": "smarthome:food:kefir", "name": "Kefir", "category": "dairy",
     "shelf_life_days": 10},
    {"code": "smarthome:food:cheese", "name": "Hard cheese", "category": "dairy",
     "shelf_life_days": 30},
    {"code": "smarthome:food:cream", "name": "Sour cream", "category": "dairy",
     "shelf_life_days": 14},
    {"code": "smarthome:food:butter", "name": "Butter", "category": "dairy",
     "shelf_life_days": 30},
    {"code": "smarthome:food:yogurt", "name": "Yogurt", "category": "dairy",
     "shelf_life_days": 10},
    {"code": "smarthome:food:eggs", "name": "Eggs", "category": "eggs",
     "shelf_life_days": 25},
    {"code": "smarthome:food:chicken", "name": "Chicken fillet", "category": "meat",
     "shelf_life_days": 3},
    {"code": "smarthome:food:sausage", "name": "Sausage", "category": "meat",
     "shelf_life_days": 12},
    {"code": "smarthome:food:salmon", "name": "Salmon steak", "category": "fish",
     "shelf_life_days": 2},
    {"code": "smarthome:food:tuna", "name": "Canned tuna", "category": "fish",
     "shelf_life_days": 365},
    {"code": "smarthome:food:tomato", "name": "Tomatoes", "category": "veg",
     "shelf_life_days": 8},
    {"code": "smarthome:food:cucumber", "name": "Cucumbers", "category": "veg",
     "shelf_life_days": 9},
    {"code": "smarthome:food:lettuce", "name": "Leaf lettuce", "category": "veg",
     "shelf_life_days": 4},
    {"code": "smarthome:food:pepper", "name": "Bell pepper", "category": "veg",
     "shelf_life_days": 10},
    {"code": "smarthome:food:potato", "name": "Potatoes", "category": "veg",
     "shelf_life_days": 30},
    {"code": "smarthome:food:carrot", "name": "Carrots", "category": "veg",
     "shelf_life_days": 25},
    {"code": "smarthome:food:onion", "name": "Onions", "category": "veg",
     "shelf_life_days": 30},
    {"code": "smarthome:food:apple", "name": "Apples", "category": "fruit",
     "shelf_life_days": 20},
    {"code": "smarthome:food:banana", "name": "Bananas", "category": "fruit",
     "shelf_life_days": 5},
    {"code": "smarthome:food:berries", "name": "Berries", "category": "fruit",
     "shelf_life_days": 3},
    {"code": "smarthome:food:bread", "name": "Bread", "category": "bakery",
     "shelf_life_days": 4},
    {"code": "smarthome:food:rice", "name": "Cooked rice", "category": "grain",
     "shelf_life_days": 4},
    {"code": "smarthome:food:pasta", "name": "Cooked pasta", "category": "grain",
     "shelf_life_days": 4},
    {"code": "smarthome:food:oatmeal", "name": "Oatmeal", "category": "grain",
     "shelf_life_days": 180},
    {"code": "smarthome:food:juice", "name": "Apple juice", "category": "drink",
     "shelf_life_days": 14},
]


# Каталог — джерело істини для імен: на старті привіднюємо імена в БД
# до актуальних (легасі-бази, створені до локалізації A7).
def localize_food_names(db: Session) -> None:
    """Idempotent: sync FoodItem.name to the current FOOD_CATALOG names."""
    by_code = {f["code"]: f["name"] for f in FOOD_CATALOG}
    changed = False
    for row in db.query(FoodItem).all():
        want = by_code.get(row.code)
        if want and row.name != want:
            row.name = want
            changed = True
    if changed:
        db.commit()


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
             f"shelf life: {i['days_left']:+.1f} days"
             f"{' — EXPIRING SOON' if i['expires_soon'] else ''})"
             for i in items]
    return {"items": items, "lines": lines,
            "expiring": [i["name"] for i in items if i["expires_soon"]]}
