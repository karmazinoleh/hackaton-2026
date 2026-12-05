"""Ядро настроїв: слоти -> конкретні девайси -> валідатор -> виконання.

Два інваріанти (AGENTS.md):
  1) жодна дія не виконується без validate_actions() з rules/validator.py
     (існування девайса/дії, параметри з маніфесту, RBAC користувача);
  2) перед активацією пишемо снапшот «відкатних» дій — deactivate повертає
     домів у стан «до настрою» детерміновано, без LLM.
"""
from sqlalchemy.orm import Session

from ..devices import REGISTRY
from ..models import Device, Mood, MoodExecution, Room
from ..rules.validator import _check_params, validate_actions

# слот -> тип девайса (расширюється новими файлами devices/, не кодом тут)
SLOTS = {
    "lights": "light",
    "music": "speaker",
    "drink": "coffee",
    "movie": "tv",
}


# ---------- шаблони дій слотів ----------

def _slot_actions(item: dict) -> list[tuple[str, dict]] | None:
    """Переводить params слоту у шаблон дій типу девайса [(action, params)].

    None = невідомий слот (помилка валідації)."""
    slot = item.get("slot")
    p = dict(item.get("params") or {})
    if slot == "lights":
        acts = [("turn_on", {})]
        if "brightness" in p:
            acts.append(("set_brightness", {"brightness": p["brightness"]}))
        if "color" in p:
            acts.append(("set_color", {"color": p["color"]}))
        return acts
    if slot == "music":
        return [("play_music", {"track": str(p.get("track", "")),
                                "volume": p.get("volume", 35)})]
    if slot == "drink":
        return [("brew", {"drink": p.get("drink", "espresso"),
                          "minutes": p.get("minutes", 8)})]
    if slot == "movie":
        return [("play_movie", {"title": str(p.get("title", ""))})]
    return None


def validate_items(db: Session, items: list[dict]) -> tuple[bool, list[str]]:
    """Структурна валідація слотів настрою (НЕ залежить від наявних девайсів):
    слот існує, params відповідають маніфестам типу, трек/фільм непорожні."""
    errors: list[str] = []
    for i, item in enumerate(items or []):
        pre = f"items[{i}]"
        slot = item.get("slot")
        acts = _slot_actions(item)
        if acts is None:
            errors.append(f"{pre}: unknown slot '{slot}' (available: {', '.join(SLOTS)})")
            continue
        cls = REGISTRY[SLOTS[slot]]
        for action, params in acts:
            spec = cls.manifest["actions"][action]
            _check_params(spec.get("params"), params, errors, f"{pre}.{slot}.{action}")
        if slot in ("music", "movie") and not str(
                (item.get("params") or {}).get("track" if slot == "music" else "title",
                                               "")).strip():
            errors.append(f"{pre}.{slot}: a non-empty name is required "
                          "('track' for music, 'title' for movie)")
    return len(errors) == 0, errors


# ---------- резолвер ----------

def _rooms_matching(db: Session, room_hint: str) -> list[Room]:
    hint = (room_hint or "").strip().lower()
    if not hint:
        return []
    out = []
    for r in db.query(Room).all():
        if hint in r.name.lower() or r.name.lower() in hint:
            out.append(r)
    return out


def resolve(db: Session, items: list[dict]) -> tuple[list[dict], list[str]]:
    """Слоти -> конкретні дії [{device, action, params}] + список нотаток.

    Семантика світла: слот lights задає СВІТЛОДІЙ ВСЬОГО ДОМУ — кімнати
    з room_hint отримують запитаний вигляд, а світло ПОЗА межами слоту
    (зараз увімкнене) вимикається. Тому «Різдво» (Living Room) не лишає
    спаленою спальню, яку хтось вмикав раніше. Слот без room_hint = весь
    дім (вимикати нічого). Настрій без слоту lights світло взагалі не чіпає.

    Нотатки (не помилки): чому слот пропущено — немає девайса потрібного
    типу / кімната не знайдена. Далі кожна дія іде у validate_actions."""
    actions: list[dict] = []
    notes: list[str] = []
    lights_scope: set[int] = set()        # кімнати, охоплені слотами lights
    lights_whole = False                  # хоч один слот lights на весь дім -> вимикати нічого
    for item in items or []:
        slot = item.get("slot")
        acts = _slot_actions(item)
        if acts is None:
            continue  # validate_items вже скасував збереження таких настроїв
        rows = db.query(Device).filter(Device.type == SLOTS[slot])
        rooms = _rooms_matching(db, item.get("room_hint") or "")
        if item.get("room_hint"):
            if rooms:
                rows = rows.filter(Device.room_id.in_([r.id for r in rooms]))
                if slot == "lights":
                    lights_scope |= {r.id for r in rooms}
            else:
                notes.append(f"Slot {slot}: room '{item['room_hint']}' was not found; "
                             "applying to all rooms.")
                if slot == "lights":
                    lights_whole = True   # неспівпадіння = весь дім
        elif slot == "lights":
            lights_whole = True           # слот без кімнати = весь дім
        rows = rows.all()
        if not rows:
            disp = REGISTRY[SLOTS[slot]].display
            notes.append(f"Slot {slot}: no {disp} device is available in this home; skipped.")
            continue
        for action, params in acts:
            for row in rows:
                actions.append({"device": row.id, "action": action, "params": params})

    # світло поза межами настрою (лише якщо ВСІ слоти lights охоплюють конкретні кімнати)
    if not lights_whole and lights_scope:
        turned_off: list[str] = []
        for row in db.query(Device).filter(Device.type == "light").all():
            if row.room_id in lights_scope:
                continue
            if (row.state or {}).get("power") != "on":
                continue  # і так вимкнене — не пишемо дубль-дію в журнал
            actions.append({"device": row.id, "action": "turn_off", "params": {}})
            turned_off.append(row.name)
        if turned_off:
            notes.append("Lights outside the mood were turned off: " + ", ".join(turned_off))
    return actions, notes


