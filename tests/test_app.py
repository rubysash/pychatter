import socket
import sqlite3
import threading
import time

import pytest

import chatter.app as app_module
from chatter.app import ChatApp
from chatter.colors import is_readable
from chatter.config import APP_TITLE
from chatter.network import send_message
from chatter.storage import Message
from chatter.widgets import PLACEHOLDER

CORAL = "#FF7B72"
SKY = "#79C0FF"
ALL_HEADING = "Logs for: All Messages"


class StubSounds:
    def __init__(self):
        self.played = []

    def load(self):
        return True

    def play(self, kind):
        self.played.append(kind)

    def close(self):
        pass


@pytest.fixture
def dialogs(monkeypatch):
    """Record messagebox calls instead of opening (blocking) dialogs."""
    calls = []

    def recorder(name, result=None):
        def record(*args, **kwargs):
            calls.append((name, *args))
            return result
        return record

    monkeypatch.setattr(app_module.messagebox, "showerror", recorder("showerror"))
    monkeypatch.setattr(app_module.messagebox, "showinfo", recorder("showinfo"))
    monkeypatch.setattr(app_module.messagebox, "askyesno", recorder("askyesno", True))
    return calls


def _close(app, root):
    app.close()
    root.grid_rowconfigure(0, weight=0)
    root.grid_columnconfigure(0, weight=0)
    root.minsize(1, 1)
    root.title("tk")


@pytest.fixture
def app(tk_root, store, dialogs):
    a = ChatApp(tk_root, store, StubSounds())
    yield a
    _close(a, tk_root)


