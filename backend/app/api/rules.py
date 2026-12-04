from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import get_db
from ..models import Rule, RuleExecution, User
from ..rules.validator import validate_rule
from ..security.deps import get_current_user
from ..security.rbac import has_perm

router = APIRouter(prefix="/api/rules", tags=["rules"])


@router.get("")
def list_rules(db=Depends(get_db)):
    rules = db.query(Rule).order_by(Rule.priority.desc()).all()
    return [{"id": r.id, "name": r.name, "type": r.type, "origin": r.origin,
             "is_active": r.is_active, "trigger": r.trigger, "actions": r.actions,
             "context_guard": r.context_guard, "validity": r.validity,
             "priority": r.priority, "explanation": r.explanation,
             "created_by": r.created_by} for r in rules]


class RuleIn(BaseModel):
    name: str
    type: str
    trigger: dict
    conditions: list[dict] = []
    actions: list[dict]
    context_guard: dict | None = None
    mode: str | None = None
    explanation: str = ""


@router.post("")
def create_rule(body: RuleIn, request: Request,
                user: User = Depends(get_current_user), db=Depends(get_db)):
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        raise HTTPException(403, "ACCESS_DENIED: право створення правил "
                                 f"відсутнє у '{user.display_name}'")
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
                mode=body.mode, explanation=body.explanation)
    db.add(rule)
    db.commit()
    request.app.state.rt.hub.broadcast_sync("rule_created",
                                            {"id": rule.id, "name": rule.name})
    return {"ok": True, "id": rule.id}


@router.post("/validate")
def validate(body: RuleIn, user: User = Depends(get_current_user), db=Depends(get_db)):
    ok, errors = validate_rule(db, body.model_dump(), user)
    return {"ok": ok, "errors": errors}


@router.patch("/{rule_id}")
def toggle(rule_id: str, body: dict, db=Depends(get_db)):
    rule = db.query(Rule).get(rule_id)
    if not rule:
        raise HTTPException(404, "rule not found")
    if "is_active" in body:
        rule.is_active = bool(body["is_active"])
    db.commit()
    return {"ok": True, "is_active": rule.is_active}


@router.delete("/{rule_id}")
def delete(rule_id: str, db=Depends(get_db)):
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
