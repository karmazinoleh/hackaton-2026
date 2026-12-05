"""Валідатор правил: JSON <-> маніфести девайсів + RBAC автора.

Викликається з ЧОТИРЬОХ місць: API, чат (tool create_rule), прийняття звича,
прийняття calendar-пропозиції. Єдиний шлях до таблиці rules — через цей валідатор.
"""
from datetime import datetime

from croniter import croniter
from sqlalchemy.orm import Session

from ..devices import REGISTRY
from ..models import Device, User
from ..security.rbac import has_perm, required_action_for

OPS = {"eq", "ne", "gt", "lt", "gte", "lte", "in"}
# порівняння >, < мають сенс лише для числових полів стану
NUMERIC_ONLY_OPS = {"gt", "lt", "gte", "lte"}


def _device_cls(db: Session, node: dict):
    row = db.query(Device).get(node.get("device")) if node.get("device") else None
    return REGISTRY.get(row.type) if row else None


def _op_errors(cls, node: dict, errors: list, path: str) -> None:
    """Оператор умови/очікування: валідний за набором і за типом поля маніфеста."""
    op = node.get("op")
    if op not in OPS:
        errors.append(f"{path}.op is invalid")
        return
    field = node.get("field") or ""
    ftype = ((cls.manifest.get("state") or {}).get(field) or {}).get("type")
    if ftype and ftype != "number" and op in NUMERIC_ONLY_OPS:
        errors.append(f"{path}: op '{op}' is not allowed for {ftype} field "
                      f"'{field}'; comparison ops require a numeric field")


def _check_params(spec: dict, params: dict, errors: list, prefix: str) -> None:
    for k, p in (spec or {}).items():
        if k not in params:
            errors.append(f"{prefix}: missing required parameter '{k}'")
            continue
        v, pv = params[k], p
        if pv.get("type") == "enum" and v not in pv.get("values", []):
            errors.append(f"{prefix}: '{k}'='{v}' is not one of the allowed values {pv.get('values')}")
        if pv.get("type") == "number":
            try:
                fv = float(v)
                if "min" in pv and fv < pv["min"]:
                    errors.append(f"{prefix}: '{k}'<{pv['min']}")
                if "max" in pv and fv > pv["max"]:
                    errors.append(f"{prefix}: '{k}'>{pv['max']}")
            except (TypeError, ValueError):
                    errors.append(f"{prefix}: '{k}' must be a number")


def validate_rule(db: Session, rule: dict, user: User) -> tuple[bool, list[str]]:
    errors: list[str] = []
    rtype = rule.get("type")
    if rtype not in ("mandatory", "dynamic"):
        errors.append("type must be mandatory or dynamic")

    trig = rule.get("trigger") or {}
    if trig.get("kind") == "time":
        try:
            croniter(trig.get("cron", ""), datetime.now())
        except Exception:
            errors.append("trigger.cron is invalid")
    elif trig.get("kind") == "telemetry":
        cls = _device_cls(db, trig)
        if cls is None:
            errors.append(f"trigger.device: device '{trig.get('device')}' does not exist")
        else:
            _op_errors(cls, trig, errors, "trigger")
    else:
        errors.append("trigger.kind must be time or telemetry")

    # умови
    for i, c in enumerate(rule.get("conditions") or []):
        pre = f"conditions[{i}]"
        cls = _device_cls(db, c)
        if cls is None:
            errors.append(f"{pre}: device '{c.get('device')}' does not exist")
            continue
        _op_errors(cls, c, errors, pre)

    # context_guard (тільки dynamic)
    guard = rule.get("context_guard")
    if guard:
        if rtype != "dynamic":
            errors.append("context_guard is only allowed for dynamic rules")
        for i, e in enumerate(guard.get("expect", [])):
            pre = f"context_guard.expect[{i}]"
            cls = _device_cls(db, e)
            if cls is None:
                errors.append(f"{pre}.device: device '{e.get('device')}' does not exist")
                continue
            _op_errors(cls, e, errors, pre)
        # ключі пре-чеку (T-N хвилин до спрацювання)
        v = guard.get("pre_check_min", 5)
        if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 60):
            errors.append("context_guard.pre_check_min must be an integer from 1 to 60 minutes")
        onna = guard.get("on_no_answer", "execute")
        if onna not in ("execute", "skip", "arbitrate"):
            errors.append("context_guard.on_no_answer must be execute, skip, or arbitrate")
        if guard.get("source") not in (None, "manual", "learned", "learning"):
            errors.append("context_guard.source must be manual, learned, or learning")

    # validity (SPEC §6, розширено R7): {"date": "YYYY-MM-DD"} — одноразове
    # правило на конкретну дату; {"date_from": "...", "date_to": "..."} —
    # подія-діапазон (відпустка 10–17 грудня = ОДНЕ правило). Взаємно
    # ексклюзивні; рушій (engine._valid_today) ігнорує дати поза діапазоном.
    v = rule.get("validity")
    if v:
        if not isinstance(v, dict):
            errors.append("validity must be {'date':'YYYY-MM-DD'} or "
                          "{'date_from':'...','date_to':'...'} or omitted")
        else:
            has_date, has_range = bool(v.get("date")), bool(v.get("date_from") or v.get("date_to"))
            if has_date and has_range:
                errors.append("validity cannot combine 'date' with 'date_from'/'date_to'")
            elif has_date:
                try:
                    datetime.strptime(str(v["date"]), "%Y-%m-%d")
                except ValueError:
                    errors.append("validity.date is invalid; expected YYYY-MM-DD")
            elif has_range:
                for key in ("date_from", "date_to"):
                    if not v.get(key):
                        errors.append(f"validity.{key} is required when using a date range")
                        continue
                    try:
                        datetime.strptime(str(v[key]), "%Y-%m-%d")
                    except ValueError:
                        errors.append(f"validity.{key} is invalid; expected YYYY-MM-DD")
                if v.get("date_from") and v.get("date_to") and \
                        str(v["date_from"]) > str(v["date_to"]):
                    errors.append("validity.date_from must not be after validity.date_to")
            else:
                errors.append("validity must be {'date':'YYYY-MM-DD'} or "
                              "{'date_from':'...','date_to':'...'} or omitted")

    # дії + RBAC автора
    if not rule.get("actions"):
        errors.append("actions cannot be empty")
    for i, a in enumerate(rule.get("actions") or []):
        errors.extend(_action_errors(db, a, user, f"actions[{i}]"))
    return len(errors) == 0, errors


