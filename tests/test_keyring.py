import threading
import time
from types import SimpleNamespace

import pytest

from chatter import crypto, wire
from chatter.keyring import KeyRing, UnknownConnectionError, UnreadablePasswordError
from chatter.resolver import Resolver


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


def test_forget_drops_connections_and_derived_keys():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw")])
    ring.encode("10.0.0.1:5000", "hi")
    old_cache = ring._cache
    assert len(old_cache._keys) == 1
    ring.forget()
    assert ring._cache is not old_cache and len(ring._cache._keys) == 0
    assert ring.addresses_for("10.0.0.1:5000") == []
    with pytest.raises(UnknownConnectionError):
        ring.encode("10.0.0.1:5000", "hi")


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


def test_encode_unreadable_raises_and_unknown_raises():
    ring = KeyRing()
    ring.update([conn("10.0.0.4", 1, "pw", unreadable=True)])
    with pytest.raises(UnreadablePasswordError):
        ring.encode("10.0.0.4:1", "hi")
    # A key that isn't in the snapshot is never sent as plain text.
    with pytest.raises(UnknownConnectionError):
        ring.encode("8.8.8.8:1", "hi")
    ring.update([conn("MyPC", 6443, "pw")])
    with pytest.raises(UnknownConnectionError):
        ring.encode("mypc:6443", "hi")  # the normalized key is not the saved one


def test_encode_control_decodes_with_control():
    sender = KeyRing()
    sender.update([conn("10.0.0.9", 1, "pw")])
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw")])
    ctl = {"kind": "file_decline", "file_id": "ab"}
    data, mid = sender.encode_control("10.0.0.9:1", ctl)
    d = ring.decode("10.0.0.1", data, time.time())
    assert d.status == "success" and d.control == ctl and d.text == ""
    assert d.conn_key == "10.0.0.1:5000" and d.msg_id == mid
    old = ring.decode("10.0.0.1", data, time.time() + 31 * 86400)
    assert old.status == "too_old" and old.control is None and old.text == ""
    assert ring.decode("10.0.0.1", sender.encode("10.0.0.9:1", "hi")[0], time.time()).control is None


def test_encode_control_refuses_without_password():
    ring = KeyRing()
    ring.update([conn("10.0.0.2", 1)])
    with pytest.raises(ValueError):
        ring.encode_control("10.0.0.2:1", {"kind": "file_cancel"})
    with pytest.raises(ValueError):
        ring.file_send_key("10.0.0.2:1")


def test_encode_control_refuses_unreadable_and_unknown():
    ring = KeyRing()
    ring.update([conn("10.0.0.4", 1, "pw", unreadable=True)])
    for call in (ring.encode_control, lambda k, c: ring.file_send_key(k)):
        with pytest.raises(UnreadablePasswordError):
            call("10.0.0.4:1", {})
        with pytest.raises(UnknownConnectionError):
            call("8.8.8.8:1", {})


def test_file_send_key_and_open_file_header_roundtrip():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw")])
    k = "10.0.0.1:5000"
    salt, key = ring.file_send_key(k)
    assert salt == b"s" * 16
    blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    assert ring.open_file_header("10.0.0.1", [k], salt, b"PCF1" + salt, blob) == (k, key, b"hdr")


def test_open_file_header_tries_old_password():
    sender = KeyRing()
    sender.update([conn("10.0.0.1", 6000, "oldpass")])
    salt, key = sender.file_send_key("10.0.0.1:6000")
    blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 6000, "newpass", old_password="oldpass")])
    assert ring.open_file_header("10.0.0.1", ["10.0.0.1:6000"], salt, b"PCF1" + salt, blob) == (
        "10.0.0.1:6000", key, b"hdr")


def test_open_file_header_none_for_other_keys():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw"), conn("10.0.0.3", 1, "other")])
    salt, key = ring.file_send_key("10.0.0.1:5000")
    blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    assert ring.open_file_header("10.0.0.3", ["10.0.0.3:1", "nope"], salt, b"PCF1" + salt, blob) is None
    assert ring.open_file_header("10.0.0.1", [], salt, b"PCF1" + salt, blob) is None


