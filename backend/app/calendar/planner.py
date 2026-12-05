"""R7: describe-first планування подій через UI-календар.

Одне proposal-ядро з Mode Builder (E2): поле опису події → ШІ (structured
output, сх CalendarDescribeOut) → RuleProposal(kind='calendar') з пакетом
operations у контракті rules/proposals.py → модалка Підтвердити/Скасувати/
Редагувати. Ручний шлях = редагування запропонованого паку або порожня
заготовка при AI-офлайн (blank_manual_proposal). Чат і календар — два
входи до того самого ядра; нуль дублювання.

Подія (CalendarEvent source='user') створюється ЛИШЕ при accept пропозиції
(finish_accept) — reject не лишає сліду в місяць-гріді.
"""
import json
import re
from datetime import datetime, time as dtime, timedelta

from sqlalchemy.orm import Session

from ..ai.schemas import CalendarDescribeOut
from ..models import CalendarEvent, RuleProposal, User
from ..rules.proposals import validate_operations
from ..security.rbac import has_perm

_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_event(ev) -> dict | None:
    """Нормалізація чернетки події від ШІ: взаємно ексклюзивні date vs
    діапазон, валідні формати; None — якщо ШІ нічого путнього не дав."""
    if not isinstance(ev, dict) or not str(ev.get("title") or "").strip():
        return None
    date = str(ev.get("date") or "").strip() or None
    dfrom = str(ev.get("date_from") or "").strip() or None
    dto = str(ev.get("date_to") or "").strip() or None
    tm = str(ev.get("time") or "").strip() or None
    if tm and not _TIME_RE.match(tm):
        tm = None
    if date and not _DATE_RE.match(date):
        date = None
    if dfrom and dto and not (_DATE_RE.match(dfrom) and _DATE_RE.match(dto)):
        dfrom = dto = None
    elif (dfrom and not _DATE_RE.match(dfrom)) or (dto and not _DATE_RE.match(dto)):
        dfrom = dto = None
    if date:
        dfrom = dto = None
    elif dfrom and not dto:
        dto = None
    elif dto and not dfrom:
        dfrom = None
    if not (date or (dfrom and dto)):
        return None
    return {"title": str(ev["title"]).strip()[:256],
            **({"date": date} if date else {}),
            **({"date_from": dfrom, "date_to": dto} if dfrom and dto else {}),
            **({"time": tm} if tm else {})}


def _require_planner_perm(db: Session, user: User) -> None:
    """RBAC планування (owner + member з create_rule; гість → 403).

    Другий рубіж після API-dep: описувати події може той, хто може
    створювати правила (валідатор і так перевіряє кожну дію пакета)."""
    from fastapi import HTTPException
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not "
                                 "have permission to plan events / manage rules.")


def create_calendar_proposal(db: Session, rt, user: User, title: str,
                             operations: list[dict], explanation: str = "",
                             event: dict | None = None) -> RuleProposal:
    """Пак → RuleProposal(kind='calendar') + WS proposal_ready.

    operations тут УЖЕ normalized (validate_operations); для ручної
    заготовки це порожній список — модалка відкриється в ручному режимі,
    а accept все одно пройде крізь валідатор."""
    p = RuleProposal(user_id=user.id, created=rt.clock.now(), kind="calendar",
                     name=(title or "Calendar event").strip()[:128],
                     explanation=(explanation or "")[:512],
                     operations=operations or [], meta={"event": event or {}})
    db.add(p)
    db.commit()
    rt.hub.broadcast_sync("proposal_ready",
                          {"proposal_id": p.id, "name": p.name,
                           "kind": "calendar", "by": user.display_name})
    return p


def blank_manual_proposal(db: Session, rt, user: User, title: str) -> RuleProposal:
    """Ручний шлях (без LLM): порожня заготовка — «що має статися» користувач
    збирає в модалці з маніфестів девайсів."""
    _require_planner_perm(db, user)
    return create_calendar_proposal(db, rt, user, title, [],
                                    explanation="Manual event draft — add what "
                                                "should happen and when.",
                                    event={"title": (title or "").strip()[:256]})


