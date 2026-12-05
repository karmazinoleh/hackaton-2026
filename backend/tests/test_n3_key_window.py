"""Тести N3 (issue #32): гостьовий ключ із вікном дії та самознищенням.

Покриває AC issue:
  * ключ працює лише у вказаному вікні (ВІРТУАЛЬНИЙ час): до вікна — «not
    active yet», після — «ключ прострочений» (401 з людською причиною);
  * активна key-сесія вмирає на межі вікна (хвилинний sweep, у т.ч. в fast);
  * власник бачить статуси ключів (scheduled/active/expired/revoked) і
    секунди до самознищення;
  * самознищення пишеться в журнал рішень (тип system, 0 токенів).

Запуск:  cd backend && .venv/bin/python -m pytest tests/test_n3_key_window.py -q
"""
import asyncio
import os
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace

# тимчасова БД ДО імпорту app.* — інтеграційна частина (Jobs) юзає SessionLocal
_TMP = tempfile.mkdtemp(prefix="n3-test-")
os.environ["SMARTHOME_DB"] = os.path.join(_TMP, "test.db")

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import app.security.tokens as tokens  # noqa: E402
from app.api.auth import (LoginBody, UserCreate, create_user, keys_payload,  # noqa: E402
                          login, parse_valid_window)
from app.models import AccessKey, Base, Permission, User  # noqa: E402
from app.security import keys as keys_sec  # noqa: E402
from app.security.presets import ROLE_PRESETS  # noqa: E402

NOW = datetime(2026, 12, 8, 15, 0)   # вівторок 15:00 (віртуальний час)


# ---------- in-memory БД (як у test_r12_access) ----------

def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([User(id=1, name="oleg", display_name="Oleg", role="owner"),
                User(id=2, name="alisa", display_name="Alice", role="member")])
    for uid, role in ((1, "owner"), (2, "member")):
        for res, acts in ROLE_PRESETS[role]:
            db.add(Permission(user_id=uid, resource=res, actions=list(acts)))
    db.commit()
    return db


def _reset_tokens():
    tokens._sessions.clear()
    tokens._revoked.clear()


def _owner(db):
    return db.get(User, 1)


def _fake_request(now: datetime):
    """Стаб FastAPI Request: request.app.state.rt.clock.now() -> now."""
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        rt=SimpleNamespace(clock=SimpleNamespace(now=lambda: now)))))


def _windowed_key(db, name="Cleaner", frm=None, until=None):
    body = UserCreate(display_name=name, role="guest",
                      valid_from=frm, valid_until=until)
    resp = create_user(body, owner=_owner(db), db=db)
    rec = (db.query(AccessKey).filter(AccessKey.user_id == resp["user"]["id"])
           .one())
    return resp["access_key"], rec


# ---------- валідація вікна при створенні ----------

def test_window_parses_and_stores():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    plain, rec = _windowed_key(db, frm=frm, until=until)
    assert plain.startswith("AHK-")
    assert rec.valid_from is not None and rec.valid_until is not None
    assert rec.valid_from < rec.valid_until
    assert rec.expired_at is None and rec.revoked_at is None


def test_window_both_or_neither():
    db = _db()
    with pytest.raises(HTTPException) as e:
        parse_valid_window(None, "2026-12-08T17:00")
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        parse_valid_window("2026-12-08T14:00", None)
    assert e.value.status_code == 422
    assert parse_valid_window(None, None) is None   # без вікна = постійний ключ


def test_window_rejects_bad_format_and_order():
    db = _db()
    with pytest.raises(HTTPException) as e:
        create_user(UserCreate(display_name="X", role="guest",
                               valid_from="tomorrow", valid_until="2026-12-08T17:00"),
                    owner=_owner(db), db=db)
    assert e.value.status_code == 422
    assert any("YYYY-MM-DD" in s for s in e.value.detail["errors"])
    with pytest.raises(HTTPException) as e:
        create_user(UserCreate(display_name="X", role="guest",
                               valid_from="2026-12-08T17:00",
                               valid_until="2026-12-08T14:00"),
                    owner=_owner(db), db=db)
    assert e.value.status_code == 422
    assert any("before" in s for s in e.value.detail["errors"])
    # у БД нічого не залишилось (профіль не створено)
    assert db.query(User).filter(User.display_name == "X").count() == 0


