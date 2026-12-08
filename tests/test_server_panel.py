import socket

import pytest

from chatter.config import DEFAULT_PORT
from chatter.network import ChatServer
from chatter.server_panel import ServerPanel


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


def errors(dialogs):
    return [d for d in dialogs if d[0] == "showerror"]


def make_panel(root, server, notices):
    panel = ServerPanel(root, server, notices.append)
    panel.pack()
    return panel


def set_port(panel, text):
    panel.port_entry.delete(0, "end")
    panel.port_entry.insert(0, text)


@pytest.fixture
def real_server():
    server = ChatServer(lambda *a: None, lambda text: None)
    yield server
    server.stop()


def test_start_and_stop(tk_root, real_server, dialogs):
    notices = []
    panel = make_panel(tk_root, real_server, notices)
    set_port(panel, "0")
    panel.toggle()
    assert real_server.is_running and panel.port > 0
    assert panel.button.cget("text") == "Server On"
    assert str(panel.button.cget("style")) == "ServerRunning.TButton"
    assert notices == [f"Server listening on port {panel.port}..."]
    panel.toggle()
    assert not real_server.is_running and panel.port is None
    assert panel.button.cget("text") == "Server"
    assert str(panel.button.cget("style")) == "ServerStopped.TButton"
    assert notices[-1] == "Server stopping..."
    assert errors(dialogs) == []


def test_empty_port_uses_default(tk_root, dialogs):
    server = FakeServer()
    panel = make_panel(tk_root, server, [])
    assert panel.port_entry.get() == str(DEFAULT_PORT)
    set_port(panel, "")
    panel.toggle()
    assert server.started_on == DEFAULT_PORT


def test_bad_ports_show_error_and_stay_stopped(tk_root, real_server, dialogs):
    notices = []
    panel = make_panel(tk_root, real_server, notices)
    set_port(panel, "abc")
    panel.toggle()
    assert errors(dialogs)[-1] == ("showerror", "Error", "Port must be a valid number")

    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        set_port(panel, str(port))
        panel.toggle()
    assert errors(dialogs)[-1][2].startswith(f"Could not start server on port {port}: ")

    set_port(panel, "70000")
    panel.toggle()  # OverflowError, not a crash
    assert errors(dialogs)[-1][2].startswith("Could not start server on port 70000: ")
    assert not real_server.is_running
    assert panel.button.cget("text") == "Server"
    assert notices == []


def test_port_and_button_on_one_row(tk_root):
    panel = make_panel(tk_root, FakeServer(), [])
    assert {int(w.grid_info()["row"]) for w in panel.winfo_children()} == {0}
