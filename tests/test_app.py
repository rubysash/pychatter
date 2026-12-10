import datetime
import os
import secrets
import socket
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import ttk

import pytest
from conftest import TEST_PW
from test_network import needs_ipv6

from chatter import app as app_module
from chatter import crypto, messaging, wire
from chatter.add_connection_dialog import AddConnectionDialog
from chatter.address import ADDRESS_ERROR, format_key
from chatter.app import ChatApp
from chatter.colors import contrast_ratio, is_readable, readable_on
from chatter.config import APP_TITLE, UI_COLORS
from chatter.connection_list import TREE_STYLE
from chatter.connections import PORT_ERROR
from chatter.encryption_badge import ALL_TEXT, SOME_TEXT
from chatter.keyring import UnreadablePasswordError
from chatter.network import send_message
from chatter.resolver import Resolver
from chatter.rows import RowCipher
from chatter.server_dialog import ServerDialog
from chatter.storage import Message
from chatter.theme import DEFAULT_LIST_PANE_WIDTH, MIN_LIST_PANE_WIDTH, current_palette, frame_bg
from chatter.vault import DB_KEY_SETTING, Vault
from chatter.widgets import NO_RECIPIENT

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


class HostTable:
    """A fake DNS lookup (tests never use the real network): answers from `answers`,
    raises OSError for other names, and records the thread each lookup ran on."""

    def __init__(self):
        self.answers: dict[str, set[str]] = {}
        self.threads: list[threading.Thread] = []
        self.names: list[str] = []  # every name looked up
        self.gate: threading.Event | None = None  # set: lookups wait for it

    def __call__(self, host):
        self.threads.append(threading.current_thread())
        self.names.append(host)
        if self.gate is not None:
            self.gate.wait(5)
        if host not in self.answers:
            raise OSError(f"unknown host {host}")
        return frozenset(self.answers[host])

    def ran_on_tk_thread(self):
        return any(t is threading.main_thread() for t in self.threads)


@pytest.fixture
def hosts():
    return HostTable()


@pytest.fixture
def app(tk_root, store, dialogs, hosts):
    a = ChatApp(tk_root, store, StubSounds(), resolver=Resolver(lookup=hosts))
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
    """Restart the server (it starts at unlock) on a fresh free port."""
    app.server_control.stop()
    assert app.server_control.start(0) is None


def menu_labels(menu):
    return [None if menu.type(i) == "separator" else menu.entrycget(i, "label")
            for i in range(menu.index("end") + 1)]


def pending_after_scripts(root):
    ids = root.tk.splitlist(root.tk.call("after", "info"))
    return [str(root.tk.call("after", "info", i)) for i in ids]


def test_builds_and_shows_all_messages(app, tk_root):
    assert heading(app) == ALL_HEADING
    assert tk_root.title() == APP_TITLE


def test_received_message_saved_logged_and_plays_received(app, tk_root):
    start_server_on_free_port(app)
    assert app.server.is_running
    send_message("127.0.0.1", app.server_control.port, b"hello there")
    assert pump(tk_root, lambda: "hello there" in log_text(app))
    [msg] = app.store.messages()
    assert (msg.text, msg.direction) == ("hello there", "in")
    assert "received" in app.sounds.played


def test_server_callbacks_only_queue_events(app):
    worker = threading.Thread(target=app.server._on_message, args=("1.2.3.4", 5555, b"hi"))
    worker.start()
    worker.join()
    assert app.store.messages() == []  # saving happens on the Tk thread
    assert app.events.queue.qsize() == 1


def test_send_does_not_block_ui(app, tk_root, monkeypatch):
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: time.sleep(2))
    app.add_connection("10.0.0.5", "7000", "", CORAL)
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
    app.add_connection("10.0.0.6", "7000", "", CORAL)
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
        ("showerror", "Error", "Select who to send to in the Connections list first.")]
    assert app.message_input.text == "hello"


def test_restart_server_twice_fast(app, tk_root, dialogs, monkeypatch):
    puts = []
    original_put = app.events.queue.put
    monkeypatch.setattr(app.events.queue, "put", lambda e: (puts.append(e), original_put(e)))
    start_server_on_free_port(app)
    start_server_on_free_port(app)
    settle(tk_root, 0.3)
    assert app.server.is_running
    assert [e for e in puts if e[0] == "server_error"] == []
    assert errors(dialogs) == []
    assert app.server_status.cget("text") == f"Server on :{app.server_control.port}"


def test_single_poll_loop(app):
    start_server_on_free_port(app)
    start_server_on_free_port(app)
    scripts = pending_after_scripts(app.root)
    assert sum("_poll" in s for s in scripts) == 1
    assert sum("_drain_events" in s for s in scripts) == 1


def test_connect_help_says_whether_server_runs(app):
    port = app.server_control.port
    dialog = app.open_connect_help()
    dialog.withdraw()
    text = dialog.text.get("1.0", "end")
    assert text.startswith("1. Your server is running") and f'"Server on :{port}"' in text
    dialog.destroy()
    app.server_control.stop()
    dialog = app.open_connect_help()
    dialog.withdraw()
    assert dialog.text.get("1.0", "end").startswith("1. Your server is off")


def test_direct_poll_keeps_one_timer(app):
    app._poll()
    app._poll()
    assert sum("_poll" in s for s in pending_after_scripts(app.root)) == 1


