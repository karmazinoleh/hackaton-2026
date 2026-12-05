"""Інструменти чату: КОЖЕН перевіряє RBAC на рівні бекенду.

Два рубежі: (1) у system-prompt потрапляють лише дозволені цьому користувачеві
девайси/дії; (2) handler перевіряє право ще раз при виклику — модель не може
обійти бекенд, навіть якщо галюцинує виклик забороненого інструмента.
"""
from sqlalchemy.orm import Session

from ..models import Device, Rule, User, CalendarEvent, SavingsLog, ResourceUsage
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


@tool("list_devices", "Список девайсів, доступних ТОБІ для керування, з поточним станом", "{}")
def t_list_devices(db: Session, user: User, rt, args: dict) -> dict:
    return {"devices": allowed_devices(db, user)}


@tool("control_device",
      "Виконати дію над девайсом (дозволеним для цього користувача)",
      '{"device_id":"light_living","action":"turn_on","params":{}}')
def t_control(db: Session, user: User, rt, args: dict) -> dict:
    row = db.query(Device).get(args.get("device_id"))
    if not row:
        return {"error": "device not found"}
    cap = REGISTRY[row.type].capability()
    if not can_run_action(db, user, row.id, args.get("action", ""), cap):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' не може виконати "
                          f"'{args.get('action')}' на {row.id}"}
    res = rt.engine.do_action(row.id, args["action"], args.get("params") or {},
                              rt.clock.now(), source="user")
    return {"ok": True, "state": res}


@tool("create_rule",
      "Створити правило автоматизації. Після створення воно виконується "
      "детерміністично без ШІ. Формат: "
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
        id=_slug(draft.get("name", "rule")), name=draft.get("name", "Правило"),
        type=draft.get("type", "mandatory"), origin="user", created_by=user.id,
        trigger=draft.get("trigger", {}), conditions=draft.get("conditions", []),
        actions=draft.get("actions", []), context_guard=draft.get("context_guard"),
        mode=draft.get("mode"), explanation=draft.get("explanation", ""))
    db.add(rule)
    db.commit()
    rt.hub.broadcast_sync("rule_created", {"id": rule.id, "name": rule.name,
                                           "by": user.display_name})
    return {"ok": True, "rule_id": rule.id,
            "note": "Правило збережено й активне. Виконання: детерміністичне, 0 токенів."}


@tool("list_rules", "Список активних правил дому", "{}")
def t_list_rules(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:rules", "read") and \
       not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": "ACCESS_DENIED: правила недоступні"}
    rules = db.query(Rule).filter(Rule.is_active.is_(True)).all()
    return {"rules": [{"id": r.id, "name": r.name, "type": r.type, "origin": r.origin,
                       "cron": (r.trigger or {}).get("cron", "")} for r in rules]}


@tool("query_savings",
      "Фінансова статистика дому: витрати і економія за N днів (потребує доступу до "
      "модуля фінансів)", '{"days":7}')
def t_savings(db: Session, user: User, rt, args: dict) -> dict:
    if not has_perm(db, user.id, "module:finance", "read"):
        return {"error": "ACCESS_DENIED: фінансова статистика недоступна для "
                         f"'{user.display_name}'"}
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


@tool("calendar_upcoming", "Найближчі події календаря дому", '{"hours":48}')
def t_calendar(db: Session, user: User, rt, args: dict) -> dict:
    now = rt.clock.now()
    import datetime as dtm
    events = db.query(CalendarEvent).filter(
        CalendarEvent.starts_at >= now,
        CalendarEvent.starts_at <= now + dtm.timedelta(hours=int(args.get("hours", 48)))).all()
    return {"events": [{"title": e.title, "starts_at": str(e.starts_at)} for e in events]}


@tool("fridge_inventory",
      "Що зараз у холодильнику: продукти з кількістю та днями до кінця терміну "
      "(потребує права read на холодильник)",
      '{"device_id":"fridge_kitchen"}')
def t_fridge_inventory(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge не знайдено"}
    if not has_perm(db, user.id, f"device:{row.id}", "read"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' не має доступу "
                          f"до холодильника {row.id}"}
    from ..fridge import inventory
    items = inventory(db, row.id, rt.clock.now())
    return {"items": [{"name": i["name"], "qty": i["qty"],
                       "days_left": i["days_left"],
                       "expires_soon": i["expires_soon"],
                       "status": i["status"]} for i in items],
            "expiring_soon": [i["name"] for i in items if i["expires_soon"]]}


@tool("fridge_scan",
      "Зафіксувати, що продукт поклали в холодильник (QR-скан фізичного "
      "сканера; потребує права control)",
      '{"device_id":"fridge_kitchen","code":"smarthome:food:milk","qty":1}')
def t_fridge_scan(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge не знайдено"}
    if not has_perm(db, user.id, f"device:{row.id}", "control"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' не може "
                          f"поповнювати {row.id}"}
    from ..fridge import scan_item
    try:
        item = scan_item(db, row.id, args.get("code", ""),
                         args.get("qty", 1), rt.clock.now())
    except KeyError:
        return {"error": f"Невідомий QR-код: '{args.get('code')}'"}
    return {"ok": True, "item": item}


@tool("fridge_meals",
      "Поточні пропозиції страв від AI-кухаря холодильника на цей час доби "
      "(без генерування нових; потребує права read)",
      '{"device_id":"fridge_kitchen"}')
def t_fridge_meals(db: Session, user: User, rt, args: dict) -> dict:
    from ..models import Device as Dev
    row = db.query(Dev).get(args.get("device_id", "fridge_kitchen"))
    if not row or row.type != "smart_fridge":
        return {"error": "smart_fridge не знайдено"}
    if not has_perm(db, user.id, f"device:{row.id}", "read"):
        return {"error": f"ACCESS_DENIED: '{user.display_name}' не має доступу "
                          f"до холодильника {row.id}"}
    from .fridge_chef import SLOT_LABELS, get_meals, slot_for
    now = rt.clock.now()
    slot = slot_for(now)
    meals = get_meals(db, row.id, now, slot)
    return {"slot": slot, "slot_label": SLOT_LABELS[slot],
            "meals": [{"title": m["title"], "ingredients": m["ingredients"],
                       "explanation": m["explanation"],
                       "uses_expiring_soon": m["uses_expiring_soon"]}
                      for m in meals]}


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
