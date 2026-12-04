from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Permission, Room, User
from ..security.deps import get_current_user, require_owner
from ..security.presets import ROLE_PRESETS, apply_preset
from ..security.rbac import MODULES, perm_summary, permissions_of

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/users")
def users(db: Session = Depends(get_db)):
    return [{"id": u.id, "name": u.name, "display_name": u.display_name, "role": u.role}
            for u in db.query(User).all()]


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"id": user.id, "name": user.name, "display_name": user.display_name,
            "role": user.role, "permissions": perm_summary(db, user.id)}


# ---------- E3: матриця прав для сторінки Access ----------

def matrix_payload(db: Session) -> dict:
    """Усе для UI одним запитом: користувачі з grants, список ресурсів,
    доступні дії та назви пресетів. Читати може будь-який користувач дому."""
    rooms = db.query(Room).order_by(Room.id).all()
    resources = [{"resource": f"room:{r.id}", "label": r.name, "kind": "room"}
                 for r in rooms]
    resources += [{"resource": f"module:{key}", "label": title, "kind": "module"}
                  for key, title in MODULES.items()]
    users = []
    for u in db.query(User).order_by(User.id).all():
        grants = [{"resource": p.resource, "actions": p.actions or []}
                  for p in permissions_of(db, u.id)]
        users.append({"id": u.id, "display_name": u.display_name,
                      "role": u.role, "grants": grants})
    return {"users": users, "resources": resources,
            "actions": ["read", "control", "create_rule", "unlock"],
            "presets": list(ROLE_PRESETS)}


@router.get("/matrix")
def matrix(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return matrix_payload(db)


# ---------- E3: точкове редагування прав ----------

class PermissionPatch(BaseModel):
    user_id: int
    resource: str
    actions: list[str]


@router.patch("/permissions")
def patch_permissions(body: PermissionPatch,
                     user: User = Depends(require_owner), db=Depends(get_db)):
    target = db.get(User, body.user_id)
    if not target:
        raise HTTPException(404, f"USER_NOT_FOUND: користувача id={body.user_id} немає")
    row = (db.query(Permission)
           .filter(Permission.user_id == body.user_id,
                   Permission.resource == body.resource).first())
    if row:
        row.actions = body.actions
    else:
        db.add(Permission(user_id=body.user_id, resource=body.resource,
                           actions=body.actions))
    db.commit()
    return {"ok": True, "permissions": perm_summary(db, body.user_id)}


# ---------- E3: пресети ролей ----------

class PresetApply(BaseModel):
    user_id: int
    role: str


@router.post("/preset")
def preset(body: PresetApply,
           user: User = Depends(require_owner), db: Session = Depends(get_db)):
    target = db.get(User, body.user_id)
    if not target:
        raise HTTPException(404, f"USER_NOT_FOUND: користувача id={body.user_id} немає")
    if body.role not in ROLE_PRESETS:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": [f"невідома роль «{body.role}»; "
                                              f"доступні: {', '.join(ROLE_PRESETS)}"]})
    if body.user_id == user.id and body.role != "owner":
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["Owner не може зняти права "
                                              "з самого себе — призначте "
                                              "іншого Owner спершу"]})
    apply_preset(db, target, body.role)
    db.commit()
    return {"ok": True, "user_id": target.id, "role": target.role,
            "permissions": perm_summary(db, target.id)}
