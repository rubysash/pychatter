import pytest

from chatter import crypto
from chatter.crypto import DecryptionError, derive_key, open_, seal, validate_password


def _key():
    return derive_key("pw", b"s" * 16)


def test_seal_open_roundtrip():
    k = _key()
    blob = seal(k, b"hi", b"a")
    assert open_(k, blob, b"a") == b"hi"
    assert seal(k, b"hi", b"a") != blob


def test_open_rejects_wrong_key_aad_and_garbage():
    k = _key()
    blob = seal(k, b"hi", b"a")
    flipped = bytearray(blob)
    flipped[-1] ^= 1
    cases = [
        (derive_key("other", b"s" * 16), blob, b"a"),
        (k, blob, b"b"),
        (k, b"", b"a"),
        (k, b"short", b"a"),
        (k, bytes(flipped), b"a"),
    ]
    for key, data, aad in cases:
        with pytest.raises(DecryptionError):
            open_(key, data, aad)


def test_derive_key_deterministic_and_salted():
    a = derive_key("pw", b"1" * 16)
    assert len(a) == 32
    assert a == derive_key("pw", b"1" * 16)
    assert a != derive_key("pw", b"2" * 16)


def test_hkdf_deterministic_32_bytes_and_separated_by_info():
    k = _key()
    a = crypto.hkdf(k, b"one")
    assert len(a) == 32
    assert a == crypto.hkdf(k, b"one")
    assert a != crypto.hkdf(k, b"two")
    assert a != k
    assert len(crypto.hkdf(k, b"one", 16)) == 16


@pytest.mark.parametrize(
    ("password", "confirm", "expected"),
    [
        ("Short-1a", "Short-1a", crypto.PW_TOO_SHORT),
        ("Pässword-12345", "Pässword-12345", crypto.PW_NOT_ASCII),
        ("alllowercase-123", "alllowercase-123", crypto.PW_CLASSES),
        ("NoSymbols12345", "NoSymbols12345", crypto.PW_CLASSES),
        ("Has Space 12a", "Has Space 12a", crypto.PW_CLASSES),
        ("Good-Password-1", "other", crypto.PW_MISMATCH),
        ("Good-Password-1", "Good-Password-1", None),
        ("Good Password-1", "Good Password-1", None),
    ],
)
def test_validate_password(password, confirm, expected):
    assert validate_password(password, confirm) == expected
