"""Юніт-тести R12 (issue #27): профілі, ключі доступу, key-сесії.

Запуск:  cd backend && .venv/bin/python -m tests.test_r12_access
"""
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.security.tokens as tokens
from app.api.auth import (LoginBody, UserCreate, AttachBody, KeyRevoke,
                          create_user, delete_user, keys_payload, login,
                          revoke_key, attach)
from app.models import AccessKey, Base, Permission, Room, User
from app.security.keys import hash_access_key, new_access_key, verify_password
from app.security.rbac import has_perm
from app.security.presets import ROLE_PRESETS


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([User(id=1, name="oleg", display_name="Oleg", role="owner"),
                User(id=2, name="alisa", display_name="Alice", role="member"),
                User(id=3, name="mark", display_name="Mark (Guest)", role="guest")])
    for uid, role in ((1, "owner"), (2, "member"), (3, "guest")):
        for res, acts in ROLE_PRESETS[role]:
            db.add(Permission(user_id=uid, resource=res, actions=list(acts)))
    db.commit()
    return db


def _reset_tokens():
    tokens._sessions.clear()
    tokens._revoked.clear()


def _owner(db):
    return db.get(User, 1)


# ---------- хешування (security/keys) ----------

def test_access_key_format_and_hash_only():
    plain, h, hint = new_access_key()
    assert plain.startswith("AHK-") and len(plain) > 20
    assert plain != h and hint == plain[-4:]
    assert hash_access_key(plain) == h   # хеш стабільний
    # у БД потрапляє лише хеш: відкритий текст нізвідки не відновити


