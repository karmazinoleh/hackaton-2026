from fastapi import APIRouter, Depends, HTTPException, Request

from ..db import get_db
from ..devices import manifests, REGISTRY
from ..models import Device, User
from ..security.deps import get_current_user
from ..security.rbac import can_run_action, has_perm

router = APIRouter(prefix="/api", tags=["devices"])


@router.get("/rooms")
def rooms(request: Request, db=Depends(get_db)):
    rt = request.app.state.rt
    snap = rt.engine.snapshot()
    for room in snap["rooms"]:
        for d in room["devices"]:
            m = REGISTRY[d["type"]].capability() if d["type"] in REGISTRY else {}
            d["actions"] = m.get("actions", {})
    return snap


@router.get("/devices/manifests")
def device_manifests():
    return manifests()


@router.get("/devices/{device_id}")
def device_state(device_id: str, db=Depends(get_db)):
    row = db.query(Device).get(device_id)
    if not row:
        raise HTTPException(404, "device not found")
    cap = REGISTRY[row.type].capability() if row.type in REGISTRY else {}
    return {"id": row.id, "name": row.name, "type": row.type, "room_id": row.room_id,
            "state": dict(row.state), "capability": cap}


@router.post("/devices/{device_id}/action")
def device_action(device_id: str, body: dict, request: Request,
                  user: User = Depends(get_current_user), db=Depends(get_db)):
    rt = request.app.state.rt
    row = db.query(Device).get(device_id)
    if not row:
        raise HTTPException(404, "device not found")
    if row.type not in REGISTRY:
        raise HTTPException(400, "unknown device type")
    action, params = body.get("action", ""), body.get("params") or {}
    cap = REGISTRY[row.type].capability()
    if action not in cap.get("actions", {}):
        raise HTTPException(400, f"unknown action '{action}' for {row.type}")
    # ДВА рубежі RBAC: дозвіл дії + гранулярні вимоги (напр. unlock)
    need = cap["actions"][action].get("requires", "control")
    if not has_perm(db, user.id, f"device:{device_id}", need):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не має права "
                                 f"'{need}' на '{device_id}'")
    state = rt.engine.do_action(device_id, action, params, rt.clock.now(), source="user")
    return {"ok": True, "state": state}
