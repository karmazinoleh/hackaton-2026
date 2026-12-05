"""Юніт-тести пресетів ролей і матриці прав (E3, без LLM/сервера).

Запуск:  cd backend && .venv/bin/python -m tests.test_auth_presets
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.auth import matrix_payload
from app.models import Base, Permission, User
from app.security.presets import ROLE_PRESETS, apply_preset
from app.security.rbac import has_perm


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _user(db, uid: int, role: str = "member") -> User:
    u = User(id=uid, name=f"u{uid}", display_name=f"Юзер {uid}", role=role)
    db.add(u)
    db.flush()
    return u


def _grants(db, uid: int) -> dict[str, list[str]]:
    return {p.resource: p.actions or [] for p in
            db.query(Permission).filter(Permission.user_id == uid).all()}


def test_seed_grants_mirror_presets():
    """Seed демо-дому і ROLE_PRESETS — одне джерело правди (E3-інваріант)."""
    from app.seed import seed_all
    db = _db()
    seed_all(db)
    for uid, role in ((1, "owner"), (2, "member"), (3, "guest"), (4, "full")):
        expected = {res: acts for res, acts in ROLE_PRESETS[role]}
        assert _grants(db, uid) == expected, f"seed != пресет для id={uid} ({role})"


def test_member_preset_denies_finance_and_rules_for_guest():
    db = _db()
    alisa, mark = _user(db, 1, "member"), _user(db, 2, "guest")
    apply_preset(db, alisa, "member")
    apply_preset(db, mark, "guest")
    db.flush()

    # member: правила так, фінанси ні (демо-кейс Аліси)
    assert has_perm(db, alisa.id, "module:rules", "create_rule")
    assert not has_perm(db, alisa.id, "module:finance", "read")
    # guest: лише спальня, ні правил, ні фінансів
    assert has_perm(db, mark.id, "room:5", "control")
    assert not has_perm(db, mark.id, "module:rules", "create_rule")
    assert not has_perm(db, mark.id, "module:finance", "read")


def test_preset_replaces_all_previous_grants_and_role():
    db = _db()
    u = _user(db, 1, "owner")
    db.add(Permission(user_id=u.id, resource="device:door_hall", actions=["unlock"]))
    apply_preset(db, u, "guest")
    db.flush()

    grants = _grants(db, u.id)
    assert grants == {"room:5": ["read", "control"]}, "старі права мають зникнути"
    assert u.role == "guest", "пресет оновлює й роль"
    assert not has_perm(db, u.id, "device:door_hall", "unlock")


def test_full_preset_all_rights_without_sim():
    """issue #50: профіль Typical User — усі права, але БЕЗ module:sim."""
    db = _db()
    u = _user(db, 1, "full")
    apply_preset(db, u, "full")
    db.flush()
    for room_id in range(1, 6):
        assert has_perm(db, u.id, f"room:{room_id}", "control")
        assert has_perm(db, u.id, f"room:{room_id}", "read")
    assert has_perm(db, u.id, "module:finance", "read")
    assert has_perm(db, u.id, "module:rules", "create_rule")
    assert has_perm(db, u.id, "module:moods", "control")
    assert has_perm(db, u.id, "module:ai", "read")
    assert not has_perm(db, u.id, "module:sim", "control"), \
        "профіль без симуляції не має отримувати module:sim"


def test_switch_presets_changes_access_immediately():
    """Демо-кейс E3: role change -> права змінюються без жодного рестарту."""
    db = _db()
    u = _user(db, 1, "member")
    apply_preset(db, u, "member")
    assert not has_perm(db, u.id, "module:finance", "read")

    apply_preset(db, u, "owner")
    db.flush()
    assert has_perm(db, u.id, "module:finance", "read")
    assert has_perm(db, u.id, "device:anything", "unlock")

    apply_preset(db, u, "member")   # назад — і знову default deny
    db.flush()
    assert not has_perm(db, u.id, "module:finance", "read")


def test_matrix_payload_lists_users_resources_presets():
    from app.models import Room
    db = _db()
    db.add_all([Room(id=5, name="Bedroom"), Room(id=1, name="Hallway")])
    u = _user(db, 1, "guest")
    apply_preset(db, u, "guest")
    db.flush()

    m = matrix_payload(db)
    kinds = {r["resource"]: r["kind"] for r in m["resources"]}
    assert kinds["room:5"] == "room"
    assert kinds["module:finance"] == "module"
    assert m["users"][0]["grants"] == [{"resource": "room:5",
                                        "actions": ["read", "control"]}]
    assert set(m["presets"]) == {"owner", "member", "guest", "full"}
    assert "unlock" in m["actions"]


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів пресетів/матриці")


if __name__ == "__main__":
    main()
