import sqlite3
import threading
import time

import pytest

from chatter import app as app_module
from chatter import messaging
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
    app.server_panel.port_entry.delete(0, "end")
    app.server_panel.port_entry.insert(0, "0")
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
    send_message("127.0.0.1", app.server_panel.port, "hello there")
    assert pump(tk_root, lambda: "hello there" in log_text(app))
    [msg] = app.store.messages()
    assert (msg.text, msg.direction) == ("hello there", "in")
    assert "received" in app.sounds.played


def test_server_callbacks_only_queue_events(app):
    worker = threading.Thread(target=app.server._on_message, args=("1.2.3.4", 5555, "hi"))
    worker.start()
    worker.join()
    assert app.store.messages() == []  # saving happens on the Tk thread
    assert app.events.queue.qsize() == 1


def test_send_does_not_block_ui(app, tk_root, monkeypatch):
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: time.sleep(2))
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

    monkeypatch.setattr(messaging, "send_message", boom)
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
    original_put = app.events.queue.put
    monkeypatch.setattr(app.events.queue, "put", lambda e: (puts.append(e), original_put(e)))
    start_server_on_free_port(app)
    app.toggle_server()
    app.toggle_server()
    settle(tk_root, 0.3)
    assert app.server.is_running
    assert [e for e in puts if e[0] == "server_error"] == []
    assert errors(dialogs) == []
    assert app.server_panel.button.cget("text") == "Server Running"


def test_single_poll_loop(app):
    start_server_on_free_port(app)
    app.toggle_server()
    app.toggle_server()
    scripts = pending_after_scripts(app.root)
    assert sum("_poll" in s for s in scripts) == 1
    assert sum("_drain_events" in s for s in scripts) == 1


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


@pytest.mark.focus
def test_enter_in_ip_field_adds_connection_not_send(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: sent.append(a))
    app.add_connection("10.0.0.10", "7000", CORAL)  # Send To has a recipient
    app.message_input._text.insert("1.0", "draft")
    show(tk_root)
    form = app.connection_form
    form.ip_entry.insert(0, "10.0.0.11")
    form.port_entry.insert(0, "7001")
    form.ip_entry.focus_force()
    tk_root.update()
    form.ip_entry.event_generate("<Return>")
    settle(tk_root, 0.2)
    assert "10.0.0.11:7001" in [c.key for c in app.store.connections()]
    assert app.message_input.text == "draft"
    assert sent == []


@pytest.mark.focus
def test_enter_elsewhere_in_window_sends(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: sent.append(a))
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

    lock_frame = app.lock._frame  # the lock screen sits beside main_frame, in the same cell
    outside = (app.main_frame, lock_frame, app.menubar)  # plus the Help menu bar
    stray = [str(w) for w in walk(tk_root)
             if w not in outside and not str(w).startswith(prefix)
             and not any(str(w).startswith(str(o) + ".") for o in outside[1:])]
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
    app.events.received("1.2.3.4", 5555, "while frozen")
    assert pump(tk_root, lambda: app.store.messages())
    assert "while frozen" not in log_text(app)


def test_unfreezing_catches_up_at_once_even_with_server_stopped(app, tk_root):
    assert not app.server.is_running
    app.freeze.set(True)
    app.events.received("1.2.3.4", 5555, "missed while frozen")
    assert pump(tk_root, lambda: app.store.messages())
    assert "missed while frozen" not in log_text(app)
    app.freeze.set(False)
    assert "missed while frozen" in log_text(app)


def test_close_cancels_loops_unbinds_and_stops_server(app):
    start_server_on_free_port(app)
    app.close()
    scripts = pending_after_scripts(app.root)
    assert not any("_poll" in s or "_drain_events" in s for s in scripts)
    assert app.root.bind("<Return>") == ""
    assert not app.server.is_running


def test_close_saves_queued_and_in_flight_messages(app, monkeypatch):
    def slow_send(*args, **kwargs):
        time.sleep(0.3)

    monkeypatch.setattr(messaging, "send_message", slow_send)
    start_server_on_free_port(app)
    app.add_connection("10.0.0.13", "7000", CORAL)
    app.send("late out")  # still in flight when close() starts
    send_message("127.0.0.1", app.server_panel.port, "late in")
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and app.events.queue.qsize() < 1:
        time.sleep(0.01)  # wait for the server thread; the Tk loop is not pumped
    app.close()
    rows = {(m.text, m.direction, m.status) for m in app.store.messages()}
    assert rows == {("late in", "in", "success"), ("late out", "out", "success")}


def test_close_saves_sends_still_queued_after_deadline_as_failures(app, monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def stuck_send(*args, **kwargs):
        started.set()
        release.wait(5)

    monkeypatch.setattr(messaging, "send_message", stuck_send)
    monkeypatch.setattr(app_module, "SEND_JOIN_SECONDS", 0.2)
    app.add_connection("10.0.0.14", "7000", CORAL)
    app.send("stuck")
    app.send("never sent")
    assert started.wait(2)
    try:
        app.close()
    finally:
        release.set()
    rows = {(m.text, m.direction, m.status) for m in app.store.messages()}
    assert ("never sent", "out", "failure") in rows


def test_close_removes_freeze_trace(app):
    assert app.freeze.trace_info()
    app.close()
    assert app.freeze.trace_info() == []
    app.close()  # still safe twice


def test_bad_save_does_not_drop_rest_of_batch(app, tk_root, monkeypatch):
    real_save = app.store.save_message

    def flaky_save(message):
        if message.text == "bad":
            raise sqlite3.OperationalError("disk I/O error")
        return real_save(message)

    monkeypatch.setattr(app.store, "save_message", flaky_save)
    app.events.received("1.2.3.4", 5555, "bad")
    app.events.received("1.2.3.4", 5555, "good")
    assert pump(tk_root, lambda: "good" in log_text(app))
    assert [m.text for m in app.store.messages()] == ["good"]
    assert "Could not save message for 1.2.3.4:5555: disk I/O error" in log_text(app)


def test_tab_order_matches_v110(app, tk_root):
    show(tk_root)
    header = app.log_heading.master.winfo_children()
    delete_logs = next(w for w in header if str(w.cget("text")) == "Delete Logs")
    order, widget = [], delete_logs
    for _ in range(3):
        widget = widget.tk_focusNext()
        order.append(str(widget.cget("text")))
    assert order == ["Freeze", "Lock", "Lock Settings…"]  # v1.3.0 adds the lock buttons
    assert widget.tk_focusNext() is app.connection_list.listbox
