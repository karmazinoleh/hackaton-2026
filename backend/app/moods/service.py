"""Ядро настроїв: слоти -> конкретні девайси -> валідатор -> виконання.

Два інваріанти (AGENTS.md):
  1) жодна дія не виконується без validate_actions() з rules/validator.py
     (існування девайса/дії, параметри з маніфесту, RBAC користувача);
  2) перед активацією пишемо снапшот «відкатних» дій — deactivate повертає
     домів у стан «до настрою» детерміновано, без LLM.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from ..devices import REGISTRY
from ..models import Device, Mood, MoodExecution, Room, User
from ..rules.validator import _check_params, validate_actions

# слот -> тип девайса (розширюється новими файлами devices/, не кодом тут)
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
    """Структурна валідація слотів настрою на збереженні:
    слот існує, params відповідають маніфестам типу, трек/фільм непорожні,
    явний вибір девайсів (item["devices"]) валідний — кожен id існує і має
    тип слота (чесно відмовляємо при збереженні; пізніше видалений девайс
    чесно пропускається резолвером при активації)."""
    errors: list[str] = []
    for i, item in enumerate(items or []):
        pre = f"items[{i}]"
        slot = item.get("slot")
        acts = _slot_actions(item)
        if acts is None:
            errors.append(f"{pre}: невідомий слот '{slot}' (доступні: {', '.join(SLOTS)})")
            continue
        cls = REGISTRY[SLOTS[slot]]
        for action, params in acts:
            spec = cls.manifest["actions"][action]
            _check_params(spec.get("params"), params, errors, f"{pre}.{slot}.{action}")
        if slot in ("music", "movie") and not str(
                (item.get("params") or {}).get("track" if slot == "music" else "title",
                                               "")).strip():
            errors.append(f"{pre}.{slot}: потрібна непорожня назва "
                          f"('track' для music, 'title' для movie)")
        for dev_id in (item.get("devices") or []):
            row = db.query(Device).get(str(dev_id))
            if not row:
                errors.append(f"{pre}.devices: девайс '{dev_id}' не існує в БД")
            elif row.type != SLOTS[slot]:
                errors.append(f"{pre}.devices: '{dev_id}' має тип '{row.type}', "
                              f"а слоту {slot} потрібен '{SLOTS[slot]}'")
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

    R11 — явний вибір девайсів (item["devices"]): резолвер НЕ підмінює вибір
    користувача — дії застосовуються саме до вибраних девайсів (усі доступні
    з вибраних). Якщо вибраний девайс зник/змінив тип — він чесно пропускається
    з нотаткою; якщо жоден з вибраних недоступний — резолвер падає до першого
    доступного девайса типу (в межах room_hint, якщо вона задана) з нотаткою.

    Без явного вибору — як раніше: всі девайси типу в межах room_hint.

    Семантика світла: слот lights задає СВІТЛОДІЙ ВСЬОГО ДОМУ — кімнати,
    охоплені слотами lights (з room_hint або з явного вибору), отримують
    запитаний вигляд, а світло ПОЗА межами слоту (зараз увімкнене)
    вимикається. Слот без кімнати/вибору = весь дім (вимикати нічого).
    Настрій без слоту lights світло взагалі не чіпає.

    Нотатки (не помилки): чому слот пропущено. Далі кожна дія іде у
    validate_actions."""
    actions: list[dict] = []
    notes: list[str] = []
    lights_scope: set[int] = set()        # кімнати, охоплені слотами lights
    lights_whole = False                  # хоч один слот lights на весь дім -> вимикати нічого
    for item in items or []:
        slot = item.get("slot")
        acts = _slot_actions(item)
        if acts is None:
            continue  # validate_items вже скасував збереження таких настроїв
        dtype = SLOTS[slot]
        disp = REGISTRY[dtype].display
        hint = item.get("room_hint") or ""
        rooms = _rooms_matching(db, hint)
        selected = [str(d) for d in (item.get("devices") or []) if str(d).strip()]

        rows: list[Device] = []
        if selected:
            picked = db.query(Device).filter(Device.id.in_(selected)).all()
            ok = [r for r in picked if r.type == dtype]
            bad = [r for r in picked if r.type != dtype]
            vanished = [d for d in selected if d not in {r.id for r in picked}]
            if bad or vanished:
                names = [f"{r.id} ({r.name}, тип {r.type})" for r in bad] + \
                        [f"{d} (видалений)" for d in vanished]
                notes.append(f"слот {slot}: вибрані девайси недоступні: "
                             f"{', '.join(names)}")
            if ok:
                rows = ok
                if slot == "lights":
                    lights_scope |= {r.room_id for r in ok}
            else:
                # вибір повністю недоступний -> чесний fallback до першого
                # доступного девайса типу (в межах room_hint, якщо задана)
                q = db.query(Device).filter(Device.type == dtype)
                if hint and rooms:
                    q = q.filter(Device.room_id.in_([r.id for r in rooms]))
                row = q.first()
                if not row:
                    notes.append(f"слот {slot}: жоден вибраний девайс недоступний, "
                                 f"доступних «{disp}» у домі немає — пропущено")
                    continue
                notes.append(f"слот {slot}: вибрані недоступні — узято перший "
                             f"доступний «{row.name}» ({row.id})")
                rows = [row]
                if slot == "lights":
                    lights_scope.add(row.room_id)
        elif hint:
            if rooms:
                rows = db.query(Device).filter(
                    Device.type == dtype,
                    Device.room_id.in_([r.id for r in rooms])).all()
                if slot == "lights":
                    lights_scope |= {r.id for r in rooms}
            else:
                notes.append(f"слот {slot}: кімната '{hint}' не знайдена "
                             f"— застосовуємо до всіх кімнат")
                rows = db.query(Device).filter(Device.type == dtype).all()
                if slot == "lights":
                    lights_whole = True   # неспівпадіння = весь дім
        else:
            rows = db.query(Device).filter(Device.type == dtype).all()
            if slot == "lights":
                lights_whole = True           # слот без кімнати = весь дім

        if not rows:
            notes.append(f"слот {slot}: у домі немає девайса «{disp}» — пропущено")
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
            notes.append("світло поза межами настрою вимкнено: " + ", ".join(turned_off))
    return actions, notes


