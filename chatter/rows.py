"""Sealed rows and keyed fingerprints, both derived from the vault's data key."""

import base64
import binascii
import hashlib
import hmac
import json

from chatter import crypto
from chatter.crypto import DecryptionError
from chatter.vault import Vault

ROW_KEY_INFO = b"pychatter:rows:v1"
INDEX_KEY_INFO = b"pychatter:index:v1"

_ROW_PREFIX = "r1:"
_FP_BYTES = 16


class RowCipher:
    def __init__(self, vault: Vault):
        self._row_key = vault.subkey(ROW_KEY_INFO)
        self._index_key = vault.subkey(INDEX_KEY_INFO)

    def fingerprint(self, label: str, value: str) -> str:
        digest = hmac.new(self._index_key, f"{label}|{value}".encode(), hashlib.sha256).digest()
        return digest[:_FP_BYTES].hex()

    def seal(self, table: str, row_id: int, fp: str, data: dict) -> str:
        plaintext = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        blob = crypto.seal(self._row_key, plaintext, _aad(table, row_id, fp))
        return _ROW_PREFIX + base64.b64encode(blob).decode("ascii")

    def open(self, table: str, row_id: int, fp: str, blob: str | None) -> dict | None:
        if not blob or not blob.startswith(_ROW_PREFIX):
            return None
        try:
            raw = base64.b64decode(blob[len(_ROW_PREFIX) :], validate=True)
            data = json.loads(crypto.open_(self._row_key, raw, _aad(table, row_id, fp)))
        except (binascii.Error, ValueError, DecryptionError):  # ValueError covers bad JSON/UTF-8
            return None
        return data if isinstance(data, dict) else None


def _aad(table: str, row_id: int, fp: str) -> bytes:
    return f"{table}|{row_id}|{fp}".encode()
