from chatter.auth import (
    MIN_PASSWORD_LENGTH,
    backoff_seconds,
    hash_password,
    validate_new_password,
    verify_password,
)


def test_roundtrip():
    assert verify_password("correct horse", hash_password("correct horse"))


def test_wrong_password():
    assert not verify_password("wrong horse", hash_password("correct horse"))


def test_salted():
    first = hash_password("same password")
    second = hash_password("same password")
    assert first != second
    assert verify_password("same password", first)
    assert verify_password("same password", second)


def test_format():
    stored = hash_password("correct horse")
    assert stored.startswith("scrypt$16384$8$1$")
    assert len(stored.split("$")) == 6


def test_exact_unicode_and_whitespace():
    stored = hash_password("  pässwörd 🔒  ")
    assert verify_password("  pässwörd 🔒  ", stored)
    assert not verify_password("pässwörd 🔒", stored)


def test_malformed_stored_is_false_not_error():
    for stored in [
        None,
        "",
        "garbage",
        "scrypt$x",
        "scrypt$16384$8$1$!!$!!",
    ]:
        assert verify_password("anything", stored) is False


def test_tampered_params_are_false_not_error():
    salt_b64, hash_b64 = hash_password("correct horse").split("$")[4:]
    for params in [
        "scrypt$abc$8$1",
        "scrypt$16385$8$1",  # not a power of two
        "scrypt$2097152$8$1",  # above 2**20
        "scrypt$16384$0$1",
        "scrypt$16384$99$1",
        "scrypt$16384$8$0",
        "scrypt$16384$8$99",
        "scrypt$²$8$1",  # superscript two: isdigit() but not int()
        "scrypt$" + "9" * 5000 + "$8$1",  # int() would raise on huge input
    ]:
        stored = f"{params}${salt_b64}${hash_b64}"
        assert verify_password("correct horse", stored) is False


def test_min_password_length():
    assert MIN_PASSWORD_LENGTH == 8


def test_validate():
    assert validate_new_password("short", "short") == (
        "Password must be at least 8 characters."
    )
    assert validate_new_password("longenough", "different1") == (
        "Passwords don't match."
    )
    assert validate_new_password("longenough", "longenough") is None


def test_backoff():
    assert [backoff_seconds(n) for n in range(1, 9)] == [1, 2, 4, 8, 16, 30, 30, 30]
    assert backoff_seconds(0) == 0
