"""FastAPI-залежності: поточний користувач (demo: заголовок X-User-Id) + require_perm."""
from fastapi import Depends, Header, HTTPException, Request

from ..db import get_db
from ..models import User
from .rbac import has_perm


def get_current_user(request: Request, x_user_id: int | None = Header(default=None),
                     db=Depends(get_db)) -> User:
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
            raise HTTPException(403, f"ACCESS_DENIED: {user.display_name} не має права "
                                      f"'{action}' на '{resource}'")
        return user
    return dep


def require_owner(user: User = Depends(get_current_user)) -> User:
    """Керування правами користувачів — лише Owner (E3: PATCH/preset)."""
    if user.role != "owner":
        raise HTTPException(403, f"ACCESS_DENIED: лише Owner керує правами "
                                  f"({user.display_name} — {user.role})")
    return user
