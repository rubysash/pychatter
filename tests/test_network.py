import queue
import socket
import threading
import time
import types

import pytest

from chatter.network import ChatServer, send_message


@pytest.fixture
def inbox():
    return queue.Queue()


@pytest.fixture
def make_server(inbox):
    servers = []

    def make():
        s = ChatServer(lambda ip, port, text: inbox.put(text), lambda t: None)
        servers.append(s)
        return s

    yield make
    for s in servers:
        s.stop()


def recv(inbox, n=1, timeout=5):
    deadline = time.monotonic() + timeout
    out = []
    while len(out) < n:
        out.append(inbox.get(timeout=max(0.01, deadline - time.monotonic())))
    return out


def test_roundtrip_multiline_unicode(make_server, inbox):
    s = make_server()
    port = s.start(0)
    text = "line1\nlïne2 🔒" + "x" * 5000
    send_message("127.0.0.1", port, text.encode("utf-8"))
    assert recv(inbox) == [text.encode("utf-8")]


def test_fifteen_messages_all_delivered(make_server, inbox):
    s = make_server()
    port = s.start(0)
    for i in range(15):
        send_message("127.0.0.1", port, f"m{i}".encode())
    assert sorted(recv(inbox, 15)) == sorted(f"m{i}".encode() for i in range(15))


def test_receives_from_legacy_client(make_server, inbox):
    s = make_server()
    port = s.start(0)
    with socket.create_connection(("127.0.0.1", port)) as c:
        c.sendall(b"hi")
    assert recv(inbox) == [b"hi"]


def test_restart_same_port_immediately(make_server, inbox):
    s = make_server()
    p = s.start(0)
    s.stop()
    assert not s.is_running
    assert s.start(p) == p
    assert s.is_running
    send_message("127.0.0.1", p, b"again")
    assert recv(inbox) == [b"again"]


def test_start_on_busy_port_raises(make_server):
    a = make_server()
    port = a.start(0)
    b = make_server()
    with pytest.raises(OSError):
        b.start(port)
    assert not b.is_running


def test_send_to_closed_port_raises_fast():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    t = time.monotonic()
    with pytest.raises(OSError):
        send_message("127.0.0.1", port, b"x", timeout=1)
    assert time.monotonic() - t < 2


def test_accept_error_does_not_stop_server(inbox, monkeypatch):
    state = {"raised": False}

    class FlakySocket(socket.socket):
        def accept(self):
            if not state["raised"]:
                state["raised"] = True
                raise ConnectionResetError("reset")
            return super().accept()

    # Swap only the name used inside chatter.network, not the global socket module.
    fake = types.SimpleNamespace(
        socket=FlakySocket, AF_INET=socket.AF_INET, AF_INET6=socket.AF_INET6,
        IPPROTO_IPV6=socket.IPPROTO_IPV6, IPV6_V6ONLY=socket.IPV6_V6ONLY, SOCK_STREAM=socket.SOCK_STREAM,
        timeout=socket.timeout, create_connection=socket.create_connection)
    monkeypatch.setattr("chatter.network.socket", fake)
    errors = queue.Queue()
    s = ChatServer(lambda ip, port, text: inbox.put(text), errors.put)
    try:
        port = s.start(0)
        assert "Error accepting client" in errors.get(timeout=5)
        send_message("127.0.0.1", port, b"still alive")
        assert recv(inbox) == [b"still alive"]
        assert s.is_running
    finally:
        s.stop()


def test_start_out_of_range_port_raises_and_closes(make_server, monkeypatch):
    created = []
    real_socket = socket.socket

    def tracking(*a, **kw):
        s = real_socket(*a, **kw)
        created.append(s)
        return s

    monkeypatch.setattr(socket, "socket", tracking)
    s = make_server()
    with pytest.raises(OverflowError):
        s.start(70000)
    assert created and all(c.fileno() == -1 for c in created)
    assert not s.is_running


def test_stop_returns_quickly(make_server):
    s = make_server()
    s.start(0)
    time.sleep(0.1)
    t0 = time.monotonic()
    s.stop()
    assert time.monotonic() - t0 < 0.2


def test_stop_waits_for_in_flight_handler(make_server, inbox):
    s = make_server()
    port = s.start(0)
    client = socket.create_connection(("127.0.0.1", port))
    client.sendall(b"par")
    time.sleep(0.2)  # handler is now blocked in recv

    def finish():
        time.sleep(0.5)
        client.sendall(b"tial")
        client.close()

    threading.Thread(target=finish, daemon=True).start()
    s.stop()
    assert inbox.get_nowait() == b"partial"


