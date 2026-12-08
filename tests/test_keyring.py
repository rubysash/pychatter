import threading
import time
from types import SimpleNamespace

from chatter import wire
from chatter.keyring import KeyRing


def conn(ip, port, password="", old_password="", unreadable=False, salt=b"s" * 16):
    return SimpleNamespace(
        ip=ip,
        port=port,
        key=f"{ip}:{port}",
        password=password,
        old_password=old_password,
        send_salt=salt,
        password_unreadable=unreadable,
    )


def test_encode_plain_vs_sealed():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw"), conn("10.0.0.2", 5000)])
    data, mid = ring.encode("10.0.0.1:5000", "hi")
    assert wire.is_sealed(data) and len(mid) == 32
    assert ring.encode("10.0.0.2:5000", "hi") == (b"hi", None)


def test_decode_statuses():
    now = time.time()
    sender = KeyRing()
    sender.update([conn("10.0.0.9", 1, "pw")])
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw"), conn("10.0.0.3", 1, "other")])
    sealed, mid = sender.encode("10.0.0.9:1", "secret")
    d = ring.decode("10.0.0.1", sealed, now)
    assert (d.status, d.text, d.conn_key, d.msg_id) == ("success", "secret", "10.0.0.1:5000", mid)
    assert ring.decode("10.0.0.1", b"plain", now).status == "unencrypted"
    d = ring.decode("10.0.0.3", sealed, now)
    assert (d.status, d.text) == ("undecrypted", "")
    assert ring.decode("10.0.0.1", sealed, now + 31 * 86400).status == "too_old"


def test_plain_from_ip_without_password_is_success():
    ring = KeyRing()
    ring.update([conn("10.0.0.3", 1)])
    d = ring.decode("10.0.0.3", b"caf\xff", time.time())
    assert d.status == "success" and d.text == "caf�" and d.conn_key is None
    assert ring.decode("9.9.9.9", b"hey", time.time()).text == "hey"


def test_unreadable_expects_encryption():
    ring = KeyRing()
    ring.update([conn("10.0.0.4", 1, "pw", unreadable=True)])
    assert ring.has_unreadable("10.0.0.4:1")
    assert not ring.has_unreadable("nope")
    assert ring.decode("10.0.0.4", b"plain", time.time()).status == "unencrypted"


def test_two_connections_same_ip_attributed_to_opener():
    sender = KeyRing()
    sender.update([conn("10.0.0.1", 6000, "B-pass")])
    data, _ = sender.encode("10.0.0.1:6000", "yo")
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "A-pass"), conn("10.0.0.1", 6000, "B-pass")])
    d = ring.decode("10.0.0.1", data, time.time())
    assert d.status == "success" and d.conn_key == "10.0.0.1:6000"


def test_old_password_opens_with_used_old():
    sender = KeyRing()
    sender.update([conn("10.0.0.1", 6000, "oldpass")])
    data, _ = sender.encode("10.0.0.1:6000", "yo")
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 6000, "newpass", old_password="oldpass")])
    d = ring.decode("10.0.0.1", data, time.time())
    assert d.status == "success" and d.used_old and d.conn_key == "10.0.0.1:6000"


def test_encode_unreadable_raises_and_unknown_is_plain():
    import pytest

    from chatter.keyring import UnreadablePasswordError

    ring = KeyRing()
    ring.update([conn("10.0.0.4", 1, "pw", unreadable=True)])
    with pytest.raises(UnreadablePasswordError):
        ring.encode("10.0.0.4:1", "hi")
    assert ring.encode("8.8.8.8:1", "hi") == (b"hi", None)


def test_update_from_another_thread_is_safe():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 1, "pw")])
    data, _ = ring.encode("10.0.0.1:1", "x")
    stop = threading.Event()
    errors = []

    def updater():
        i = 0
        while not stop.is_set():
            i += 1
            ring.update([conn("10.0.0.1", 1, "pw"), conn("10.0.0.1", 2 + i % 3, "other")])

    t = threading.Thread(target=updater)
    t.start()
    try:
        for _ in range(200):
            try:
                assert ring.decode("10.0.0.1", data, time.time()).status == "success"
            except Exception as exc:
                errors.append(exc)
    finally:
        stop.set()
        t.join()
    assert not errors


def test_decoded_carries_the_sender_ts():
    sender, ring = KeyRing(), KeyRing()
    sender.update([conn("10.0.0.9", 1, "pw")])
    ring.update([conn("10.0.0.1", 5000, "pw")])
    sealed, _ = sender.encode("10.0.0.9:1", "secret")
    now = time.time()
    assert abs(ring.decode("10.0.0.1", sealed, now).ts - now) < 5
    assert ring.decode("10.0.0.1", sealed, now + 31 * 86400).ts is not None  # too_old too
    assert ring.decode("10.0.0.1", b"plain", now).ts is None
