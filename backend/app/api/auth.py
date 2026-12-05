from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import AccessKey, Permission, Room, User
from ..security import keys as keys_sec
from ..security import tokens
from ..security.deps import (bearer_token, get_current_user, require_owner,
                             session_kind)
from ..security.presets import ROLE_PRESETS, apply_preset
from ..security.rbac import MODULES, perm_summary, permissions_of

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/users")
def users(db: Session = Depends(get_db)):
    return [{"id": u.id, "name": u.name, "display_name": u.display_name, "role": u.role,
             "has_login": u.login is not None}
            for u in db.query(User).all()]


@router.get("/me")
def me(user: User = Depends(get_current_user),
       kind: str | None = Depends(session_kind),
       db: Session = Depends(get_db)):
    d = me_payload(db, user)
    d["session_kind"] = kind   # admin | password | key | None (demo X-User-Id)
    return d


# ---------- E3: login-сесії (P2: Bearer замість голого X-User-Id) ----------

def me_payload(db: Session, user: User) -> dict:
    return {"id": user.id, "name": user.name, "display_name": user.display_name,
            "role": user.role, "permissions": perm_summary(db, user.id)}


def session_response(db: Session, user: User, s: tokens.Session) -> dict:
    return {"token": s.token,
            "session_kind": s.kind,
            "expires_at": datetime.fromtimestamp(s.expires_at).isoformat(),
            "user": me_payload(db, user)}


class LoginBody(BaseModel):
    username: str | None = None
    password: str | None = None
    key: str | None = None   # R12: вхід за унікальним ключем доступу


@router.post("/login")
def login(body: LoginBody, db: Session = Depends(get_db)):
    """Вхід у систему одним із трьох способів (R12):

    1. унікальний ключ доступу  -> key-сесія, ПРИВ'ЯЗАНА до свого профілю;
    2. логін + пароль профілю   -> password-сесія (профілі, створені в Access);
    3. демо-оператор admin      -> admin-сесія до Owner (attach для RBAC-демо).
    """
    # 1) Ключ доступу: знайти НЕВІДКЛИКАНИЙ запис за хешем
    if body.key:
        plain = body.key.strip()
        if not plain:
            raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                       "errors": ["Access key is empty."]})
        rec = (db.query(AccessKey)
               .filter(AccessKey.key_hash == keys_sec.hash_access_key(plain))
               .first())
        if rec is None or rec.revoked_at is not None:
            raise HTTPException(401, "ACCESS_DENIED: Invalid or revoked access key.")
        user = db.get(User, rec.user_id)
        if user is None:
            raise HTTPException(401, "ACCESS_DENIED: This access key belongs to a profile that no longer exists.")
        return session_response(db, user,
                                tokens.create_session(user.id, kind="key",
                                                      key_id=rec.id))

    # 2/3) Логін + пароль: спершу профіль (users.login), потім демо-оператор
    if not body.username or not body.password:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["Provide username and password, or an access key."]})

    profile = (db.query(User).filter(User.login == body.username.strip()).first())
    if profile is not None:
        if not keys_sec.verify_password(body.password, profile.password_hash):
            raise HTTPException(401, "ACCESS_DENIED: Invalid username or password.")
        return session_response(db, profile,
                                tokens.create_session(profile.id, kind="password"))

    if (body.username == settings.admin_username
            and body.password == settings.admin_password):
        owner = (db.query(User).filter(User.role == "owner").first()
                 or db.query(User).first())
        if owner is None:
            raise HTTPException(401, "no users seeded")
        return session_response(db, owner, tokens.create_session(owner.id))

    raise HTTPException(401, "ACCESS_DENIED: Invalid username or password.")


class AttachBody(BaseModel):
    user_id: int


@router.post("/attach")
def attach(body: AttachBody, token: str = Depends(bearer_token),
           db: Session = Depends(get_db)):
    """«Підключитись до акаунта з тестовими даними»: переприв'язати сесію
    до обраного демо-користувача (RBAC-демо як і раніше на боці API/чату).

    R12: key-сесія ПРИВ'ЯЗАНА до свого профілю — перемикання заборонене (403).
    """
    sess = tokens.resolve(token)
    if sess is None:
        raise HTTPException(401, "BAD_TOKEN: Session not found or expired. Please sign in again.")
    if sess.kind == "key":
        raise HTTPException(403, "ACCESS_DENIED: A sign-in with an access key is bound "
                                 "to its profile and cannot switch to other accounts.")
    target = db.get(User, body.user_id)
    if not target:
        raise HTTPException(404, f"USER_NOT_FOUND: User with id={body.user_id} was not found.")
    sess = tokens.attach(token, target.id)
    if sess is None:
        raise HTTPException(401, "BAD_TOKEN: Session not found or expired. Please sign in again.")
    return {"ok": True, "user": me_payload(db, target)}


@router.post("/logout")
def logout(token: str = Depends(bearer_token)):
    tokens.revoke(token)
    return {"ok": True}


# ---------- R12: профілі (owner-only CRUD) ----------

class GrantItem(BaseModel):
    resource: str
    actions: list[str]


class UserCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=64)
    name: str | None = None        # логін для входу паролем; дефолт — з display_name
    role: str = "member"           # пресет прав: owner | member | guest
    grants: list[GrantItem] | None = None   # матриця прав (замінює пресет)
    password: str | None = Field(default=None, min_length=4, max_length=128)
    with_key: bool = True          # згенерувати унікальний ключ доступу


