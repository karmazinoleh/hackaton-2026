from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import get_db
from ..models import Rule, RuleExecution, User
from ..rules.learning import learn_guard
from ..rules.validator import fill_action_defaults, validate_rule
from ..security.deps import get_current_user
from ..security.rbac import has_perm

router = APIRouter(prefix="/api/rules", tags=["rules"])


def _require_rules_perm(db, user: User) -> None:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 "permission to manage rules.")


@router.get("")
def list_rules(db=Depends(get_db)):
    rules = db.query(Rule).order_by(Rule.priority.desc()).all()
    return [{"id": r.id, "name": r.name, "type": r.type, "origin": r.origin,
             "is_active": r.is_active, "trigger": r.trigger, "actions": r.actions,
             "context_guard": r.context_guard, "validity": r.validity, "mode": r.mode,
             "priority": r.priority, "explanation": r.explanation,
             "created_by": r.created_by} for r in rules]


class RuleIn(BaseModel):
    name: str
    type: str
    trigger: dict
    conditions: list[dict] = []
    actions: list[dict]
    context_guard: dict | None = None
    validity: dict | None = None          # {"date": "YYYY-MM-DD"} — одноразове правило
    mode: str | None = None
    explanation: str = ""


@router.post("")
def create_rule(body: RuleIn, request: Request,
                user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    draft = body.model_dump()
    ok, errors = validate_rule(db, draft, user)
    if not ok:
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
    import re, time
    rid = re.sub(r"[^a-z0-9]+", "_", body.name.lower()).strip("_")[:40] or "rule"
    rule = Rule(id=f"{rid}_{int(time.time() * 1000) % 100000}", name=body.name,
                type=body.type, origin="user", created_by=user.id,
                trigger=body.trigger, conditions=body.conditions,
                actions=body.actions, context_guard=body.context_guard,
                validity=body.validity, mode=body.mode, explanation=body.explanation)
    # dynamic без явного context_guard -> навчаємось на історії дому
    # (event_log за 3 доби) або заходимо в learning-режим (снапшоти)
    if rule.type == "dynamic" and not (rule.context_guard or {}).get("expect"):
        rule.context_guard = learn_guard(db, rule, request.app.state.rt.clock.now())
    db.add(rule)
    db.commit()
    request.app.state.rt.hub.broadcast_sync("rule_created",
                                            {"id": rule.id, "name": rule.name})
    return {"ok": True, "id": rule.id}


@router.post("/validate")
def validate(body: RuleIn, user: User = Depends(get_current_user), db=Depends(get_db)):
    ok, errors = validate_rule(db, body.model_dump(), user)
    return {"ok": ok, "errors": errors}


CONTENT_FIELDS = ("name", "trigger", "conditions", "actions",
                  "context_guard", "validity", "mode", "explanation")


@router.patch("/{rule_id}")
def patch_rule(rule_id: str, body: dict, request: Request,
               user: User = Depends(get_current_user), db=Depends(get_db)):
    """Зміна типу (mandatory <-> dynamic), is_active ТА змісту правила
    (trigger/actions/validity/...) — з повторною валідацією через validator.py.

    Другий рубіж RBAC: усі девайси у actions мусять бути в правах автора
    зміни (база для «розширити правило» з чату/пропозицій режимів).
    """
    _require_rules_perm(db, user)
    rule = db.query(Rule).get(rule_id)
    if not rule:
        raise HTTPException(404, "rule not found")
    now = request.app.state.rt.clock.now()
    if "type" in body:
        if body["type"] not in ("mandatory", "dynamic"):
            raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                      "errors": ["type: mandatory | dynamic"]})
        rule.type = body["type"]
        if rule.type == "dynamic" and not (rule.context_guard or {}).get("expect"):
            # без вивченого контексту — навчаємось з історії дому
            rule.context_guard = learn_guard(db, rule, now)
    if any(f in body for f in CONTENT_FIELDS):
        merged = {
            "name": body.get("name", rule.name),
            "type": rule.type,
            "trigger": body.get("trigger", rule.trigger or {}),
            "conditions": body.get("conditions", rule.conditions or []),
            "actions": body.get("actions", rule.actions or []),
            "context_guard": body.get("context_guard", rule.context_guard),
            "validity": body.get("validity", rule.validity),
            "mode": body.get("mode", rule.mode),
            "explanation": body.get("explanation", rule.explanation),
        }
        merged["actions"] = fill_action_defaults(db, merged["actions"])
        ok, errors = validate_rule(db, merged, user)
        if not ok:
            raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})
        rule.name = merged["name"]
        rule.trigger = merged["trigger"]
        rule.conditions = merged["conditions"]
        rule.actions = merged["actions"]
        if "context_guard" in body:
            rule.context_guard = merged["context_guard"]
        if "validity" in body:
            rule.validity = merged["validity"]
        if "mode" in body:
            rule.mode = merged["mode"]
        if "explanation" in body:
            rule.explanation = merged["explanation"]
    if "is_active" in body:
        rule.is_active = bool(body["is_active"])
    db.commit()
    return {"ok": True, "id": rule.id, "type": rule.type,
            "is_active": rule.is_active, "context_guard": rule.context_guard}


@router.post("/{rule_id}/learn-guard")
def learn_rule_guard(rule_id: str, request: Request,
                     user: User = Depends(get_current_user), db=Depends(get_db)):
    """Примусове перенавчання context_guard dynamic-правила з історії дому."""
    _require_rules_perm(db, user)
    rule = db.query(Rule).get(rule_id)
    if not rule:
        raise HTTPException(404, "rule not found")
    if rule.type != "dynamic":
            raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                      "errors": ["A context guard can only be learned for dynamic rules."]})
    rule.context_guard = learn_guard(db, rule, request.app.state.rt.clock.now())
    db.commit()
    return {"ok": True, "id": rule.id, "context_guard": rule.context_guard}


@router.delete("/{rule_id}")
def delete(rule_id: str, user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    rule = db.query(Rule).get(rule_id)
    if rule:
        db.delete(rule)
        db.commit()
    return {"ok": True}


@router.get("/{rule_id}/executions")
def executions(rule_id: str, limit: int = 30, db=Depends(get_db)):
    rows = (db.query(RuleExecution).filter(RuleExecution.rule_id == rule_id)
            .order_by(RuleExecution.id.desc()).limit(limit).all())
    return [{"ts": r.ts, "status": r.status, "detail": r.detail} for r in rows]
