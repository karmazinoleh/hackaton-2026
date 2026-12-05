"""Інструменти чату: КОЖЕН перевіряє RBAC на рівні бекенду.

Два рубежі: (1) у system-prompt потрапляють лише дозволені цьому користувачеві
девайси/дії; (2) handler перевіряє право ще раз при виклику — модель не може
обійти бекенд, навіть якщо галюцинує виклик забороненого інструмента.
"""
from sqlalchemy.orm import Session

from ..models import (Device, EventLog, HabitProposal, ProviderPlan, Rule,
                      RuleExecution, User, CalendarEvent, Mood, SavingsLog,
                      ResourceUsage, RuleProposal)
from ..security.rbac import (can_run_action, has_perm, perm_summary)
from ..devices import REGISTRY

from datetime import timedelta

TOOLS = []


def tool(name: str, description: str, params: str):
    def deco(fn):
        TOOLS.append({"name": name, "description": description, "params": params,
                      "handler": fn})
        return fn
    return deco


def allowed_devices(db: Session, user: User) -> list[dict]:
    out = []
    for row in db.query(Device).all():
        cls = REGISTRY.get(row.type)
        if not cls:
            continue
        cap = cls.capability()
        actions = {a: spec for a, spec in cap.get("actions", {}).items()
                   if can_run_action(db, user, row.id, a, cap)}
        if actions or has_perm(db, user.id, f"device:{row.id}", "read"):
            out.append({"id": row.id, "name": row.name, "type": row.type,
                        "room_id": row.room_id, "state": dict(row.state),
                        "actions": actions, "state_schema": cap.get("state", {})})
    return out


@tool("list_devices", "List devices you are allowed to control, including their current state.", "{}")
def t_list_devices(db: Session, user: User, rt, args: dict) -> dict:
    return {"devices": allowed_devices(db, user)}


@tool("control_device",
      "Perform an action on a device this user is allowed to control.",
      '{"device_id":"light_living","action":"turn_on","params":{}}')
def t_control(db: Session, user: User, rt, args: dict) -> dict:
    row = db.query(Device).get(args.get("device_id"))
    if not row:
        return {"error": "device not found"}
    cap = REGISTRY[row.type].capability()
    if not can_run_action(db, user, row.id, args.get("action", ""), cap):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot perform "
                          f"'{args.get('action')}' on {row.id}."}
    res = rt.engine.do_action(row.id, args["action"], args.get("params") or {},
                              rt.clock.now(), source="user")
    return {"ok": True, "state": res}


@tool("move_device",
      "Track a physical relocation: the user says they MOVED a device to another "
      "room (e.g. 'I moved the heater to the bedroom'); update the home so the "
      "device shows in that room. Requires control permission on both the device "
      "and the target room. Find ids with list_devices; the room is its name or id.",
      '{"device_id":"heater_living","room":"Bedroom"}')