# ---------- снапшот для відкату ----------

def _undo_chain(dtype: str, st: dict) -> list[tuple[str, dict]]:
    """Ланцюжок дій, що відтворює стан st з МАНІФЕСТУ типу (без хардкоду типів).

    power -> turn_on/turn_off; решта записуваних полів -> дія, у якої є
    рівно один параметр з тим самим імʼям (mode->set_mode, target_c->
    set_target, brightness->set_brightness, color->set_color, ...).
    Поля, для яких такої дії нема (brewing, playing...), чесно не
    відновлюються — незворотні процеси не «скасовуються»."""
    cls = REGISTRY[dtype]
    state_spec = cls.manifest.get("state") or {}
    actions_spec = cls.manifest.get("actions") or {}
    out: list[tuple[str, dict]] = []
    if "power" in state_spec and st.get("power") is not None:
        # вимкнений девайс — лише turn_off (решта полів не має сенсу)
        if st.get("power") != "on":
            return [("turn_off", {})]
        if "turn_on" in actions_spec:
            out.append(("turn_on", {}))
        elif "play_music" in actions_spec:
            out.append(("play_music", {"track": st.get("track", ""),
                                       "volume": st.get("volume", 35)}))
    for field, spec in state_spec.items():
        if field == "power" or spec.get("readonly") or field not in st:
            continue
        for act_name, act_spec in actions_spec.items():
            keys = list((act_spec.get("params") or {}).keys())
            if keys == [field]:
                out.append((act_name, {field: st[field]}))
                break
    return out


