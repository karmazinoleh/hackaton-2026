from fastapi import APIRouter, Depends, HTTPException, Request

from ..db import get_db
from ..devices import manifests, REGISTRY
from ..devices.base import validate_config_updates
from ..models import Device, EventLog, User
from ..optimizer.thermal import adjust_plan_for_draws, simulate_heat_curve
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
                 target_c: float | None = None, from_temp: float | None = None,
                 consider_draws: bool = False, ready_min: int | None = None):
    """E2 Mode Builder, кнопка «Деталі» в модалці пропозиції: як термо-девайс
    грітиметься до ready_at, якщо правило спрацює о start_min.

    Детермінований прогноз (0 токенів): дзеркало ThermalDevice._thermal_tick —
    1-хвилинні кроки, нагрів з клампом по target + охолодження Ньютона,
    ambient як у симулятора на цю хвилину доби.

    from_temp — очікувана температура НА МОМЕНТ спрацювання правила (напр.
    «повернення в eco після душу» стартує з ~65°C, а не з поточної):
    дозволяє малювати криву охолодження для follow-up операцій режиму.

    #46: consider_draws=True — прогноз враховує МАЙБУТНІ водозабори (демо-оверайди
    з панелі DEMO WATER DRAWS + заплановані якорі попиту DEMAND_SCHEDULE на дні,
    які покриває вікно): у хвилину забору віднімається змішування об'ємів
    (mix_volumes, вхідна вода = ambient). ready_min — хвилина доби «готовності»
    (ready_at з outcome пропозиції): якщо після забору target не досягається
    вчасно, повертається adjusted — детермінований перерахунок mode/target/часу
    старту (adjust_plan_for_draws), який гарантує target на момент попиту.
    Перемикач off (дефолт) — чесна «літеральна» крива 1:1 з попередньою.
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

    # #46: майбутні водозабори у вікні прогнозу — демо-оверайди (панель
    # DEMO WATER DRAWS, хвилина доби) + заплановані якорі DEMAND_SCHEDULE
    # на кожен день, який покриває вікно (дзеркало _day_sim у device_insights).
    draws_at: dict[int, float] = {}
    if consider_draws and row.type == "boiler":
        from ..optimizer.planner import _anchors_of
        for off in sorted({(int(start_min) + m) // 1440
                           for m in range(int(minutes) + 1)}):
            day = now.date() + timedelta(days=off)
            for a in _anchors_of(day):
                hh, mm = a["at"]
                draws_at[hh * 60 + mm] = float(a["liters"])
        demo_map = getattr(rt, "demo_draws", None)
        if demo_map:
            for d in demo_map.get(device_id, []):
                draws_at[int(d["min"])] = float(d["liters"])   # демо перемагає якір

    # «готовність» з outcome пропозиції: хвилина доби -> відносна хвилина вікна
    ready_rel = None
    if ready_min is not None:
        cand = (int(ready_min) - int(start_min)) % 1440
        if cand <= int(minutes):
            ready_rel = cand

    sim = simulate_heat_curve(int(minutes), int(start_min) % 1440, t, target,
                              watts, vol, ambient,
                              draws_at or None, ready_rel=ready_rel)
    points, reaches = sim["points"], sim["reaches_min"]
    draws_applied = sim["draws_applied"]
    ready_temp = sim["ready_temp_c"]
    started_below = t < target

    # #46: після заборів target не досягається вчасно -> скоригований план
    adjusted = None
    if draws_at and ready_rel is not None and ready_temp is not None \
            and ready_temp < target - 0.25 and started_below:
        watts_by_mode = {m: float(dev.config.get("watts_" + m, 2000))
                         for m in ("eco", "boost")}
        adjusted = adjust_plan_for_draws(
            int(minutes), int(start_min) % 1440, t, target, vol, ambient,
            watts_by_mode, mode, draws_at, ready_rel)

    return {"ok": True, "device": row.id, "mode": mode, "watts": watts,
            "volume_l": vol, "target_c": target, "ambient_c": round(ambient, 1),
            "current_temp_c": float(st.get("temp_c", 32.0)),
            "from_temp": float(from_temp) if from_temp is not None else None,
            "reaches_target_min": reaches, "points": points,
            "consider_draws": bool(consider_draws), "draws": draws_applied,
            "ready_min": ready_min,
            "ready_temp_c": (round(ready_temp, 2)
                             if ready_temp is not None else None),
            "ready_ok": (ready_temp >= target - 0.25
                         if ready_temp is not None else None),
            "adjusted": adjusted}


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