def test_open_file_header_refuses_a_sender_no_contact_matches(monkeypatch):
    """Like messages, a file header is only tried with the passwords of contacts the sender's
    IP matches: a stranger can't make this side run scrypt (or flush the key cache)."""
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw")])
    k = "10.0.0.1:5000"
    salt, key = ring.file_send_key(k)
    blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    ring.forget()  # an empty key cache: a password tried now would be derived
    ring.update([conn("10.0.0.1", 5000, "pw")])
    derived = []
    real = crypto.derive_key
    monkeypatch.setattr(crypto, "derive_key", lambda *a, **kw: derived.append(a) or real(*a, **kw))
    assert ring.open_file_header("6.6.6.6", [k], salt, b"PCF1" + salt, blob) is None
    assert derived == []
    assert ring.open_file_header("10.0.0.1", [k], salt, b"PCF1" + salt, blob) == (k, key, b"hdr")
    assert len(derived) == 1


def test_open_file_header_looks_up_a_stale_hostname_contact():
    ring, lookup = resolving_ring({"carl.example.net": {"2.2.2.2"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    k = "carl.example.net:7000"
    salt, key = ring.file_send_key(k)
    blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    assert ring.open_file_header("2.2.2.2", [k], salt, b"PCF1" + salt, blob) == (k, key, b"hdr")
    assert lookup.calls == ["carl.example.net"]
    assert ring.open_file_header("3.3.3.3", [k], salt, b"PCF1" + salt, blob) is None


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


# --- hostname contacts (v2.4.0) ---

class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeLookup:
    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, host: str) -> frozenset[str]:
        self.calls.append(host)
        answer = self.answers[host]
        if isinstance(answer, BaseException):
            raise answer
        return frozenset(answer)


def sealed_for(password, text="hi"):
    sender = KeyRing()
    sender.update([conn("9.9.9.9", 1, password)])
    data, _ = sender.encode("9.9.9.9:1", text)
    return data


def resolving_ring(answers, clock=None, timeout=3.0):
    lookup = FakeLookup(answers)
    return KeyRing(Resolver(lookup=lookup, timeout=timeout, clock=clock or FakeClock())), lookup


def test_peer_for_literal_contacts():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw"), conn("10.0.0.2", 5000)])
    now = time.time()
    assert ring.decode("10.0.0.1", sealed_for("pw"), now).peer == "10.0.0.1"
    assert ring.decode("10.0.0.1", b"plain", now).peer == "10.0.0.1"
    assert ring.decode("10.0.0.1", sealed_for("nope"), now).peer == "10.0.0.1"
    assert ring.decode("10.0.0.2", b"plain", now).peer == "10.0.0.2"
    assert ring.decode("10.0.0.1", sealed_for("pw"), now + 31 * 86400).peer == "10.0.0.1"
    assert ring.decode("9.9.9.9", b"plain", now).peer == "9.9.9.9"


def test_hostname_contact_followed_after_ip_change():
    clock = FakeClock()
    ring, lookup = resolving_ring({"carl.example.net": {"1.1.1.1"}}, clock)
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    ring.resolver.refresh(["carl.example.net"])
    assert ring.decode("1.1.1.1", sealed_for("carl-pw"), time.time()).peer == "carl.example.net"
    lookup.calls.clear()
    clock.t += 600
    lookup.answers["carl.example.net"] = {"2.2.2.2"}
    d = ring.decode("2.2.2.2", sealed_for("carl-pw", "moved"), time.time())
    assert (d.status, d.text, d.conn_key, d.peer) == ("success", "moved", "carl.example.net:7000",
                                                      "carl.example.net")
    assert lookup.calls == ["carl.example.net"]


def test_hostname_contact_matched_on_first_message():
    ring, lookup = resolving_ring({"carl.example.net": {"2.2.2.2"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
    assert (d.status, d.peer) == ("success", "carl.example.net")
    assert lookup.calls == ["carl.example.net"]
    ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
    assert lookup.calls == ["carl.example.net"]  # cached now


def test_shared_router_ip():
    ring, lookup = resolving_ring({"carl.example.net": {"5.5.5.5"}})
    ring.update([conn("5.5.5.5", 6443, "A-pass"), conn("carl.example.net", 7000, "B-pass")])
    ring.resolver.refresh(["carl.example.net"])
    now = time.time()
    d = ring.decode("5.5.5.5", sealed_for("B-pass"), now)
    assert (d.status, d.conn_key, d.peer) == ("success", "carl.example.net:7000", "carl.example.net")
    d = ring.decode("5.5.5.5", sealed_for("A-pass"), now)
    assert (d.status, d.conn_key, d.peer) == ("success", "5.5.5.5:6443", "5.5.5.5")
    d = ring.decode("5.5.5.5", b"plain", now)
    assert (d.status, d.peer) == ("unencrypted", "5.5.5.5")  # ambiguous: the sender IP
    d = ring.decode("5.5.5.5", sealed_for("C-pass"), now)
    assert (d.status, d.peer) == ("undecrypted", "5.5.5.5")
    assert lookup.calls == ["carl.example.net"]


def test_plain_from_single_hostname_match_names_the_contact():
    ring, _ = resolving_ring({"carl.example.net": {"5.5.5.5"}})
    ring.update([conn("carl.example.net", 7000)])
    ring.resolver.refresh(["carl.example.net"])  # plain text alone never triggers a lookup
    d = ring.decode("5.5.5.5", b"plain", time.time())
    assert (d.status, d.peer) == ("success", "carl.example.net")


def test_same_address_two_ports_is_one_peer():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "A"), conn("10.0.0.1", 6000, "B")])
    assert ring.decode("10.0.0.1", b"plain", time.time()).peer == "10.0.0.1"


def test_unknown_sender_peer_is_ip():
    ring, lookup = resolving_ring({"carl.example.net": {"1.1.1.1"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    now = time.time()
    d = ring.decode("8.8.8.8", b"hello", now)
    assert (d.status, d.text, d.conn_key, d.peer) == ("success", "hello", None, "8.8.8.8")
    d = ring.decode("8.8.8.8", sealed_for("carl-pw"), now)
    assert (d.status, d.peer) == ("undecrypted", "8.8.8.8")
    assert lookup.calls == ["carl.example.net"]  # looked up once, then fresh


def test_no_lookup_when_literal_match():
    ring, lookup = resolving_ring({"carl.example.net": {"1.1.1.1"}})
    ring.update([conn("10.0.0.1", 5000, "pw"), conn("carl.example.net", 7000, "carl-pw")])
    now = time.time()
    assert ring.decode("10.0.0.1", sealed_for("pw"), now).status == "success"
    assert ring.decode("10.0.0.1", b"plain", now).status == "unencrypted"
    assert lookup.calls == []


def test_unopened_frame_from_known_ip_refreshes_stale_hosts():
    # Carl moved behind the same router as an IP contact: the IP contact matches
    # literally, but its password doesn't open Carl's frame, so stale names are looked up.
    ring, lookup = resolving_ring({"carl.example.net": {"5.5.5.5"}})
    ring.update([conn("5.5.5.5", 6443, "A-pass"), conn("carl.example.net", 7000, "B-pass")])
    d = ring.decode("5.5.5.5", sealed_for("B-pass"), time.time())
    assert (d.status, d.peer) == ("success", "carl.example.net")
    assert lookup.calls == ["carl.example.net"]


def test_decode_without_refresh_never_looks_up():
    ring, lookup = resolving_ring({"carl.example.net": {"2.2.2.2"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time(), refresh=False)
    assert (d.status, d.peer) == ("undecrypted", "2.2.2.2")
    assert lookup.calls == []
    ring.resolver.refresh(["carl.example.net"])
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time(), refresh=False)
    assert (d.status, d.peer) == ("success", "carl.example.net")


def test_dns_hanging_still_decodes_as_unknown():
    release = threading.Event()

    def hang(host):
        release.wait(10)
        return frozenset({"2.2.2.2"})

    ring = KeyRing(Resolver(lookup=hang, timeout=0.2, clock=FakeClock()))
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    try:
        start = time.monotonic()
        d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
        assert time.monotonic() - start < 2
        assert (d.status, d.peer) == ("undecrypted", "2.2.2.2")
    finally:
        release.set()


def test_no_resolver_hostname_contacts_never_match():
    ring = KeyRing()
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
    assert (d.status, d.peer) == ("undecrypted", "2.2.2.2")
    assert ring.addresses_for("carl.example.net:7000") == ["carl.example.net"]
    ring.note_sent("carl.example.net:7000", ["2.2.2.2"])  # no resolver: ignored


def test_addresses_for_and_note_sent():
    ring, lookup = resolving_ring({})
    ring.update([conn("carl.example.net", 7000, "carl-pw"), conn("10.0.0.1", 5000)])
    assert ring.addresses_for("carl.example.net:7000") == ["carl.example.net"]
    ring.note_sent("carl.example.net:7000", ["2.2.2.2", "::ffff:1.1.1.1", "bogus%addr"])
    assert ring.addresses_for("carl.example.net:7000") == ["carl.example.net", "1.1.1.1", "2.2.2.2"]
    ring.note_sent("10.0.0.1:5000", ["10.0.0.1"])  # IP contacts have nothing to remember
    assert ring.addresses_for("10.0.0.1:5000") == ["10.0.0.1"]
    assert ring.addresses_for("[2001:db8::5]:6443") == []  # not a connection
    assert ring.addresses_for("garbage") == []
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
    assert (d.status, d.peer) == ("success", "carl.example.net")
    assert lookup.calls == []  # matched through the IPs note_sent remembered


def test_addresses_for_with_refresh():
    ring, lookup = resolving_ring({"carl.example.net": {"2.2.2.2"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    assert ring.addresses_for("carl.example.net:7000", refresh=True) == ["carl.example.net", "2.2.2.2"]
    assert lookup.calls == ["carl.example.net"]


# --- final review fixes ---

def test_decoded_carries_the_contacts_port():
    ring = KeyRing()
    ring.update([conn("10.0.0.1", 5000, "pw")])
    assert ring.decode("10.0.0.1", sealed_for("pw"), time.time()).port == 5000
    assert ring.decode("10.0.0.1", b"plain", time.time()).port is None


def test_legacy_rows_use_the_stored_address_and_port():
    """Rows saved by 2.3.1 and older were never validated: their keys are used as stored."""
    ring, lookup = resolving_ring({"mypc": {"5.5.5.5"}})
    ring.update([conn("MyPC", 6443, "pc-pw"), conn("my host", 6443, "host-pw"),
                 conn("10.0.0.5", 70000, "port-pw"), conn("carl.example.net.", 7000, "carl-pw")])
    data, mid = ring.encode("MyPC:6443", "sealed")
    assert wire.is_sealed(data) and mid
    assert wire.is_sealed(ring.encode("carl.example.net.:7000", "x")[0])
    now = time.time()
    d = ring.decode("5.5.5.5", sealed_for("pc-pw"), now)  # looked up by its normalized name
    assert (d.status, d.conn_key, d.peer, d.port) == ("success", "MyPC:6443", "MyPC", 6443)
    d = ring.decode("10.0.0.5", sealed_for("port-pw"), now)
    assert (d.status, d.conn_key, d.peer, d.port) == ("success", "10.0.0.5:70000", "10.0.0.5", 70000)
    assert "my host" not in lookup.calls  # not a valid name: never looked up
    assert ring.addresses_for("MyPC:6443") == ["MyPC", "5.5.5.5"]
    assert ring.addresses_for("my host:6443") == ["my host"]
    assert ring.addresses_for("10.0.0.5:70000") == ["10.0.0.5"]
    ring.note_sent("carl.example.net.:7000", ["6.6.6.6"])
    assert ring.resolver.cached("carl.example.net") == {"6.6.6.6"}
    d = ring.decode("6.6.6.6", sealed_for("carl-pw"), now)
    assert (d.status, d.peer, d.port) == ("success", "carl.example.net.", 7000)
    # The undecrypted retry matches by the address a row is filed under.
    d = ring.decode("MyPC", sealed_for("pc-pw"), now, refresh=False)
    assert (d.status, d.peer) == ("success", "MyPC")


def test_note_sent_keeps_the_other_family():
    """A send over IPv6 must not make a reply from the IPv4 address undecryptable."""
    ring, lookup = resolving_ring({"carl.example.net": {"1.2.3.4", "2001:db8::5"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    ring.resolver.refresh(["carl.example.net"])
    ring.note_sent("carl.example.net:7000", ["2001:db8::5"])
    d = ring.decode("1.2.3.4", sealed_for("carl-pw"), time.time())
    assert (d.status, d.peer) == ("success", "carl.example.net")
    assert lookup.calls == ["carl.example.net"]


def test_ipv6_sender_matched_on_its_64_prefix():
    """Windows sends from temporary privacy addresses: a contact's /64 matches."""
    ring, lookup = resolving_ring({"vee.example.net": {"2001:db8:5:6::20"}})
    ring.update([conn("2001:db8:1:2::10", 6443, "v6-pw"), conn("vee.example.net", 7000, "vee-pw")])
    ring.resolver.refresh(["vee.example.net"])
    now = time.time()
    d = ring.decode("2001:db8:1:2:abcd::99", sealed_for("v6-pw"), now)
    assert (d.status, d.conn_key, d.peer) == ("success", "2001:db8:1:2::10:6443", "2001:db8:1:2::10")
    d = ring.decode("2001:db8:1:2:abcd::99", b"plain", now)
    assert (d.status, d.peer) == ("unencrypted", "2001:db8:1:2::10")  # exactly one address matches
    d = ring.decode("2001:db8:5:6:1:2:3:4", sealed_for("vee-pw"), now)
    assert (d.status, d.peer) == ("success", "vee.example.net")  # a resolved address's /64
    d = ring.decode("2001:db8:1:3::99", sealed_for("v6-pw"), now)  # another /64
    assert (d.status, d.peer) == ("undecrypted", "2001:db8:1:3::99")
    d = ring.decode("2001:db8:1:3::99", b"plain", now)
    assert (d.status, d.peer) == ("success", "2001:db8:1:3::99")


def test_reset_during_lookup_uses_the_new_passwords():
    ring = None

    def lookup(host):
        ring.update([])  # the lock was reset while the name was being looked up
        return frozenset({"2.2.2.2"})

    ring = KeyRing(Resolver(lookup=lookup, clock=FakeClock()))
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    d = ring.decode("2.2.2.2", sealed_for("carl-pw"), time.time())
    assert (d.status, d.conn_key, d.text) == ("undecrypted", None, "")


def test_plain_or_junk_from_unknown_ip_looks_nothing_up():
    ring, lookup = resolving_ring({"carl.example.net": {"1.1.1.1"}})
    ring.update([conn("carl.example.net", 7000, "carl-pw")])
    now = time.time()
    assert ring.decode("8.8.8.8", b"GET / HTTP/1.0\r\n\r\n", now).peer == "8.8.8.8"
    assert ring.decode("8.8.8.8", b"\x00\xff", now).status == "success"
    assert lookup.calls == []  # e.g. a port scanner: no DNS traffic
    ring.decode("8.8.8.8", sealed_for("carl-pw"), now)  # only a sealed frame triggers a lookup
    assert lookup.calls == ["carl.example.net"]