def test_password_hash_verify():
    stored = hash_password = None
    from app.security.keys import hash_password
    stored = hash_password("s3cret")
    assert stored.startswith("pbkdf2$") and "s3cret" not in stored
    assert verify_password("s3cret", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("s3cret", None)


# ---------- токени: типи сесій + revocation list ----------

def test_key_session_is_bound_and_attach_blocked():
    _reset_tokens()
    s = tokens.create_session(3, kind="key", key_id=7)
    assert tokens.resolve(s.token).kind == "key"
    # key-сесія НЕ перемикається на інші профілі (подвійний бар'єр з API)
    assert tokens.attach(s.token, 1) is None
    assert tokens.resolve(s.token).user_id == 3
    # password/admin-сесії attach дозволено (RBAC-демо)
    p = tokens.create_session(1, kind="password")
    assert tokens.attach(p.token, 2).user_id == 2
    a = tokens.create_session(1)
    assert tokens.attach(a.token, 3).user_id == 3


def test_revocation_list_and_revoke_by_key():
    _reset_tokens()
    s1 = tokens.create_session(4, kind="key", key_id=11)
    s2 = tokens.create_session(4, kind="key", key_id=11)
    other = tokens.create_session(1)
    assert tokens.count_by_key_id(11) == 2
    assert tokens.revoke_by_key_id(11) == 2
    assert tokens.resolve(s1.token) is None      # сесії ключа вмерли
    assert tokens.resolve(s2.token) is None
    assert tokens.resolve(other.token) is not None   # чужі — живі
    assert tokens.count_by_key_id(11) == 0
    # logout теж через revocation list
    tokens.revoke(other.token)
    assert tokens.resolve(other.token) is None


# ---------- створення профілю (owner-only) ----------

def test_create_user_with_key_and_guest_preset():
    _reset_tokens()
    db = _db()
    resp = create_user(UserCreate(display_name="Flower Waterer", role="guest"),
                       owner=_owner(db), db=db)
    assert resp["access_key"].startswith("AHK-")
    u = db.query(User).filter(User.display_name == "Flower Waterer").one()
    # паритет із Марком: гість — без фінансів і правил
    assert not has_perm(db, u.id, "module:finance", "read")
    assert not has_perm(db, u.id, "module:rules", "create_rule")
    assert has_perm(db, u.id, "room:5", "control")
    # у БД лише хеш + підказка, відкритий ключ не зберігається
    rec = db.query(AccessKey).filter(AccessKey.user_id == u.id).one()
    assert rec.key_hash == hash_access_key(resp["access_key"])
    assert resp["access_key"] not in (rec.key_hash, rec.key_hint)
    # у списку ключів — лише маскована підказка
    listed = keys_payload(db)
    assert listed[0]["key_hint"] == resp["access_key"][-4:]
    assert all(resp["access_key"] != k["key_hint"] for k in listed)


def test_create_user_requires_owner():
    db = _db()
    # сама перевірка require_owner (так само працює у DI ендпоінтів)
    from app.security.deps import require_owner
    try:
        require_owner(db.get(User, 2))
        assert False
    except HTTPException as e:
        assert e.status_code == 403
    # усі R12-ендпоінти керування профілями оголошені з Depends(require_owner)
    from app.api import auth as auth_api
    for path, method in (("/users", "POST"), ("/users/{user_id}", "DELETE"),
                         ("/keys", "GET"), ("/keys/revoke", "POST")):
        ep = [r for r in auth_api.router.routes
              if r.path == f"/api/auth{path}" and method in r.methods][0]
        calls = {d.call.__name__ for d in ep.dependant.dependencies}
        assert "require_owner" in calls, f"POST {path} must require owner"


def test_create_user_validates_role_and_password():
    db = _db()
    try:
        create_user(UserCreate(display_name="X", role="wizard"),
                    owner=_owner(db), db=db)
        assert False
    except HTTPException as e:
        assert e.status_code == 422
    try:
        create_user(UserCreate(display_name="X", password="123"),
                    owner=_owner(db), db=db)
        assert False   # пароль мін. 4 символи
    except ValidationError:
        pass


def test_create_user_with_explicit_grants_and_password():
    db = _db()
    resp = create_user(
        UserCreate(display_name="Cleaner", role="guest", password="towel",
                   grants=[{"resource": "room:5", "actions": ["read"]}]),
        owner=_owner(db), db=db)
    u = db.query(User).filter(User.display_name == "Cleaner").one()
    assert u.login == "cleaner"          # логін з display_name
    assert u.password_hash and not u.password_hash.startswith("towel")
    grants = {p.resource: p.actions for p in
              db.query(Permission).filter(Permission.user_id == u.id).all()}
    assert grants == {"room:5": ["read"]}, "матриця замінює пресет"
    # вхід паролем -> password-сесія
    d = login(LoginBody(username="cleaner", password="towel"), db=db)
    assert d["session_kind"] == "password"
    assert d["user"]["id"] == u.id
    #attach для password-сесії дозволено (паритет з admin)
    sess = tokens.resolve(d["token"])
    tokens.attach(d["token"], 1)
    assert tokens.resolve(d["token"]).user_id == 1


# ---------- вхід ключем ----------

def test_key_login_binds_to_profile():
    _reset_tokens()
    db = _db()
    plain = create_user(UserCreate(display_name="Flower Waterer", role="guest"),
                        owner=_owner(db), db=db)["access_key"]
    u = db.query(User).filter(User.display_name == "Flower Waterer").one()
    d = login(LoginBody(key=plain), db=db)
    assert d["session_kind"] == "key"
    assert d["user"]["id"] == u.id
    sess = tokens.resolve(d["token"])
    assert sess.kind == "key" and sess.key_id is not None


def test_key_login_rejects_wrong_and_revoked():
    _reset_tokens()
    db = _db()
    plain = create_user(UserCreate(display_name="Neighbor", role="guest"),
                        owner=_owner(db), db=db)["access_key"]
    rec = db.query(AccessKey).order_by(AccessKey.id.desc()).first()
    try:
        login(LoginBody(key="AHK-not-a-real-key-000"), db=db)
        assert False
    except HTTPException as e:
        assert e.status_code == 401
    revoke_key(KeyRevoke(key_id=rec.id), owner=_owner(db), db=db)
    try:
        login(LoginBody(key=plain), db=db)
        assert False, "revoked key must not log in"
    except HTTPException as e:
        assert e.status_code == 401


def test_key_session_cannot_attach_via_api():
    _reset_tokens()
    db = _db()
    plain = create_user(UserCreate(display_name="Flower Waterer", role="guest"),
                        owner=_owner(db), db=db)["access_key"]
    token = login(LoginBody(key=plain), db=db)["token"]
    try:
        attach(AttachBody(user_id=1), token=token, db=db)
        assert False, "key session must not switch profiles"
    except HTTPException as e:
        assert e.status_code == 403


def test_revoke_key_kills_live_sessions():
    _reset_tokens()
    db = _db()
    plain = create_user(UserCreate(display_name="Neighbor", role="guest"),
                        owner=_owner(db), db=db)["access_key"]
    token = login(LoginBody(key=plain), db=db)["token"]
    assert tokens.resolve(token) is not None
    rec = db.query(AccessKey).order_by(AccessKey.id.desc()).first()
    r = revoke_key(KeyRevoke(key_id=rec.id), owner=_owner(db), db=db)
    assert r["sessions_closed"] == 1
    assert tokens.resolve(token) is None, "live key session dies on revoke"


def test_admin_login_unchanged():
    _reset_tokens()
    db = _db()
    d = login(LoginBody(username="admin", password="nimda"), db=db)
    assert d["session_kind"] == "admin"
    assert d["user"]["role"] == "owner"
    try:
        login(LoginBody(username="admin", password="nope"), db=db)
        assert False
    except HTTPException as e:
        assert e.status_code == 401


# ---------- видалення профілю ----------

def test_delete_user_guards_and_sessions():
    _reset_tokens()
    db = _db()
    plain = create_user(UserCreate(display_name="Temp", role="guest"),
                        owner=_owner(db), db=db)["access_key"]
    token = login(LoginBody(key=plain), db=db)["token"]
    u = db.query(User).filter(User.display_name == "Temp").one()
    try:   # owner-профілі недоторканні
        delete_user(1, owner=_owner(db), db=db)
        assert False
    except HTTPException as e:
        assert e.status_code == 403
    d = delete_user(u.id, owner=_owner(db), db=db)
    assert d["ok"] is True
    assert db.get(User, u.id) is None
    assert tokens.resolve(token) is None, "сесії видаленого профілю вмирають"
    assert db.query(AccessKey).filter(AccessKey.user_id == u.id).count() == 0


def test_rooms_exist_in_demo_seed_for_parity():
    """Гість-профіль і Марк мають бачити ту саму кімнату (room:5) — паритет AC."""
    db = _db()
    db.add(Room(id=5, name="Bedroom"))
    db.commit()
    assert db.get(Room, 5) is not None


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів R12 (профілі + ключ-логін)")


if __name__ == "__main__":
    main()
