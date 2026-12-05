"""N5 (issue #44): каталог типів девайсів + імпорт нового типу через
JSON-маніфест + LLM-чернетка з опису природною мовою.

Три рівні «підключення девайсів»:
  1) каталог: усі типи REGISTRY (вбудовані + імпортовані) — підключити
     девайс = створити інстанс відомого типу (POST /api/devices);
  2) імпорт: POST /api/device-types/import — валідний JSON-маніфест
     (детермінована валідація, дублікат type_id → зрозуміла помилка);
  3) LLM-помічник: POST /api/device-types/generate — «опиши пристрій
     словами» → чернетка маніфеста (НЕ зберігається; фронт показує превью
     і підтверджує через /import). LLM офлайн → 503, фронт чесно відкриває
     ручну JSON-форму — імпорт працює повністю.

RBAC: керування каталогом типів — owner (як і права користувачів: це
змінює можливості всього дому); перегляд каталогу — усім авторизованим.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from ..db import get_db
from ..devices import REGISTRY
from ..devices.manifest_schema import validate_manifest
from ..devices.registry import make_dynamic_class, remove_dynamic
from ..models import Device, DeviceType, User
from ..security.deps import require_owner

router = APIRouter(prefix="/api", tags=["device-types"])


def _catalog(db) -> list[dict]:
    """Каталог = вбудовані плагіни + імпортовані типи (джерело інвентаря N4)."""
    imported = {r.type_id: r for r in db.query(DeviceType).all()}
    out = []
    for t, cls in REGISTRY.items():
        row = imported.get(t)
        if row is not None:
            out.append({"type": t, "display": cls.display, "icon": row.icon,
                        "physics": row.physics, "builtin": False,
                        "source": row.source, "actions": cls.manifest.get("actions", {}),
                        "count": db.query(Device).filter(Device.type == t).count()})
        else:
            out.append({"type": t, "display": cls.display, "icon": "🔧",
                        "physics": "plugin", "builtin": True, "source": "builtin",
                        "actions": cls.manifest.get("actions", {}),
                        "count": db.query(Device).filter(Device.type == t).count()})
    return out


@router.get("/device-types")
def device_types(db=Depends(get_db)):
    return {"types": _catalog(db)}


@router.post("/device-types/import")
def import_device_type(body: dict, request: Request,
                       user: User = Depends(require_owner), db=Depends(get_db)):
    """Імпорт нового типу через JSON-маніфест (рівень 2, ядро механізму).

    Тіло = маніфест (або {"manifest": {...}}). Невалідний → 422
    VALIDATION_FAILED + перелік полів людською мовою; дублікат type_id →
    зрозуміла помилка. Тип реєструється живою (без рестарту) і переживає
    рестарти (device_types у БД; сід таблиці не чіпає)."""
    rt = request.app.state.rt
    manifest = body.get("manifest") if isinstance(body.get("manifest"), dict) else body
    source = "llm" if body.get("source") == "llm" else "import"
    taken = set(REGISTRY) | {r.type_id for r in db.query(DeviceType).all()}
    clean, errors = validate_manifest(manifest, taken)
    if clean is None:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    row = DeviceType(type_id=clean["type_id"], display=clean["display"],
                     icon=clean["icon"], physics=clean["physics"],
                     sensitive=clean["sensitive"], manifest=clean,
                     source=source, created_by=user.id, created_at=rt.clock.now())
    db.add(row)
    db.commit()
    cls = make_dynamic_class(row)
    rt.hub.broadcast_sync("device_type_imported",
                          {"type": row.type_id, "display": cls.display,
                           "by": user.display_name})
    return {"ok": True, "type": row.type_id, "display": cls.display,
            "physics": row.physics,
            "note": "Type is live: add devices from the catalog and control them "
                    "from chat/rules with no restart."}


@router.delete("/device-types/{type_id}")
def delete_device_type(type_id: str, request: Request,
                       user: User = Depends(require_owner), db=Depends(get_db)):
    """Видалити ІМПОРТОВАНИЙ тип (вбудовані недоторканні). Девайси цього типу
    мають бути відключені наперед — інакше 409."""
    rt = request.app.state.rt
    row = db.get(DeviceType, type_id)
    if row is None:
        raise HTTPException(404, f"imported device type '{type_id}' not found")
    if type_id not in REGISTRY or not getattr(REGISTRY[type_id], "dynamic", False):
        raise HTTPException(400, f"'{type_id}' is a built-in plugin type and cannot be deleted")
    in_use = db.query(Device).filter(Device.type == type_id).count()
    if in_use:
        raise HTTPException(409, f"type '{type_id}' still has {in_use} connected "
                                  f"device(s) — remove them first")
    db.delete(row)
    db.commit()
    remove_dynamic(type_id)
    rt.hub.broadcast_sync("device_type_removed", {"type": type_id})
    return {"ok": True}


@router.post("/device-types/generate")
def generate_device_type(body: dict, request: Request,
                         user: User = Depends(require_owner), db=Depends(get_db)):
    """Рівень 3: опис природною мовою → LLM-чернетка маніфеста.

    Завжди повертає чернетку БЕЗ збереження: фронт показує превью, користувач
    підтверджує → POST /import (той самий детермінований валідатор).
    LLM офлайн/помилка → 503 з fallback:'manual' — ручна JSON-форма працює
    повністю (залізне правило №1)."""
    rt = request.app.state.rt
    description = str((body or {}).get("description") or "").strip()
    if not description:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["description: describe the device "
                                              "in your own words"]})
    if not rt.llm.available:
        raise HTTPException(503, {"error": "LLM_UNAVAILABLE",
                                  "fallback": "manual",
                                  "detail": "AI assistant is offline — use the JSON "
                                            "import form, it works fully without AI."})
    from ..ai.schemas import DeviceTypeDraft
    existing = sorted(set(REGISTRY))
    prompt = (
        "You design a manifest for a NEW smart home device type. The user describes "
        "it in their own words; you produce a JSON manifest draft. The device runs "
        "on GENERIC physics only: 'generic_switch' (power on/off, fixed watt draw) "
        "or 'generic_sensor' (static readings changed manually or by rules). Do NOT "
        "promise real thermal/mechanical physics.\n\n"
        "Schema:\n"
        '{"type_id":"lowercase_snake_case","display":"Human name","icon":"emoji",'
        '"physics":"generic_switch|generic_sensor","sensitive":false,'
        '"state":{"field":{"type":"enum|number|bool|string","label":"...",'
        '"values":["..."],"min":0,"max":100,"readonly":false}},'
        '"actions":{"turn_on":{"params":{}},"turn_off":{"params":{}},'
        '"set_<field>":{"params":{"<field>":<same schema as state field>}}},'
        '"telemetry":["field"],"description":"one sentence"}\n\n'
        "Rules: actions may ONLY be turn_on, turn_off, or set_<field> where the "
        "field exists in state and the param schema matches it. A switch should "
        "have state.power; a sensor should have readonly fields only. "
        f"Existing type ids (do NOT reuse): {existing}\n"
        f"User description: {description}\n"
        "Return JSON only."
    )
    try:
        draft = rt.llm.generate_json(prompt, DeviceTypeDraft)
    except Exception as e:
        raise HTTPException(503, {"error": "LLM_UNAVAILABLE", "fallback": "manual",
                                   "detail": f"AI assistant failed ({e}) — use the "
                                             "JSON import form."})
    taken = set(REGISTRY) | {r.type_id for r in db.query(DeviceType).all()}
    clean, errors = validate_manifest(draft.model_dump(), taken)
    return {"ok": clean is not None, "manifest": clean or draft.model_dump(),
            "errors": errors,
            "note": "Draft only — nothing is saved until confirmed via "
                    "POST /api/device-types/import."}