def t_move_device(db: Session, user: User, rt, args: dict) -> dict:
    from ..devices.inventory import InventoryError, move_device
    from ..models import Device as Dev, Room
    row = db.query(Dev).get(args.get("device_id"))
    if not row:
        return {"error": "device not found"}
    if not has_perm(db, user.id, f"device:{row.id}", "control"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot move {row.id}."}
    ref = args.get("room")
    room = None
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        room = db.get(Room, int(ref))
    if room is None:
        name = str(ref or "").strip().lower()
        rooms = db.query(Room).all()
        room = next((r for r in rooms if r.name.lower() == name), None) \
            or next((r for r in rooms if name in r.name.lower()), None)
    if room is None:
        return {"error": f"room '{ref}' not found",
                "rooms": [r.name for r in db.query(Room).all()]}
    if not has_perm(db, user.id, f"room:{room.id}", "control"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          f"permission 'control' for room {room.name}."}
    try:
        row, old_room = move_device(db, row.id, room, rt.clock.now(), source="user")
    except InventoryError as e:
        return {"error": e.message}
    inst = rt.engine.devices.get(row.id)
    if inst is not None:
        inst.room_id = row.room_id
    rt.hub.broadcast_sync("device_moved", {"id": row.id, "name": row.name,
                                           "from_room": old_room,
                                           "to_room": row.room_id,
                                           "by": user.display_name})
    return {"ok": True, "device": row.name, "now_in_room": room.name,
            "note": "The app now shows the device in its new room."}


@tool("create_rule",
      "Create an automation rule. Once created, it runs deterministically without AI. Format: "
      '{"rule":{"name":"...","type":"mandatory|dynamic",'
      '"trigger":{"kind":"time","cron":"M H * * *"},'
      '"actions":[{"device":"...","action":"...","params":{}}],'
      '"context_guard":{"expect":[{"device":"...","field":"...","op":"eq","value":"..."}]}|null}}',
      '{"rule":{...}}')
def t_create_rule(db: Session, user: User, rt, args: dict) -> dict:
    from ..rules.validator import fill_action_defaults, validate_rule
    draft = args.get("rule") or {}
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    ok, errors = validate_rule(db, draft, user)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    from ..models import Rule as RuleModel
    rule = RuleModel(
        id=_slug(draft.get("name", "rule")), name=draft.get("name", "Rule"),
        type=draft.get("type", "mandatory"), origin="user", created_by=user.id,
        trigger=draft.get("trigger", {}), conditions=draft.get("conditions", []),
        actions=draft.get("actions", []), context_guard=draft.get("context_guard"),
        validity=draft.get("validity"), mode=draft.get("mode"),
        explanation=draft.get("explanation", ""))
    db.add(rule)
    db.commit()
    rt.hub.broadcast_sync("rule_created", {"id": rule.id, "name": rule.name,
                                           "by": user.display_name})
    return {"ok": True, "rule_id": rule.id,
            "note": "Rule saved and active. Execution is deterministic and uses 0 tokens."}


@tool("propose_mode",
      "Propose a mode or rule changes based on the user's schedule. Do NOT apply "
      "changes immediately: save a proposal for the user to review in a modal with "
      "Accept/Cancel/Edit buttons. Check existing rules first; if a new request "
      "overlaps an existing rule, propose op:update instead of a duplicate op:create. "
      "Format for operations: "
      '[{"op":"create","rule":{"name":"...","type":"mandatory",'
      '"trigger":{"kind":"time","cron":"M H * * DOW"},'
      '"actions":[{"device":"...","action":"...","params":{}}],'
       '"validity":{"date":"YYYY-MM-DD"} or {"date_from":"YYYY-MM-DD",'
       '"date_to":"YYYY-MM-DD"} or omitted,'
      '"explanation":"..."},'
       '"outcome":{"ready_at":"HH:MM","goal":"Hot water ready for the shower"}}, '
      '{"op":"update","rule_id":"...","changes":{"trigger":{...},'
      '"actions":[...],"validity":{...}|null},'
      '"outcome":{"ready_at":"HH:MM","goal":"..."}}]. '
       "outcome.ready_at is WHEN THE RESULT IS READY for the user (their event time, "
       "such as a shower or arrival), not the rule trigger time; goal describes what "
       "will be ready. For preparation rules (such as heating in advance), outcome "
       "is REQUIRED. "
       "Cron field 5 is the weekday (1-5 Mon–Fri, 6 Sat, 0/7 Sun, * every day). "
       "Recurring schedules use the weekday in cron and omit validity; a one-time "
       "date-specific rule uses validity={'date':...}; a multi-day event such as a "
       "vacation uses ONE rule with validity={'date_from':...,'date_to':...} — "
       "never split a date range into per-day rules.",
      '{"name":"...","explanation":"...","operations":[...]}')
def t_propose_mode(db: Session, user: User, rt, args: dict) -> dict:
    from ..rules.proposals import validate_operations
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to create rules."}
    ops = args.get("operations") or []
    name = (args.get("name") or "Mode").strip()[:128]
    ok, errors, norm = validate_operations(db, user, ops)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors,
                "hint": "Fix the operations and call propose_mode again."}
    # фізика замість інтуїції: тригери нагріву виставляємо за термо-моделлю,
    # щоб цільова t°C була досягнута саме до outcome.ready_at
    from ..rules.proposals import fixup_heat_triggers
    fixup_heat_triggers(db, rt, norm)
    kind = "update" if all(o["op"] == "update" for o in norm) else "mode"
    p = RuleProposal(user_id=user.id, created=rt.clock.now(), kind=kind,
                     name=name, explanation=(args.get("explanation") or "")[:512],
                     operations=norm)
    db.add(p)
    db.commit()
    rt.hub.broadcast_sync("proposal_ready",
                          {"proposal_id": p.id, "name": name,
                           "kind": kind, "by": user.display_name})
    return {"ok": True, "proposal_id": p.id,
             "note": "Proposal saved and shown to the user for review. The home has "
                     "NOT changed; rules will only be applied after confirmation."}


