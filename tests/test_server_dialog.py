import pytest

from chatter.colors import contrast_ratio, readable_on
from chatter.config import UI_COLORS
from chatter.network import ChatServer
from chatter.server_control import ServerControl
from chatter.server_dialog import ServerDialog, ServerStatusLabel
from chatter.theme import Preferences, apply_theme, current_palette, frame_bg
from tests.test_server_control import FakeServer


def make(store, server=None):
    prefs = Preferences(store)
    server = server or FakeServer()
    return ServerControl(server, prefs, lambda text: None), prefs, server


def type_port(dialog, text):
    dialog.port_entry.delete(0, "end")
    dialog.port_entry.insert(0, text)


def test_label_follows_control(tk_root, store):
    control, _prefs, _server = make(store)
    label = ServerStatusLabel(tk_root, control, lambda: None)
    assert label.cget("text") == "Server off"
    control.start(7123)
    assert label.cget("text") == "Server on :7123"
    assert str(label.cget("foreground")) == readable_on(UI_COLORS["server_running"], frame_bg())
    control.stop()
    assert label.cget("text") == "Server off"
    assert str(label.cget("foreground")) == readable_on(UI_COLORS["server_stopped"], frame_bg())


def test_label_click_calls_back(tk_root, store):
    control, _prefs, _server = make(store)
    calls = []
    label = ServerStatusLabel(tk_root, control, lambda: calls.append(1))
    label.pack()
    label.update()
    label.event_generate("<Button-1>")
    assert calls == [1]
    assert str(label.cget("cursor")) == "hand2"


def test_label_recolors_on_palette(tk_root, store):
    control, _prefs, _server = make(store)
    control.start(7123)
    label = ServerStatusLabel(tk_root, control, lambda: None)
    try:
        apply_theme("flatly")
        label.set_palette(current_palette())
        assert contrast_ratio(str(label.cget("foreground")), frame_bg()) >= 4.5
    finally:
        apply_theme("darkly")


def test_dialog_start_and_stop(tk_root, store):
    server = ChatServer(lambda *a: None, lambda text: None)
    control, _prefs, _ = make(store, server)
    try:
        dialog = ServerDialog(tk_root, control)
        type_port(dialog, "0")
        dialog.button.invoke()
        assert control.is_running
        assert dialog.button.cget("text") == "Stop"
        assert dialog.status_label.cget("text") == f"Listening on port {control.port}"
        dialog.button.invoke()
        assert not control.is_running
        assert dialog.button.cget("text") == "Start"
        assert dialog.status_label.cget("text") == "Stopped"
    finally:
        server.stop()


def test_dialog_bad_port_text(tk_root, store):
    control, _prefs, _ = make(store)
    dialog = ServerDialog(tk_root, control)
    type_port(dialog, "abc")
    dialog.button.invoke()
    assert dialog.error_label.cget("text") == "Port must be a valid number"
    assert not control.is_running


def test_dialog_new_port_while_running(tk_root, store):
    control, prefs, server = make(store)
    control.start(7123)
    dialog = ServerDialog(tk_root, control)
    assert dialog.port_entry.get() == "7123"
    assert dialog.button.cget("text") == "Stop"
    type_port(dialog, "8000")
    dialog.button.invoke()
    assert not control.is_running
    assert dialog.port_entry.get() == "8000"
    assert prefs.server_port == 7123

    def busy(port):
        raise OSError("busy")

    server.start = busy
    dialog.button.invoke()
    assert dialog.error_label.cget("text").startswith("Could not start server on port 8000: ")
    assert not control.is_running
    assert prefs.server_port == 7123


def test_dialog_follows_outside_change(tk_root, store):
    control, prefs, _ = make(store)
    dialog = ServerDialog(tk_root, control)
    assert dialog.port_entry.get() == str(prefs.server_port)
    control.start(7123)
    assert dialog.button.cget("text") == "Stop"
    assert dialog.status_label.cget("text") == "Listening on port 7123"
    dialog.destroy()
    control.stop()


def test_enter_invokes_and_escape_closes(tk_root, store):
    control, _prefs, _ = make(store)
    dialog = ServerDialog(tk_root, control)
    type_port(dialog, "7124")
    for seq in ("<Return>", "<KP_Enter>", "<Escape>"):
        assert dialog.bind(seq)
    # event_generate needs focus; call the bound handlers directly.
    assert dialog._on_return() == "break"
    assert control.is_running
    dialog._on_escape()
    assert not dialog.winfo_exists()


@pytest.fixture(autouse=True)
def _restore_theme():
    yield
    apply_theme("darkly")
