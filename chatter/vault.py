"""Vault: a random data key wrapped by a key derived from the lock password."""

import base64
import binascii
import os

from chatter import crypto
from chatter.crypto import DecryptionError

DB_KEY_SETTING = "db_key"

_PREFIX = "scrypt"
_FIELD_PREFIX = "e1:"
_WRAP_AAD = b"pychatter:db_key:v1"
_KEY_LEN = 32
_MAX_N = 2**16  # the 64 MiB scrypt limit (crypto._MAXMEM) refuses anything larger; unlock catches 2**16
_MAX_RP = 16


def _parse_int(text: str) -> int | None:
    # Length cap keeps int() off huge input (2**16 has 5 digits).
    if not (0 < len(text) <= 7 and text.isascii() and text.isdigit()):
        return None
    return int(text)


def _params_ok(n: int | None, r: int | None, p: int | None) -> bool:
    if n is None or r is None or p is None:
        return False
    if n < 2 or n > _MAX_N or n & (n - 1):
        return False
    return 1 <= r <= _MAX_RP and 1 <= p <= _MAX_RP


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class Vault:
    def __init__(self, key: bytes):
        self._key = key

    @classmethod
    def create(cls, password: str) -> tuple["Vault", str]:
        vault = cls(os.urandom(_KEY_LEN))
        return vault, vault.wrap(password)

    @classmethod
    def unlock(cls, password: str, setting: str | None) -> "Vault | None":
        if not setting:
            return None
        parts = setting.split("$")
        if len(parts) != 6 or parts[0] != _PREFIX:
            return None
        n, r, p = (_parse_int(part) for part in parts[1:4])
        # derive_key uses the module's r and p, so only those values are accepted.
        if not _params_ok(n, r, p) or (r, p) != (crypto.KDF_R, crypto.KDF_P):
            return None
        try:
            salt = base64.b64decode(parts[4], validate=True)
            wrapped = base64.b64decode(parts[5], validate=True)
        except (binascii.Error, ValueError):
            return None
        if not salt:
            return None
        try:
            key = crypto.open_(crypto.derive_key(password, salt, n), wrapped, _WRAP_AAD)
        except (DecryptionError, ValueError, MemoryError):  # ValueError: scrypt's memory limit
            return None
        return cls(key) if len(key) == _KEY_LEN else None

    def wrap(self, password: str) -> str:
        salt = os.urandom(crypto.SALT_LEN)
        n = crypto.KDF_N
        wrapped = crypto.seal(crypto.derive_key(password, salt, n), self._key, _WRAP_AAD)
        return "$".join((_PREFIX, str(n), str(crypto.KDF_R), str(crypto.KDF_P), _b64(salt), _b64(wrapped)))

    def subkey(self, info: bytes) -> bytes:
        return crypto.hkdf(self._key, info)

    def encrypt(self, plaintext: str | bytes, aad: bytes) -> str:
        data = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
        return _FIELD_PREFIX + _b64(crypto.seal(self._key, data, aad))

    def decrypt(self, field: str, aad: bytes) -> bytes:
        if not field.startswith(_FIELD_PREFIX):
            raise DecryptionError("not an encrypted field")
        try:
            blob = base64.b64decode(field[len(_FIELD_PREFIX) :], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise DecryptionError("bad encoding") from exc
        return crypto.open_(self._key, blob, aad)