# ---------- снапшот для відкату ----------

def _restore_action(dev_id: str, dtype: str, st: dict) -> dict | None:
    """Одна «відкатна» дія, що повертає девайс у стан st (якщо можливо).

    Кава не відваровується — напій не чіпаємо."""
    if dtype == "light":
        if st.get("power") != "on":
            return {"device": dev_id, "action": "turn_off", "params": {}}
        return None  # on-стан відновлюємо ланцюжком у _snapshot_actions
    if dtype == "speaker":
        if st.get("playing"):
            return {"device": dev_id, "action": "play_music",
                    "params": {"track": st.get("track", ""), "volume": st.get("volume", 35)}}
        return {"device": dev_id, "action": "stop", "params": {}}
    if dtype == "tv":
        if st.get("playing"):
            return {"device": dev_id, "action": "play_movie",
                    "params": {"title": st.get("title", "")}}
        return {"device": dev_id, "action": "turn_off", "params": {}}
    return None


def _snapshot_actions(db: Session, device_ids: list[str]) -> list[dict]:
    """Ланцюжок дій, що відтворює ПОТОЧНІ стани девайсів (для deactivate)."""
    out: list[dict] = []
    for dev_id in device_ids:
        row = db.query(Device).get(dev_id)
        if not row or row.type not in REGISTRY:
            continue
        st = row.state or {}
        if row.type == "light" and st.get("power") == "on":
            out.append({"device": dev_id, "action": "turn_on", "params": {}})
            if "brightness" in st:
                out.append({"device": dev_id, "action": "set_brightness",
                            "params": {"brightness": st["brightness"]}})
            if st.get("color"):
                out.append({"device": dev_id, "action": "set_color",
                            "params": {"color": st["color"]}})
            continue
        act = _restore_action(dev_id, row.type, st)
        if act:
            out.append(act)
    return out


# ---------- активація / відкат ----------

def activate(db: Session, rt, user, mood: Mood) -> dict:
    """Вмикає настрій: (1) відкат попереднього активного, (2) снапшот,
    (3) резолв слотів, (4) валідація дій через validator, (5) виконання."""
    now = rt.clock.now()
    active = (db.query(Mood).filter(Mood.is_active.is_(True), Mood.id != mood.id)
              .first())
    if active:
        _restore(db, rt, user, active)  # чесно повертаємо стан «до» старого настрою

    actions, notes = resolve(db, mood.items)
    per_action = validate_actions(db, actions, user)

    # снапшот лише для девайсів, які РЕАЛЬНО змінемо (недозволені не чіпаємо)
    will_change = list(dict.fromkeys(
        a["device"] for a, errs in zip(actions, per_action) if not errs))
    snapshot = {"at": now.isoformat(),
                "actions": _snapshot_actions(db, will_change)} if will_change else None

    applied, skipped = [], []
    for a, errs in zip(actions, per_action):
        if errs:
            skipped.append({**a, "errors": errs})
            continue
        if a["device"] not in rt.engine.devices:
            skipped.append({**a, "errors": ["Device is not loaded in the engine."]})
            continue
        rt.engine.do_action(a["device"], a["action"], a["params"], now, source="user")
        applied.append(a)

    mood.is_active = True
    mood.snapshot = snapshot
    status = "executed" if not skipped else "partial"
    db.add(MoodExecution(ts=now, mood_id=mood.id, user_id=user.id, status=status,
                         applied=applied, skipped=skipped))
    db.commit()
    rt.hub.broadcast_sync("mood_changed", {
        "id": mood.id, "name": mood.name, "icon": mood.icon, "is_active": True,
        "status": status, "by": user.display_name})
    return {"ok": True, "status": status, "mood": mood.name,
            "applied": applied, "skipped": skipped, "notes": notes}


def deactivate(db: Session, rt, user) -> dict:
    """Вимикає активний настрій і повертає збережений снапшот станів."""
    mood = db.query(Mood).filter(Mood.is_active.is_(True)).first()
    if not mood:
        return {"ok": False, "error": "No active mood."}
    res = _restore(db, rt, user, mood)
    rt.hub.broadcast_sync("mood_changed", {
        "id": mood.id, "name": mood.name, "icon": mood.icon, "is_active": False,
        "by": user.display_name})
    res["mood"] = mood.name
    return res


def _restore(db: Session, rt, user, mood: Mood) -> dict:
    """Застосовує снапшот-відкат (кожна дія — теж через валідатор+RBAC)."""
    now = rt.clock.now()
    actions = (mood.snapshot or {}).get("actions", [])
    per_action = validate_actions(db, actions, user)
    applied, skipped = [], []
    for a, errs in zip(actions, per_action):
        if errs:
            skipped.append({**a, "errors": errs})
            continue
        if a["device"] not in rt.engine.devices:
            skipped.append({**a, "errors": ["Device is not loaded in the engine."]})
            continue
        rt.engine.do_action(a["device"], a["action"], a["params"], now, source="system")
        applied.append(a)
    mood.is_active = False
    mood.snapshot = None
    db.add(MoodExecution(ts=now, mood_id=mood.id, user_id=user.id, status="restored",
                         applied=applied, skipped=skipped))
    db.commit()
    return {"ok": True, "status": "restored", "applied": applied, "skipped": skipped}
