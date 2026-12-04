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


def _check_params(spec: dict, params: dict, errors: list, prefix: str) -> None:
    for k, p in (spec or {}).items():
        if k not in params:
            errors.append(f"{prefix}: відсутній параметр '{k}'")
            continue
        v, pv = params[k], p
        if pv.get("type") == "enum" and v not in pv.get("values", []):
            errors.append(f"{prefix}: '{k}'='{v}' поза допустимими {pv.get('values')}")
        if pv.get("type") == "number":
            try:
                fv = float(v)
                if "min" in pv and fv < pv["min"]:
                    errors.append(f"{prefix}: '{k}'<{pv['min']}")
                if "max" in pv and fv > pv["max"]:
                    errors.append(f"{prefix}: '{k}'>{pv['max']}")
            except (TypeError, ValueError):
                errors.append(f"{prefix}: '{k}' не число")


def validate_rule(db: Session, rule: dict, user: User) -> tuple[bool, list[str]]:
    errors: list[str] = []
    rtype = rule.get("type")
    if rtype not in ("mandatory", "dynamic"):
        errors.append("type має бути mandatory|dynamic")

    trig = rule.get("trigger") or {}
    if trig.get("kind") == "time":
        try:
            croniter(trig.get("cron", ""), datetime.now())
        except Exception:
            errors.append("trigger.cron невалідний")
    elif trig.get("kind") == "telemetry":
        _validate_device_ref(db, trig, errors, "trigger.device")
    else:
        errors.append("trigger.kind має бути time|telemetry")

    # умови
    for i, c in enumerate(rule.get("conditions") or []):
        pre = f"conditions[{i}]"
        if not _validate_device_ref(db, c, errors, f"{pre}.device"):
            continue
        if c.get("op") not in {"eq", "ne", "gt", "lt", "gte", "lte", "in"}:
            errors.append(f"{pre}.op невалідний")

    # context_guard (тільки dynamic)
    guard = rule.get("context_guard")
    if guard:
        if rtype != "dynamic":
            errors.append("context_guard допустимий лише для dynamic-правил")
        for i, e in enumerate(guard.get("expect", [])):
            _validate_device_ref(db, e, errors, f"context_guard.expect[{i}].device")
        # ключі пре-чеку (T-N хвилин до спрацювання)
        v = guard.get("pre_check_min", 5)
        if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 60):
            errors.append("context_guard.pre_check_min: ціле число 1..60 (хвилини)")
        onna = guard.get("on_no_answer", "execute")
        if onna not in ("execute", "skip", "arbitrate"):
            errors.append("context_guard.on_no_answer: execute | skip | arbitrate")
        if guard.get("source") not in (None, "manual", "learned", "learning"):
            errors.append("context_guard.source: manual | learned | learning")

    # validity: одноразове правило на конкретну дату (календар, чат, режими).
    # Див. SPEC §6 — {"date": "YYYY-MM-DD"}; рушій тихо ігнорує інші дати.
    v = rule.get("validity")
    if v:
        if not isinstance(v, dict) or not v.get("date"):
            errors.append("validity має бути {'date':'YYYY-MM-DD'} або відсутнім")
        else:
            try:
                datetime.strptime(str(v["date"]), "%Y-%m-%d")
            except ValueError:
                errors.append("validity.date: невалідна дата, формат YYYY-MM-DD")

    # дії + RBAC автора
    if not rule.get("actions"):
        errors.append("actions порожні")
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
        errs.append(f"{prefix}: девайс '{dev_id}' не існує в БД")
        return errs
    cls = REGISTRY.get(row.type)
    if cls is None:
        errs.append(f"{prefix}: тип '{row.type}' не зареєстрований")
        return errs
    spec = (cls.manifest.get("actions") or {}).get(a.get("action", ""))
    if spec is None:
        errs.append(f"{prefix}: дія '{a.get('action')}' не існує для {row.type}")
        return errs
    _check_params(spec.get("params"), a.get("params") or {}, errs, prefix)
    need = required_action_for(db, dev_id, a["action"], cls.capability())
    if not has_perm(db, user.id, f"device:{dev_id}", need):
        errs.append(f"RBAC: у '{user.display_name}' нема права '{need}' "
                    f"на девайс '{dev_id}'")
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


def _validate_device_ref(db: Session, node: dict, errors: list, path: str) -> bool:
    dev_id = node.get("device")
    row = db.query(Device).get(dev_id) if dev_id else None
    if not row:
        errors.append(f"{path}: девайс '{dev_id}' не існує в БД")
        return False
    return True
