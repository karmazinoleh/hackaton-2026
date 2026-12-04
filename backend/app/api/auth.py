from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import get_db
from ..models import Permission, User
from ..security.deps import get_current_user
from ..security.rbac import perm_summary

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/users")
def users(db=Depends(get_db)):
    return [{"id": u.id, "name": u.name, "display_name": u.display_name, "role": u.role}
            for u in db.query(User).all()]


@router.get("/me")
def me(user: User = Depends(get_current_user), db=Depends(get_db)):
    return {"id": user.id, "name": user.name, "display_name": user.display_name,
            "role": user.role, "permissions": perm_summary(db, user.id)}


class PermissionPatch(BaseModel):
    user_id: int
    resource: str
    actions: list[str]


@router.patch("/permissions")
def patch_permissions(body: PermissionPatch,
                      user: User = Depends(get_current_user), db=Depends(get_db)):
    if user.role != "owner":
        raise HTTPException(403, "ACCESS_DENIED: лише Owner керує правами")
    row = (db.query(Permission)
           .filter(Permission.user_id == body.user_id,
                   Permission.resource == body.resource).first())
    if row:
        row.actions = body.actions
    else:
        db.add(Permission(user_id=body.user_id, resource=body.resource,
                          actions=body.actions))
    db.commit()
    return {"ok": True}
