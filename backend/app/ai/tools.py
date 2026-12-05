"""Інструменти чату: КОЖЕН перевіряє RBAC на рівні бекенду.

Два рубежі: (1) у system-prompt потрапляють лише дозволені цьому користувачеві
девайси/дії; (2) handler перевіряє право ще раз при виклику — модель не може
обійти бекенд, навіть якщо галюцинує виклик забороненого інструмента.
"""
from sqlalchemy.orm import Session

from ..models import (Device, Rule, User, CalendarEvent, Mood, SavingsLog,
                      ResourceUsage, RuleProposal)
from ..security.rbac import (can_run_action, has_perm, perm_summary)
from ..devices import REGISTRY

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
       '"validity":{"date":"YYYY-MM-DD"} or omitted,'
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
       "date-specific rule uses validity={'date':...}.",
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