def _snapshot_actions(db: Session, device_ids: list[str]) -> list[dict]:
    """Ланцюжок дій, що відтворює ПОТОЧНІ стани девайсів (для deactivate).

    Світло/розетки/бойлери/обігрівачі — з маніфестів (generic-ланцюжок);
    колонка/ТВ — спеціальні випадки (грати далі або вимкнути)."""
    out: list[dict] = []
    for dev_id in device_ids:
        row = db.query(Device).get(dev_id)
        if not row or row.type not in REGISTRY:
            continue
        st = row.state or {}
        if row.type == "speaker":
            if st.get("playing"):
                out.append({"device": dev_id, "action": "play_music",
                            "params": {"track": st.get("track", ""),
                                       "volume": st.get("volume", 35)}})
            else:
                out.append({"device": dev_id, "action": "stop", "params": {}})
            continue
        if row.type == "tv":
            if st.get("playing"):
                out.append({"device": dev_id, "action": "play_movie",
                            "params": {"title": st.get("title", "")}})
            else:
                out.append({"device": dev_id, "action": "turn_off", "params": {}})
            continue
        for action, params in _undo_chain(row.type, st):
            out.append({"device": dev_id, "action": action, "params": params})
    return out


# ---------- пропозиції ШІ (R11b): спільна валідація тіла настрою ----------

def validate_mood_payload(db: Session, user: User, payload: dict,
                          now: datetime) -> tuple[dict, list[str]]:
    """Валідація тіла настрою СПІЛЬНИМ ядром (з чату/пропозиції ШІ/чернетки):
    слоти + явні девайси, дії-наслідки через validator.validate_actions
    (маніфести + RBAC користувача), розклад через scheduler.parse_schedule.
    Повертає (нормалізований payload, errors). Нічого не пише в БД."""
    from ..rules.validator import validate_actions
    from .scheduler import parse_schedule
    errors: list[str] = []
    items = payload.get("items") or []
    _, errs = validate_items(db, items)
    errors.extend(errs)
    actions = [dict(a) for a in (payload.get("actions") or [])]
    for i, errs in enumerate(validate_actions(db, actions, user)):
        errors.extend(f"actions[{i}]: {e}" for e in errs)
    schedule, sc_errors = parse_schedule(payload.get("schedule"), now)
    errors.extend(sc_errors)
    normalized = {
        "name": str(payload.get("name", "Настрій"))[:64],
        "icon": str(payload.get("icon", "✨"))[:16],
        "description": str(payload.get("description", ""))[:256],
        "items": items,
        "actions": actions,
        "schedule": schedule,
    }
    return normalized, errors


def create_mood_from_payload(db: Session, user, payload: dict,
                             now: datetime, origin: str = "ai") -> "Mood":
    """Створює настрій з ПЕРЕВІРЕНОГО payload (викликається з accept-пропозиції
    та зі збереження чернетки — вже після validate_mood_payload)."""
    m = Mood(name=payload["name"], icon=payload["icon"],
             description=payload["description"], items=payload["items"],
             actions=payload["actions"], schedule=payload["schedule"],
             origin=origin, created_by=user.id, is_active=False, created=now)
    db.add(m)
    db.commit()
    return m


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
    # R11: дії-наслідки настрою (формат правил) — теж у спільний потік валідації
    extra = [dict(a) for a in (mood.actions or [])]
    if extra:
        actions.extend(extra)
        notes.append(f"дій-наслідків настрою: {len(extra)}")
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
            skipped.append({**a, "errors": ["девайс не завантажений у рушій"]})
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
        return {"ok": False, "error": "немає активного настрою"}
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
            skipped.append({**a, "errors": ["девайс не завантажений у рушій"]})
            continue
        rt.engine.do_action(a["device"], a["action"], a["params"], now, source="system")
        applied.append(a)
    mood.is_active = False
    mood.snapshot = None
    db.add(MoodExecution(ts=now, mood_id=mood.id, user_id=user.id, status="restored",
                         applied=applied, skipped=skipped))
    db.commit()
    return {"ok": True, "status": "restored", "applied": applied, "skipped": skipped}
