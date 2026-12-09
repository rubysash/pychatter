import json
import os

from chatter import crypto, wire

SALT = b"s" * 16


def test_seal_open_roundtrip():
    cache = wire.KeyCache()
    data = wire.seal_message("héllo", "pw-A", SALT, cache, "a" * 32, 1234)
    assert wire.is_sealed(data)
    assert not wire.is_sealed(b"hello")
    got = wire.open_message(data, [wire.Candidate("1.1.1.1:1", "pw-A", False)], cache)
    assert got == wire.Opened("1.1.1.1:1", False, "a" * 32, 1234, "héllo")


def test_open_tries_candidates_in_order():
    cache = wire.KeyCache()
    data = wire.seal_message("x", "right", SALT, cache, "b" * 32, 5)
    cands = [wire.Candidate("c1", "wrong", False), wire.Candidate("c2", "right", True)]
    got = wire.open_message(data, cands, cache)
    assert got.conn_key == "c2"
    assert got.used_old is True


def test_truncated_and_garbage_frames_return_none():
    cache = wire.KeyCache()
    cands = [wire.Candidate("c", "pw", False)]
    frames = (
        b"PCE2",
        b"PCE2abc",
        wire.MAGIC + SALT,
        wire.MAGIC + SALT + os.urandom(10),
        wire.MAGIC + SALT + os.urandom(100),
        b"plain",
    )
    for data in frames:
        assert wire.open_message(data, cands, cache) is None


def test_malformed_json_or_bad_version_returns_none():
    cache = wire.KeyCache()
    key = cache.get("pw", SALT)
    aad = wire.MAGIC + SALT
    cands = [wire.Candidate("c", "pw", False)]
    for payload in (b"not json", b'{"v": 1, "id": "a", "ts": 1, "text": "t"}', b'{"v": 2}', b"[]"):
        data = aad + crypto.seal(key, payload, aad)
        assert wire.open_message(data, cands, cache) is None


def test_control_roundtrip():
    cache = wire.KeyCache()
    data = wire.seal_control({"kind": "file_accept", "file_id": "ab", "first": 3}, "pw-Aa1!xxxxxx",
                             b"s" * 16, cache, "id1", 1700000000)
    opened = wire.open_message(data, [wire.Candidate("k", "pw-Aa1!xxxxxx", False)], cache)
    assert opened.control == {"kind": "file_accept", "file_id": "ab", "first": 3}
    assert opened.text == "" and opened.msg_id == "id1"


def test_v3_without_dict_ctl_is_rejected():
    cache = wire.KeyCache()
    key = cache.get("pw", SALT)
    aad = wire.MAGIC + SALT
    cands = [wire.Candidate("c", "pw", False)]
    for ctl in ("x", None, [1], 5):
        payload = json.dumps({"v": 3, "id": "a", "ts": 1, "ctl": ctl}).encode()
        assert wire.open_message(aad + crypto.seal(key, payload, aad), cands, cache) is None
    payload = json.dumps({"v": 3, "id": "a", "ts": 1}).encode()
    assert wire.open_message(aad + crypto.seal(key, payload, aad), cands, cache) is None


def test_text_message_has_no_control():
    cache = wire.KeyCache()
    data = wire.seal_message("hi", "pw", SALT, cache, "m", 1)
    assert wire.open_message(data, [wire.Candidate("c", "pw", False)], cache).control is None


def test_file_piece_key_differs_per_file():
    k = b"k" * 32
    assert wire.file_piece_key(k, "a") != wire.file_piece_key(k, "b")
    assert len(wire.file_piece_key(k, "a")) == 32


def test_key_cache_derives_once(monkeypatch):
    calls = []
    real = crypto.derive_key

    def counting(password, salt, n=None):
        calls.append(1)
        return real(password, salt, n)

    monkeypatch.setattr(crypto, "derive_key", counting)
    cache = wire.KeyCache()
    wire.seal_message("a", "pw", SALT, cache, "c" * 32, 1)
    wire.seal_message("b", "pw", SALT, cache, "d" * 32, 2)
    assert len(calls) == 1


def test_cache_hit_not_blocked_by_in_progress_derive(monkeypatch):
    import threading

    real = crypto.derive_key
    started = threading.Event()
    release = threading.Event()
    slow_salt = b"z" * 16

    def blocking(password, salt, n=None):
        if salt == slow_salt:
            started.set()
            release.wait(10)
        return real(password, salt, n)

    cache = wire.KeyCache()
    cache.get("pw", SALT)
    monkeypatch.setattr(crypto, "derive_key", blocking)
    t = threading.Thread(target=cache.get, args=("pw", slow_salt))
    t.start()
    try:
        assert started.wait(5)
        done = []
        h = threading.Thread(target=lambda: done.append(cache.get("pw", SALT)))
        h.start()
        h.join(2)
        assert done, "cache hit blocked behind another derive"
    finally:
        release.set()
        t.join()


def test_cache_is_bounded():
    cache = wire.KeyCache()
    for i in range(wire.KeyCache.MAX_ENTRIES + 20):
        cache.get("pw", i.to_bytes(16, "big"))
    assert len(cache._keys) <= wire.KeyCache.MAX_ENTRIES
