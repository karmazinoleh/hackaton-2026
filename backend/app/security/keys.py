"""Ключі доступу та паролі профілів (R12): хешування без нових залежностей.

Ключ — високентропійний випадковий рядок `AHK-…`, тому для нього достатньо
швидкого sha256 (перебір нереальний). Паролі людей — pbkdf2_hmac з сіллю.
Сам ключ живе ТІЛЬКИ у відповіді API один раз; у БД — лише хеш + підказка.
"""
import hashlib
import secrets

# Ключі доступу
KEY_PREFIX = "AHK-"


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
