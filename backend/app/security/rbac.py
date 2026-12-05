"""Гранулярний RBAC. Default deny; owner має resource='*' actions=['*'].

Ресурси: 'device:<id>' | 'room:<id>' | 'module:rules' | 'module:finance' | '*'
Дії: 'control' | 'read' | 'create_rule' | 'unlock' | '*'
Рівень кімнати покриває всі девайси в ній.
"""
from sqlalchemy.orm import Session

from ..models import Device, Permission, User

MODULES = {"rules": "Rule management", "finance": "Finance, tariffs, and savings",
           "moods": "Home moods (lights, music, drinks, and movies)",
           "sim": "Simulation & demo controls (Time Machine, fast-forward)",
           "ai": "AI decisions journal (arbitrations, proposals, generations)"}


def permissions_of(db: Session, user_id: int) -> list[Permission]:
    return db.query(Permission).filter(Permission.user_id == user_id).all()


def _row_grants(p: Permission, resource: str, action: str) -> bool:
    res_ok = p.resource == "*" or p.resource == resource
    if not res_ok and resource.startswith("device:") and p.resource.startswith("room:"):
        return False  # перевірка кімнати виконується в has_perm (потрібен device->room)
    act_ok = action in (p.actions or []) or "*" in (p.actions or [])
    return res_ok and act_ok


def has_perm(db: Session, user_id: int, resource: str, action: str) -> bool:
    perms = permissions_of(db, user_id)
    for p in perms:
        if _row_grants(p, resource, action):
            return True
    # кімнатний дозвіл покриває девайси цієї кімнати
    if resource.startswith("device:"):
        dev = db.query(Device).get(resource.split(":", 1)[1])
        if dev:
            for p in perms:
                if p.resource == f"room:{dev.room_id}" and (
                        action in (p.actions or []) or "*" in (p.actions or [])):
                    return True
    return False


def required_action_for(db: Session, device_id: str, action: str,
                        manifest: dict) -> str:
    """Який permission потрібен для дії девайса (з маніфесту; unlock — гранулярно)."""
    spec = (manifest.get("actions") or {}).get(action, {})
    return spec.get("requires", "control")


def can_run_action(db: Session, user: User, device_id: str, action: str,
                   manifest: dict) -> bool:
    need = required_action_for(db, device_id, action, manifest)
    return has_perm(db, user.id, f"device:{device_id}", need)


def can_control_all(db: Session, user_id: int, device_ids: list[str]) -> bool:
    return all(has_perm(db, user_id, f"device:{d}", "control") for d in device_ids)


def perm_summary(db: Session, user_id: int) -> dict:
    """Коротке описання прав для UI та system-prompt чату."""
    perms = permissions_of(db, user_id)
    rows = [{"resource": p.resource, "actions": p.actions} for p in perms]
    return {"user_id": user_id, "grants": rows,
            "finance": has_perm(db, user_id, "module:finance", "read"),
            "rules": has_perm(db, user_id, "module:rules", "create_rule"),
            "moods": has_perm(db, user_id, "module:moods", "control"),
            "sim": has_perm(db, user_id, "module:sim", "control"),
            "ai": has_perm(db, user_id, "module:ai", "read")}
