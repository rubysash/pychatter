import pytest

from chatter import crypto
from chatter.crypto import DecryptionError
from chatter.vault import DB_KEY_SETTING, Vault


def test_setting_name():
    assert DB_KEY_SETTING == "db_key"


def test_create_then_unlock():
    vault, setting = Vault.create("Correct-Horse-9")
    assert setting.startswith("scrypt$")
    other = Vault.unlock("Correct-Horse-9", setting)
    assert other is not None
    token = vault.encrypt("hi", b"aad")
    assert other.decrypt(token, b"aad") == b"hi"


@pytest.mark.parametrize(
    "setting",
    [None, "", "scrypt$3$8$1$x$y", "scrypt$1024$99$1$AAAA$AAAA", "scrypt$1024$8$1$!!$!!", "nope$1$2"],
)
def test_wrong_password_and_bad_settings_return_none(setting):
    assert Vault.unlock("Correct-Horse-9", setting) is None


def test_wrong_password_returns_none():
    _, setting = Vault.create("Correct-Horse-9")
    assert Vault.unlock("Wrong-Horse-9!", setting) is None


def test_wrap_keeps_same_key():
    vault, _ = Vault.create("Correct-Horse-9")
    token = vault.encrypt(b"data", b"a")
    wrapped = vault.wrap("New-Password-7!")
    assert Vault.unlock("Correct-Horse-9", wrapped) is None
    again = Vault.unlock("New-Password-7!", wrapped)
    assert again is not None and again.decrypt(token, b"a") == b"data"


def test_field_roundtrip_and_aad_binding():
    vault, _ = Vault.create("Correct-Horse-9")
    token = vault.encrypt("héllo", b"row1")
    assert token.startswith("e1:")
    assert vault.decrypt(token, b"row1") == "héllo".encode()
    with pytest.raises(DecryptionError):
        vault.decrypt(token, b"row2")


@pytest.mark.parametrize("field", ["hello", "e1:!!!", "e1:", ""])
def test_decrypt_rejects_plain_and_garbage(field):
    vault, _ = Vault.create("Correct-Horse-9")
    with pytest.raises(DecryptionError):
        vault.decrypt(field, b"a")


def test_setting_survives_kdf_n_change(monkeypatch):
    vault, setting = Vault.create("Correct-Horse-9")
    assert setting.split("$")[1] == str(crypto.KDF_N)
    monkeypatch.setattr(crypto, "KDF_N", 2**11)
    again = Vault.unlock("Correct-Horse-9", setting)
    assert again is not None
    assert again.decrypt(vault.encrypt("x", b"a"), b"a") == b"x"
    assert vault.wrap("Other-Pass-12!").split("$")[1] == str(2**11)


def test_subkey_differs_from_data_key_and_per_label():
    vault, _ = Vault.create("Correct-Horse-9")
    a = vault.subkey(b"label-a")
    assert len(a) == 32
    assert a != vault._key
    assert a != vault.subkey(b"label-b")
    assert a == vault.subkey(b"label-a")


def test_derive_key_n_override():
    salt = b"s" * 16
    assert crypto.derive_key("pw", salt, n=2**10) != crypto.derive_key("pw", salt, n=2**11)
    assert crypto.derive_key("pw", salt, n=2**10) == crypto.derive_key("pw", salt, n=2**10)


@pytest.mark.parametrize("n", [2**16, 2**17, 2**20])
def test_unlock_with_a_cost_beyond_the_memory_limit_returns_none(n):
    """A tampered or foreign setting must not crash unlock: scrypt refuses these
    under the 64 MiB limit (2**16 is accepted by the check but still too big)."""
    _, setting = Vault.create("Correct-Horse-9")
    parts = setting.split("$")
    parts[1] = str(n)
    assert Vault.unlock("Correct-Horse-9", "$".join(parts)) is None


def test_unlock_survives_memory_error(monkeypatch):
    _, setting = Vault.create("Correct-Horse-9")

    def no_memory(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(crypto, "derive_key", no_memory)
    assert Vault.unlock("Correct-Horse-9", setting) is None
