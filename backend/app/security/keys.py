"""Ключі доступу та паролі профілів (R12): хешування без нових залежностей.

Ключ — високентропійний випадковий рядок `AHK-…`, тому для нього достатньо
швидкого sha256 (перебір нереальний). Паролі людей — pbkdf2_hmac з сіллю.
Сам ключ живе ТІЛЬКИ у відповіді API один раз; у БД — лише хеш + підказка.

N3 (#32): у ключа може бути вікно дії у ВІРТУАЛЬНОМУ часі (valid_from /
valid_until). Тут — чиста логіка: перевірка вікна при вході та хвилинний
«самознищувач» (expire_due_keys), який детерміновано анулює прострочені
ключі й повертає список подій для WS та журналу рішень.
"""
import hashlib
import secrets
from datetime import datetime

from sqlalchemy.orm import Session

# Ключі доступу
KEY_PREFIX = "AHK-"


def window_error(valid_from: datetime | None, valid_until: datetime | None,
                 now: datetime) -> str | None:
    """Чесна перевірка вікна: чому ключ зараз не приймається (EN, людською).

    None = ключ діє. До вікна — «not active yet», після — «expired»
    («ключ прострочений» за AC issue #32).
    """
    if valid_from is not None and now < valid_from:
        return (f"ACCESS_DENIED: This access key is not active yet — "
                f"it becomes valid at {valid_from.strftime('%Y-%m-%d %H:%M')} "
                f"(home time).")
    if valid_until is not None and now >= valid_until:
        return (f"ACCESS_DENIED: This access key has expired — "
                f"it was valid until {valid_until.strftime('%Y-%m-%d %H:%M')} "
                f"(home time).")
    return None


def new_access_key() -> tuple[str, str, str]:
    """Згенерувати ключ -> (відкритий текст — показати один раз, хеш, підказка)."""
    plain = KEY_PREFIX + secrets.token_urlsafe(18)
    return plain, hash_access_key(plain), plain[-4:]


def hash_access_key(plain: str) -> str:
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()


def verify_access_key(plain: str, key_hash: str) -> bool:
    return secrets.compare_digest(hash_access_key(plain), key_hash)


# Паролі профілів (людські, низька ентропія -> повільний хеш)

_PBKDF2_ITERS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             salt.encode("utf-8"), _PBKDF2_ITERS)
    return f"pbkdf2${_PBKDF2_ITERS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("pbkdf2$"):
        return False
    try:
        _, iters, salt, dk_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 salt.encode("utf-8"), int(iters))
        return secrets.compare_digest(dk.hex(), dk_hex)
    except (ValueError, TypeError):
        return False


# ---------- N3: самознищення прострочених ключів ----------

def expire_due_keys(db: Session, now: datetime) -> list[dict]:
    """Анулювати ключі, вікно яких закрилось (віртуальний час).

    Детерміновано, без LLM; викликається хвилинним sweep-ом (jobs.py) — у т.ч.
    під час fast-forward (sim skip / generate_history), тож 30-денний стрибок
    чесно вбиває всі ключі, чиї вікна минули. Повертає події для WS і журналу:
    [{key_id, user_id, user, valid_until, sessions_closed}].
    """
    from . import tokens
    from ..models import AccessKey, User

    rows = (db.query(AccessKey)
            .filter(AccessKey.valid_until.isnot(None),
                    AccessKey.revoked_at.is_(None),
                    AccessKey.expired_at.is_(None),
                    AccessKey.valid_until <= now).all())
    events: list[dict] = []
    for k in rows:
        # момент смерті = ТОЧНА межа вікна (не час sweep-а): у fast-режимі
        # sweep ходить кожні 10 хв, але час самознищення не зсувається
        k.expired_at = k.valid_until
        killed = tokens.revoke_by_key_id(k.id)   # усі живі key-сесії вмирають
        user = db.get(User, k.user_id)
        events.append({"key_id": k.id, "user_id": k.user_id,
                       "user": user.display_name if user else "?",
                       "valid_until": k.valid_until.isoformat() if k.valid_until else None,
                       "sessions_closed": killed})
    if events:
        db.commit()
    return events
