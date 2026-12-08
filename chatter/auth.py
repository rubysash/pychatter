"""Lock-screen password logic.

This is a privacy screen, not encryption: it hides the chat UI, while the
database stays readable on disk (D1). Passwords are hashed with scrypt.
"""

import base64
import hashlib
import hmac
import os

MIN_PASSWORD_LENGTH = 8
PASSWORD_KEY = "lock_password_hash"
IDLE_KEY = "lock_idle_minutes"
DEFAULT_IDLE_MINUTES = 5

_N = 16384
_R = 8
_P = 1
_DKLEN = 32
_SALT_LEN = 16
_MAX_N = 2**20
_MAX_RP = 16
_PREFIX = "scrypt"


def _derive(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen
    )


def hash_password(password: str) -> str:
    salt = os.urandom(_SALT_LEN)
    digest = _derive(password, salt, _N, _R, _P, _DKLEN)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"{_PREFIX}${_N}${_R}${_P}${salt_b64}${hash_b64}"


def _parse_int(text: str) -> int | None:
    # Length cap keeps int() off huge input; 2**20 has 7 digits.
    if not (0 < len(text) <= 7 and text.isascii() and text.isdigit()):
        return None
    return int(text)


def _params_ok(n: int | None, r: int | None, p: int | None) -> bool:
    if n is None or r is None or p is None:
        return False
    if n < 2 or n > _MAX_N or n & (n - 1):
        return False
    return 1 <= r <= _MAX_RP and 1 <= p <= _MAX_RP


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != _PREFIX:
        return False
    n, r, p = (_parse_int(part) for part in parts[1:4])
    if not _params_ok(n, r, p):
        return False
    try:
        salt = base64.b64decode(parts[4], validate=True)
        expected = base64.b64decode(parts[5], validate=True)
        if not salt or not 16 <= len(expected) <= 64:
            return False
        actual = _derive(password, salt, n, r, p, len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def validate_new_password(password: str, confirm: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password != confirm:
        return "Passwords don't match."
    return None


def backoff_seconds(failures: int) -> int:
    if failures <= 0:
        return 0
    return 2 ** (failures - 1) if failures <= 5 else 30