def _event_from_ops(operations: list[dict], fallback_title: str) -> dict | None:
    """Backstop (детермінований): ШІ повернув operations, але не заповнив event —
    деривуємо подію з validity першого create-опа (одна дата або діапазон)."""
    for op in operations or []:
        if not isinstance(op, dict) or op.get("op") != "create":
            continue
        rule = op.get("rule") or {}
        v = rule.get("validity") or {}
        ev: dict = {"title": str(rule.get("name") or fallback_title)[:256]}
        if v.get("date"):
            ev["date"] = str(v["date"])
            return ev
        if v.get("date_from") and v.get("date_to"):
            ev["date_from"] = str(v["date_from"])
            ev["date_to"] = str(v["date_to"])
            return ev
        # рекурентне правило без validity — подію не деривуємо, дивимось далі
    return None


def describe_proposal(db: Session, rt, user: User, description: str) -> RuleProposal:
    """Describe-first: опис природною мовою → 1–2 LLM-виклики → пропозиція.

    Fallback (AI-офлайн або валідатор двічі відсік галюцинації): детермінована
    порожня заготовка — подія все одно планується вручну через модалку."""
    _require_planner_perm(db, user)
    description = (description or "").strip()
    if not description:
        raise ValueError("description is empty")
    title, explanation, event, ops = description[:128], "", None, []
    if rt.llm.available:
        ops, event, explanation, name = _llm_describe(db, rt, user, description)
        if name:
            title = name[:128]
    if ops:
        ok, errors, norm = validate_operations(db, user, ops)
        if ok:
            ops = norm
            # подія не прийшла від ШІ — деривуємо з validity пакета (backstop)
            event = event or _event_from_ops(ops, title)
        else:
            # одна повторна спроба: даємо моделі виправити помилки валідатора
            # (самовиправлення, як у chat-loop E2); не виправило — заготовка
            ops, event, explanation = [], event or {}, ""
            if rt.llm.available:
                ops, event, explanation, name = _llm_describe(
                    db, rt, user, description, fix_errors=errors)
                if ops:
                    ok2, errors2, norm2 = validate_operations(db, user, ops)
                    if ok2:
                        ops = norm2
                    else:
                        ops = []
    if not ops and not event:
        event = {"title": description[:256]}
    explanation = explanation or ("AI is offline — fill in the event manually."
                                  if not rt.llm.available else "")
    return create_calendar_proposal(db, rt, user, title, ops, explanation, event)


def _llm_describe(db: Session, rt, user: User, description: str,
                  fix_errors: list[str] | None = None):
    """Один structured-output виклик. Повертає (ops, event, explanation, name).
    Будь-який збій ШІ -> порожній результат (детермінований fallback догори)."""
    try:
        return _llm_describe_call(db, rt, user, description, fix_errors)
    except Exception:
        import logging
        logging.getLogger("ai.calendar").exception("describe-first LLM call failed")
        return [], None, "", ""


