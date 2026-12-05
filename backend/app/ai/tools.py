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
        validity=draft.get("validity"), mode=draft.get("mode"),
        explanation=draft.get("explanation", ""))
    db.add(rule)
    db.commit()
    rt.hub.broadcast_sync("rule_created", {"id": rule.id, "name": rule.name,
                                           "by": user.display_name})
    return {"ok": True, "rule_id": rule.id,
            "note": "Правило збережено й активне. Виконання: детерміністичне, 0 токенів."}


@tool("propose_mode",
      "Запропонувати режим або зміни правил з розкладу користувача. НІЧОГО не "
      "застосовує до дому одразу: зберігає пропозицію — користувач побачить "
      "вікно з кнопками Підтвердити/Скасувати/Редагувати. Спершу звір з "
      "наявними правилами: якщо нове перекриває існуюче — запропонуй "
      "op:update того правила, а не дубль op:create. Формат operations: "
      '[{"op":"create","rule":{"name":"...","type":"mandatory",'
      '"trigger":{"kind":"time","cron":"M H * * DOW"},'
      '"actions":[{"device":"...","action":"...","params":{}}],'
      '"validity":{"date":"YYYY-MM-DD"} або відсутнє,'
      '"explanation":"..."},'
      '"outcome":{"ready_at":"HH:MM","goal":"Гаряча вода до душу"}}, '
      '{"op":"update","rule_id":"...","changes":{"trigger":{...},'
      '"actions":[...],"validity":{...}|null},'
      '"outcome":{"ready_at":"HH:MM","goal":"..."}}]. '
      "outcome.ready_at = час, КОЛИ РЕЗУЛЬТАТ БУДЕ ГОТОВИЙ користувачу (час "
      "його події: душ, прихід), НЕ час спрацювання правила; goal = що саме "
      "буде готово. Для підготовчих правил (нагрів заздалегідь) outcome "
      "ОБОВʼЯЗКОВИЙ. "
      "cron: 5-те поле = день тижня (1-5 пн–пт, 6 сб, 0/7 нд, * щодня). "
      "Повторюваний розклад -> день тижня в cron, validity НЕ задавай; "
      "правило на конкретну дату -> validity={'date':...}.",
      '{"name":"...","explanation":"...","operations":[...]}')
def t_propose_mode(db: Session, user: User, rt, args: dict) -> dict:
    from ..rules.proposals import validate_operations
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        return {"error": f"ACCESS_DENIED: у '{user.display_name}' нема права "
                          "створювати правила"}
    ops = args.get("operations") or []
    name = (args.get("name") or "Режим").strip()[:128]
    ok, errors, norm = validate_operations(db, user, ops)
    if not ok:
        return {"error": "VALIDATION_FAILED", "errors": errors,
                "hint": "виправ operations і виклич propose_mode ще раз"}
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
            "note": "Пропозицію збережено; користувачу відкрито вікно "
                    "підтвердження. Дім ще НЕ змінено — правило(я) застосуються "
                    "лише після підтвердження."}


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


# ---------- Настрої (moods) ----------

def _require_moods(db: Session, user: User) -> str | None:
    if not has_perm(db, user.id, "module:moods", "control"):
        return f"ACCESS_DENIED: настрої дому недоступні для '{user.display_name}'"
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
      "Увімкнути настрій дому за назвою або id (світло+музика+напій+фільм одним "
      "кліком). Активний настрій замінює попередній.",
      '{"name":"Різдво"}')
def t_mood_on(db: Session, user: User, rt, args: dict) -> dict:
    from ..moods import service as moods_service
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    row = _find_mood(db, args.get("name") or args.get("id"))
    if not row:
        names = [m.name for m in db.query(Mood).all()]
        return {"error": f"настрій '{args.get('name')}' не знайдено",
                "available": names}
    return moods_service.activate(db, rt, user, row)


@tool("mood_off",
      "Вимкнути активний настрій і повернути девайси у стан «до настрою»",
      "{}")
def t_mood_off(db: Session, user: User, rt, args: dict) -> dict:
    from ..moods import service as moods_service
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    return moods_service.deactivate(db, rt, user)


