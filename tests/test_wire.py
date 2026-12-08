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