def _has_ipv6():
    """True only if an IPv6 loopback connection really works (some hosts block it)."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
            probe.bind(("::1", 0))
            probe.listen(1)
            socket.create_connection(("::1", probe.getsockname()[1]), timeout=2).close()
        return True
    except OSError:
        return False


needs_ipv6 = pytest.mark.skipif(not _has_ipv6(), reason="no IPv6 on this machine")


def _addr_server(make_server_cls=ChatServer):
    seen = queue.Queue()
    return make_server_cls(lambda ip, port, data: seen.put((ip, data)), lambda t: None), seen


def test_ipv4_sender_normalized():
    s, seen = _addr_server()
    try:
        port = s.start(0)
        send_message("127.0.0.1", port, b"hi")
        assert seen.get(timeout=5) == ("127.0.0.1", b"hi")
    finally:
        s.stop()


@needs_ipv6
def test_ipv6_loopback():
    s, seen = _addr_server()
    try:
        port = s.start(0)
        assert s.ipv6 is True
        send_message("::1", port, b"hi6")
        assert seen.get(timeout=5) == ("::1", b"hi6")
    finally:
        s.stop()


def test_falls_back_to_ipv4(monkeypatch):
    real_socket = socket.socket

    def no_v6(family=-1, *a, **kw):
        if family == socket.AF_INET6:
            raise OSError("no ipv6")
        return real_socket(family, *a, **kw)

    monkeypatch.setattr(socket, "socket", no_v6)
    s, seen = _addr_server()
    try:
        port = s.start(0)
        assert s.ipv6 is False
        send_message("127.0.0.1", port, b"v4")
        assert seen.get(timeout=5) == ("127.0.0.1", b"v4")
    finally:
        s.stop()


def test_busy_port_still_raises():
    a, _ = _addr_server()
    b, _ = _addr_server()
    try:
        port = a.start(0)
        with pytest.raises(OSError):
            b.start(port)
        assert not b.is_running
    finally:
        a.stop()


def test_busy_port_raises_on_ipv4_fallback(monkeypatch):
    real_socket = socket.socket

    def no_v6(family=-1, *a, **kw):
        if family == socket.AF_INET6:
            raise OSError("no ipv6")
        return real_socket(family, *a, **kw)

    monkeypatch.setattr(socket, "socket", no_v6)
    a, _ = _addr_server()
    b, _ = _addr_server()
    try:
        port = a.start(0)
        with pytest.raises(OSError):
            b.start(port)
    finally:
        a.stop()


def test_send_message_returns_peer_ip():
    s, _ = _addr_server()
    try:
        port = s.start(0)
        assert send_message("127.0.0.1", port, b"x") == "127.0.0.1"
        assert send_message("localhost", port, b"x") in ("127.0.0.1", "::1")
    finally:
        s.stop()


def test_file_connection_goes_to_on_file(inbox):
    seen = queue.Queue()

    def on_file(conn, ip, port, initial):
        rest = b""
        while len(rest) < 10:  # drain everything sent so closing doesn't reset the connection
            rest += conn.recv(10 - len(rest))
        seen.put((ip, initial, rest))
        conn.sendall(b"ok")

    s = ChatServer(lambda ip, port, data: inbox.put(data), lambda t: None, on_file)
    try:
        port = s.start(0)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            c.sendall(b"PCF1hello")
            c.sendall(b"world")
            assert c.recv(2) == b"ok"
        ip, initial, rest = seen.get(timeout=5)
        assert ip == "127.0.0.1"
        assert initial == b"PCF1"
        assert rest == b"helloworld"
        assert inbox.empty()
    finally:
        s.stop()


def test_message_starting_like_pcf_is_a_message_without_on_file(make_server, inbox):
    port = make_server().start(0)
    send_message("127.0.0.1", port, b"PCF1x")
    assert recv(inbox) == [b"PCF1x"]


def test_short_message_still_delivered(make_server, inbox):
    port = make_server().start(0)
    send_message("127.0.0.1", port, b"hi")
    assert recv(inbox) == [b"hi"]


def test_on_file_error_reported(inbox):
    errors = queue.Queue()

    def on_file(conn, ip, port, initial):
        raise RuntimeError("boom")

    s = ChatServer(lambda ip, port, data: inbox.put(data), errors.put, on_file)
    try:
        port = s.start(0)
        send_message("127.0.0.1", port, b"PCF1abc")
        assert "Error handling client" in errors.get(timeout=5)
        assert inbox.empty()
    finally:
        s.stop()
