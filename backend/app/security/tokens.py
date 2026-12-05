"""Короткоживучі сесійні токени (E3-P2 + R12): in-memory, без нових залежностей.

Логін admin/<пароль з конфігу> -> bearer-токен -> «підключення» до демо-
акаунта (attach). Це сесія РЕАЛЬНОГО інтерактиву, тому TTL — реальний час
(time.time), а не віртуальний годинник симуляції (rt.clock — тільки для домену).

R12: сесії мають ТИП (kind):
  - "admin"    — демо-оператор (attach до будь-якого акаунта дозволено);
  - "password" — профіль з логіном/паролем (attach дозволено — паритет);
  - "key"      — вхід за унікальним ключем доступу: ПРИВ'ЯЗАНА до профілю,
                 attach заблоковано (сесія не може перейти на інші профілі).
Revocation list: відкликані токени не резолвляться навіть до витікання TTL.
"""
import secrets
import threading
import time
from dataclasses import dataclass, field

TOKEN_TTL_S = 12 * 3600   # реальних годин


@dataclass
class Session:
    token: str
    user_id: int          # до якого демо-акаунта підключена сесія
    created_at: float
    expires_at: float
    kind: str = "admin"   # admin | password | key (R12)
    key_id: int | None = None   # access_keys.id, якщо сесія створена ключем
    attached: bool = field(default=False, repr=False)  # уже перемикалась


_lock = threading.Lock()
_sessions: dict[str, Session] = {}
_revoked: set[str] = set()    # revocation list (R12): logout/revoke ключа


def _purge_locked() -> None:
    """Видалити прострочені (під локом; time.time дешевий)."""
    now = time.time()
    for t in [t for t, s in _sessions.items() if s.expires_at <= now]:
        del _sessions[t]


def create_session(user_id: int, kind: str = "admin",
                   key_id: int | None = None) -> Session:
    token = secrets.token_urlsafe(24)
    now = time.time()
    s = Session(token=token, user_id=user_id, created_at=now,
                expires_at=now + TOKEN_TTL_S, kind=kind, key_id=key_id)
    with _lock:
        _purge_locked()
        _sessions[token] = s
    return s


def resolve(token: str) -> Session | None:
    with _lock:
        if token in _revoked:
            return None
        _purge_locked()
        return _sessions.get(token)


def attach(token: str, user_id: int) -> Session | None:
    """Перепідключити сесію до іншого демо-акаунта (TTL не подовжуємо).

    key-сесії (R12) не перемикаються на інші профілі — повертаємо None
    (API відповість 403; подвійний бар'єр на рівні і API, і токенів).
    """
    with _lock:
        s = _sessions.get(token)
        if s is None:
            return None
        if s.kind == "key":
            return None
        s.user_id = user_id
        s.attached = True
        return s


def revoke(token: str) -> bool:
    """Внести токен до revocation list (навіть якщо він уже не в памʼяті)."""
    with _lock:
        was = _sessions.pop(token, None) is not None
        _revoked.add(token)
        return was


def revoke_by_key_id(key_id: int) -> int:
    """R12: відкликати ВСІ сесії, створені ключем (ревокація з Access)."""
    with _lock:
        dead = [t for t, s in _sessions.items() if s.key_id == key_id]
        for t in dead:
            _revoked.add(t)
            del _sessions[t]
        return len(dead)


def revoke_by_user(user_id: int) -> int:
    """R12: сесії видаленого профілю вмирають одразу."""
    with _lock:
        dead = [t for t, s in _sessions.items() if s.user_id == user_id]
        for t in dead:
            _revoked.add(t)
            del _sessions[t]
        return len(dead)


def count_by_key_id(key_id: int) -> int:
    """Скільки живих сесій створено ключем (для списку в UI)."""
    with _lock:
        _purge_locked()
        return sum(1 for s in _sessions.values() if s.key_id == key_id)


def drop_from_revocation(token: str) -> None:
    """Прибрати з revocation list (тест-хелпер; живі токени не реалізовуються)."""
    with _lock:
        _revoked.discard(token)


def active_count() -> int:
    with _lock:
        _purge_locked()
        return len(_sessions)
