import socket

import pytest

from chatter.config import DEFAULT_PORT
from chatter.network import ChatServer
from chatter.server_control import ServerControl, parse_port_text
from chatter.theme import Preferences


class FakeServer:
    def __init__(self):
        self.is_running = False
        self.started_on = None

    def start(self, port):
        self.started_on = port
        self.is_running = True
        return port

    def stop(self):
        self.is_running = False


@pytest.fixture
def real_server():
    server = ChatServer(lambda *a: None, lambda text: None)
    yield server
    server.stop()


def make_control(server, store):
    notices, calls = [], []
    prefs = Preferences(store)
    control = ServerControl(server, prefs, notices.append)
    control.add_listener(lambda: calls.append(1))
    return control, prefs, notices, calls


def test_start_saves_port_and_notifies(real_server, store):
    control, prefs, notices, calls = make_control(real_server, store)
    assert control.start(0) is None
    assert control.is_running and control.port > 0
    assert prefs.server_port == 0
    assert notices == [f"Server listening on port {control.port}..."]
    assert calls == [1]


def test_start_defaults_to_saved_port(store):
    server = FakeServer()
    control, prefs, _notices, _calls = make_control(server, store)
    prefs.server_port = 7123
    control.start()
    assert server.started_on == 7123


def test_start_failure_returns_error_and_saves_nothing(real_server, store):
    control, prefs, notices, calls = make_control(real_server, store)
    prefs.server_port = 7000
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        error = control.start(port)
    assert error.startswith(f"Could not start server on port {port}: ")
    assert control.start(70000).startswith("Could not start server on port 70000: ")
    assert prefs.server_port == 7000
    assert notices == [] and calls == []
    assert not control.is_running and control.port is None


def test_stop_notifies_and_clears_port(real_server, store):
    control, _prefs, notices, calls = make_control(real_server, store)
    control.start(0)
    control.stop()
    assert not real_server.is_running and control.port is None
    assert notices[-1] == "Server stopping..."
    assert calls == [1, 1]


def test_start_twice_and_stop_twice_are_noops(store):
    server = FakeServer()
    control, _prefs, notices, calls = make_control(server, store)
    control.stop()
    assert notices == [] and calls == []
    control.start(7001)
    assert control.start(7002) is None
    assert server.started_on == 7001
    control.stop()
    control.stop()
    assert len(notices) == 2 and len(calls) == 2


def test_removed_listener_not_called(store):
    control = ServerControl(FakeServer(), Preferences(store), lambda text: None)
    calls = []
    control.add_listener(calls.append)
    control.remove_listener(calls.append)
    control.start(7001)
    assert calls == []


def test_parse_port_text():
    assert parse_port_text("") == DEFAULT_PORT == 6443
    assert parse_port_text("   ") == DEFAULT_PORT
    assert parse_port_text(" 80 ") == 80
    with pytest.raises(ValueError):
        parse_port_text("abc")