def _action_errors(db: Session, a: dict, user: User, prefix: str) -> list[str]:
    """Перевірка ОДНОЇ дії: девайс існує · дія/параметри з маніфесту · RBAC автора.

    Спільне ядро для validate_rule (правила) і validate_actions (настрої moods)."""
    errs: list[str] = []
    dev_id = a.get("device")
    row = db.query(Device).get(dev_id) if dev_id else None
    if not row:
        errs.append(f"{prefix}: device '{dev_id}' does not exist")
        return errs
    cls = REGISTRY.get(row.type)
    if cls is None:
        errs.append(f"{prefix}: device type '{row.type}' is not registered")
        return errs
    spec = (cls.manifest.get("actions") or {}).get(a.get("action", ""))
    if spec is None:
        errs.append(f"{prefix}: action '{a.get('action')}' is not available for {row.type}")
        return errs
    _check_params(spec.get("params"), a.get("params") or {}, errs, prefix)
    need = required_action_for(db, dev_id, a["action"], cls.capability())
    if not has_perm(db, user.id, f"device:{dev_id}", need):
        errs.append(f"RBAC: '{user.display_name}' does not have permission '{need}' "
                    f"for device '{dev_id}'")
    return errs


def validate_actions(db: Session, actions: list[dict], user: User) -> list[list[str]]:
    """Валідація «голого» списку дій (без trigger/guard) — для настроїв (moods).

    Повертає список помилок ПАРАЛЕЛЬНО actions: порожній список = дію дозволено
    (девайс існує, дія/параметри з маніфесту, є RBAC-право автора)."""
    return [_action_errors(db, a, user, f"actions[{i}]") for i, a in enumerate(actions)]


def fill_action_defaults(db: Session, actions: list[dict]) -> list[dict]:
    """Дозаповнює відсутні обов'язкові параметри дій дефолтами з маніфестів.

    Викликається на ВСІХ входах чернеток правил (майнер звич, календар, чат,
    прийняття пропозицій) ДО validate_rule — щоб LLM-чернетки без вичерпних
    params не відхилялись валідатором за формальністю.
    """
    out = []
    for a in actions or []:
        a = dict(a)
        row = db.query(Device).get(a.get("device"))
        if row and row.type in REGISTRY:
            spec = (REGISTRY[row.type].manifest.get("actions") or {}).get(a.get("action", ""))
            params = dict(a.get("params") or {})
            # неіснуюча дія -> params лишається як є, далі її відхилить validate_rule
            for k, p in ((spec or {}).get("params") or {}).items():
                if k not in params and isinstance(p, dict) and "default" in p:
                    params[k] = p["default"]
            a["params"] = params
        out.append(a)
    return out