def pump(root, cond, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not cond():
        root.update()
        time.sleep(0.01)
    return cond()


def settle(root, seconds):
    pump(root, lambda: False, seconds)


def show(root):
    root.deiconify()
    root.update()


def errors(dialogs):
    return [d for d in dialogs if d[0] == "showerror"]


def log_text(app):
    return app.log_view.text.get("1.0", "end")


def heading(app):
    return app.log_heading.cget("text")


def start_server_on_free_port(app):
    app.listen_port_entry.delete(0, "end")
    app.listen_port_entry.insert(0, "0")
    app.toggle_server()


def pending_after_scripts(root):
    ids = root.tk.splitlist(root.tk.call("after", "info"))
    return [str(root.tk.call("after", "info", i)) for i in ids]


def test_builds_and_shows_all_messages(app, tk_root):
    assert heading(app) == ALL_HEADING
    assert tk_root.title() == APP_TITLE


def test_received_message_saved_logged_and_plays_received(app, tk_root):
    start_server_on_free_port(app)
    assert app.server.is_running
    send_message("127.0.0.1", app.listen_port, "hello there")
    assert pump(tk_root, lambda: "hello there" in log_text(app))
    [msg] = app.store.messages()
    assert (msg.text, msg.direction) == ("hello there", "in")
    assert "received" in app.sounds.played


def test_server_callbacks_only_queue_events(app):
    worker = threading.Thread(target=app._on_server_message, args=("1.2.3.4", 5555, "hi"))
    worker.start()
    worker.join()
    assert app.store.messages() == []  # saving happens on the Tk thread
    assert app.events.qsize() == 1


def test_send_does_not_block_ui(app, tk_root, monkeypatch):
    monkeypatch.setattr(app_module, "send_message", lambda *a, **k: time.sleep(2))
    app.add_connection("10.0.0.5", "7000", CORAL)
    start = time.monotonic()
    assert app.send("x") is True
    assert time.monotonic() - start < 0.2
    assert app.store.messages() == []
    assert pump(tk_root, lambda: app.store.messages(), timeout=4)
    [msg] = app.store.messages()
    assert (msg.direction, msg.status) == ("out", "success")
    assert "sent" in app.sounds.played


def test_send_failure_shows_error_once(app, tk_root, dialogs, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("no route")

    monkeypatch.setattr(app_module, "send_message", boom)
    app.add_connection("10.0.0.6", "7000", CORAL)
    app.send("lost")
    assert pump(tk_root, lambda: errors(dialogs))
    settle(tk_root, 0.3)
    assert errors(dialogs) == [("showerror", "Error", "Failed to send message: no route")]
    [msg] = app.store.messages()
    assert (msg.text, msg.direction, msg.status) == ("lost", "out", "failure")
    assert "lost (FAILED)" in log_text(app)


def test_send_without_recipient_shows_error_and_keeps_text(app, dialogs):
    app.message_input._text.insert("1.0", "hello")
    app.message_input.submit()
    assert errors(dialogs) == [
        ("showerror", "Error", "Choose who to send to under \"Their Connection\" first.")]
    assert app.message_input.text == "hello"


def test_toggle_server_twice_fast(app, tk_root, dialogs, monkeypatch):
    puts = []
    original_put = app.events.put
    monkeypatch.setattr(app.events, "put", lambda e: (puts.append(e), original_put(e)))
    start_server_on_free_port(app)
    app.toggle_server()
    app.toggle_server()
    settle(tk_root, 0.3)
    assert app.server.is_running
    assert [e for e in puts if e[0] == "server_error"] == []
    assert errors(dialogs) == []
    assert app.server_button.cget("text") == "Server Running"


def test_single_poll_loop(app):
    start_server_on_free_port(app)
    app.toggle_server()
    app.toggle_server()
    scripts = pending_after_scripts(app.root)
    assert sum("_poll" in s for s in scripts) == 1
    assert sum("_drain_events" in s for s in scripts) == 1


def test_start_server_bad_ports(app, dialogs):
    app.listen_port_entry.delete(0, "end")
    app.listen_port_entry.insert(0, "abc")
    app.toggle_server()
    assert errors(dialogs)[-1] == ("showerror", "Error", "Port must be a valid number")

    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        app.listen_port_entry.delete(0, "end")
        app.listen_port_entry.insert(0, str(port))
        app.toggle_server()
    assert errors(dialogs)[-1][2].startswith(f"Could not start server on port {port}: ")

    app.listen_port_entry.delete(0, "end")
    app.listen_port_entry.insert(0, "70000")
    app.toggle_server()  # OverflowError, not a crash
    assert errors(dialogs)[-1][2].startswith("Could not start server on port 70000: ")
    assert not app.server.is_running
    assert app.server_button.cget("text") == "Start Server"


def test_color_change_updates_heading_list_dropdown_and_chat(app):
    key = "10.0.0.7:7000"
    app.add_connection("10.0.0.7", "7000", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.0.7", 7000, "colored line", "in"))
    app.select_log_filter(key)
    app.set_connection_color(key, SKY)
    assert str(app.log_heading.cget("foreground")) == SKY
    assert app.connection_list.listbox.itemcget(0, "fg") == SKY
    assert app.dropdown.cget("fg") == SKY
    index = app.log_view.text.search("colored line", "1.0")
    assert SKY in app.log_view.text.tag_names(index)
    assert app.connection_list.selected() == key


def test_delete_connection_resets_send_to_and_shows_all(app, dialogs):
    key = "10.0.0.8:7000"
    app.add_connection("10.0.0.8", "7000", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.0.8", 7000, "keep me", "out"))
    app.select_log_filter(key)
    assert heading(app) == f"Logs for: {key}"
    app.delete_selected_connection()
    assert [d[1] for d in dialogs if d[0] == "askyesno"] == ["Delete Connection"]
    assert app.store.connections() == []
    assert app.dropdown.variable.get() == PLACEHOLDER
    assert heading(app) == ALL_HEADING
    assert [m.text for m in app.store.messages()] == ["keep me"]


def test_click_selected_again_shows_all(app, tk_root):
    key = "10.0.0.9:7000"
    app.add_connection("10.0.0.9", "7000", CORAL)
    app.select_log_filter(key)
    show(tk_root)
    listbox = app.connection_list.listbox
    x, y, _w, h = listbox.bbox(0)
    listbox.event_generate("<Button-1>", x=x + 2, y=y + h // 2)
    tk_root.update()
    assert app.connection_list.selected() is None
    assert heading(app) == ALL_HEADING


def test_enter_in_ip_field_adds_connection_not_send(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(app_module, "send_message", lambda *a, **k: sent.append(a))
    app.add_connection("10.0.0.10", "7000", CORAL)  # Send To has a recipient
    app.message_input._text.insert("1.0", "draft")
    show(tk_root)
    app.new_ip_entry.insert(0, "10.0.0.11")
    app.new_port_entry.insert(0, "7001")
    app.new_ip_entry.focus_force()
    tk_root.update()
    app.new_ip_entry.event_generate("<Return>")
    settle(tk_root, 0.2)
    assert "10.0.0.11:7001" in [c.key for c in app.store.connections()]
    assert app.message_input.text == "draft"
    assert sent == []


def test_enter_elsewhere_in_window_sends(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(app_module, "send_message", lambda *a, **k: sent.append(a))
    app.add_connection("10.0.0.12", "7000", CORAL)
    app.message_input._text.insert("1.0", "via enter")
    show(tk_root)
    app.connection_list.listbox.focus_force()
    tk_root.update()
    app.connection_list.listbox.event_generate("<Return>")
    assert pump(tk_root, lambda: sent)
    assert sent == [("10.0.0.12", 7000, "via enter")]
    assert app.message_input.text == ""


def test_main_frame_contains_all_ui(app, tk_root):
    prefix = str(app.main_frame) + "."

    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)

    stray = [str(w) for w in walk(tk_root)
             if w is not app.main_frame and not str(w).startswith(prefix)]
    assert stray == []
    info = app.main_frame.grid_info()
    assert (int(info["row"]), int(info["column"])) == (0, 0)
    assert int(tk_root.grid_rowconfigure(0)["weight"]) == 1
    assert int(tk_root.grid_columnconfigure(0)["weight"]) == 1


def test_save_connection_db_error_shows_dialog(app, dialogs, monkeypatch):
    def boom(*args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.store, "save_connection", boom)
    app.add_connection("1.2.3.4", "6443", CORAL)  # must not raise
    assert errors(dialogs) == [
        ("showerror", "Database Error", "Failed to save connection: disk I/O error")]


def test_startup_repairs_unreadable_colors(tk_root, store, dialogs):
    store.save_connection("10.0.1.1", 7000, "#000000")
    store.save_connection("10.0.1.2", 7000, "red")
    store.save_connection("10.0.1.3", 7000, CORAL)
    app = ChatApp(tk_root, store, StubSounds())
    try:
        colors = store.connection_colors()
        assert all(is_readable(c) for c in colors.values())
        assert len(set(colors.values())) == 3
        assert colors["10.0.1.3:7000"] == CORAL
    finally:
        _close(app, tk_root)


def test_frozen_log_does_not_redraw_on_new_messages(app, tk_root):
    app.freeze.set(True)
    app._on_server_message("1.2.3.4", 5555, "while frozen")
    assert pump(tk_root, lambda: app.store.messages())
    assert "while frozen" not in log_text(app)


def test_close_cancels_loops_unbinds_and_stops_server(app):
    start_server_on_free_port(app)
    app.close()
    scripts = pending_after_scripts(app.root)
    assert not any("_poll" in s or "_drain_events" in s for s in scripts)
    assert app.root.bind("<Return>") == ""
    assert not app.server.is_running