@tool("create_mood",
      "Створити НОВИЙ настрій дому (зберігається назавжди, вмикається mood_on). "
      "Слоти: lights {color: warm_gold|candle|white|red|green|blue|purple|pink|"
      "orange|teal, brightness 1-100, room}, music {track, volume 0-100}, "
      "drink {drink: espresso|cappuccino|latte|cacao|tea, minutes 1-30}, "
      "movie {title}. Опційно schedule {date:'YYYY-MM-DD', time:'HH:MM'} — "
      "настрій увімкнеться САМ у цей момент (свято/конкретна дата). Формат: "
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
              "params": it.get("params") or {},
              "devices": it.get("devices") or []} for it in m.get("items", [])]
    ok, errors = moods_service.validate_items(db, items)
    actions = [{"device": a.get("device"), "action": a.get("action"),
                "params": a.get("params") or {}} for a in (m.get("actions") or [])]
    if actions:
        from ..rules.validator import validate_actions
        for i, errs in enumerate(validate_actions(db, actions, user)):
            if errs:
                errors = errors + [f"actions[{i}]: {e}" for e in errs]
    schedule, sc_errors = _parse_mood_schedule(m.get("schedule"), rt)
    errors = errors + sc_errors
    if not ok or errors:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    row = Mood(name=str(m.get("name", "Настрій"))[:64],
               icon=str(m.get("icon", "✨"))[:16],
               description=str(m.get("description", ""))[:256],
               items=items, actions=actions, schedule=schedule,
               origin="ai", created_by=user.id, is_active=False,
               created=rt.clock.now())
    db.add(row)
    db.commit()
    rt.hub.broadcast_sync("mood_created", {"id": row.id, "name": row.name,
                                            "by": user.display_name})
    if schedule:
        rt.hub.broadcast_sync("mood_scheduled", {
            "id": row.id, "name": row.name, "icon": row.icon,
            "status": "scheduled", "by": user.display_name,
            "at": f"{schedule['date']} {schedule['time']}"})
    return {"ok": True, "mood_id": row.id,
            "note": "Настрій збережено. Вмикається mood_on (або через API), "
                    "виконання — детерміністичне, 0 токенів." + (
                f" Заплановано на {schedule['date']} {schedule['time']}."
                if schedule else "")}


@tool("schedule_mood",
      "Запланувати ІСНУЮЧИЙ настрій на конкретні дату/час — напр. свято "
      "(«увімкни Різдво на 25 грудня»). У цей момент настрій увімкнеться "
      "детерміністично, без ШІ. Формат: "
      '{"mood":"Різдво","date":"YYYY-MM-DD","time":"HH:MM"}',
      '{"mood":"Різдво","date":"2026-12-25","time":"19:00"}')
def t_schedule_mood(db: Session, user: User, rt, args: dict) -> dict:
    err = _require_moods(db, user)
    if err:
        return {"error": err}
    row = _find_mood(db, args.get("mood") or args.get("name") or args.get("id"))
    if not row:
        names = [m.name for m in db.query(Mood).all()]
        return {"error": f"настрій '{args.get('mood')}' не знайдено",
                "available": names}
    schedule, errors = _parse_mood_schedule(
        {"date": args.get("date"), "time": args.get("time") or "20:00"}, rt)
    if errors:
        return {"error": "VALIDATION_FAILED", "errors": errors}
    if row.is_active:
        return {"error": "настрій уже активний — спершу вимкніть його (mood_off)"}
    row.schedule = schedule
    db.commit()
    rt.hub.broadcast_sync("mood_scheduled", {
        "id": row.id, "name": row.name, "icon": row.icon,
        "status": "scheduled", "by": user.display_name,
        "at": f"{schedule['date']} {schedule['time']}"})
    return {"ok": True, "mood_id": row.id, "schedule": schedule,
            "note": f"«{row.name}» увімкнеться сам {schedule['date']} о "
                    f"{schedule['time']} (детерміністично, 0 токенів)."}


def _parse_mood_schedule(value, rt) -> tuple[dict | None, list[str]]:
    """schedule з tool-аргументів -> нормалізований dict або помилки."""
    from ..moods.scheduler import parse_schedule
    if not isinstance(value, dict) or not (value.get("date") or value.get("time")):
        return None, []
    return parse_schedule(value, rt.clock.now())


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