def _slugify_login(db: Session, display_name: str, explicit: str | None) -> str:
    """Логін профілю: явний або трансліт display_name; гарантована унікальність."""
    base = (explicit or display_name).strip().lower().replace(" ", "_") or "profile"
    login, n = base, 1
    while db.query(User).filter(User.login == login).first() is not None:
        n += 1
        login = f"{base}{n}"
    return login


def _set_grants(db: Session, user_id: int,
                grants: list[GrantItem] | None) -> None:
    """Замінити ВСІ права користувача матрицею (порожні дії -> рядок видаляється)."""
    db.query(Permission).filter(Permission.user_id == user_id).delete()
    for g in grants or []:
        if g.actions:
            db.add(Permission(user_id=user_id, resource=g.resource,
                              actions=list(g.actions)))


@router.post("/users", status_code=201)
def create_user(body: UserCreate,
                owner: User = Depends(require_owner), db=Depends(get_db)):
    """Створити профіль (owner-only): імʼя, пресет/матриця прав, опційний
    пароль; разом із профілем — унікальний ключ доступу, який показується
    ОДИН РАЗ у цій відповіді (у БД лишається лише хеш)."""
    if body.role not in ROLE_PRESETS:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": [f"Unknown role “{body.role}”; "
                                              f"available roles: {', '.join(ROLE_PRESETS)}"]})
    display = body.display_name.strip()
    if not display:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["Profile name cannot be empty."]})

    user = User(name=body.name or display, display_name=display, role=body.role)
    if body.password:
        user.login = _slugify_login(db, display, body.name)
        user.password_hash = keys_sec.hash_password(body.password)
    db.add(user)
    db.flush()   # user.id для грантів і ключа

    if body.grants is not None:
        _set_grants(db, user.id, body.grants)
    else:
        apply_preset(db, user, body.role)
    user.role = body.role

    plain = None
    if body.with_key:
        plain, key_hash, hint = keys_sec.new_access_key()
        db.add(AccessKey(user_id=user.id, key_hash=key_hash, key_hint=hint))
    db.commit()

    resp = {"user": me_payload(db, user), "permissions": perm_summary(db, user.id)}
    if plain:
        # ЄДИНИЙ момент, коли ключ видно — далі лише хеш (ревокація з Access).
        resp["access_key"] = plain
    return resp


class UserDelete(BaseModel):
    user_id: int


@router.delete("/users/{user_id}")
def delete_user(user_id: int, owner: User = Depends(require_owner),
                db=Depends(get_db)):
    """Видалити профіль (owner-only). Owner-профілі недоторканні — вони
    тримають адмінку дому; сесії видаленого профілю вмирають одразу."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, f"USER_NOT_FOUND: User with id={user_id} was not found.")
    if target.role == "owner":
        raise HTTPException(403, "ACCESS_DENIED: Owner profiles cannot be deleted.")
    if target.id == owner.id:
        raise HTTPException(403, "ACCESS_DENIED: You cannot delete your own profile.")
    db.query(Permission).filter(Permission.user_id == target.id).delete()
    db.query(AccessKey).filter(AccessKey.user_id == target.id).delete()
    db.delete(target)
    db.commit()
    tokens.revoke_by_user(user_id)
    return {"ok": True, "deleted": user_id}


# ---------- R12: ключі доступу (список + ревокація одним кліком) ----------

def keys_payload(db: Session) -> list[dict]:
    rows = (db.query(AccessKey).order_by(AccessKey.id.desc()).all())
    users = {u.id: u for u in db.query(User).all()}
    return [{"id": k.id, "user_id": k.user_id,
             "user": users[k.user_id].display_name if k.user_id in users else "?",
             "role": users[k.user_id].role if k.user_id in users else "?",
             "key_hint": k.key_hint,
             "created_at": k.created_at.isoformat() if k.created_at else None,
             "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None,
             "active_sessions": tokens.count_by_key_id(k.id)}
            for k in rows]


@router.get("/keys")
def list_keys(owner: User = Depends(require_owner), db=Depends(get_db)):
    return {"keys": keys_payload(db)}


class KeyRevoke(BaseModel):
    key_id: int


@router.post("/keys/revoke")
def revoke_key(body: KeyRevoke, owner: User = Depends(require_owner),
               db=Depends(get_db)):
    """Відкликати ключ: ключ анульовано + усі його живі сесії вмирають."""
    rec = db.get(AccessKey, body.key_id)
    if not rec:
        raise HTTPException(404, f"KEY_NOT_FOUND: Access key with id={body.key_id} was not found.")
    if rec.revoked_at is None:
        rec.revoked_at = datetime.utcnow()
        db.commit()
    killed = tokens.revoke_by_key_id(rec.id)
    return {"ok": True, "key_id": rec.id, "sessions_closed": killed}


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
                      "role": u.role, "grants": grants, "has_login": u.login is not None})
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
        raise HTTPException(404, f"USER_NOT_FOUND: User with id={body.user_id} was not found.")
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
        raise HTTPException(404, f"USER_NOT_FOUND: User with id={body.user_id} was not found.")
    if body.role not in ROLE_PRESETS:
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": [f"Unknown role “{body.role}”; "
                                              f"available roles: {', '.join(ROLE_PRESETS)}"]})
    if body.user_id == user.id and body.role != "owner":
        raise HTTPException(422, {"error": "VALIDATION_FAILED",
                                   "errors": ["An Owner cannot remove their own Owner access. "
                                              "Assign another Owner first."]})
    apply_preset(db, target, body.role)
    db.commit()
    return {"ok": True, "user_id": target.id, "role": target.role,
            "permissions": perm_summary(db, target.id)}
