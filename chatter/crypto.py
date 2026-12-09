"""Encryption primitives: scrypt key derivation, AES-256-GCM, password rules."""

import hashlib
import os
import string

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KDF_N = 2**15
KDF_R = 8
KDF_P = 1
SALT_LEN = 16
NONCE_LEN = 12
_KEY_LEN = 32
_TAG_LEN = 16
_MAXMEM = 64 * 1024 * 1024

MIN_PASSWORD_LENGTH = 12
PW_TOO_SHORT = "Password must be at least 12 characters."
PW_NOT_ASCII = "Use only plain keyboard characters (printable ASCII)."
PW_CLASSES = "Password needs an uppercase letter, a lowercase letter, a number and a symbol."
PW_MISMATCH = "Passwords don't match."


class DecryptionError(Exception):
    """Wrong key, wrong associated data, or corrupted/truncated data."""


def derive_key(password: str, salt: bytes, n: int | None = None) -> bytes:
    """Derive a 32-byte key; n defaults to the current module-level KDF_N."""
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=KDF_N if n is None else n,
        r=KDF_R,
        p=KDF_P,
        dklen=_KEY_LEN,
        maxmem=_MAXMEM,
    )


def hkdf(key: bytes, info: bytes, length: int = _KEY_LEN) -> bytes:
    """HKDF-SHA256 sub-key of `key`, separated by `info`."""
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=info).derive(key)


def seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """Encrypt; returns nonce || ciphertext || tag."""
    nonce = os.urandom(NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def open_(key: bytes, blob: bytes, aad: bytes) -> bytes:
    """Decrypt a seal() blob; any failure raises DecryptionError."""
    if len(blob) < NONCE_LEN + _TAG_LEN:
        raise DecryptionError("data too short")
    try:
        return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], aad)
    except (InvalidTag, ValueError) as exc:
        raise DecryptionError("decryption failed") from exc


def validate_password(password: str, confirm: str) -> str | None:
    """Return an error message, or None if the password is acceptable."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return PW_TOO_SHORT
    if not all(c in string.printable[:-5] for c in password):
        return PW_NOT_ASCII
    has_symbol = any(c in string.punctuation for c in password)
    if not (
        any(c in string.ascii_uppercase for c in password)
        and any(c in string.ascii_lowercase for c in password)
        and any(c in string.digits for c in password)
        and has_symbol
    ):
        return PW_CLASSES
    if password != confirm:
        return PW_MISMATCH
    return None
