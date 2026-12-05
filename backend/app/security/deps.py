"""FastAPI-залежності: поточний користувач (Bearer-сесія login або demo X-User-Id)
+ require_perm / require_owner."""
from fastapi import Depends, Header, HTTPException, Request

from ..db import get_db
from ..models import User
from . import tokens
from .rbac import has_perm


def bearer_token(authorization: str | None = Header(default=None)) -> str:
    """Витягти обов'язковий Bearer-токен (login-сесія E3) або 401."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "BAD_TOKEN: A Bearer token is required. Sign in at /api/auth/login.")
    return authorization[7:].strip()


def session_kind(authorization: str | None = Header(default=None)) -> str | None:
    """Тип сесії (R12): admin | password | key; None — демо-шлях X-User-Id."""
    if authorization and authorization.lower().startswith("bearer "):
        sess = tokens.resolve(authorization[7:].strip())
        return sess.kind if sess else None
    return None



def get_current_user(request: Request,
                     authorization: str | None = Header(default=None),
                     x_user_id: int | None = Header(default=None),
                     db=Depends(get_db)) -> User:
    # 1) Bearer-сесія (login) — має пріоритет; протермінований токен = 401,
    #    а не тихий fallback (щоб фронт чесно повертав на сторінку логіну)
    if authorization and authorization.lower().startswith("bearer "):
        sess = tokens.resolve(authorization[7:].strip())
        if sess is None:
            raise HTTPException(401, "BAD_TOKEN: Session not found or expired. Please sign in again.")
        u = db.get(User, sess.user_id)
        if u:
            return u
        raise HTTPException(401, "BAD_TOKEN: The session account no longer exists.")
    # 2) demo-fallback: X-User-Id (смоук-скрипти, curl-демо)
    if x_user_id is not None:
        u = db.get(User, x_user_id)
        if u:
            return u
    owner = db.query(User).filter(User.role == "owner").first()
    if owner:
        return owner
    raise HTTPException(401, "no users seeded")


def require_perm(resource: str, action: str):
    def dep(request: Request, user: User = Depends(get_current_user),
             db=Depends(get_db)) -> User:
        if not has_perm(db, user.id, resource, action):
            raise HTTPException(403, f"ACCESS_DENIED: {user.display_name} does not have "
                                      f"permission '{action}' for '{resource}'.")
        return user
    return dep


def require_owner(user: User = Depends(get_current_user)) -> User:
    """Керування правами користувачів — лише Owner (E3: PATCH/preset)."""
    if user.role != "owner":
        raise HTTPException(403, f"ACCESS_DENIED: Only an Owner can manage permissions "
                                  f"({user.display_name} is {user.role}).")
    return user
