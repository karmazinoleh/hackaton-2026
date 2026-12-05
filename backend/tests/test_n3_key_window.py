"""Тести N3 (issue #32): гостьовий ключ із вікном дії та самознищенням.

Покриває AC issue:
  * ключ працює лише у вказаному вікні (ВІРТУАЛЬНИЙ час): до вікна — «not
    active yet», після — «ключ прострочений» (401 з людською причиною);
  * активна key-сесія вмирає на межі вікна (sweep, у т.ч. в fast);
  * власник бачить статуси ключів (scheduled/active/expired/revoked) і
    секунди до самознищення;
  * самознищення пишеться в журнал рішень (тип system, 0 токенів).

Без залежності pytest (CI: run_unit_tests.py запускає модулі як скрипти),
але працює і під pytest.

Запуск:  cd backend && .venv/bin/python -m tests.test_n3_key_window
"""
import asyncio
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

# тимчасова БД ДО імпорту app.* — інтеграційна частина (Jobs) юзає SessionLocal
_TMP = tempfile.mkdtemp(prefix="n3-test-")
os.environ["SMARTHOME_DB"] = os.path.join(_TMP, "test.db")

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


class _ExcBox:
    """Спійманий виняток (ctx.value) — міні-заміна pytest.raises.ExcInfo."""
    value: Exception | None = None


@contextmanager
def _raises(status_code: int, match: str | None = None):
    """Міні-заміна pytest.raises: очікуємо HTTPException зі статусом.
    `with _raises(...) as ctx:` -> спійманий виняток у ctx.value."""
    box = _ExcBox()
    try:
        yield box
    except HTTPException as e:
        box.value = e
        assert e.status_code == status_code, f"{e.status_code} != {status_code}: {e.detail}"
        if match:
            assert match in str(e.detail), f"«{match}» не знайдено в {e.detail}"
    else:
        raise AssertionError(f"очікували HTTPException {status_code}, а його не було")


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
    with _raises(422):
        parse_valid_window(None, "2026-12-08T17:00")
    with _raises(422):
        parse_valid_window("2026-12-08T14:00", None)
    assert parse_valid_window(None, None) is None   # без вікна = постійний ключ


def test_window_rejects_bad_format_and_order():
    db = _db()
    with _raises(422, match="YYYY-MM-DD"):
        create_user(UserCreate(display_name="X", role="guest",
                               valid_from="tomorrow", valid_until="2026-12-08T17:00"),
                    owner=_owner(db), db=db)
    with _raises(422, match="before"):
        create_user(UserCreate(display_name="X", role="guest",
                               valid_from="2026-12-08T17:00",
                               valid_until="2026-12-08T14:00"),
                    owner=_owner(db), db=db)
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
    with _raises(401, match="not active yet"):
        login(LoginBody(key=plain), request=_fake_request(NOW), db=db)


def test_login_after_window_is_expired():
    _reset_tokens()
    db = _db()
    frm = (NOW - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M")
    until = (NOW - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    plain, rec = _windowed_key(db, frm=frm, until=until)
    # помилка вікна навіть ДО sweep-а (сесія не створюється), з датою вікна
    with _raises(401, match="expired") as ctx:
        login(LoginBody(key=plain), request=_fake_request(NOW), db=db)
    assert str(rec.valid_until.year) in ctx.value.detail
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
    # момент смерті = ТОЧНА межа вікна (не час sweep-а) — чесний журнал
    assert rec.expired_at == rec.valid_until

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


# ---------- інтеграція: реальна БД через SessionLocal (як у Jobs) ----------

_SETUP: dict = {}


def _setup_db():
    """Seed у тимчасовій файловій БД + вікно-ключ «Cleaner» + жива сесія."""
    if "db" in _SETUP:
        return _SETUP["db"]
    from app.db import SessionLocal, engine
    from app.seed import seed_all
    Base.metadata.create_all(engine)
    db = SessionLocal()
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
    _SETUP["db"] = db
    return db


def test_jobs_on_minute_runs_sweep_in_fast():
    """Sweep всередині on_minute і в fast-forward (sim skip / generate_history).

    У fast sweep ходить на minute % 10 == 0 (продуктивність 43k тіків
    30-денного skip); expired_at все одно фіксується точною межею вікна.
    """
    from app.jobs import Jobs
    db = _setup_db()
    # власний ключ для цього тесту (інші тести вже могли спалити Cleaner)
    resp = create_user(
        UserCreate(display_name="Night Guard", role="guest",
                   valid_from=NOW.strftime("%Y-%m-%dT%H:%M"),
                   valid_until=(NOW + timedelta(hours=1))
                   .strftime("%Y-%m-%dT%H:%M")),
        owner=db.get(User, 1), db=db)
    events: list[tuple[str, dict]] = []
    rt = SimpleNamespace(hub=SimpleNamespace(
        broadcast_sync=lambda t, d: events.append((t, d))))
    jobs = Jobs(rt)
    after = NOW + timedelta(hours=3)
    asyncio.run(jobs.on_minute(after.replace(minute=10), fast=True))
    kinds = [t for t, _ in events]
    assert "key_expired" in kinds, "sweep повенен спрацювати і в fast"
    # (інші тести могли спалити свої ключі — шукаємо СВІЙ ключ у події)
    payload = dict(events)["key_expired"]["keys"]
    assert "Night Guard" in [p["user"] for p in payload]
    guard = next(p for p in payload if p["user"] == "Night Guard")
    db.expire_all()
    rec = (db.query(AccessKey)
           .filter(AccessKey.user_id == guard["user_id"]).one())
    assert rec.expired_at == rec.valid_until, "час смерті = межа вікна"


def test_decision_journal_records_self_destruct():
    from app.ai.decisions import collect
    db = _setup_db()
    after = NOW + timedelta(hours=3)
    keys_sec.expire_due_keys(db, after)   # ідемпотентно (може вже бути після Jobs)
    out = collect(db, after, days=7, kind="system")
    assert out["counter"]["by_type"]["system"] >= 1
    # шукаємо СВІЙ запис (інші тести могли додати свої самознищення)
    entries = [e for e in out["decisions"]
               if e["type"] == "system" and e["subtype"] == "key_expired"
               and e["input"]["profile"] == "Cleaner"]
    assert entries, "має бути запис самознищення ключа Cleaner"
    entry = entries[0]
    assert entry["decided_by"] == "system" and entry["tokens"] == 0
    assert entry["input"]["valid_until"] is not None
    assert "annulled" in entry["outcome"]
    # ts у журналі = точний момент самознищення (межа вікна)
    assert entry["ts"] == datetime.fromisoformat(entry["input"]["valid_until"])


def main() -> None:
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів N3 (вікно дії ключа + самознищення)")


if __name__ == "__main__":
    main()