def _llm_describe_call(db: Session, rt, user: User, description: str,
                       fix_errors: list[str] | None = None):
    from ..ai.chat import _actions_compact
    from ..ai.tools import allowed_devices
    from ..models import Rule

    devices = allowed_devices(db, user)
    dev_desc = [{"id": d["id"], "name": d["name"], "actions": _actions_compact(d)}
                for d in devices]
    rules = db.query(Rule).filter(Rule.is_active.is_(True)).all()
    rules_desc = [{"id": r.id, "name": r.name, "trigger": r.trigger,
                   "validity": r.validity, "actions": r.actions} for r in rules]
    today = rt.clock.now().strftime("%A %Y-%m-%d %H:%M")
    prompt = (
        f"The home's current date and time is {today} (interpret weekdays and "
        f"'next week' relative to this date).\n"
        f"DEVICES AVAILABLE TO THIS USER (only these): "
        f"{json.dumps(dev_desc, ensure_ascii=False)}\n"
        f"ACTIVE RULES: {json.dumps(rules_desc, ensure_ascii=False)}\n"
        "The user described a calendar event in one field:\n"
        f"\"{description}\"\n"
        "Extract the event (ALWAYS fill it: title, dates, optional time) and "
        "propose WHAT SHOULD "
        "HAPPEN at home as a package of rule operations in the same contract as "
        "propose_mode: [{\"op\":\"create\",\"rule\":{\"name\":\"...\","
        "\"type\":\"mandatory\",\"trigger\":{\"kind\":\"time\",\"cron\":\"M H * * DOW\"},"
        "\"actions\":[{\"device\":\"...\",\"action\":\"...\",\"params\":{}}],"
        "\"validity\":...,\"explanation\":\"...\"}} | {\"op\":\"update\","
        "\"rule_id\":\"...\",\"changes\":{...}}]. "
        "Validity contract: one-time date -> {'date':'YYYY-MM-DD'} with the matching "
        "weekday in cron; multi-day event (vacation) -> ONE rule with "
        "{'date_from':'YYYY-MM-DD','date_to':'YYYY-MM-DD'} and cron weekday '*'; "
        "recurring (every Saturday) -> weekday in cron, no validity. If the request "
        "overlaps an ACTIVE RULE, propose op:update with its rule_id instead of a "
        "duplicate. Use only listed devices/actions and only valid parameter values. "
        "If nothing should be automated (a plain reminder), return an empty "
        "operations array but still fill the event.\n"
        + (f"PREVIOUS ATTEMPT FAILED VALIDATION: {fix_errors}. Fix exactly these "
           "problems and return the corrected JSON.\n" if fix_errors else "")
        + "Return JSON only.")
    out: CalendarDescribeOut = rt.llm.generate_json(prompt, CalendarDescribeOut)
    event = _clean_event(out.event.model_dump() if out.event else None)
    ops = list(out.operations or [])
    return ops, event, (out.explanation or "")[:512], (out.title or "").strip()


def event_bounds(ev: dict, fallback_title: str) -> tuple[str, datetime, datetime] | None:
    """meta.event -> (title, starts_at, ends_at). Діапазон без часу = цілі дні."""
    if not isinstance(ev, dict):
        return None
    title = str(ev.get("title") or fallback_title or "").strip()[:256]
    if not title:
        return None
    tm = ev.get("time")
    hh, mm = 0, 0
    if tm and _TIME_RE.match(str(tm)):
        hh, mm = (int(x) for x in str(tm).split(":"))
    try:
        if ev.get("date"):
            d = datetime.strptime(str(ev["date"]), "%Y-%m-%d")
            start = datetime.combine(d.date(), dtime(hh, mm))
            # з часом — годинний слот для гріду; без часу — цілий день
            if tm:
                end = start + timedelta(hours=1)
            else:
                end = datetime.combine(d.date(), dtime(23, 59))
            return title, start, end
        if ev.get("date_from") and ev.get("date_to"):
            d1 = datetime.strptime(str(ev["date_from"]), "%Y-%m-%d")
            d2 = datetime.strptime(str(ev["date_to"]), "%Y-%m-%d")
            end_day = datetime.combine(d2.date(), dtime(23, 59))
            return title, datetime.combine(d1.date(), dtime(hh, mm)), end_day
    except ValueError:
        return None
    return None


def finish_accept(db: Session, rt, p: RuleProposal) -> dict | None:
    """Після accept календарної пропозиції: створює CalendarEvent(source='user')
    з meta (рішення «подія з'являється в гріді лише при accept»)."""
    bounds = event_bounds((p.meta or {}).get("event") or {}, p.name)
    if not bounds:
        return None
    title, starts, ends = bounds
    e = CalendarEvent(title=title, starts_at=starts, ends_at=ends, source="user")
    db.add(e)
    db.commit()
    rt.hub.broadcast_sync("calendar_changed",
                          {"reason": "event_created", "event_id": e.id,
                           "title": title})
    return {"event_id": e.id, "title": title, "starts_at": str(starts),
            "ends_at": str(ends)}
