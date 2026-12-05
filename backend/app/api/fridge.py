"""API розумного холодильника (A6): каталог, інвентар, скан, страви.

Сканер — фізичний (QR на самому холодильнику): він POST-ить код сюди.
Права: read -> дивитись інвентар/страви; control -> сканувати/прибирати/
генерувати пропозиції. Гість без прав отримує 403 (демо RBAC).
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from ..db import get_db
from ..fridge import FOOD_CATALOG, inventory, remove_item, scan_item, sweep_expiry
from ..ai.fridge_chef import SLOT_LABELS, generate_meals, get_meals, slot_for
from ..models import Device, User
from ..security.deps import get_current_user
from ..security.rbac import has_perm

router = APIRouter(prefix="/api/fridge", tags=["fridge"])


def _fridge(db, device_id: str) -> Device:
    row = db.query(Device).get(device_id)
    if not row or row.type != "smart_fridge":
        raise HTTPException(404, "smart_fridge device not found")
    return row


def _require(db, user: User, device_id: str, action: str) -> None:
    if not has_perm(db, user.id, f"device:{device_id}", action):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' lacks the "
                                 f"'{action}' permission on {device_id}")


@router.get("/{device_id}/catalog")
def catalog(device_id: str, user: User = Depends(get_current_user),
            db=Depends(get_db)):
    _fridge(db, device_id)
    _require(db, user, device_id, "read")
    return {"items": FOOD_CATALOG}


@router.get("/{device_id}/inventory")
def get_inventory(device_id: str, request: Request,
                  user: User = Depends(get_current_user), db=Depends(get_db),
                  history: bool = False):
    _fridge(db, device_id)
    _require(db, user, device_id, "read")
    now = request.app.state.rt.clock.now()
    items = inventory(db, device_id, now, include_history=history)
    return {"device_id": device_id, "now": now.isoformat(), "items": items,
            "expiring_soon": [i["name"] for i in items if i["expires_soon"]],
            "expired_count": sum(1 for i in items if i["status"] == "expired")}


@router.post("/{device_id}/scan")
def post_scan(device_id: str, body: dict, request: Request,
              user: User = Depends(get_current_user), db=Depends(get_db)):
    _fridge(db, device_id)
    _require(db, user, device_id, "control")
    rt = request.app.state.rt
    now = rt.clock.now()
    code, qty = (body.get("code") or "").strip(), body.get("qty", 1)
    if not code:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["code: product QR code is required"]})
    try:
        item = scan_item(db, device_id, code, qty, now)
    except KeyError:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": [f"Unknown QR code: '{code}' — "
                                             "no such product in the catalog"]})
    rt.hub.broadcast_sync("fridge_inventory", {"device_id": device_id,
                                               "scanned": item["name"]})
    return {"ok": True, "item": item}


@router.post("/{device_id}/remove")
def post_remove(device_id: str, body: dict, request: Request,
                user: User = Depends(get_current_user), db=Depends(get_db)):
    _fridge(db, device_id)
    _require(db, user, device_id, "control")
    rt = request.app.state.rt
    now = rt.clock.now()
    code = (body.get("code") or "").strip()
    if not code:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["code: product code is required"]})
    try:
        item = remove_item(db, device_id, code, body.get("qty"),
                           body.get("status", "consumed"), now)
    except KeyError:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": [f"'{code}' is not in the fridge"]})
    rt.hub.broadcast_sync("fridge_inventory", {"device_id": device_id,
                                              "removed": item["name"]})
    return {"ok": True, "item": item}


@router.get("/{device_id}/meals")
def get_fridge_meals(device_id: str, request: Request,
                     user: User = Depends(get_current_user), db=Depends(get_db),
                     slot: str | None = None):
    _fridge(db, device_id)
    _require(db, user, device_id, "read")
    now = request.app.state.rt.clock.now()
    cur = slot_for(now)
    return {"device_id": device_id, "now": now.isoformat(),
            "slot": cur, "slot_label": SLOT_LABELS[cur],
            "meals": get_meals(db, device_id, now, slot or cur)}


@router.post("/{device_id}/meals/generate")
def post_generate(device_id: str, request: Request,
                  user: User = Depends(get_current_user), db=Depends(get_db)):
    _fridge(db, device_id)
    _require(db, user, device_id, "control")
    rt = request.app.state.rt
    now = rt.clock.now()
    meals = generate_meals(db, rt.llm, device_id, now)
    rt.hub.broadcast_sync("fridge_meals", {"device_id": device_id,
                                            "count": len(meals)})
    slot = slot_for(now)
    return {"ok": True, "slot": slot, "slot_label": SLOT_LABELS[slot],
            "meals": meals}
