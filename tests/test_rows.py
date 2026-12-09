import base64
import hashlib
import hmac
import json

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from chatter import crypto
from chatter.rows import INDEX_KEY_INFO, ROW_KEY_INFO, RowCipher
from chatter.vault import Vault


@pytest.fixture
def cipher():
    vault, _ = Vault.create("Correct-Horse-9")
    return RowCipher(vault)


def test_sub_key_labels_are_distinct():
    assert ROW_KEY_INFO == b"pychatter:rows:v1"
    assert INDEX_KEY_INFO == b"pychatter:index:v1"


def test_known_answer_pins_sub_key_labels_and_layout():
    """A change to a label, the fingerprint layout or the AAD makes every existing database
    unreadable, so the values are computed here without RowCipher and pinned."""
    data_key = bytes(range(32))
    vault = Vault(data_key)

    def derive(info):
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(data_key)

    index_key, row_key = derive(b"pychatter:index:v1"), derive(b"pychatter:rows:v1")
    cipher = RowCipher(vault)
    fp = cipher.fingerprint("peer", "1.2.3.4")
    assert fp == hmac.new(index_key, b"peer|1.2.3.4", hashlib.sha256).digest()[:16].hex()
    assert fp == "5b9c0813c8b18d8513450b8cf2f33478"
    blob = cipher.seal("messages2", 7, fp, {"text": "hi"})
    raw = base64.b64decode(blob[3:])
    opened = AESGCM(row_key).decrypt(raw[:12], raw[12:], f"messages2|7|{fp}".encode())
    assert json.loads(opened) == {"text": "hi"}


def test_fingerprint_shape_and_stability(cipher):
    fp = cipher.fingerprint("peer", "10.0.0.5")
    assert len(fp) == 32
    int(fp, 16)
    assert fp == cipher.fingerprint("peer", "10.0.0.5")
    assert fp != cipher.fingerprint("conn", "10.0.0.5")
    assert fp != cipher.fingerprint("peer", "10.0.0.6")


def test_fingerprint_differs_between_vaults(cipher):
    other, _ = Vault.create("Correct-Horse-9")
    assert cipher.fingerprint("peer", "x") != RowCipher(other).fingerprint("peer", "x")


def test_fingerprint_same_for_the_same_data_key():
    vault, setting = Vault.create("Correct-Horse-9")
    again = Vault.unlock("Correct-Horse-9", setting)
    assert RowCipher(vault).fingerprint("seen", "m1") == RowCipher(again).fingerprint("seen", "m1")


def test_seal_open_roundtrip_with_emoji_and_nesting(cipher):
    data = {"text": "héllo 👋", "meta": {"n": [1, 2, {"ok": True}], "none": None}}
    fp = cipher.fingerprint("peer", "a")
    blob = cipher.seal("messages", 7, fp, data)
    assert blob.startswith("r1:")
    assert cipher.open("messages", 7, fp, blob) == data


def test_blob_hides_plaintext(cipher):
    fp = cipher.fingerprint("peer", "a")
    blob = cipher.seal("messages", 1, fp, {"text": "supersecret"})
    raw = base64.b64decode(blob[3:])
    assert b"supersecret" not in raw
    assert "supersecret" not in blob


def test_seal_is_randomised(cipher):
    fp = cipher.fingerprint("peer", "a")
    assert cipher.seal("t", 1, fp, {"a": 1}) != cipher.seal("t", 1, fp, {"a": 1})


def test_open_rejects_other_table_row_fp_and_vault(cipher):
    fp = cipher.fingerprint("peer", "a")
    blob = cipher.seal("messages", 1, fp, {"a": 1})
    other, _ = Vault.create("Correct-Horse-9")
    assert cipher.open("peers", 1, fp, blob) is None
    assert cipher.open("messages", 2, fp, blob) is None
    assert cipher.open("messages", 1, cipher.fingerprint("peer", "b"), blob) is None
    assert RowCipher(other).open("messages", 1, fp, blob) is None


def test_seen_rows_use_row_id_zero(cipher):
    fp = cipher.fingerprint("seen", "m1")
    blob = cipher.seal("seen2", 0, fp, {"at": 5})
    assert cipher.open("seen2", 0, fp, blob) == {"at": 5}


def test_open_rejects_tampering_and_garbage(cipher):
    fp = cipher.fingerprint("peer", "a")
    blob = cipher.seal("t", 1, fp, {"a": 1})
    raw = bytearray(base64.b64decode(blob[3:]))
    raw[-1] ^= 1
    flipped = "r1:" + base64.b64encode(bytes(raw)).decode("ascii")
    for bad in (flipped, None, "", "r1:@@", "r1:", "e1:" + blob[3:], blob[3:]):
        assert cipher.open("t", 1, fp, bad) is None


def test_open_rejects_valid_ciphertext_that_is_not_a_dict(cipher):
    fp = cipher.fingerprint("peer", "a")
    aad = f"t|1|{fp}".encode()
    key = cipher._row_key
    for payload in (b"[1]", b"not json", b"\xff\xfe"):
        blob = "r1:" + base64.b64encode(crypto.seal(key, payload, aad)).decode("ascii")
        assert cipher.open("t", 1, fp, blob) is None