def test_color_change_updates_heading_list_recipient_and_chat(app):
    key = "10.0.0.7:7000"
    app.add_connection("10.0.0.7", "7000", "", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.0.7", 7000, "colored line", "in"))
    app.select_log_filter(key)
    app.set_connection_color(key, SKY)
    assert str(app.log_heading.cget("foreground")) == SKY
    assert app.connection_list.row_color(key) == SKY
    assert str(app.message_input.recipient_label.cget("foreground")) == SKY
    index = app.log_view.text.search("colored line", "1.0")
    assert SKY in app.log_view.text.tag_names(index)
    assert app.connection_list.selected() == key


def test_delete_connection_clears_recipient_and_shows_all(app, dialogs):
    key = "10.0.0.8:7000"
    app.add_connection("10.0.0.8", "7000", "", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.0.8", 7000, "keep me", "out"))
    app.select_log_filter(key)
    assert heading(app) == f"Logs for: {key}"
    app.delete_connection(key)
    assert [d[1] for d in dialogs if d[0] == "askyesno"] == ["Delete Connection"]
    assert app.store.connections() == []
    assert app.target is None
    assert app.message_input.recipient_label.cget("text") == NO_RECIPIENT
    assert heading(app) == ALL_HEADING
    assert [m.text for m in app.store.messages()] == ["keep me"]


def test_click_selected_again_shows_all(app, tk_root):
    key = "10.0.0.9:7000"
    app.add_connection("10.0.0.9", "7000", "", CORAL)
    app.select_log_filter(key)
    show(tk_root)
    tree = app.connection_list.tree
    x, y, _w, h = tree.bbox(key)
    tree.event_generate("<Button-1>", x=x + 2, y=y + h // 2)
    tk_root.update()
    assert app.connection_list.selected() is None
    assert heading(app) == ALL_HEADING


@pytest.mark.focus
def test_enter_in_address_field_adds_connection_not_send(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: sent.append(a))
    app.add_connection("10.0.0.10", "7000", "", CORAL)  # now the recipient
    app.message_input._text.insert("1.0", "draft")
    show(tk_root)
    form = app.open_add_connection()
    form.address_entry.insert(0, "10.0.0.11")
    form.port_entry.insert(0, "7001")
    form.address_entry.focus_force()
    tk_root.update()
    form.address_entry.event_generate("<Return>")
    settle(tk_root, 0.2)
    assert "10.0.0.11:7001" in [c.key for c in app.store.connections()]
    assert app.message_input.text == "draft"
    assert sent == []


@pytest.mark.focus
def test_enter_elsewhere_in_window_sends(app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: sent.append(a))
    app.add_connection("10.0.0.12", "7000", "", CORAL)
    app.message_input._text.insert("1.0", "via enter")
    show(tk_root)
    app.connection_list.tree.focus_force()
    tk_root.update()
    app.connection_list.tree.event_generate("<Return>")
    assert pump(tk_root, lambda: sent)
    assert sent == [("10.0.0.12", 7000, b"via enter")]  # no password: plain bytes on the wire
    assert app.message_input.text == ""


def test_main_frame_contains_all_ui(app, tk_root):
    prefix = str(app.main_frame) + "."

    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)

    lock_frame = app.lock._frame  # the lock screen sits beside main_frame, in the same cell
    outside = (app.main_frame, lock_frame, app.menubar)  # plus the Settings / Help menu bar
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
    app.add_connection("1.2.3.4", "6443", "", CORAL)  # must not raise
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
    app.events.received("1.2.3.4", 5555, b"while frozen")
    assert pump(tk_root, lambda: app.store.messages())
    assert "while frozen" not in log_text(app)


def test_unfreezing_catches_up_at_once_even_with_server_stopped(app, tk_root):
    app.server_control.stop()
    app.freeze.set(True)
    app.events.received("1.2.3.4", 5555, b"missed while frozen")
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
    app.add_connection("10.0.0.13", "7000", "", CORAL)
    app.send("late out")  # still in flight when close() starts
    send_message("127.0.0.1", app.server_control.port, b"late in")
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
    app.add_connection("10.0.0.14", "7000", "", CORAL)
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


def test_close_collects_garbage_on_the_tk_thread(app, monkeypatch):
    """Tk objects in reference cycles are finalized here, not later on a network thread."""
    threads = []
    monkeypatch.setattr(app_module.gc, "collect", lambda *a: threads.append(threading.current_thread()))
    app.close()
    assert threads == [threading.main_thread()]


def test_bad_save_does_not_drop_rest_of_batch(app, tk_root, monkeypatch):
    real_save = app.store.save_message

    def flaky_save(message):
        if message.text == "bad":
            raise sqlite3.OperationalError("disk I/O error")
        return real_save(message)

    monkeypatch.setattr(app.store, "save_message", flaky_save)
    app.events.received("1.2.3.4", 5555, b"bad")
    app.events.received("1.2.3.4", 5555, b"good")
    assert pump(tk_root, lambda: "good" in log_text(app))
    assert [m.text for m in app.store.messages()] == ["good"]
    assert "Could not save message for 1.2.3.4:5555: disk I/O error" in log_text(app)


def test_tab_order_matches_v110(app, tk_root):
    show(tk_root)
    header = app.log_heading.master.winfo_children()
    delete_logs = next(w for w in header if str(w.cget("text")) == "Delete Logs")
    order, widget = [], delete_logs
    for _ in range(2):
        widget = widget.tk_focusNext()
        order.append(str(widget.cget("text")))
    assert order == ["Freeze", "Lock"]  # v1.5.0 moves Lock Settings to the Settings menu
    assert widget.tk_focusNext() is app.connection_list.search_entry
    assert app.connection_list.search_entry.tk_focusNext() is app.connection_list.tree


def test_nickname_shown_in_list_heading_log_and_recipient(app):
    key = "10.0.0.20:7000"
    app.add_connection("10.0.0.20", "7000", "77something", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.0.20", 51000, "hi there", "in"))
    assert app.connection_list.row_names()[1] == "77something"
    assert app.target == key
    assert app.message_input.recipient_label.cget("text") == "To: 77something"
    app.select_log_filter(key)
    assert heading(app) == "Logs for: 77something"
    assert "77something: hi there" in log_text(app)
    assert "10.0.0.20" not in log_text(app)


def test_rename_updates_everywhere(app):
    key = "10.0.0.21:7000"
    app.add_connection("10.0.0.21", "7000", "", CORAL)
    app.select_log_filter(key)
    asked = []
    app.connections.rename(key, lambda prompt, current: asked.append(current) or "  1977Mustang ")
    assert asked == [""]
    assert app.store.connection_names() == {key: "1977Mustang"}
    assert app.connection_list.row_names()[1] == "1977Mustang"
    assert heading(app) == "Logs for: 1977Mustang"
    assert app.message_input.recipient_label.cget("text") == "To: 1977Mustang"
    app.connections.rename(key, lambda prompt, current: None)  # cancelled
    assert app.store.connection_names() == {key: "1977Mustang"}


def test_adding_existing_connection_without_nickname_keeps_it(app, dialogs):
    app.add_connection("10.0.0.22", "7000", "Bob", CORAL)
    app.add_connection("10.0.0.22", "7000", "", SKY)
    [conn] = app.store.connections()
    assert (conn.nickname, conn.color) == ("Bob", SKY)


def test_clicking_log_line_makes_sender_the_recipient(app):
    app.add_connection("10.0.0.23", "7000", "Ann", CORAL)
    app.add_connection("10.0.0.24", "7000", "Cy", SKY)
    assert app.target == "10.0.0.24:7000"
    app._on_log_peer_click("10.0.0.23")
    assert app.target == "10.0.0.23:7000"
    assert app.message_input.recipient_label.cget("text") == "To: Ann"


def test_showing_all_messages_keeps_recipient(app):
    app.add_connection("10.0.0.25", "7000", "Ann", CORAL)
    app.select_log_filter(None)
    assert app.target == "10.0.0.25:7000"


def test_no_lock_settings_button_but_settings_menu(app):
    texts = [str(w.cget("text")) for w in app.log_heading.master.winfo_children()
             if w.winfo_class() == "TButton"]
    assert "Lock Settings…" not in texts
    assert app.menubar.entrycget(0, "label") == "Settings"
    assert app.menubar.entrycget(1, "label") == "Help"


def test_theme_switch_saves_and_recolors(app, store):
    try:
        app.set_theme("flatly")
        assert store.get_setting("theme") == "flatly"
        assert app.log_view.text.cget("bg").lower() == "#ffffff"
        assert ttk.Style().lookup(TREE_STYLE, "fieldbackground").lower() == "#ffffff"
        assert str(app.connection_list.tree.cget("style")) == TREE_STYLE
        assert "Treeitem.indicator" not in str(ttk.Style().layout(TREE_STYLE + ".Item"))  # re-applied
        assert app.message_input._text.cget("bg").lower() == "#ffffff"
    finally:
        app.set_theme("darkly")  # the Style is shared by every test
    assert app.log_view.text.cget("bg").lower() == "#2f2f2f"


def test_saved_theme_and_font_sizes_applied_at_startup(tk_root, store, dialogs):
    store.set_setting("log_font_size", "16")
    store.set_setting("list_font_size", "14")
    app = ChatApp(tk_root, store, StubSounds())
    try:
        assert app.log_view.font.cget("size") == 16
        assert app.connection_list.font.cget("size") == 14
        assert app.settings_menu.log_font_size.get() == 16
        app.set_log_font_size(11)
        assert store.get_setting("log_font_size") == "11"
    finally:
        _close(app, tk_root)


# Encryption (v2.0.0)
OTHER_PW = "Other-Password-1"
SHARED_PW = "Shared-Password-1"


def seal(text, password, ts=None, msg_id=None):
    """A new PCE2 frame, as the peer's app would send it."""
    return wire.seal_message(text, password, os.urandom(16), wire.KeyCache(),
                             msg_id or secrets.token_hex(16), int(time.time()) if ts is None else ts)


def notices(app):
    return [line for line in log_text(app).splitlines() if line.startswith("Ignored")]


def set_password_via_dialog(app, key, password):
    dialog = app.set_connection_password(key)
    dialog.withdraw()
    dialog.password_entry.insert(0, password)
    dialog.confirm_entry.insert(0, password)
    assert dialog.save()


def capture_sends(monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda ip, port, data: sent.append((ip, port, data)))
    return sent


def test_send_sealed_end_to_end(app, tk_root, monkeypatch):
    sent = capture_sends(monkeypatch)
    key = "10.0.3.1:7000"
    app.add_connection("10.0.3.1", "7000", "Ann", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    assert app.send("hello sealed") is True
    assert pump(tk_root, lambda: sent)
    [(ip, port, data)] = sent
    assert (ip, port) == ("10.0.3.1", 7000)
    assert data.startswith(b"PCE2") and b"hello sealed" not in data
    app.events.received("10.0.3.1", 51000, seal("sealed reply", SHARED_PW))
    assert pump(tk_root, lambda: "Ann: sealed reply" in log_text(app))
    replies = [m for m in app.store.messages() if m.direction == "in"]
    assert [(m.text, m.port, m.status) for m in replies] == [("sealed reply", 7000, "success")]


def test_wrong_password_shows_invalid_then_retry_opens(app, tk_root):
    key = "10.0.3.2:7000"
    app.add_connection("10.0.3.2", "7000", "Bo", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    # A row whose payload is unreadable at rest is skipped by the retry, not a crash.
    app.store.save_message(Message("2026-12-07 09:00:00", "10.0.3.2", 51000, "", "in", "undecrypted"))
    app.events.received("10.0.3.2", 51001, seal("finally readable", OTHER_PW))
    assert pump(tk_root, lambda: log_text(app).count("Bo: [invalid decryption, right-click the user]") == 2)
    set_password_via_dialog(app, key, OTHER_PW)
    assert "Bo: finally readable" in log_text(app)
    statuses = sorted((m.status, m.text, m.port) for m in app.store.messages())
    assert statuses == [("success", "finally readable", 7000), ("undecrypted", "", 51000)]


def test_retry_keeps_one_copy_of_a_replayed_undecrypted_frame(app, tk_root):
    key = "10.0.3.9:7000"
    app.add_connection("10.0.3.9", "7000", "Eve", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)  # the wrong one
    frame = seal("said once", OTHER_PW)
    app.events.received("10.0.3.9", 51000, frame)
    app.events.received("10.0.3.9", 51001, frame)
    assert pump(tk_root, lambda: len(app.store.undecrypted_messages(["10.0.3.9"])) == 2)
    set_password_via_dialog(app, key, OTHER_PW)
    rows = [(m.text, m.status) for m in app.store.messages()]
    assert rows == [("said once", "success")]
    assert notices(app) == ["Ignored a repeated message from Eve"]


def test_retry_deletes_replay_of_an_already_seen_message(app, tk_root):
    key = "10.0.3.10:7000"
    app.add_connection("10.0.3.10", "7000", "Fay", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    frame = seal("first time", SHARED_PW)
    app.events.received("10.0.3.10", 51000, frame)
    assert pump(tk_root, lambda: "Fay: first time" in log_text(app))
    set_password_via_dialog(app, key, OTHER_PW)
    set_password_via_dialog(app, key, "Third-Password-1")  # SHARED_PW is forgotten now
    app.events.received("10.0.3.10", 51001, frame)  # the replay can't be opened
    assert pump(tk_root, lambda: app.store.undecrypted_messages(["10.0.3.10"]))
    set_password_via_dialog(app, key, SHARED_PW)
    assert app.store.undecrypted_messages(["10.0.3.10"]) == []
    assert [(m.text, m.status) for m in app.store.messages()] == [("first time", "success")]
    assert notices(app) == ["Ignored a repeated message from Fay"]


def test_replay_dropped_with_notice(app, tk_root, monkeypatch):
    sent = capture_sends(monkeypatch)
    key = "10.0.3.3:7000"
    app.add_connection("10.0.3.3", "7000", "Cy", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    frame = seal("only once", SHARED_PW)
    app.events.received("10.0.3.3", 51000, frame)
    app.events.received("10.0.3.3", 51001, frame)
    assert pump(tk_root, lambda: notices(app))
    assert notices(app) == ["Ignored a repeated message from Cy"]
    assert [m.text for m in app.store.messages()] == ["only once"]
    assert app.sounds.played.count("received") == 1  # a dropped message makes no sound
    # Our own sealed message bounced back at us is a repeat too.
    app.send("mine")
    assert pump(tk_root, lambda: any(m.direction == "out" for m in app.store.messages()))
    assert notices(app) == []  # the redraw for the sent message
    app.events.received("10.0.3.3", 51002, sent[0][2])
    assert pump(tk_root, lambda: notices(app))
    assert notices(app) == ["Ignored a repeated message from Cy"]
    assert [m.text for m in app.store.messages() if m.direction == "in"] == ["only once"]


def test_old_message_dropped_with_notice(app, tk_root):
    key = "10.0.3.4:7000"
    app.add_connection("10.0.3.4", "7000", "", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    app.events.received("10.0.3.4", 51000, seal("ancient", SHARED_PW, ts=int(time.time()) - 31 * 86400))
    assert pump(tk_root, lambda: notices(app))
    assert notices(app) == [f"Ignored an old (replayed?) message from {key}"]
    assert app.store.messages() == []


def test_current_password_forgets_old_one(app, tk_root):
    key = "10.0.3.5:7000"
    app.add_connection("10.0.3.5", "7000", "", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    set_password_via_dialog(app, key, OTHER_PW)  # SHARED_PW is now the previous one
    app.events.received("10.0.3.5", 51000, seal("still old", SHARED_PW))
    assert pump(tk_root, lambda: "still old" in log_text(app))
    assert app.store.connections()[0].old_password == SHARED_PW
    app.events.received("10.0.3.5", 51001, seal("switched", OTHER_PW))
    assert pump(tk_root, lambda: "switched" in log_text(app))
    assert app.store.connections()[0].old_password == ""
    app.events.received("10.0.3.5", 51002, seal("too late", SHARED_PW))
    assert pump(tk_root, lambda: "[invalid decryption" in log_text(app))


def make_unreadable(app, key):
    store = app.store
    rows = RowCipher(store.vault)
    fp = rows.fingerprint("conn", key)
    conn = sqlite3.connect(store.db_path)
    with conn:
        [(row_id, blob)] = conn.execute("SELECT id, data FROM connections2 WHERE fp = ?", (fp,)).fetchall()
        data = rows.open("connections2", row_id, fp, blob) | {"password": "", "pw_unreadable": True}
        conn.execute("UPDATE connections2 SET data = ? WHERE id = ?",
                     (rows.seal("connections2", row_id, fp, data), row_id))
    conn.close()
    store.vault = store.vault  # drop the store's cached contacts: the file changed under it
    app.connections.reload()


def test_unreadable_password_blocks_send(app, dialogs, monkeypatch):
    sent = capture_sends(monkeypatch)
    key = "10.0.3.6:7000"
    app.add_connection("10.0.3.6", "7000", "", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    make_unreadable(app, key)
    assert app.store.connections()[0].password_unreadable
    app.message_input._text.insert("1.0", "keep me")
    app.message_input.submit()
    assert errors(dialogs) == [("showerror", "Error", f"Can't read the saved password for {key}: "
                                                      "right-click the user and set it again")]
    assert app.message_input.text == "keep me"
    assert sent == []
    assert app.badge.label.cget("text") == SOME_TEXT


def test_send_failed_unreadable_shows_password_copy(app, tk_root, dialogs):
    app.add_connection("10.0.3.7", "7000", "Dee", CORAL)
    failed = Message("2026-12-07 10:00:00", "10.0.3.7", 7000, "x", "out", "failure")
    app.events.queue.put(("send_failed", failed, UnreadablePasswordError("10.0.3.7:7000"), 0))
    assert pump(tk_root, lambda: errors(dialogs))
    assert errors(dialogs) == [("showerror", "Error", "Can't read the saved password for Dee: "
                                                      "right-click the user and set it again")]


def test_badge_and_flash_follow_passwords(app):
    badge = app.badge
    assert badge.label.cget("text") == ALL_TEXT
    header = list(app.log_heading.master.winfo_children())
    lock = next(w for w in header if w.winfo_class() == "TButton" and str(w.cget("text")) == "Lock")
    assert header.index(badge) == header.index(lock) + 1
    key = "10.0.3.8:7000"
    app.add_connection("10.0.3.8", "7000", "", CORAL)
    assert badge.label.cget("text") == SOME_TEXT
    before = app._flash_on
    app._toggle_flash()
    assert app._flash_on is not before
    assert app.connection_list._flash is app._flash_on and badge._flash is app._flash_on
    set_password_via_dialog(app, key, SHARED_PW)
    assert badge.label.cget("text") == ALL_TEXT
    assert sum("_toggle_flash" in s for s in pending_after_scripts(app.root)) == 1


def test_close_cancels_flash_timer(app):
    assert any("_toggle_flash" in s for s in pending_after_scripts(app.root))
    app.close()
    assert not any("_toggle_flash" in s for s in pending_after_scripts(app.root))
    app.close()  # still safe twice


def test_old_seen_ids_pruned_at_load(tk_root, store, dialogs):
    store.add_seen("ancient", "2000-01-01 00:00:00")
    store.add_seen("recent", messaging.now())
    app = ChatApp(tk_root, store, StubSounds())
    try:
        assert not store.is_seen("ancient") and store.is_seen("recent")
    finally:
        _close(app, tk_root)


def seen_at(app, msg_id):
    rows = RowCipher(app.store.vault)
    fp = rows.fingerprint("seen", msg_id)
    conn = sqlite3.connect(app.store.db_path)
    try:
        [(blob,)] = conn.execute("SELECT data FROM seen2 WHERE fp = ?", (fp,)).fetchall()
    finally:
        conn.close()
    return rows.open("seen2", 0, fp, blob)["at"]


def local(seconds):
    return time.strftime(app_module.TIME_FORMAT, time.localtime(seconds))


def test_seen_id_kept_until_a_future_sender_ts_is_old(app, tk_root):
    """A peer whose clock runs ahead: the id is remembered until its own ts is
    30 days old, so pruning by the receive time can't let a replay back in."""
    app.add_connection("10.0.3.20", "7000", "Gus", CORAL)
    set_password_via_dialog(app, "10.0.3.20:7000", SHARED_PW)
    ahead = int(time.time()) + 90 * 86400
    app.events.received("10.0.3.20", 51000, seal("from the future", SHARED_PW, ts=ahead, msg_id="f" * 32))
    assert pump(tk_root, lambda: "Gus: from the future" in log_text(app))
    assert seen_at(app, "f" * 32) >= local(ahead)
    app.store.prune_seen(local(time.time() + 31 * 86400))
    assert app.store.is_seen("f" * 32)


def test_seen_id_from_retry_uses_the_future_sender_ts(app, tk_root):
    app.add_connection("10.0.3.22", "7000", "Ivy", CORAL)
    set_password_via_dialog(app, "10.0.3.22:7000", OTHER_PW)  # the wrong one at first
    ahead = int(time.time()) + 90 * 86400
    app.events.received("10.0.3.22", 51000, seal("opened later", SHARED_PW, ts=ahead, msg_id="d" * 32))
    assert pump(tk_root, lambda: app.store.undecrypted_messages(["10.0.3.22"]))
    set_password_via_dialog(app, "10.0.3.22:7000", SHARED_PW)
    assert "Ivy: opened later" in log_text(app)
    assert seen_at(app, "d" * 32) >= local(ahead)


def test_seen_id_with_an_absurd_sender_ts_is_still_remembered(app, tk_root):
    app.add_connection("10.0.3.21", "7000", "Hal", CORAL)
    set_password_via_dialog(app, "10.0.3.21:7000", SHARED_PW)
    app.events.received("10.0.3.21", 51000, seal("far far ahead", SHARED_PW, ts=10**18, msg_id="e" * 32))
    assert pump(tk_root, lambda: "Hal: far far ahead" in log_text(app))
    app.store.prune_seen("9000-01-01 00:00:00")
    assert app.store.is_seen("e" * 32)


# Server and Add Connection in the Settings menu (v2.2.0)
def test_server_starts_at_unlock(app):
    port = app.server_control.port
    assert app.server_control.is_running and port
    assert app.server_status.cget("text") == f"Server on :{port}"
    assert f"Server listening on port {port}..." in log_text(app)


def test_busy_saved_port_at_startup(tk_root, store, dialogs):
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        store.set_setting("server_port", str(port))
        app = ChatApp(tk_root, store, StubSounds())
        try:
            assert not app.server_control.is_running
            assert errors(dialogs) == []  # no pop-up at startup
            assert f"Could not start server on port {port}: " in log_text(app)
            assert app.server_status.cget("text") == "Server off"
            assert store.get_setting("server_port") == str(port)  # kept for next time
        finally:
            _close(app, tk_root)


def test_settings_menu_items(app):
    menu = app.settings_menu
    assert menu_labels(menu)[:4] == ["Add Connection…", "Server…", None, "Lock Settings…"]
    menu.invoke("Server…")
    server = app.dialogs.get("server")
    server.withdraw()
    assert isinstance(server, ServerDialog)
    menu.invoke("Add Connection…")
    add = app.dialogs.get("add_connection")
    add.withdraw()
    assert isinstance(add, AddConnectionDialog)
    menu.invoke("Server…")
    menu.invoke("Add Connection…")
    assert app.dialogs.get("server") is server and server.winfo_exists()  # one of each
    assert app.dialogs.get("add_connection") is add and add.winfo_exists()
    assert app.open_server_dialog() is server and app.open_add_connection() is add


def test_status_label_click_opens_server_dialog(app, tk_root):
    show(tk_root)
    app.server_status.event_generate("<Button-1>", x=2, y=2)
    tk_root.update()
    dialog = app.dialogs.get("server")
    dialog.withdraw()
    assert isinstance(dialog, ServerDialog) and dialog.winfo_exists()


def test_add_connection_dialog_adds_and_selects(app, dialogs):
    dialog = app.open_add_connection()
    dialog.withdraw()
    first_color = dialog.color.get()
    assert first_color == app.connections.next_free_color()
    dialog.address_entry.insert(0, "10.0.0.30")
    dialog.port_entry.insert(0, "70x")
    dialog.add_button.invoke()
    assert dialog.winfo_exists()  # stays open with the fields kept
    assert errors(dialogs) == [("showerror", "Error", PORT_ERROR)]
    assert dialog.address_entry.get() == "10.0.0.30"
    dialog.port_entry.delete(0, "end")
    dialog.port_entry.insert(0, "7000")
    dialog.add_button.invoke()
    assert not dialog.winfo_exists()
    assert [c.key for c in app.store.connections()] == ["10.0.0.30:7000"]
    assert app.target == "10.0.0.30:7000"
    assert ("showinfo", "Success", "Connection 10.0.0.30:7000 added successfully.") in dialogs
    again = app.open_add_connection()  # a fresh dialog suggests the next free color
    again.withdraw()
    assert again is not dialog
    assert again.color.get() == app.connections.next_free_color() != first_color


def test_no_bottom_row(app):
    assert app.main_frame.grid_slaves(row=2) == []
    assert [w for w in app.main_frame.winfo_children() if w.winfo_class() == "TLabelframe"] == []
    assert not hasattr(app, "server_panel") and not hasattr(app, "connection_form")


def test_theme_switch_recolors_status_label(app):
    add = app.open_add_connection()
    add.withdraw()
    try:
        app.set_theme("flatly")
        fg = str(app.server_status.cget("foreground"))
        assert fg == readable_on(UI_COLORS["server_running"], frame_bg())
        assert contrast_ratio(fg, frame_bg()) >= 4.5
        assert str(add.color_picker.cget("bg")) == current_palette().bg  # an open dialog follows
    finally:
        app.set_theme("darkly")
    assert str(app.server_status.cget("foreground")) == readable_on(UI_COLORS["server_running"], frame_bg())


def resize(root, size=None):
    """Show the window (off-screen) at `size` ("WxH"), or at its minimum size."""
    if size is None:
        size = "{}x{}".format(*root.tk.splitlist(root.tk.call("wm", "minsize", root)))
    show(root)
    root.geometry(size)
    root.update()
    assert f"{root.winfo_width()}x{root.winfo_height()}" == size


def assert_header_fits(app, root):
    """Delete Logs, Freeze, Lock, the badge and the server status are whole and
    inside the header; only the "Logs for: ..." heading may be cut."""
    root.update_idletasks()
    header = app.log_heading.master
    buttons = {str(w.cget("text")): w for w in header.winfo_children()
               if w.winfo_class() in ("TButton", "TCheckbutton")}
    widgets = [buttons["Delete Logs"], buttons["Freeze"], buttons["Lock"], app.badge, app.server_status]
    assert header.winfo_x() + header.winfo_width() <= header.master.winfo_width()
    for widget in widgets:
        assert widget.winfo_ismapped()
        assert widget.winfo_width() >= widget.winfo_reqwidth()  # not squeezed
        assert widget.winfo_x() + widget.winfo_width() <= header.winfo_width()
    assert app.log_heading.winfo_x() + app.log_heading.winfo_width() <= widgets[0].winfo_x()


def test_header_fits_at_minimum_size(app, tk_root):
    resize(tk_root)
    assert_header_fits(app, tk_root)
    app.badge.set_state(False)  # the longer "Some chats NOT encrypted"
    assert_header_fits(app, tk_root)
    assert app.log_heading.winfo_width() >= app.log_heading.winfo_reqwidth()  # "All Messages" not cut


def test_long_nickname_cuts_heading_not_controls(app, tk_root):
    key = "10.0.0.22:7000"
    app.add_connection("10.0.0.22", "7000", "N" * 30, CORAL)
    app.select_log_filter(key)
    assert heading(app) == "Logs for: " + "N" * 30
    resize(tk_root, "1000x800")
    assert_header_fits(app, tk_root)
    resize(tk_root)
    assert_header_fits(app, tk_root)


# Divider between the Connections list and the chat (v2.3.0)
def fresh_app(root, store):
    """A new ChatApp on `store`, after removing what a previous one left in the shared root."""
    for child in root.winfo_children():
        child.destroy()
    return ChatApp(root, store, StubSounds())


def pane_width_near(app, px):
    return abs(app.list_pane_width() - px) <= 2


def test_divider_moves_and_is_saved(tk_root, store, dialogs):
    app = fresh_app(tk_root, store)
    try:
        assert isinstance(app.panes, tk.PanedWindow)
        resize(tk_root, "1000x800")
        assert pane_width_near(app, DEFAULT_LIST_PANE_WIDTH)
        app.set_list_pane_width(320)
        tk_root.update()
        assert pane_width_near(app, 320)
        assert store.get_setting("list_pane_width") == "320"
    finally:
        _close(app, tk_root)
    again = fresh_app(tk_root, store)
    try:
        resize(tk_root, "1000x800")
        assert pane_width_near(again, 320)
    finally:
        _close(again, tk_root)


def test_divider_set_before_the_window_is_shown(app, tk_root, store):
    # The panes have no size yet when this test runs alone; after other tests the
    # shared root may already have laid them out while withdrawn.
    app.set_list_pane_width(320)
    assert store.get_setting("list_pane_width") == "320"
    resize(tk_root, "1000x800")
    assert pane_width_near(app, 320)


def test_divider_clamped_to_minimums(app, tk_root, store):
    resize(tk_root, "1000x800")
    app.set_list_pane_width(10)
    tk_root.update()
    assert app.list_pane_width() == MIN_LIST_PANE_WIDTH
    assert store.get_setting("list_pane_width") == str(MIN_LIST_PANE_WIDTH)
    app.set_list_pane_width(5000)
    tk_root.update()
    assert app.list_pane_width() > DEFAULT_LIST_PANE_WIDTH  # as far right as the header allows
    assert store.get_setting("list_pane_width") == str(app.list_pane_width())
    assert_header_fits(app, tk_root)
    prefix = int(tk_root.tk.call("font", "measure", app_module.HEADING_FONT, "Logs for:"))
    assert app.log_heading.winfo_ismapped() and app.log_heading.winfo_width() >= prefix
    app.badge.set_state(False)  # the longer badge text pushes the divider left
    tk_root.update()
    assert_header_fits(app, tk_root)
    app.server_control.stop()  # "Server off", then a 5-digit port: the label changes width
    tk_root.update()
    assert app.server_control.start(0) is None
    tk_root.update()
    assert_header_fits(app, tk_root)


def test_list_and_log_line_up(app, tk_root):
    resize(tk_root)
    body = app.log_view.master
    assert app.connection_list.winfo_y() == body.winfo_y() > app.log_heading.master.winfo_y()
    lst = app.connection_list
    assert lst.winfo_x() == 10  # same margins as before the divider
    assert app.log_heading.master.winfo_x() - (lst.winfo_x() + lst.winfo_width()) == 10


def test_shrinking_window_keeps_right_minimum(tk_root, store, dialogs):
    store.set_setting("list_pane_width", "500")
    app = fresh_app(tk_root, store)
    try:
        resize(tk_root, "1400x800")
        assert pane_width_near(app, 500)
        resize(tk_root)  # the minimum size: the left pane gives way
        assert_header_fits(app, tk_root)
        assert app.list_pane_width() >= MIN_LIST_PANE_WIDTH
        app.badge.set_state(False)
        tk_root.update()
        assert_header_fits(app, tk_root)
        resize(tk_root, "1400x800")  # wide again: back to the chosen width
        assert pane_width_near(app, 500)
        assert store.get_setting("list_pane_width") == "500"  # only the user's moves are saved
    finally:
        _close(app, tk_root)


@pytest.mark.parametrize("raw", ["abc", "-5", "99999", "5000"])
def test_bad_saved_width_reads_default(tk_root, store, dialogs, raw):
    store.set_setting("list_pane_width", raw)
    app = fresh_app(tk_root, store)
    try:
        resize(tk_root, "1000x800")
        if raw != "5000":  # unreadable or out of range: the default
            assert pane_width_near(app, DEFAULT_LIST_PANE_WIDTH)
        assert app.list_pane_width() >= MIN_LIST_PANE_WIDTH
        assert_header_fits(app, tk_root)  # "5000" is clamped so the header fits
        resize(tk_root)
        assert_header_fits(app, tk_root)
    finally:
        _close(app, tk_root)


def test_lock_keeps_divider(app, tk_root):
    resize(tk_root, "1000x800")
    app.set_list_pane_width(300)
    tk_root.update()
    app.lock.lock()
    tk_root.update()
    assert not app.main_frame.winfo_ismapped() and not app.panes.winfo_ismapped()
    assert app.lock._frame.winfo_ismapped()
    assert app.lock.try_unlock(TEST_PW)
    tk_root.update()
    assert app.panes.winfo_ismapped()
    assert pane_width_near(app, 300)
    assert_header_fits(app, tk_root)


def test_divider_follows_theme(app, tk_root):
    resize(tk_root, "1000x800")
    dark = frame_bg()
    try:
        app.set_theme("flatly")
        assert frame_bg() != dark
        assert str(app.panes.cget("bg")).lower() == frame_bg().lower()
    finally:
        app.set_theme("darkly")
    assert str(app.panes.cget("bg")).lower() == frame_bg().lower() == dark.lower()


def drag_divider(app, root, width):
    """Press on the middle of the divider, drag it until the left pane would be
    `width` wide and release, as the mouse would."""
    panes = app.panes
    middle = int(panes.cget("sashwidth")) // 2
    grab = panes.sash_coord(0)[0] + middle
    assert panes.identify(grab, 50)[1] == "sash"
    panes.event_generate("<ButtonPress-1>", x=grab, y=50)
    panes.event_generate("<B1-Motion>", x=width + middle, y=50)
    panes.event_generate("<ButtonRelease-1>", x=width + middle, y=50)
    root.update()


def test_dragging_divider_saves_on_release(app, tk_root, store):
    resize(tk_root, "1000x800")
    drag_divider(app, tk_root, 280)
    assert pane_width_near(app, 280)
    assert store.get_setting("list_pane_width") == str(app.list_pane_width())
    drag_divider(app, tk_root, 2)  # far left: stops at the minimum
    assert app.list_pane_width() == MIN_LIST_PANE_WIDTH
    assert store.get_setting("list_pane_width") == str(MIN_LIST_PANE_WIDTH)
    drag_divider(app, tk_root, 990)  # far right: stops where the header still fits
    assert_header_fits(app, tk_root)
    assert app.list_pane_width() > DEFAULT_LIST_PANE_WIDTH
    assert store.get_setting("list_pane_width") == str(app.list_pane_width())


def test_click_on_squeezed_divider_keeps_saved_width(tk_root, store, dialogs):
    store.set_setting("list_pane_width", "500")
    app = fresh_app(tk_root, store)
    try:
        resize(tk_root)  # the narrow window has pushed the divider left of 500
        squeezed = app.list_pane_width()
        assert squeezed < 500
        panes = app.panes
        grab = squeezed + int(panes.cget("sashwidth")) // 2
        panes.event_generate("<ButtonPress-1>", x=grab, y=50)
        tk_root.update()  # a real click has an event-loop turn between press and release
        panes.event_generate("<ButtonRelease-1>", x=grab, y=50)
        tk_root.update()
        assert app.list_pane_width() == squeezed
        assert store.get_setting("list_pane_width") == "500"
        resize(tk_root, "1400x800")
        assert pane_width_near(app, 500)
    finally:
        _close(app, tk_root)


def test_unsaved_width_fits_the_list_font(tk_root, store, dialogs):
    store.set_setting("list_font_size", "20")
    app = fresh_app(tk_root, store)
    try:
        resize(tk_root, "1400x800")
        needed = app.connection_list.winfo_reqwidth() + 10 + app_module.PANE_GAP
        assert needed > DEFAULT_LIST_PANE_WIDTH
        assert pane_width_near(app, needed)
        assert app.connection_list.winfo_width() >= app.connection_list.winfo_reqwidth()
        assert store.get_setting("list_pane_width") is None  # nothing saved until the user moves it
    finally:
        _close(app, tk_root)
    store.set_setting("list_pane_width", "300")  # a saved width still wins
    again = fresh_app(tk_root, store)
    try:
        resize(tk_root, "1400x800")
        assert pane_width_near(again, 300)
    finally:
        _close(again, tk_root)


# Hostname and IPv6 contacts (v2.4.0)
CARL = "carl.test"


def add_carl(app, hosts, port=7000, password=SHARED_PW):
    """Contact "Carl" by hostname; the fake DNS points the name at loopback."""
    hosts.answers[CARL] = {"127.0.0.1"}
    key = format_key(CARL, port)
    app.add_connection(CARL, str(port), "Carl", CORAL)
    if password:
        set_password_via_dialog(app, key, password)
    return key


def point_at(app, needle):
    """Widget coordinates just inside the first `needle` in the (shown) log."""
    index = app.log_view.text.search(needle, "1.0")
    assert index
    x, y, _w, h = app.log_view.text.bbox(f"{index}+1c")
    return x + 1, y + h // 2


def test_add_hostname_and_ipv6_contacts(app, dialogs):
    for address, port in (("Carl.Example.NET.", "7000"), ("2001:DB8::5", "6443")):
        dialog = app.open_add_connection()
        dialog.withdraw()
        dialog.address_entry.insert(0, address)
        dialog.port_entry.insert(0, port)
        dialog.add_button.invoke()
        assert not dialog.winfo_exists()
    keys = ["carl.example.net:7000", "[2001:db8::5]:6443"]
    assert [c.key for c in app.store.connections()] == keys
    tree = app.connection_list.tree
    assert [tree.item(k, "text") for k in keys] == keys  # no nickname: listed by key
    assert app.target == "[2001:db8::5]:6443"
    assert ("showinfo", "Success", "Connection [2001:db8::5]:6443 added successfully.") in dialogs
    dialog = app.open_add_connection()
    dialog.withdraw()
    dialog.address_entry.insert(0, "bad_host_")
    dialog.port_entry.insert(0, "7000")
    dialog.add_button.invoke()
    assert dialog.winfo_exists()  # stays open with the fields kept
    assert errors(dialogs) == [("showerror", "Error", ADDRESS_ERROR)]
    assert dialog.address_entry.get() == "bad_host_"
    # The IPv6 contact works like any other.
    app.select_log_filter(keys[1])
    assert heading(app) == "Logs for: [2001:db8::5]:6443"
    app.delete_connection(keys[1])
    assert [c.key for c in app.store.connections()] == keys[:1]


def test_port_must_be_in_range(app, dialogs):
    for port in ("0", "65536", "70x"):
        assert app.add_connection("10.0.4.9", port, "", CORAL) is False
    assert errors(dialogs) == [("showerror", "Error", PORT_ERROR)] * 3
    assert app.store.connections() == []


def test_hostname_contact_message_filed_under_contact(app, tk_root, hosts, dialogs):
    start_server_on_free_port(app)
    key = add_carl(app, hosts)
    app.add_connection("10.0.4.1", "7000", "Dee", SKY)
    app.store.save_message(Message("2026-12-08 00:00:01", "10.0.4.1", 7000, "from dee", "in"))
    send_message("127.0.0.1", app.server_control.port, seal("hi from carl", SHARED_PW))
    assert pump(tk_root, lambda: "Carl: hi from carl" in log_text(app), timeout=5)
    [msg] = app.store.messages(peer=CARL)
    assert (msg.ip, msg.port, msg.peer, msg.status) == ("127.0.0.1", 7000, CARL, "success")
    assert hosts.threads and not hosts.ran_on_tk_thread()
    show(tk_root)
    x, y = point_at(app, "Carl: hi")
    app.log_view.text.event_generate("<Motion>", x=x, y=y)
    assert app.log_view.tooltip.text == f"{msg.timestamp}  ·  127.0.0.1"  # where it came from
    app.log_view.tooltip.hide()
    app.select_log_filter(key)
    assert heading(app) == "Logs for: Carl"
    assert "Carl: hi from carl" in log_text(app) and "from dee" not in log_text(app)
    app.delete_logs()
    assert app.store.messages(peer=CARL) == []
    assert [m.text for m in app.store.messages()] == ["from dee"]
    assert ("showinfo", "Logs Deleted", "All logs for Carl (carl.test) have been deleted.") in dialogs


@needs_ipv6
def test_ipv6_contact_end_to_end(app, tk_root):
    start_server_on_free_port(app)
    assert app.server.ipv6
    port = app.server_control.port
    app.add_connection("::1", str(port), "", CORAL)
    assert app.target == format_key("::1", port)
    assert app.send("hello over v6") is True
    assert pump(tk_root, lambda: len(app.store.messages(peer="::1")) == 2, timeout=5)
    rows = sorted((m.direction, m.ip, m.peer, m.text) for m in app.store.messages(peer="::1"))
    assert rows == [("in", "::1", "::1", "hello over v6"), ("out", "::1", "::1", "hello over v6")]


def test_ipv6_contact_without_the_network(app, tk_root, monkeypatch):
    """The IPv6 wiring where the end-to-end test above can't run (no IPv6 loopback)."""
    sent = []
    monkeypatch.setattr(messaging, "send_message", lambda *a: sent.append(a) or "2001:db8::5")
    app.add_connection("2001:db8::5", "6443", "Vee", CORAL)
    set_password_via_dialog(app, "[2001:db8::5]:6443", SHARED_PW)
    assert app.send("to vee") is True
    app.events.received("2001:db8::5", 51000, seal("from vee", SHARED_PW))
    assert pump(tk_root, lambda: "Vee: from vee" in log_text(app) and "→ Vee: to vee" in log_text(app))
    assert sent[0][:2] == ("2001:db8::5", 6443) and sent[0][2].startswith(b"PCE2")
    rows = sorted((m.direction, m.port, m.text) for m in app.store.messages(peer="2001:db8::5"))
    assert rows == [("in", 6443, "from vee"), ("out", 6443, "to vee")]


def test_retry_uses_resolved_ips(app, tk_root, hosts):
    """Messages that arrived before the contact was added open once its password is set.
    The name is looked up off the Tk thread first; the retry runs when the answer arrives."""
    app.events.received("127.0.0.1", 51000, seal("sent before you added me", SHARED_PW))
    assert pump(tk_root, lambda: app.store.undecrypted_messages(["127.0.0.1"]))
    key = add_carl(app, hosts, password=None)
    hosts.gate = threading.Event()  # hold the lookup until released
    start = time.monotonic()
    set_password_via_dialog(app, key, SHARED_PW)
    assert time.monotonic() - start < 1  # the Tk thread did not wait for DNS
    assert app.store.undecrypted_messages(["127.0.0.1"])  # not yet: the name is being looked up
    hosts.gate.set()
    assert pump(tk_root, lambda: "Carl: sent before you added me" in log_text(app))
    [msg] = app.store.messages()
    assert (msg.status, msg.peer, msg.port, msg.ip) == ("success", CARL, 7000, "127.0.0.1")
    assert len(hosts.threads) == 1 and not hosts.ran_on_tk_thread()
    # The answer is fresh now: a later retry runs at once, with no lookup. This row is
    # filed under the hostname already (the sender IP matched Carl through the cache).
    app.events.received("127.0.0.1", 51001, seal("second", OTHER_PW))
    assert pump(tk_root, lambda: app.store.undecrypted_messages([CARL]))
    set_password_via_dialog(app, key, OTHER_PW)
    assert "Carl: second" in log_text(app)
    assert len(hosts.threads) == 1


def test_retry_runs_after_a_failed_lookup(app, tk_root, hosts):
    """A name that doesn't resolve: the retry still runs with what is known (here a
    row already filed under the hostname)."""
    key = add_carl(app, hosts, password=None)
    del hosts.answers[CARL]
    app.store.save_message(Message("2026-12-08 00:00:01", "127.0.0.1", 51000, "", "in", "undecrypted",
                                   payload=seal("filed under carl", SHARED_PW), peer=CARL))
    set_password_via_dialog(app, key, SHARED_PW)
    assert pump(tk_root, lambda: "Carl: filed under carl" in log_text(app))
    assert hosts.threads and not hosts.ran_on_tk_thread()


def test_click_selects_hostname_contact(app, tk_root, hosts):
    key = add_carl(app, hosts, password=None)
    app.add_connection("10.0.4.2", "7000", "Dee", SKY)
    assert app.target == "10.0.4.2:7000"
    app.store.save_message(Message("2026-12-08 00:00:01", "127.0.0.1", 7000, "hi", "in", peer=CARL))
    app.refresh()
    show(tk_root)
    x, y = point_at(app, "Carl: hi")
    app.log_view.text.event_generate("<Button-1>", x=x, y=y)
    assert app.target == key
    assert app.message_input.recipient_label.cget("text") == "To: Carl"


def test_send_to_hostname_uses_target_peer(app, tk_root, hosts, monkeypatch):
    sent = []

    def fake_send(host, port, data):
        sent.append((host, port, data))
        return "203.0.113.7"  # the IP the connect used

    monkeypatch.setattr(messaging, "send_message", fake_send)
    key = add_carl(app, hosts, password=None)
    assert app.target == key
    assert app.send("hello carl") is True
    assert pump(tk_root, lambda: app.store.messages())
    assert [(host, port) for host, port, _ in sent] == [(CARL, 7000)]
    [msg] = app.store.messages(peer=CARL)
    assert (msg.ip, msg.peer, msg.port, msg.direction, msg.status) == (CARL, CARL, 7000, "out", "success")
    assert "→ Carl: hello carl" in log_text(app)
    assert app.resolver.cached(CARL) == {"203.0.113.7"}  # learned from the send, no lookup
    assert hosts.threads == []


# Rows saved by 2.3.1 and older, whose Add Connection didn't check the address or port
def add_legacy(app, ip, port, password=None, nickname=None):
    """Save a connection as an old version would have, unchecked."""
    app.store.save_connection(ip, port, CORAL, nickname)
    if password:
        app.store.set_password(ip, port, password)
    app.connections.reload()
    return f"{ip}:{port}"


@pytest.mark.parametrize("address", ["MyPC", "DESKTOP-AB12", "carl.example.net."])
def test_send_to_legacy_password_contact_is_sealed(app, tk_root, monkeypatch, address):
    sent = capture_sends(monkeypatch)
    key = add_legacy(app, address, 6443, SHARED_PW)
    app.select_log_filter(key)
    assert app.target == key
    assert app.send("never in the clear") is True
    assert pump(tk_root, lambda: sent and app.store.messages())
    [(host, port, data)] = sent
    assert data.startswith(b"PCE2") and b"never in the clear" not in data, data
    assert (host, port) == (address, 6443)
    [msg] = app.store.messages(peer=address)
    assert (msg.direction, msg.status) == ("out", "success")
    assert f"→ {address}: never in the clear" in log_text(app)


def test_send_to_a_key_missing_from_the_keyring_fails_visibly(app, tk_root, dialogs, monkeypatch):
    sent = capture_sends(monkeypatch)
    app.add_connection("10.0.4.20", "7000", "Gus", CORAL)
    set_password_via_dialog(app, "10.0.4.20:7000", SHARED_PW)
    app.keyring.update([])  # out of step with the saved connections, however that happened
    assert app.send("not in the clear") is True
    assert pump(tk_root, lambda: errors(dialogs))
    [(_kind, title, text)] = errors(dialogs)
    assert title == "Error" and text.startswith("Failed to send message:") and "10.0.4.20:7000" in text
    assert sent == []
    [msg] = app.store.messages()
    assert (msg.text, msg.status) == ("not in the clear", "failure")
    app.set_target("10.9.9.9:7000")  # not a connection at all
    app.message_input._text.insert("1.0", "keep me")
    app.message_input.submit()
    assert errors(dialogs)[-1] == ("showerror", "Error",
                                   "Select who to send to in the Connections list first.")
    assert app.message_input.text == "keep me" and sent == []


def test_legacy_rows_stay_usable(app, tk_root, hosts, dialogs, monkeypatch):
    sent = capture_sends(monkeypatch)
    keys = [add_legacy(app, "MyPC", 6443, SHARED_PW), add_legacy(app, "my host", 6443),
            add_legacy(app, "10.0.0.5", 70000)]
    assert keys == ["MyPC:6443", "my host:6443", "10.0.0.5:70000"]
    for key, address in zip(keys, ("MyPC", "my host", "10.0.0.5"), strict=True):
        app.store.save_message(Message("2026-12-08 00:00:01", address, 51000, f"old {address}", "in",
                                       peer=address))
        app.select_log_filter(key)  # raised in refresh() and stopped the poll before
        assert heading(app) == f"Logs for: {key}"
        assert f"{address}: old {address}" in log_text(app)
        app._poll()
        assert sum("_poll" in s for s in pending_after_scripts(app.root)) == 1
        app.set_connection_color(key, SKY)
        app.connections.rename(key, lambda prompt, current, a=address: f"Nick {a}")
        set_password_via_dialog(app, key, OTHER_PW)
        assert heading(app) == f"Logs for: Nick {address}"
    conns = app.store.connections()
    assert [(c.key, c.color, c.nickname, c.password) for c in conns] == [
        (k, SKY, f"Nick {a}", OTHER_PW) for k, a in zip(keys, ("MyPC", "my host", "10.0.0.5"), strict=True)]
    app.select_log_filter(keys[0])
    assert app.send("sealed for pc") is True
    assert pump(tk_root, lambda: sent)
    assert sent[0][:2] == ("MyPC", 6443) and sent[0][2].startswith(b"PCE2")
    app.delete_logs()
    assert app.store.messages(peer="MyPC") == []
    assert ("showinfo", "Logs Deleted", "All logs for Nick MyPC (MyPC) have been deleted.") in dialogs
    for key in keys:
        app.delete_connection(key)
    assert app.store.connections() == []
    assert "my host" not in hosts.names  # not a valid name: never looked up


def test_legacy_contacts_receive_sealed_frames(app, tk_root, hosts):
    start_server_on_free_port(app)
    hosts.answers["mypc"] = {"127.0.0.1"}  # looked up by its normalized name
    add_legacy(app, "MyPC", 6443, SHARED_PW, "Pc")
    add_legacy(app, "10.0.0.5", 70000, OTHER_PW, "Big")
    add_legacy(app, "my host", 6443, "Third-Password-1")
    send_message("127.0.0.1", app.server_control.port, seal("from my pc", SHARED_PW))
    assert pump(tk_root, lambda: "Pc: from my pc" in log_text(app), timeout=5)
    app.events.received("10.0.0.5", 51000, seal("big port", OTHER_PW))
    assert pump(tk_root, lambda: "Big: big port" in log_text(app))
    rows = sorted((m.peer, m.port, m.text, m.status) for m in app.store.messages())
    assert rows == [("10.0.0.5", 70000, "big port", "success"), ("MyPC", 6443, "from my pc", "success")]
    assert "my host" not in hosts.names and not hosts.ran_on_tk_thread()


def test_retries_run_after_the_batch_notices_and_failure_dialogs(app, monkeypatch):
    order = []
    monkeypatch.setattr(app, "_retry_undecrypted", lambda key: order.append(("retry", key)) or True)
    monkeypatch.setattr(app.log_view, "append_notice", lambda text: order.append(("notice", text)))
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text: order.append(("error", text)))
    failed = Message("2026-12-08 10:00:00", "10.0.3.7", 7000, "x", "out", "failure")
    app._apply_events([("resolved", "carl.test:7000"), ("server_error", "boom"),
                       ("send_failed", failed, OSError("no route"))])
    # A retry that redrew the log wiped the notices: they are shown again.
    assert order == [("notice", "boom"), ("error", "Failed to send message: no route"),
                     ("retry", "carl.test:7000"), ("notice", "boom")]


# Log search (v2.5.0)
ANN, BO = "10.0.5.1:7000", "10.0.5.2:7000"


def seed_search(app):
    app.add_connection("10.0.5.1", "7000", "Ann", CORAL)
    app.add_connection("10.0.5.2", "7000", "Bo", SKY)
    lines = [("10.0.5.1", "I like potato soup"), ("10.0.5.2", "no match here"),
             ("10.0.5.2", "POTATO salad"), ("10.0.5.1", "tomato")]
    for i, (ip, text) in enumerate(lines):
        app.store.save_message(Message(f"2026-01-01 00:00:0{i}", ip, 7000, text, "in"))
    app.refresh()


def log_lines(app):
    return [line for line in log_text(app).splitlines() if line]


def search_log(app, text):
    app.log_search.set(text)
    app.apply_log_search()  # what the typing pause runs


def test_log_search_filters_after_pause(app, tk_root):
    seed_search(app)
    assert len(log_lines(app)) == 4
    app.log_search.set("Potato")
    app.refresh()  # no pause yet: still the whole log
    assert len(log_lines(app)) == 4 and heading(app) == ALL_HEADING
    assert any("apply_log_search" in s for s in pending_after_scripts(tk_root))
    app.apply_log_search()
    assert log_lines(app) == ["Ann: I like potato soup", "Bo: POTATO salad"]
    assert heading(app) == f"{ALL_HEADING} · 2 matches"
    assert not any("apply_log_search" in s for s in pending_after_scripts(tk_root))
    assert app._search_cache is not None
    assert app.log_search_entry.bind("<Escape>")
    app.clear_log_search()  # what Escape does
    assert len(log_lines(app)) == 4 and heading(app) == ALL_HEADING
    assert app.log_search.get() == ""
    assert app._search_cache is None  # no decrypted matches kept once the box is empty


def test_log_search_follows_view(app):
    seed_search(app)
    search_log(app, "potato")
    app.select_log_filter(BO)
    assert log_lines(app) == ["Bo: POTATO salad"]
    assert heading(app) == "Logs for: Bo · 1 match"
    assert app.log_search.get() == "potato"  # switching the view keeps the search
    app.select_log_filter(None)
    assert heading(app) == f"{ALL_HEADING} · 2 matches"


def test_keep_marks_the_line_and_delete_logs_asks_about_kept(app, dialogs):
    app.add_connection("10.0.6.1", "7000", "Dan", CORAL)
    ids = [app.store.save_message(Message(f"2026-01-01 00:00:0{i}", "10.0.6.1", 7000, f"m{i}", "in"))
           for i in range(4)]
    app.select_log_filter(format_key("10.0.6.1", 7000))
    assert not any(line.startswith("★") for line in log_lines(app))
    for mid in ids[:3]:
        app.set_keep(next(m for m in app.store.messages() if m.id == mid), True)
    assert [line.startswith("★ ") for line in log_lines(app)] == [True, True, True, False]
    app.delete_logs()
    asked = [d[2] for d in dialogs if d[0] == "askyesno"]
    assert asked == [
        "Are you sure you want to delete all logs for Dan (10.0.6.1), including 3 kept messages?"]
    assert app.store.messages(peer="10.0.6.1") == []  # Delete Logs removes kept ones too


def test_delete_logs_asks_the_plain_question_without_kept(app, dialogs):
    app.add_connection("10.0.6.2", "7000", "Eve", SKY)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.6.2", 7000, "x", "in"))
    app.select_log_filter(format_key("10.0.6.2", 7000))
    app.delete_logs()
    assert [d[2] for d in dialogs if d[0] == "askyesno"] == [
        "Are you sure you want to delete all logs for Eve (10.0.6.2)?"]


def test_one_kept_message_is_singular(app, dialogs):
    key = format_key("10.0.6.3", 7000)
    app.add_connection("10.0.6.3", "7000", "Fay", SKY)
    mid = app.store.save_message(Message("2026-01-01 00:00:00", "10.0.6.3", 7000, "x", "in"))
    app.select_log_filter(key)
    app.set_keep(app.store.messages()[0], True)
    assert app.store.messages()[0].id == mid
    app.delete_logs()
    assert [d[2] for d in dialogs if d[0] == "askyesno"] == [
        "Are you sure you want to delete all logs for Fay (10.0.6.3), including 1 kept message?"]


# Delete messages (v2.8.0)
def seed_delete(app, count=3):
    app.add_connection("10.0.7.1", "7000", "Gus", CORAL)
    for i in range(count):
        app.store.save_message(Message(f"2026-01-01 00:00:0{i}", "10.0.7.1", 7000, f"m{i}", "in"))
    app.select_log_filter(format_key("10.0.7.1", 7000))
    return app.store.messages(peer="10.0.7.1")


def questions(dialogs):
    return [d[1:] for d in dialogs if d[0] == "askyesno"]


def test_delete_messages_asks_and_deletes_only_your_copy(app, dialogs):
    msgs = seed_delete(app)
    app.delete_messages(msgs[:2])
    assert questions(dialogs) == [("Delete messages", "Delete 2 messages? Only your copy is deleted.")]
    assert [m.text for m in app.store.messages()] == ["m2"]
    assert log_lines(app) == ["Gus: m2"]


def test_delete_one_message_question(app, dialogs):
    msgs = seed_delete(app)
    app.delete_messages(msgs[:1])
    assert questions(dialogs) == [("Delete messages", "Delete this message? Only your copy is deleted.")]


def test_delete_messages_skips_kept_and_says_so(app, dialogs):
    msgs = seed_delete(app)
    app.set_keep(msgs[0], True)
    app.delete_messages(msgs)
    assert questions(dialogs)[-1][1] == (
        "Delete 2 messages? Only your copy is deleted. 1 kept message is skipped.")
    assert [m.text for m in app.store.messages()] == ["m0"]


def test_delete_messages_counts_kept_in_the_question(app, dialogs):
    msgs = seed_delete(app)
    app.set_keep(msgs[0], True)
    app.set_keep(msgs[1], True)
    app.delete_messages(msgs)
    assert questions(dialogs)[-1][1] == (
        "Delete this message? Only your copy is deleted. 2 kept messages are skipped.")
    assert [m.text for m in app.store.messages()] == ["m0", "m1"]


def test_delete_messages_all_kept_asks_nothing(app, dialogs):
    msgs = seed_delete(app, 2)
    for m in msgs:
        app.set_keep(m, True)
    app.delete_messages(app.store.messages(peer="10.0.7.1"))
    assert questions(dialogs) == [] and len(app.store.messages()) == 2


def test_delete_messages_uses_the_stored_keep(app, dialogs):
    [stale] = seed_delete(app, 1)
    app.set_keep(stale, True)
    app.delete_messages([stale])  # the menu's copy says keep=False
    assert questions(dialogs) == [] and len(app.store.messages()) == 1


def test_delete_messages_answer_no_deletes_nothing(app, monkeypatch):
    msgs = seed_delete(app)
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *a, **k: False)
    app.delete_messages(msgs)
    assert len(app.store.messages()) == 3


def test_kept_message_found_by_log_search_still_shows_star(app):
    seed_search(app)
    app.set_keep(app.store.messages(peer="10.0.5.2")[1], True)  # "POTATO salad"
    search_log(app, "potato")
    assert log_lines(app) == ["Ann: I like potato soup", "★ Bo: POTATO salad"]
    app.set_keep(app.store.messages(peer="10.0.5.2")[1], False)  # the cached search must refresh
    assert log_lines(app) == ["Ann: I like potato soup", "Bo: POTATO salad"]


def test_log_search_does_not_redecrypt_every_poll(app, monkeypatch):
    seed_search(app)
    calls = []
    real = app.store.search_messages
    monkeypatch.setattr(app.store, "search_messages", lambda *a, **k: calls.append(a) or real(*a, **k))
    search_log(app, "potato")
    for _ in range(3):
        app._poll()
    assert len(calls) == 1
    app.store.save_message(Message("2026-01-01 00:01:00", "10.0.5.1", 7000, "more potato", "in"))
    app.store.save_message(Message("2026-01-01 00:01:01", "10.0.5.1", 7000, "carrot", "in"))
    app._poll()
    assert len(calls) == 2
    assert log_lines(app)[-1] == "Ann: more potato" and "carrot" not in log_text(app)
    assert heading(app) == f"{ALL_HEADING} · 3 matches"
    app._poll()
    assert len(calls) == 2
    app.lock.lock()
    assert app.lock.try_unlock(TEST_PW)  # what can be decrypted may have changed
    app._poll()
    assert len(calls) == 3


def test_matches_highlighted(app):
    seed_search(app)
    search_log(app, "POTATO")
    text = app.log_view.text
    ranges = text.tag_ranges("match")
    assert [text.get(a, b) for a, b in zip(ranges[::2], ranges[1::2], strict=True)] == ["potato", "POTATO"]


def test_highlight_readable_on_light_theme(app):
    seed_search(app)
    search_log(app, "potato")
    text = app.log_view.text
    try:
        for theme in ("darkly", "flatly"):
            app.set_theme(theme)
            assert text.tag_ranges("match")
            fg, bg = str(text.tag_cget("match", "foreground")), str(text.tag_cget("match", "background"))
            assert contrast_ratio(fg, bg) >= 4.5
            assert bg.lower() != current_palette().bg.lower()
    finally:
        app.set_theme("darkly")


def test_search_boxes_line_up(app, tk_root):
    resize(tk_root, "1000x800")
    lst = app.connection_list
    for list_size, log_size in ((8, 8), (12, 12), (20, 20), (8, 20), (20, 8)):
        app.set_list_font_size(list_size)
        app.set_log_font_size(log_size)
        for _ in range(3):
            tk_root.update()
        assert abs(lst.search_entry.winfo_rooty() - app.log_search_entry.winfo_rooty()) <= 1
        assert abs(lst.tree.winfo_rooty() - app.log_view.winfo_rooty()) <= 1  # list and log tops
        assert lst.winfo_y() == app.log_view.master.winfo_y()


def test_tab_order_with_log_search(app, tk_root):
    show(tk_root)
    header = {str(w.cget("text")): w for w in app.log_heading.master.winfo_children()
              if w.winfo_class() in ("TButton", "TCheckbutton")}
    lst = app.connection_list
    expected = [header["Freeze"], header["Lock"], lst.search_entry, lst.tree, app.log_search_entry,
                app.message_input._text]
    order, widget = [], header["Delete Logs"]
    for _ in expected:
        widget = widget.tk_focusNext()
        order.append(widget)
    assert order == expected


def test_reset_clears_log_search(app, tk_root):
    seed_search(app)
    search_log(app, "potato")
    app.log_search.set("potat")  # the search job is still pending
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert app.lock.reset()
    assert app.log_search.get() == ""
    assert app._log_search_job is None
    assert app._search_cache is None
    assert heading(app) == ALL_HEADING
    assert log_text(app).strip() == ""


def test_search_boxes_have_tooltips(app, tk_root, monkeypatch):
    show(tk_root)
    shown, hidden = [], []
    for tip in (app.list_search_tip, app.log_search_tip):
        monkeypatch.setattr(tip, "show", lambda text, x, y: shown.append(text))
        monkeypatch.setattr(tip, "hide", lambda: hidden.append(1))
    lst = app.connection_list
    widgets = (lst.search_icon, lst.search_entry, app.log_search_icon, app.log_search_entry)
    for widget in widgets:
        widget.event_generate("<Enter>")
    assert shown == ["Search connections"] * 2 + ["Search the log"] * 2
    # Leaving, clicking or typing hides it, so it never covers what you type. (Key events can't be
    # generated without keyboard focus, so the key binding is only checked to exist.)
    for widget in widgets:
        assert widget.bind("<Leave>") and widget.bind("<ButtonPress>")
    for icon in (lst.search_icon, app.log_search_icon):
        assert not icon.bind("<KeyPress>")  # a key binding would put the icon in the Tab order
    for entry in (lst.search_entry, app.log_search_entry):
        assert entry.bind("<KeyPress>")
        entry.event_generate("<ButtonPress>", button=1, x=5, y=5)
        entry.event_generate("<Leave>")
    assert len(hidden) == 4
    assert lst.search_entry.bind("<Escape>") and app.log_search_entry.bind("<Escape>")  # still bound


# Auto-delete
def days_ago(days):
    return (datetime.datetime.now() - datetime.timedelta(days=days)).strftime(app_module.TIME_FORMAT)


def hourly_jobs(root):
    return sum("_hourly" in s for s in pending_after_scripts(root))


def idle_auto_delete(app, tk_root):
    """Let the run started at unlock finish (it deletes nothing)."""
    assert pump(tk_root, lambda: not app.auto_delete.running)


def test_first_unlock_starts_auto_delete(tk_root, store, dialogs, hosts):
    store.vault = None  # as at startup
    app = ChatApp(tk_root, store, StubSounds(), resolver=Resolver(lookup=hosts))
    try:
        app.lock.start()
        assert hourly_jobs(tk_root) == 0 and not app.auto_delete.running
        assert app.lock.try_unlock(TEST_PW)
        assert hourly_jobs(tk_root) == 1 and app.auto_delete.running
        app.lock.lock()
        assert app.lock.try_unlock(TEST_PW)
        assert hourly_jobs(tk_root) == 1  # later unlocks find it running
    finally:
        _close(app, tk_root)
    assert hourly_jobs(tk_root) == 0  # close stops it


def test_reset_stops_auto_delete(app, tk_root):
    assert hourly_jobs(tk_root) == 1
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert app.lock.reset()
    assert hourly_jobs(tk_root) == 0 and not app.auto_delete.running


def test_auto_delete_menus_and_dialogs_need_unlock(app):
    app.add_connection("10.0.0.1", "5000", "Ann")
    assert "Auto-delete…" in menu_labels(app.settings_menu)
    app.lock.lock()
    assert app.open_auto_delete() is None
    assert app.open_contact_auto_delete("10.0.0.1:5000") is None
    assert app.dialogs.get("auto_delete") is None and app.dialogs.get("contact_auto_delete") is None


def test_contact_auto_delete_saves_and_runs(app, tk_root):
    app.add_connection("10.0.0.1", "5000", "Ann")
    app.store.save_message(Message(days_ago(10), "10.0.0.1", 5000, "old news", "in"))
    app.store.save_message(Message(days_ago(1), "10.0.0.1", 5000, "fresh", "in"))
    idle_auto_delete(app, tk_root)
    app.refresh()
    assert "old news" in log_text(app)
    dialog = app.open_contact_auto_delete("10.0.0.1:5000")
    dialog.withdraw()
    assert dialog.days_spinbox.get() == "0"
    assert app.open_contact_auto_delete("10.0.0.1:5000") is dialog  # one at a time
    dialog.days_spinbox.set("7")
    assert dialog.save()
    assert app.store.connections()[0].auto_delete_days == 7
    assert pump(tk_root, lambda: "Auto-delete removed 1 old message" in log_text(app))
    assert "old news" not in log_text(app) and "fresh" in log_text(app)


def test_auto_delete_settings_dialog(app, tk_root):
    app.add_connection("10.0.0.1", "5000", "Ann")
    app.add_connection("10.0.0.2", "5000")
    app.store.set_auto_delete("10.0.0.1", 5000, 7)
    app.store.save_message(Message(days_ago(40), "10.9.9.9", 1, "stranger", "in"))
    app.store.save_message(Message(days_ago(40), "10.9.9.9", 1, "stranger again", "in"))
    idle_auto_delete(app, tk_root)
    app.settings_menu.invoke("Auto-delete…")
    dialog = app.dialogs.get("auto_delete")
    dialog.withdraw()
    assert list(dialog.spinboxes) == ["10.0.0.1:5000", "10.0.0.2:5000"]
    assert [s.get() for s in dialog.spinboxes.values()] == ["7", "0"]
    assert dialog.unknown_spinbox.get() == "0"
    dialog.spinboxes["10.0.0.2:5000"].set("90")
    dialog.unknown_spinbox.set("30")
    assert dialog.save()
    assert [c.auto_delete_days for c in app.store.connections()] == [7, 90]
    assert app.store.unknown_auto_delete_days() == 30
    assert pump(tk_root, lambda: "Auto-delete removed 2 old messages" in log_text(app))
    assert "stranger" not in log_text(app)


def test_auto_delete_notice_only_when_something_went(app):
    app._on_auto_deleted(0)
    assert "Auto-delete" not in log_text(app)
    app.freeze.set(True)
    app._on_auto_deleted(12)
    assert "Auto-delete removed 12 old messages" in log_text(app)


# Erase everything (v2.6.0)
NEW_PW = "Brand-New-Pass-456"


@pytest.fixture
def default_port(monkeypatch):
    """A free port standing in for DEFAULT_PORT (a running PyChatter may hold the real one):
    after Erase the saved port is gone, so the server starts on the default."""
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr("chatter.theme.DEFAULT_PORT", port)
    return port


def test_erase_while_receiving(app, tk_root, default_port):
    key = format_key("10.0.7.1", 7000)
    app.add_connection("10.0.7.1", "7000", "Ann", CORAL)
    set_password_via_dialog(app, key, SHARED_PW)
    app.keyring.encode(key, "x")  # derives Ann's send key, as a send would
    assert len(app.keyring._cache._keys) == 1
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.7.1", 7000, "old talk", "in"))
    app.resolver.remember(CARL, {"127.0.0.1"})
    backup = app.store.db_path.with_name("chat_app-v1-unencrypted.db")
    backup.write_bytes(b"v1")
    app.refresh()
    app.events.received("10.0.7.2", 5555, b"arrived just now")  # queued, not drained yet
    app.connection_list.search.set("An")
    search_log(app, "talk")
    app.message_input._text.insert("1.0", "half-typed draft")
    assert app.target == key and app.keyring.addresses_for(key) == ["10.0.7.1"]
    assert app.erase_everything(TEST_PW) is None
    settle(tk_root, 0.3)  # the drain loop runs: nothing queued before the erase is saved
    assert app.store.messages() == [] and app.store.connections() == []
    assert len(app.connection_list.tree.get_children()) == 1  # only All Logs Combined
    assert app.connection_list.search.get() == "" and app.log_search.get() == ""
    assert app.message_input._text.get("1.0", "end").strip() == ""
    assert app.target is None
    assert app.keyring.addresses_for(key) == [] and app.resolver.cached(CARL) == frozenset()
    assert len(app.keyring._cache._keys) == 0  # no old password or key left in memory
    assert heading(app) == ALL_HEADING
    text = log_text(app)
    assert "Everything was erased." in text
    assert "old talk" not in text and "arrived just now" not in text
    assert app.server_control.is_running and app.server_control.port == default_port
    assert hourly_jobs(tk_root) == 1  # auto-delete runs again
    assert not backup.exists()
    assert Vault.unlock(TEST_PW, app.store.get_setting(DB_KEY_SETTING)) is not None


def test_erase_needs_the_lock_password(app):
    app.add_connection("10.0.7.1", "7000", "Ann", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.7.1", 7000, "still here", "in"))
    port, setting = app.server_control.port, app.store.get_setting(DB_KEY_SETTING)
    assert app.erase_everything("Wrong-Password-1") == "Incorrect password."
    assert app.erase_everything(TEST_PW, "weak", "weak") == crypto.validate_password("weak", "weak")
    assert [c.nickname for c in app.store.connections()] == ["Ann"]
    assert [m.text for m in app.store.messages()] == ["still here"]
    assert app.store.get_setting(DB_KEY_SETTING) == setting and app.store.get_setting("server_port") == "0"
    assert app.server_control.port == port and "Everything was erased." not in log_text(app)


def test_erase_can_change_the_lock_password(app, default_port):
    assert app.erase_everything(TEST_PW, NEW_PW, NEW_PW) is None
    setting = app.store.get_setting(DB_KEY_SETTING)
    assert Vault.unlock(NEW_PW, setting) is not None and Vault.unlock(TEST_PW, setting) is None
    app.lock.lock()
    assert app.lock.try_unlock(NEW_PW)


def test_erase_logs_what_it_could_not_delete(app, default_port, monkeypatch):
    monkeypatch.setattr(app_module, "delete_v1_backups", lambda db: ["Couldn't delete x.db: in use"])
    assert app.erase_everything(TEST_PW) is None
    text = log_text(app)
    assert text.index("Everything was erased.") < text.index("Couldn't delete x.db: in use")


@pytest.mark.parametrize("was_running", [True, False])
def test_failed_erase_is_a_no_op(app, tk_root, monkeypatch, was_running):
    app.add_connection("10.0.7.1", "7000", "Ann", CORAL)
    app.store.save_message(Message("2026-01-01 00:00:00", "10.0.7.1", 7000, "still here", "in"))
    app.refresh()
    if not was_running:
        app.server_control.stop()

    def disk_error(vault, wrapped):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.store, "erase_everything", disk_error)
    app.events.received("10.0.7.2", 5555, b"arrived just now")  # queued, not drained yet
    assert app.erase_everything(TEST_PW) == "Erase failed: disk I/O error"
    assert app.server_control.is_running is was_running
    settle(tk_root, 0.3)  # the drain loop runs: the queued message is still saved
    assert [c.nickname for c in app.store.connections()] == ["Ann"]
    assert [m.ip for m in app.store.messages()] == ["10.0.7.1", "10.0.7.2"]
    assert "Everything was erased." not in log_text(app)
    assert hourly_jobs(tk_root) == 1  # auto-delete runs again


def test_erase_does_nothing_while_locked(app):
    app.add_connection("10.0.7.1", "7000", "Ann", CORAL)
    assert "Erase everything…" in menu_labels(app.settings_menu)
    app.lock.lock()
    assert app.open_erase() is None
    app.settings_menu.invoke("Erase everything…")
    assert app.dialogs.get("erase") is None
    assert app.erase_everything(TEST_PW) == ""
    assert [c.nickname for c in app.store.connections()] == ["Ann"]
