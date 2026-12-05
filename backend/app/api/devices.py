from fastapi import APIRouter, Depends, HTTPException, Request

from ..db import get_db
from ..devices import manifests, REGISTRY
from ..devices.base import validate_config_updates
from ..models import Device, EventLog, User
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
            "state": dict(row.state), "config": dict(row.config or {}),
            "settings": cap.get("settings", {}), "capability": cap}


@router.patch("/devices/{device_id}/config")
def device_config(device_id: str, body: dict, request: Request,
                  user: User = Depends(get_current_user), db=Depends(get_db)):
    """Кастомізація фіч девайса (A7): значення перевіряються за секцією
    'settings' маніфесту, застосовуються ЖИВИМ екземпляру у рушії + персист."""
    rt = request.app.state.rt
    row = db.query(Device).get(device_id)
    if not row:
        raise HTTPException(404, "device not found")
    if row.type not in REGISTRY:
        raise HTTPException(400, "unknown device type")
    if not has_perm(db, user.id, f"device:{device_id}", "control"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не має "
                                 f"права 'control' на {device_id}")
    schema = REGISTRY[row.type].manifest.get("settings") or {}
    if not schema:
        raise HTTPException(400, f"тип '{row.type}' не має налаштовуваних фіч")
    if not isinstance(body, dict) or not body:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                  "errors": ["очікується JSON-об'єкт з налаштуваннями"]})
    clean, errors = validate_config_updates(REGISTRY[row.type].manifest, body)
    if errors:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    row.config = {**(row.config or {}), **clean}
    now = rt.clock.now()
    db.add(EventLog(ts=now, device_id=device_id, kind="config",
                    payload={"updated": clean}, source="user"))
    db.commit()
    # живе застосування екземпляру у рушії (без перезавантаження)
    dev = rt.engine.devices.get(device_id)
    if dev is not None:
        dev.config.update(clean)
    rt.hub.broadcast_sync("device_config", {"id": device_id,
                                            "config": dict(row.config)})
    return {"ok": True, "id": device_id, "config": dict(row.config)}


@router.post("/devices/{device_id}/reset-config")
def device_reset_config(device_id: str, request: Request,
                        user: User = Depends(get_current_user), db=Depends(get_db)):
    """Скинути кастомізацію до заводських defaults.config з маніфесту."""
    rt = request.app.state.rt
    row = db.query(Device).get(device_id)
    if not row:
        raise HTTPException(404, "device not found")
    if row.type not in REGISTRY:
        raise HTTPException(400, "unknown device type")
    if not has_perm(db, user.id, f"device:{device_id}", "control"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' не має "
                                 f"права 'control' на {device_id}")
    defaults = (REGISTRY[row.type].manifest.get("defaults", {}) or {}).get("config", {})
    row.config = dict(defaults)
    now = rt.clock.now()
    db.add(EventLog(ts=now, device_id=device_id, kind="config",
                    payload={"reset": True}, source="user"))
    db.commit()
    dev = rt.engine.devices.get(device_id)
    if dev is not None:
        dev.config = dict(defaults)
    rt.hub.broadcast_sync("device_config", {"id": device_id,
                                            "config": dict(row.config)})
    return {"ok": True, "id": device_id, "config": dict(row.config)}


@router.get("/devices/{device_id}/heat-preview")
def heat_preview(device_id: str, request: Request, db=Depends(get_db),
                 mode: str = "boost", start_min: int = 0, minutes: int = 180,
                 target_c: float | None = None, from_temp: float | None = None):
    """E2 Mode Builder, кнопка «Деталі» в модалці пропозиції: як термо-девайс
    грітиметься до ready_at, якщо правило спрацює о start_min.

    Детермінований прогноз (0 токенів): дзеркало ThermalDevice._thermal_tick —
    1-хвилинні кроки, нагрів з клампом по target + охолодження Ньютона,
    ambient як у симулятора на цю хвилину доби.

    from_temp — очікувана температура НА МОМЕНТ спрацювання правила (напр.
    «повернення в eco після душу» стартує з ~65°C, а не з поточної):
    дозволяє малювати криву охолодження для follow-up операцій режиму.
    """
    from datetime import timedelta

    rt = request.app.state.rt
    row = db.query(Device).get(device_id)
    if not row or row.type not in ("boiler", "heater"):
        raise HTTPException(404, "Heat preview is only available for thermal devices (boiler/heater).")
    if mode not in ("eco", "boost"):
        raise HTTPException(400, "Mode must be eco or boost.")
    dev = rt.engine.devices[row.id]          # живий інстанс: актуальний temp_c
    st = dict(dev.state)
    target = float(target_c if target_c is not None
                   else st.get("target_c", 55))
    watts = float(dev.config.get("watts_" + mode, 2000))
    vol = float(dev.config.get("volume_l", 80))
    now = rt.clock.now()
    ambient = rt.engine.ambient(now.replace(hour=0, minute=0, second=0,
                                            microsecond=0)
                                + timedelta(minutes=int(start_min)))
    t = float(from_temp if from_temp is not None else st.get("temp_c", 32.0))
    started_below = t < target
    points = [{"min": 0, "temp_c": round(t, 2)}]
    reaches = None
    k = 0.05 / 60.0
    gain = watts * 60.0 / (4186.0 * vol)
    for m in range(1, int(minutes) + 1):
        if t < target:                       # дзеркало тіку: кламп + холод
            t = min(target, t + gain)
        t = ambient + (t - ambient) * (1 - k)
        # «до цілі» має сенс лише якщо стартували ЗНИЗУ (інакше це охолодження)
        if started_below and reaches is None and t >= target - 0.1:
            reaches = m
        if m % 5 == 0 or m == int(minutes):
            points.append({"min": m, "temp_c": round(t, 2)})
    return {"ok": True, "device": row.id, "mode": mode, "watts": watts,
            "volume_l": vol, "target_c": target, "ambient_c": round(ambient, 1),
            "current_temp_c": float(st.get("temp_c", 32.0)),
            "from_temp": float(from_temp) if from_temp is not None else None,
            "reaches_target_min": reaches, "points": points}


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
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 f"permission '{need}' for '{device_id}'.")
    state = rt.engine.do_action(device_id, action, params, rt.clock.now(), source="user")
    return {"ok": True, "state": state}