# ---------- вхід у вікні / до / після ----------

def test_login_inside_window():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    plain, _ = _windowed_key(db, frm=frm, until=until)
    d = login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
    assert d["session_kind"] == "key"
    assert tokens.resolve(d["token"]) is not None


def test_login_before_window_is_not_active_yet():
    _reset_tokens()
    db = _db()
    frm = (NOW + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M")
    plain, _ = _windowed_key(db, frm=frm, until=until)
    with pytest.raises(HTTPException) as e:
        login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
    assert e.value.status_code == 401
    assert "not active yet" in e.value.detail


def test_login_after_window_is_expired():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    plain, rec = _windowed_key(db, frm=frm, until=until)
    # помилка вікна навіть ДО sweep-а (сесія не створюється)
    with pytest.raises(HTTPException) as e:
        login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
    assert e.value.status_code == 401
    assert "expired" in e.value.detail and str(rec.valid_until.year) in e.value.detail
    assert tokens.active_count() == 0


def test_login_without_runtime_still_works_for_permanent_keys():
    """Юніт-виклик без request (стара поведінка R12): постійний ключ входить."""
    _reset_tokens()
    db = _db()
    plain, _ = _windowed_key(db)   # вікна нема
    d = login(LoginBody(key=plain), db=db)
    assert d["session_kind"] == "key"


# ---------- статуси в payload для Access ----------

def test_keys_payload_statuses_and_countdown():
    _reset_tokens()
    db = _db()
    _windowed_key(db, name="Scheduled Key",
                  frm=(NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M"),
                  until=(NOW + timedelta(minutes=40)).strftime("%Y-%m-%dT%H:%M"))
    plain_active, _ = _windowed_key(
        db, name="Active Key",
        frm=(NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M"),
        until=(NOW + timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M"))
    _windowed_key(db, name="Past Key",
                  frm=(NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M"),
                  until=(NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
    _windowed_key(db, name="Permanent Key")
    login(LoginBody(key=plain_active), request=_fake_request(NOW), db=db)

    rows = {r["user"]: r for r in keys_payload(db, now=NOW)}
    assert rows["Scheduled Key"]["status"] == "scheduled"
    assert rows["Scheduled Key"]["active_sessions"] == 0
    assert rows["Active Key"]["status"] == "active"
    assert rows["Active Key"]["seconds_left"] == 20 * 60      # каундаун
    assert rows["Active Key"]["active_sessions"] == 1
    assert rows["Past Key"]["status"] == "expired"            # вікно минуло
    assert rows["Permanent Key"]["status"] == "active"
    assert rows["Permanent Key"]["seconds_left"] is None

    # ручна ревокація -> статус revoked (незалежно від вікна)
    revoked = db.query(AccessKey).filter(
        AccessKey.user_id == rows["Past Key"]["user_id"]).one()
    revoked.revoked_at = NOW
    db.commit()
    rows = {r["user"]: r for r in keys_payload(db, now=NOW)}
    assert rows["Past Key"]["status"] == "revoked"


def test_payload_countdown_seconds():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW + timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M")
    plain, _ = _windowed_key(db, name="Countdown", frm=frm, until=until)
    login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
    row = keys_payload(db, now=NOW)[0]
    assert row["status"] == "active"
    assert row["seconds_left"] == 20 * 60
    assert row["active_sessions"] == 1


# ---------- самознищення (expire_due_keys + Jobs) ----------

def test_expire_due_keys_pure_logic():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    plain, rec = _windowed_key(db, frm=frm, until=until)
    token = login(LoginBody(key=plain), request=_fake_request(
        NOW - timedelta(hours=2)), db=db)["token"]
    assert tokens.resolve(token) is not None

    events = keys_sec.expire_due_keys(db, NOW)
    assert len(events) == 1
    ev = events[0]
    assert ev["key_id"] == rec.id and ev["sessions_closed"] == 1
    assert ev["valid_until"] == rec.valid_until.isoformat()
    assert tokens.resolve(token) is None, "активна key-сесія вмирає на межі вікна"
    db.refresh(rec)
    assert rec.expired_at == NOW

    # повторний sweep — нічого не робить (ідемпотентно)
    assert keys_sec.expire_due_keys(db, NOW + timedelta(minutes=1)) == []


def test_expire_skips_future_revoked_and_permanent():
    _reset_tokens()
    db = _db()
    _, past = _windowed_key(db, name="Past", frm="2026-12-08T10:00",
                            until="2026-12-08T11:00")
    _, future = _windowed_key(db, name="Future", frm="2026-12-08T20:00",
                              until="2026-12-08T21:00")
    _, permanent = _windowed_key(db, name="Permanent")
    _, rec_revoked = _windowed_key(db, name="Revoked",
                                   frm="2026-12-08T10:00",
                                   until="2026-12-08T11:00")
    rec_revoked.revoked_at = NOW
    db.commit()
    events = keys_sec.expire_due_keys(db, NOW)
    assert {e["key_id"] for e in events} == {past.id}   # лише прострочений
    db.expire_all()
    assert db.get(AccessKey, future.id).expired_at is None
    assert db.get(AccessKey, permanent.id).expired_at is None
    assert db.get(AccessKey, rec_revoked.id).expired_at is None


def test_jobs_on_minute_runs_sweep_in_fast(tmp_setup_db):
    """Sweep всередині on_minute і в fast-forward (sim skip / generate_history)."""
    from app.jobs import Jobs
    events: list[tuple[str, dict]] = []
    rt = SimpleNamespace(hub=SimpleNamespace(
        broadcast_sync=lambda t, d: events.append((t, d))))
    jobs = Jobs(rt)
    after = NOW + timedelta(hours=3)
    asyncio.run(jobs.on_minute(after.replace(minute=5), fast=True))
    kinds = [t for t, _ in events]
    assert "key_expired" in kinds, "sweep повенен спрацювати і в fast"
    payload = dict(events)["key_expired"]["keys"]
    assert payload[0]["user"] == "Cleaner"


# ---------- журнал рішень (R15, тип system) ----------

def test_decision_journal_records_self_destruct(tmp_setup_db):
    from app.ai.decisions import collect
    db = tmp_setup_db
    after = NOW + timedelta(hours=3)
    keys_sec.expire_due_keys(db, after)   # ідемпотентно (може вже бути після Jobs)
    out = collect(db, after, days=7, kind="system")
    out = collect(db, NOW, days=7, kind="system")
    assert out["counter"]["by_type"]["system"] == 1
    entry = out["decisions"][0]
    assert entry["type"] == "system" and entry["subtype"] == "key_expired"
    assert entry["decided_by"] == "system" and entry["tokens"] == 0
    assert entry["input"]["valid_until"] is not None
    assert "annulled" in entry["outcome"]
    # фільтр за іншим типом не повертає key_expired
    out_all = collect(db, after, days=7)
    assert out_all["counter"]["by_type"]["system"] == 1


# ---------- інтеграція: реальна БД через SessionLocal ----------

@pytest.fixture(scope="module")
def tmp_setup_db():
    """Seed у тимчасовій БД + вікно-ключ «Cleaner» для Jobs-тесту."""
    from app.db import SessionLocal, engine
    from app.seed import seed_all
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_all(db)
        resp = create_user(
            UserCreate(display_name="Cleaner", role="guest",
                       valid_from=NOW.strftime("%Y-%m-%dT%H:%M"),
                       valid_until=(NOW + timedelta(hours=2))
                       .strftime("%Y-%m-%dT%H:%M")),
            owner=db.get(User, 1), db=db)
        plain = resp["access_key"]
        # вхід У вікні -> жива key-сесія
        d = login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
        assert tokens.resolve(d["token"]) is not None
        yield db
    finally:
        db.close()


def main() -> None:
    import sys
    sys.exit(pytest.main([__file__, "-q"]))


if __name__ == "__main__":
    main()
