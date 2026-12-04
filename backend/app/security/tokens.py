"""Короткоживучі сесійні токени (E3-P2): in-memory, без нових залежностей.

Логін admin/<пароль з конфігу> -> bearer-токен -> «підключення» до демо-
акаунта (attach). Це сесія РЕАЛЬНОГО інтерактиву, тому TTL — реальний час
(time.time), а не віртуальний годинник симуляції (rt.clock — тільки для домену).
"""
import secrets
import threading
import time
from dataclasses import dataclass

TOKEN_TTL_S = 12 * 3600   # реальних годин


@dataclass
class Session:
    token: str
    user_id: int          # до якого демо-акаунта підключена сесія
    created_at: float
    expires_at: float


_lock = threading.Lock()
_sessions: dict[str, Session] = {}


def _purge_locked() -> None:
    """Видалити прострочені (під локом; time.time дешевий)."""
    now = time.time()
    for t in [t for t, s in _sessions.items() if s.expires_at <= now]:
        del _sessions[t]


def create_session(user_id: int) -> Session:
    token = secrets.token_urlsafe(24)
    now = time.time()
    s = Session(token=token, user_id=user_id, created_at=now,
                expires_at=now + TOKEN_TTL_S)
    with _lock:
        _purge_locked()
        _sessions[token] = s
    return s


def resolve(token: str) -> Session | None:
    with _lock:
        _purge_locked()
        return _sessions.get(token)


def attach(token: str, user_id: int) -> Session | None:
    """Перепідключити сесію до іншого демо-акаунта (TTL не подовжуємо)."""
    with _lock:
        s = _sessions.get(token)
        if s is None:
            return None
        s.user_id = user_id
        return s


def revoke(token: str) -> bool:
    with _lock:
        return _sessions.pop(token, None) is not None


def active_count() -> int:
    with _lock:
        _purge_locked()
        return len(_sessions)
