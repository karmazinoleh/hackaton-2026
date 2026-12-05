"""Пресети ролей (E3): канонічні набори прав — ОДНЕ джерело для seed і API.

Seed демо-дому (app/seed.py) і POST /api/auth/preset застосовують однакові
набори, тож кнопки «Owner / Member / Guest» у UI дають рівно те, що було
засіяно. Див. docs/FEATURES.md §E3.
"""
from sqlalchemy.orm import Session

from ..models import Permission, User

# role -> [(resource, actions)]
ROLE_PRESETS: dict[str, list[tuple[str, list[str]]]] = {
    # власник: все (рядок-маска '*', дія-маска '*')
    "owner": [("*", ["*"])],
    # мешканець: своя спальня + вибрані девайси + правила + настрої, БЕЗ фінансів і дверей
    "member": [
        ("room:5", ["*"]),                                  # спальня Аліси
        ("device:boiler_bath", ["control", "read"]),
        ("device:coffee_kitchen", ["control", "read"]),
        ("device:light_living", ["control", "read"]),
        ("device:fridge_kitchen", ["control", "read"]),   # розумний холодильник (A6)
        ("device:speaker_living", ["control", "read"]),
        ("device:tv_living", ["control", "read"]),   # настрої: фільм вмикається і для неї
        ("module:rules", ["read", "create_rule"]),
        ("module:moods", ["read", "control"]),   # гірлянда — не її, той слот
        ("module:ai", ["read"]),   # R15: журнал рішень ШІ — прозорість для мешканця
    ],                                        # чесно пропускається (демо RBAC)
    # гість: лише спальня (читати й керувати світлом)
    "guest": [
        ("room:5", ["read", "control"]),
    ],
    # профіль «Typical User»: УСІ права дому, але БЕЗ фіч симуляції
    # (issue #50) — перелік ресурсів замість маски '*', щоб не отримати
    # module:sim; симуляція видається окремим грантом module:sim.
    "full": [(f"room:{i}", ["*"]) for i in range(1, 6)] + [
        ("module:rules", ["*"]),
        ("module:finance", ["*"]),
        ("module:moods", ["*"]),
        ("module:ai", ["*"]),   # журнал рішень ШІ — теж «усі права» (не симуляція)
    ],
}


def apply_preset(db: Session, user: User, role: str) -> None:
    """Замінити ВСІ права користувача набором ролі й оновити user.role.

    Викликається з seed і з API. Не комітить — коміт на боці виклику.
    KeyError -> невідома роль (валідація на боці API).
    """
    if role not in ROLE_PRESETS:
        raise KeyError(f"unknown role: {role!r}")
    db.query(Permission).filter(Permission.user_id == user.id).delete()
    for resource, actions in ROLE_PRESETS[role]:
        db.add(Permission(user_id=user.id, resource=resource,
                          actions=list(actions)))
    user.role = role
