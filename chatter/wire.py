"""PCE2 wire frames: MAGIC || salt(16) || seal(key, json, aad=MAGIC || salt)."""

import json
import threading
from collections import OrderedDict
from dataclasses import dataclass

from chatter import crypto

MAGIC = b"PCE2"
MAX_AGE_SECONDS = 30 * 86400
_VERSION = 2
_CONTROL_VERSION = 3


class KeyCache:
    """Thread-safe cache so each (password, salt) pair is run through scrypt once."""

    MAX_ENTRIES = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: OrderedDict[tuple[str, bytes], bytes] = OrderedDict()
        self._inflight: dict[tuple[str, bytes], threading.Event] = {}

    def get(self, password: str, salt: bytes) -> bytes:
        k = (password, bytes(salt))
        while True:
            with self._lock:
                key = self._keys.get(k)
                if key is not None:
                    self._keys.move_to_end(k)
                    return key
                event = self._inflight.get(k)
                if event is None:
                    event = self._inflight[k] = threading.Event()
                    mine = True
                else:
                    mine = False
            if not mine:
                event.wait()
                continue
            try:
                key = crypto.derive_key(password, k[1])  # slow; never under the lock
                with self._lock:
                    self._keys[k] = key
                    while len(self._keys) > self.MAX_ENTRIES:
                        self._keys.popitem(last=False)
                return key
            finally:
                with self._lock:
                    self._inflight.pop(k, None)
                event.set()


@dataclass(frozen=True)
class Candidate:
    conn_key: str
    password: str
    is_old: bool


@dataclass(frozen=True)
class Opened:
    conn_key: str
    used_old: bool
    msg_id: str
    ts: int
    text: str  # "" for a control frame
    control: dict | None = None


def is_sealed(data: bytes) -> bool:
    return data.startswith(MAGIC)


def seal_message(text: str, password: str, salt: bytes, cache: KeyCache, msg_id: str, ts: int) -> bytes:
    payload = json.dumps({"v": _VERSION, "id": msg_id, "ts": ts, "text": text}).encode("utf-8")
    aad = MAGIC + salt
    return aad + crypto.seal(cache.get(password, salt), payload, aad)


def seal_control(ctl: dict, password: str, salt: bytes, cache: KeyCache, msg_id: str, ts: int) -> bytes:
    """A sealed control message (file offer, accept, ...): same frame as seal_message."""
    payload = json.dumps({"v": _CONTROL_VERSION, "id": msg_id, "ts": ts, "ctl": ctl}).encode("utf-8")
    aad = MAGIC + salt
    return aad + crypto.seal(cache.get(password, salt), payload, aad)


def file_piece_key(key: bytes, file_id: str) -> bytes:
    """The key a file's pieces are sealed with, derived from the connection key."""
    return crypto.hkdf(key, b"pychatter:file:v1|" + file_id.encode())


def _parse(plaintext: bytes) -> tuple[str, int, str, dict | None] | None:
    try:
        obj = json.loads(plaintext.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("v") not in (_VERSION, _CONTROL_VERSION):
        return None
    msg_id, ts = obj.get("id"), obj.get("ts")
    if not isinstance(msg_id, str) or isinstance(ts, bool) or not isinstance(ts, int):
        return None
    if obj["v"] == _CONTROL_VERSION:
        ctl = obj.get("ctl")
        return (msg_id, ts, "", ctl) if isinstance(ctl, dict) else None
    text = obj.get("text")
    if not isinstance(text, str):
        return None
    return msg_id, ts, text, None


def open_message(data: bytes, candidates: list[Candidate], cache: KeyCache) -> Opened | None:
    header = len(MAGIC) + crypto.SALT_LEN
    if not is_sealed(data) or len(data) < header:
        return None
    aad = data[:header]
    salt = data[len(MAGIC) : header]
    blob = data[header:]
    for cand in candidates:
        try:
            plaintext = crypto.open_(cache.get(cand.password, salt), blob, aad)
        except crypto.DecryptionError:
            continue
        parsed = _parse(plaintext)
        if parsed is None:
            return None
        msg_id, ts, text, control = parsed
        return Opened(cand.conn_key, cand.is_old, msg_id, ts, text, control)
    return None
