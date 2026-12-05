"""E2 Mode Builder: API пропозицій ШІ з чату.

GET  /api/proposals                  — pending-пропозиції користувача
POST /api/proposals/{id}/accept       — підтвердити (тіло: {operations?} —
                                        відредагований пакет з модалки);
                                        транзакційно: валідуються ВСІ ops,
                                        помилка -> 422 і дім не змінюється
POST /api/proposals/{id}/reject       — скасувати (нічого не застосовано)

RBAC: мутації під module:rules/create_rule + валідатор перевіряє девайси
кожної операції проти прав користувача, що підтверджує (другий рубіж).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import get_db
from ..models import RuleProposal, User
from ..rules.proposals import apply_operations, validate_operations
from ..security.deps import get_current_user
from ..security.rbac import has_perm

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


def _serialize(p: RuleProposal) -> dict:
    return {"id": p.id, "user_id": p.user_id, "kind": p.kind, "name": p.name,
            "explanation": p.explanation, "operations": p.operations,
            "meta": p.meta, "status": p.status, "created": p.created}


def _require_rules_perm(db, user: User) -> None:
    if not has_perm(db, user.id, "module:rules", "create_rule"):
        raise HTTPException(403, f"ACCESS_DENIED: '{user.display_name}' does not have "
                                 "permission to manage rules.")


@router.get("")
def list_pending(user: User = Depends(get_current_user), db=Depends(get_db)):
    rows = (db.query(RuleProposal)
            .filter(RuleProposal.user_id == user.id, RuleProposal.status == "pending")
            .order_by(RuleProposal.id.desc()).limit(20).all())
    return [_serialize(p) for p in rows]


class AcceptIn(BaseModel):
    # необовʼязковий відредагований пакет з модалки; без поля — як запропонував ШІ
    operations: list[dict] | None = None
    # R7 календар: модалка може відредагувати чернетку події (title/дати/час)
    meta: dict | None = None


@router.post("/{pid}/accept")
def accept(pid: int, body: AcceptIn, request: Request,
           user: User = Depends(get_current_user), db=Depends(get_db)):
    _require_rules_perm(db, user)
    p = db.get(RuleProposal, pid)
    if not p:
        raise HTTPException(404, "proposal not found")
    if p.status != "pending":
        raise HTTPException(409, f"Proposal has already been {p.status}.")

    ops = body.operations if body.operations is not None else p.operations
    ok, errors, norm = validate_operations(db, user, ops)
    if not ok:
        # користувач міг відредагувати пакет у модалці — захист той самий
        raise HTTPException(422, {"error": "VALIDATION_FAILED", "errors": errors})

    rt = request.app.state.rt
    # R7: пропозиції з календаря компілюються в правила origin='calendar'
    origin = "calendar" if p.kind == "calendar" else "mode"
    res = apply_operations(db, rt, user, p.name, norm, origin=origin)
    if body.meta is not None and isinstance(body.meta, dict):
        p.meta = {**(p.meta or {}), **body.meta}
    p.status = "accepted"
    # R7: подія з'являється в місяць-гріді лише при accept (див. planner)
    event = None
    if p.kind == "calendar":
        from ..calendar.planner import finish_accept
        event = finish_accept(db, rt, p)
    db.commit()
    rt.hub.broadcast_sync("proposal_accepted",
                          {"id": pid, "name": p.name, "by": user.display_name,
                           "kind": p.kind,
                           "created": len(res["created"]),
                           "updated": len(res["updated"]),
                           "mode_id": res["mode_id"]})
    return {"ok": True, **res, "event": event}


@router.post("/{pid}/reject")
def reject(pid: int, request: Request,
           user: User = Depends(get_current_user), db=Depends(get_db)):
    p = db.get(RuleProposal, pid)
    if not p:
        raise HTTPException(404, "proposal not found")
    if p.status != "pending":
        raise HTTPException(409, f"Proposal has already been {p.status}.")
    p.status = "rejected"
    db.commit()
    request.app.state.rt.hub.broadcast_sync(
        "proposal_rejected", {"id": pid, "name": p.name})
    return {"ok": True}
