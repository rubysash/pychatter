import queue
import socket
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
    send_message("127.0.0.1", port, text)
    assert recv(inbox) == [text]


def test_fifteen_messages_all_delivered(make_server, inbox):
    s = make_server()
    port = s.start(0)
    for i in range(15):
        send_message("127.0.0.1", port, f"m{i}")
    assert sorted(recv(inbox, 15)) == sorted(f"m{i}" for i in range(15))


def test_receives_from_legacy_client(make_server, inbox):
    s = make_server()
    port = s.start(0)
    with socket.create_connection(("127.0.0.1", port)) as c:
        c.sendall(b"hi")
    assert recv(inbox) == ["hi"]


def test_restart_same_port_immediately(make_server, inbox):
    s = make_server()
    p = s.start(0)
    s.stop()
    assert not s.is_running
    assert s.start(p) == p
    assert s.is_running
    send_message("127.0.0.1", p, "again")
    assert recv(inbox) == ["again"]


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
        send_message("127.0.0.1", port, "x", timeout=1)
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
        socket=FlakySocket, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM,
        timeout=socket.timeout, create_connection=socket.create_connection)
    monkeypatch.setattr("chatter.network.socket", fake)
    errors = queue.Queue()
    s = ChatServer(lambda ip, port, text: inbox.put(text), errors.put)
    try:
        port = s.start(0)
        assert "Error accepting client" in errors.get(timeout=5)
        send_message("127.0.0.1", port, "still alive")
        assert recv(inbox) == ["still alive"]
        assert s.is_running
    finally:
        s.stop()