@tool("list_rules", "List active home rules.", "{}")
def t_list_rules(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "read") and \
       not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": "ACCESS_DENIED: Rules are not available to this user."}
    rules = db.query(Rule).filter(Rule.is_active.is_(True)).all()
    return {"rules": [{"id": r.id, "name": r.name, "type": r.type, "origin": r.origin,
                       "cron": (r.trigger or {}).get("cron", "")} for r in rules]}


@tool("query_savings",
       "Home financial statistics: costs and savings for the last N days (requires "
       "access to the finance module).", '{"days":7}')
def t_savings(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:finance", "read"):
        return {"error": f"ACCESS_DENIED: Financial statistics are unavailable to "
                         f"'{user.display_name}'."}
    days = int(args.get("days", 7))
    since = rt.clock.now() - __import__("datetime").timedelta(days=days)
    usage = (db.query(ResourceUsage)
             .filter(ResourceUsage.ts >= since, ResourceUsage.device_id.is_(None)).all())
    savings = db.query(SavingsLog).filter(SavingsLog.ts >= since).all()
    return {"days": days,
            "kwh": round(sum(u.amount for u in usage if u.kind == "kwh"), 2),
            "cost_pln": round(sum(u.cost_pln for u in usage if u.kind == "kwh"), 2),
            "saved_pln": round(sum(s.saved_pln for s in savings), 2),
            "savings_events": [{"at": str(s.ts), "what": s.what,
                                "pln": s.saved_pln, "why": s.explanation}
                               for s in savings[-10:]]}


@tool("calendar_upcoming", "List upcoming events in the home calendar.", '{"hours":48}')
def t_calendar(db: Session, user: User, rt, args: dict) -> dict:
    now = rt.clock.now()
    import datetime as dtm
    events = db.query(CalendarEvent).filter(
        CalendarEvent.starts_at >= now,
        CalendarEvent.starts_at <= now + dtm.timedelta(hours=int(args.get("hours", 48)))).all()
    return {"events": [{"title": e.title, "starts_at": str(e.starts_at)} for e in events]}


@tool("fridge_inventory",
      "What is in the fridge right now: food items with quantity and days left "
      "before expiry (requires read permission on the fridge)",
      '{"device_id":"fridge_kitchen"}')
def t_fridge_inventory(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge device not found"}
    if not has_perm(db, user.id, f"device:{row.id}", "read"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' has no access "
                          f"to the fridge {row.id}"}
    from ..fridge import inventory
    items = inventory(db, row.id, rt.clock.now())
    return {"items": [{"name": i["name"], "qty": i["qty"],
                       "days_left": i["days_left"],
                       "expires_soon": i["expires_soon"],
                       "status": i["status"]} for i in items],
            "expiring_soon": [i["name"] for i in items if i["expires_soon"]]}


@tool("fridge_scan",
      "Record that a food item was placed into the fridge (QR scan from the "
      "physical scanner; requires control permission)",
      '{"device_id":"fridge_kitchen","code":"smarthome:food:milk","qty":1}')
def t_fridge_scan(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge device not found"}
    if not has_perm(db, user.id, f"device:{row.id}", "control"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot "
                          f"restock {row.id}"}
    from ..fridge import scan_item
    try:
        item = scan_item(db, row.id, args.get("code", ""),
                         args.get("qty", 1), rt.clock.now())
    except KeyError:
        return {"error": f"Unknown QR code: '{args.get('code')}'"}
    return {"ok": True, "item": item}


@tool("fridge_meals",
      "Current meal suggestions from the fridge AI chef for this time of day "
      "(no new generation; requires read permission)",
      '{"device_id":"fridge_kitchen"}')
def t_fridge_meals(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge device not found"}
    if not has_perm(db, user.id, f"device:{row.id}", "read"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' has no access "
                          f"to the fridge {row.id}"}
    from .fridge_chef import SLOT_LABELS, get_meals, slot_for
    now = rt.clock.now()
    slot = slot_for(now)
    meals = get_meals(db, row.id, now, slot)
    return {"slot": slot, "slot_label": SLOT_LABELS[slot],
            "meals": [{"title": m["title"], "ingredients": m["ingredients"],
                       "explanation": m["explanation"],
                       "uses_expiring_soon": m["uses_expiring_soon"]}
                      for m in meals]}
# ---------- Настрої (moods) ----------

def _require_moods(db: Session, user: User) -> str | None:
    if not has_perm(db, user.id, "module:moods", "control"):
        return f"ACCESS_DENIED: Home moods are unavailable to '{user.display_name}'."
    return None


def _find_mood(db: Session, ref) -> Mood | None:
    """Настрій за id або назвою (точний збіг, потім підрядок)."""
    try:
        return db.get(Mood, int(ref))
    except (TypeError, ValueError):
        pass
    ref_l = str(ref or "").strip().lower()
    rows = db.query(Mood).all()
    return (next((m for m in rows if m.name.lower() == ref_l), None)
            or next((m for m in rows if ref_l in m.name.lower()), None))


@tool("mood_on",
      "Activate a home mood by name or ID (lights, music, drink, and movie in one "
      "click). Activating a mood replaces the current one.",
      '{"name":"Christmas"}')
def t_mood_on(db: Session, user: User, rt, args: dict) -> dict:
    from ..moods import service as moods_service
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    row = _find_mood(db, args.get("name") or args.get("id"))
    if not row:
        names = [m.name for m in db.query(Mood).all()]
        return {"error": f"Mood '{args.get('name')}' was not found.",
                "available": names}
    return moods_service.activate(db, rt, user, row)


@tool("mood_off",
      "Deactivate the current mood and restore devices to their previous state.",
      "{}")
def t_mood_off(db: Session, user: User, rt, args: dict) -> dict:
    from ..moods import service as moods_service
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    return moods_service.deactivate(db, rt, user)


@tool("create_mood",
      "Create a new home mood (saved permanently and activated with mood_on). "
      "Slots: lights {color: warm_gold|candle|white|red|green|blue|purple|pink|"
      "orange|teal, brightness 1-100, room}, music {track, volume 0-100}, "
      "drink {drink: espresso|cappuccino|latte|cacao|tea, minutes 1-30}, "
      "movie {title}. Format: "
      '{"mood":{"name":"...","icon":"emoji","description":"...",'
      '"items":[{"slot":"lights","room_hint":"Living Room","params":{...}}]}}',
      '{"mood":{...}}')
def t_create_mood(db: Session, user: User, rt, args: dict) -> dict:
    from ..moods import service as moods_service
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    m = args.get("mood") or {}
    items = [{"slot": it.get("slot"), "room_hint": it.get("room_hint", ""),
              "params": it.get("params") or {}} for it in m.get("items", [])]
    ok, errors = moods_service.validate_items(db, items)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    row = Mood(name=str(m.get("name", "Mood"))[:64],
               icon=str(m.get("icon", "✨"))[:16],
               description=str(m.get("description", ""))[:256],
               items=items, origin="ai", created_by=user.id, is_active=False,
               created=rt.clock.now())
    db.add(row)
    db.commit()
    rt.hub.broadcast_sync("mood_created", {"id": row.id, "name": row.name,
                                            "by": user.display_name})
    return {"ok": True, "mood_id": row.id,
             "note": "Mood saved. Activate it with mood_on or the API. Execution is "
                     "deterministic and uses 0 tokens."}


# ---------- Статус дому / розширена телеметрія (спільно для чату і MCP-агента) ----------

@tool("home_status",
      "Whole-home status: virtual time, playback speed, total live power draw (watts), "
      "the active mood, and AI usage stats. The home runs on a VIRTUAL demo clock — "
      "interpret 'today/tomorrow' against this time.",
      "{}")
def t_home_status(db: Session, user: User, rt, args: dict) -> dict:
    mood = db.query(Mood).filter(Mood.is_active.is_(True)).first()
    total_w = sum(d.state.get("power_w", 0.0) for d in rt.engine.devices.values())
    return {"now": str(rt.clock.now()), "speed": rt.clock.speed, "fast": rt.clock.fast,
            "total_w": round(total_w, 1),
            "active_mood": mood.name if mood else None,
            "ai": rt.llm.stats()}


@tool("get_device",
      "Full details of ONE device: live state, state schema (field types and allowed "
      "enum values), and the actions THIS user is allowed to run on it. Use exact ids "
      "and parameter values from here; never invent them.",
      '{"device_id":"boiler_bath"}')
def t_get_device(db: Session, user: User, rt, args: dict) -> dict:
    row = db.query(Device).get(args.get("device_id"))
    if not row:
        return {"error": "device not found"}
    cap = REGISTRY[row.type].capability()
    actions = {a: spec for a, spec in (cap.get("actions") or {}).items()
               if can_run_action(db, user, row.id, a, cap)}
    if not actions and not has_perm(db, user.id, f"device:{row.id}", "read"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot read {row.id}."}
    return {"id": row.id, "name": row.name, "type": row.type, "room_id": row.room_id,
            "state": dict(row.state), "state_schema": cap.get("state", {}),
            "allowed_actions": actions}


@tool("device_history",
      "Recent events of one device from the home event log: manual actions, rule "
      "executions, presence changes, water draws (who/when/what).",
      '{"device_id":"boiler_bath","limit":10}')
def t_device_history(db: Session, user: User, rt, args: dict) -> dict:
    dev_id = args.get("device_id")
    row = db.query(Device).get(dev_id)
    if not row:
        return {"error": "device not found"}
    cap = REGISTRY[row.type].capability()
    allowed = (any(can_run_action(db, user, row.id, a, cap)
                   for a in (cap.get("actions") or {}))
              or has_perm(db, user.id, f"device:{row.id}", "read"))
    if not allowed:
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot read {row.id}."}
    limit = max(1, min(int(args.get("limit", 10)), 50))
    rows = (db.query(EventLog).filter(EventLog.device_id == dev_id)
            .order_by(EventLog.id.desc()).limit(limit).all())
    keep = ("what", "action", "params", "value", "presence", "by", "mode")
    return {"events": [{"ts": str(e.ts), "kind": e.kind, "source": e.source,
                        "payload": {k: v for k, v in (e.payload or {}).items()
                                    if k in keep}}
                       for e in rows]}


@tool("rule_executions",
      "Recent executions of one automation rule: executed / skipped / precheck results "
      "with timestamps and detail.",
      '{"rule_id":"rule_eco_leave","limit":10}')
def t_rule_executions(db: Session, user: User, rt, args: dict) -> dict:
    if not (has_perm(db, user.id, "module:rules", "read")
            or has_perm(db, user.id, "module:rules", "create_rule")):
        return {"error": f"ACCESS_DENIED: Rules are not available to "
                         f"'{user.display_name}'."}
    limit = max(1, min(int(args.get("limit", 10)), 50))
    rows = (db.query(RuleExecution)
            .filter(RuleExecution.rule_id == args.get("rule_id"))
            .order_by(RuleExecution.id.desc()).limit(limit).all())
    return {"executions": [{"ts": str(r.ts), "status": r.status,
                            "detail": r.detail} for r in rows]}


# ---------- Звіча (habits) ----------

@tool("list_habits",
      "AI-mined habit proposals: repeated behaviors observed in the event history, "
      "with pattern, confidence and status (pending/accepted/rejected).",
      "{}")
def t_list_habits(db: Session, user: User, rt, args: dict) -> dict:
    rows = (db.query(HabitProposal).order_by(HabitProposal.id.desc()).limit(10).all())
    return {"proposals": [{"id": p.id, "pattern": p.pattern,
                          "explanation": p.explanation, "confidence": p.confidence,
                          "status": p.status, "created": str(p.created)} for p in rows]}


@tool("accept_habit",
      "Accept a pending habit proposal as an automation rule (mandatory or dynamic). "
      "Runs the rule validator first; hallucinated devices/actions are rejected.",
      '{"habit_id":3,"as_type":"mandatory|dynamic"}')
def t_accept_habit(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to create rules."}
    p = db.get(HabitProposal, int(args.get("habit_id") or 0))
    if not p or p.status != "pending":
        return {"error": "habit proposal not found or not pending"}
    as_type = args.get("as_type", "mandatory")
    if as_type not in ("mandatory", "dynamic"):
        return {"error": "VALIDATION_FAILED", "errors": ["as_type: mandatory | dynamic"]}
    from ..rules.validator import fill_action_defaults, validate_rule
    draft = dict(p.suggested_rule)
    draft["name"] = draft.get("name") or "Habit"
    draft["type"] = as_type
    if as_type == "mandatory":
        draft["context_guard"] = None
    draft["actions"] = fill_action_defaults(db, draft.get("actions", []))
    ok, errors = validate_rule(db, draft, user)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    rule = Rule(id=_slug(draft["name"]), name=draft["name"], type=as_type,
                origin="habit", created_by=user.id,
                trigger=draft.get("trigger", {}), conditions=draft.get("conditions", []),
                actions=draft.get("actions", []), context_guard=draft.get("context_guard"),
                explanation=draft.get("explanation", ""))
    db.add(rule)
    p.status, p.accepted_as = "accepted", as_type
    db.commit()
    rt.hub.broadcast_sync("rule_created", {"id": rule.id, "name": rule.name,
                                            "origin": "habit"})
    return {"ok": True, "rule_id": rule.id}


@tool("reject_habit",
      "Reject a pending habit proposal (7-day cooldown in virtual time).",
      '{"habit_id":3}')
def t_reject_habit(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to manage rules."}
    p = db.get(HabitProposal, int(args.get("habit_id") or 0))
    if not p:
        return {"error": "habit proposal not found"}
    p.status = "rejected"
    p.rejected_at = rt.clock.now()
    db.commit()
    return {"ok": True}


# ---------- Економіка (фінансовий модуль, RBAC) ----------

@tool("economy_status",
      "Electricity provider plans (which one is current, with price bands), plus the "
      "cost benchmark and expected savings. Requires the finance module.",
      '{"days":7}')
def t_economy_status(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:finance", "read"):
        return {"error": f"ACCESS_DENIED: Financial statistics are unavailable to "
                          f"'{user.display_name}'."}
    from ..economy.benchmark import benchmark
    days = max(1, min(int(args.get("days", 7)), 30))
    plans = db.query(ProviderPlan).all()
    return {"plans": [{"id": p.id, "name": p.name, "is_current": p.is_current,
                       "slots": p.slots} for p in plans],
            "benchmark": benchmark(db, rt.clock.now(), days=days)}


@tool("switch_economy_plan",
      "Switch the home to another electricity provider plan and immediately replan "
      "the optimizer windows (boiler/battery/washer). Requires finance control.",
      '{"plan_id":2}')
def t_switch_plan(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:finance", "control"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' cannot switch "
                          "the provider plan."}
    from ..economy.core import check_slots_cover, switch_provider_plan
    from ..optimizer.planner import run_all_planners
    plan = db.get(ProviderPlan, int(args.get("plan_id") or 0))
    if not plan:
        return {"error": "plan not found"}
    errors = check_slots_cover(plan.slots)
    if errors:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    prev_name = switch_provider_plan(db, plan)
    db.add(EventLog(ts=rt.clock.now(), device_id="energy_meter_main", kind="action",
                    payload={"what": "switch_plan", "from": prev_name, "to": plan.name},
                    source="user"))
    db.commit()
    rt.hub.broadcast_sync("plan_switched", {"plan_id": plan.id, "name": plan.name,
                                            "prev": prev_name})
    new_plans = run_all_planners(db, rt.clock.now())
    return {"ok": True, "plan": plan.name,
            "optimizer_plans": [{"device_id": p.device_id,
                                 "window_start": p.window_start,
                                 "window_end": p.window_end,
                                 "expected_saving_pln": p.expected_saving_pln}
                                for p in new_plans]}


# ---------- Пропозиції режимів (E2) ----------

@tool("pending_proposals",
      "Your pending mode/rule/calendar proposals (chat or the home calendar), "
      "awaiting review — decide with proposal_decide.", "{}")
def t_pending_proposals(db: Session, user: User, rt, args: dict) -> dict:
    rows = (db.query(RuleProposal)
            .filter(RuleProposal.user_id == user.id, RuleProposal.status == "pending")
            .order_by(RuleProposal.id.desc()).limit(10).all())
    return {"proposals": [{"id": p.id, "name": p.name, "kind": p.kind,
                           "explanation": p.explanation, "operations": p.operations,
                           "created": str(p.created)} for p in rows]}


@tool("proposal_decide",
      "Accept or reject a pending proposal. Accept applies ALL operations "
      "atomically after revalidation through the rule validator; reject discards "
      "them. Only the proposal's author sees it.",
      '{"proposal_id":3,"decision":"accept|reject"}')
def t_proposal_decide(db: Session, user: User, rt, args: dict) -> dict:
    from ..rules.proposals import apply_operations, validate_operations
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to manage rules."}
    p = db.get(RuleProposal, int(args.get("proposal_id") or 0))
    if not p:
        return {"error": "proposal not found"}
    if p.status != "pending":
        return {"error": f"Proposal has already been {p.status}."}
    decision = (args.get("decision") or "").lower()
    if decision == "reject":
        p.status = "rejected"
        db.commit()
        rt.hub.broadcast_sync("proposal_rejected", {"id": p.id, "name": p.name})
        return {"ok": True, "status": "rejected"}
    if decision != "accept":
        return {"error": "VALIDATION_FAILED", "errors": ["decision: accept | reject"]}
    ok, errors, norm = validate_operations(db, user, p.operations)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    origin = "calendar" if p.kind == "calendar" else "mode"
    res = apply_operations(db, rt, user, p.name, norm, origin=origin)
    p.status = "accepted"
    event = None
    if p.kind == "calendar":
        from ..calendar.planner import finish_accept
        event = finish_accept(db, rt, p)
    db.commit()
    rt.hub.broadcast_sync("proposal_accepted",
                          {"id": p.id, "name": p.name, "by": user.display_name,
                           "kind": p.kind,
                           "created": len(res["created"]),
                           "updated": len(res["updated"]),
                           "mode_id": res["mode_id"]})
    return {"ok": True, "created": res["created"], "updated": res["updated"],
            "mode_id": res["mode_id"], "event": event}


# ---------- Керування правилами ----------

@tool("set_rule_active",
      "Pause or resume an automation rule without deleting it.",
      '{"rule_id":"rule_eco_leave","active":false}')
def t_set_rule_active(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to manage rules."}
    rule = db.query(Rule).get(args.get("rule_id"))
    if not rule:
        return {"error": "rule not found"}
    rule.is_active = bool(args.get("active"))
    db.commit()
    return {"ok": True, "rule_id": rule.id, "is_active": rule.is_active}


@tool("delete_rule",
      "Delete an automation rule permanently.",
      '{"rule_id":"my_old_rule"}')
def t_delete_rule(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' does not have "
                          "permission to manage rules."}
    rule = db.query(Rule).get(args.get("rule_id"))
    if not rule:
        return {"error": "rule not found"}
    db.delete(rule)
    db.commit()
    return {"ok": True}


# ---------- Віртуальний час (демо Time Machine) ----------

def _require_sim(db: Session, user: User) -> str | None:
    """Мутації демо-годинника — тільки з правом module:sim control
    (RBAC, як і в REST /api/sim/*): owner через маску, інші — явним грантом."""
    if not has_perm(db, user.id, "module:sim", "control"):
        return (f"ACCESS_DENIED: {user.display_name} does not have permission "
                f"'control' for 'module:sim'.")
    return None


@tool("sim_status",
      "Demo clock status: virtual time, playback speed, fast-forward flag, AI usage.",
      "{}")
def t_sim_status(db: Session, user: User, rt, args: dict) -> dict:
    return {"now": str(rt.clock.now()), "speed": rt.clock.speed,
            "fast": rt.clock.fast, "ai": rt.llm.stats()}


@tool("sim_skip",
      "Time Machine: fast-forward virtual time by N minutes — physics, rules and "
      "AI jobs run for EVERY skipped minute. Owner-only demo tool.",
      '{"minutes":60}')
def t_sim_skip(db: Session, user: User, rt, args: dict) -> dict:
    err = _require_sim(db, user)
    if err:
        return {"error": err}
    if getattr(rt, "loop", None) is None:
        return {"error": "The demo clock is not running (start the backend)."}
    minutes = max(1, min(int(args.get("minutes", 60)), 60 * 24 * 7))
    import asyncio
    asyncio.run_coroutine_threadsafe(rt.clock.skip_minutes(minutes), rt.loop)
    return {"ok": True, "target": str(rt.clock.now() + timedelta(minutes=minutes)),
            "note": "Fast-forward is running in the background; state updates live."}


@tool("sim_speed",
      "Set demo clock playback speed (virtual seconds per real second; 60 = one "
      "minute per second, 0 = paused). Owner-only demo tool.",
      '{"speed":120}')
def t_sim_speed(db: Session, user: User, rt, args: dict) -> dict:
    err = _require_sim(db, user)
    if err:
        return {"error": err}
    rt.clock.set_speed(float(args.get("speed", 60)))
    rt.persist_clock()
    return {"ok": True, "speed": rt.clock.speed}


@tool("sim_generate_history",
      "Time Machine: instantly generate N days of history (3, 7 or 30) by "
      "running minute ticks offline, then run all AI jobs for the last day "
      "(digest, habit mining, optimizer). Owner-only demo tool.",
      '{"days":7}')
def t_sim_generate_history(db: Session, user: User, rt, args: dict) -> dict:
    err = _require_sim(db, user)
    if err:
        return {"error": err}
    if getattr(rt, "loop", None) is None:
        return {"error": "The demo clock is not running (start the backend)."}
    from ..sim_history import run_history_generation, validate_days
    days = int(args.get("days", 3))
    verr = validate_days(days)
    if verr:
        return {"error": f"VALIDATION_FAILED: {verr}"}
    if rt.history_generating:
        return {"error": "History generation is already running — wait for history_ready."}
    target = rt.clock.now() + timedelta(days=days)
    import asyncio
    asyncio.run_coroutine_threadsafe(run_history_generation(rt, days), rt.loop)
    return {"ok": True, "target": str(target), "days": days,
            "note": "History generation is running in the background; "
                    "progress arrives as WS history_progress."}


def _slug(name: str) -> str:
    import re as _re
    s = _re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "rule"
    import time
    return f"{s}_{int(time.time() * 1000) % 100000}"


def tool_specs_for(db: Session, user: User) -> list[dict]:
    """Описи інструментів для промпту: фінанси/правила прибираються, якщо прав нема."""
    return [{"name": t["name"], "description": t["description"], "params": t["params"]}
            for t in TOOLS]


def find_tool(name: str) -> dict | None:
    return next((t for t in TOOLS if t["name"] == name), None)


def context_profile(db: Session, user: User) -> dict:
    return {"user": user.display_name, "permissions": perm_summary(db, user.id)}
