"""Юніт-тести login-сесій (E3-P2): токени in-memory, реальний час, без LLM.

Запуск:  cd backend && .venv/bin/python -m tests.test_auth_login
"""
import time

import app.security.tokens as tokens
from app.config import settings


def test_default_admin_credentials():
    """Дефолт у конфігу: admin / nimda (перевизначається через .env)."""
    assert settings.admin_username == "admin"
    assert settings.admin_password == "nimda"


def test_create_resolve_attach_revoke():
    tokens._sessions.clear()
    s = tokens.create_session(1)
    assert tokens.resolve(s.token) is not None
    assert tokens.resolve(s.token).user_id == 1

    # «підключення до акаунта»: attach переприв'язує, TTL не подовжується
    before = tokens.resolve(s.token).expires_at
    assert tokens.attach(s.token, 2).user_id == 2
    assert tokens.resolve(s.token).user_id == 2
    assert tokens.resolve(s.token).expires_at == before

    assert tokens.resolve("не-існуючий") is None
    assert tokens.attach("не-існуючий", 1) is None
    assert tokens.revoke(s.token) is True
    assert tokens.resolve(s.token) is None          # logout одразу діє
    assert tokens.revoke(s.token) is False          # повторний logout — no-op


def test_ttl_expiry_purges_session():
    tokens._sessions.clear()
    s = tokens.create_session(1)
    assert tokens.active_count() == 1

    # час пішов вперед понад TTL -> сесія прострочена
    real_now = time.time
    try:
        time.time = lambda: real_now() + tokens.TOKEN_TTL_S + 1
        assert tokens.resolve(s.token) is None
        assert tokens.active_count() == 0
    finally:
        time.time = real_now


def test_sessions_are_unguessable_and_unique():
    tokens._sessions.clear()
    toks = {tokens.create_session(i).token for i in range(20)}
    assert len(toks) == 20 and all(len(t) >= 24 for t in toks)
    tokens._sessions.clear()


def main() -> None:
    tests = [(n, f) for n, f in globals().items()
             if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"PASS: {len(tests)} тестів login-сесій")


if __name__ == "__main__":
    main()
