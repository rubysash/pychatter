"""ChatApp with the lock screen wired in (Task 3)."""
import re
import threading
from tkinter import messagebox
from types import SimpleNamespace

import pytest
from conftest import TEST_PW as PW
from legacy_db import LegacyDb
from test_app import StubSounds, _close, log_text, pump, settle, show

from chatter import messaging
from chatter.app import ChatApp
from chatter.connection_list import ALL_LOGS
from chatter.encryption_badge import ALL_TEXT
from chatter.network import send_message
from chatter.storage import Message
from chatter.upgrade import UPGRADED
from chatter.vault import DB_KEY_SETTING
from chatter.widgets import NO_RECIPIENT


@pytest.fixture
def make_app(tk_root, store, dialogs):
    apps = []

    def make(password=PW):
        if not password:
            store.reset_encrypted_data()  # no vault yet: the create view comes first
        store.vault = None  # as at startup: the lock password opens the vault
        app = ChatApp(tk_root, store, StubSounds())
        apps.append(app)
        app.lock.start()  # as main() does
        return app

    yield make
    for app in apps:
        _close(app, tk_root)


@pytest.fixture
def unlocked(make_app):
    app = make_app()
    assert app.lock.try_unlock(PW)
    return app


def header_button(app, text):
    header = app.log_heading.master
    return next(w for w in header.winfo_children()
                if w.winfo_class() == "TButton" and str(w.cget("text")) == text)


def press(widget, sequence):
    """Run what `sequence` is bound to on `widget`, as Tk would for a key event.
    A generated key event goes to the focus window and is dropped while the app
    has no keyboard focus, which depends on what the user is doing, so the
    binding script is evaluated directly (%W is the widget, other fields 0)."""
    script = widget.bind(sequence)
    assert script, f"nothing bound to {sequence}"
    script = re.sub(r"%(\S)", lambda m: str(widget) if m.group(1) == "W" else "0", script)
    widget.tk.call("catch", script)


def open_settings(app):
    dialog = app.open_lock_settings()
    dialog.withdraw()  # keep it off screen; no update has run yet
    return dialog


def test_upgrade_without_password_shows_create_view_first(make_app, tk_root, store):
    app = make_app(password=None)
    show(tk_root)
    assert store.get_setting(DB_KEY_SETTING) is None
    assert app.lock.is_locked
    assert not app.main_frame.winfo_ismapped()
    assert app.main_frame.winfo_manager() == ""
    assert app.lock._create_view.winfo_ismapped()
    assert not app.lock._lock_view.winfo_ismapped()


def test_starts_locked_when_password_set(make_app, tk_root):
    app = make_app()
    show(tk_root)
    assert app.lock.is_locked
    assert not app.main_frame.winfo_ismapped()
    assert app.lock._lock_view.winfo_ismapped()
    assert app.lock.try_unlock(PW)
    tk_root.update()
    assert app.main_frame.winfo_ismapped()


def test_app_without_start_is_unlocked(tk_root, store, dialogs):
    app = ChatApp(tk_root, store, StubSounds())
    try:
        assert not app.lock.is_locked
        assert app.main_frame.winfo_manager() == "grid"
    finally:
        _close(app, tk_root)


@pytest.mark.parametrize("sequence", ["<Control-l>", "<Control-L>"])
def test_ctrl_l_locks(unlocked, tk_root, sequence):
    press(tk_root, sequence)
    assert unlocked.lock.is_locked


def test_ctrl_l_while_locked_is_noop(make_app, tk_root):
    app = make_app()
    calls = []
    app.lock._on_lock = lambda: calls.append(1)
    press(tk_root, "<Control-l>")
    assert app.lock.is_locked
    assert calls == []


@pytest.mark.focus
def test_ctrl_l_from_message_box_locks(unlocked, tk_root):
    show(tk_root)
    unlocked.message_input._text.focus_force()
    tk_root.update()
    unlocked.message_input._text.event_generate("<Control-l>")
    tk_root.update()
    assert unlocked.lock.is_locked


def test_lock_button_locks(unlocked):
    button = header_button(unlocked, "Lock")
    button.invoke()
    assert unlocked.lock.is_locked


def test_header_order_after_freeze(unlocked):
    children = unlocked.log_heading.master.winfo_children()
    texts = [str(w.cget("text")) for w in children if w.winfo_class() == "TButton"
             or w.winfo_class() == "TCheckbutton"]
    assert texts[-2:] == ["Freeze", "Lock"]
    # the encryption badge comes right after Lock, then the server status
    assert children[-2:] == [unlocked.badge, unlocked.server_status]


def test_enter_while_locked_does_not_send(make_app, tk_root, monkeypatch):
    sent = []
    monkeypatch.setattr(ChatApp, "send", lambda self, text: sent.append(text) or True)
    app = make_app()  # MessageInput captures the stubbed send
    app.message_input._text.insert("1.0", "draft")
    for sequence in ("<Return>", "<KP_Enter>"):
        press(tk_root, sequence)  # the root binding, i.e. the guard
    app._on_enter()  # the window-level handler itself, whatever has focus
    assert sent == []
    assert app.message_input.text == "draft"
    assert app.lock.try_unlock(PW)
    app._on_enter()
    assert sent == ["draft"]


def test_settings_menu_lock_settings_opens_one_dialog(unlocked):
    unlocked.settings_menu.invoke("Lock Settings…")
    dialog = unlocked.dialogs.get("lock")
    dialog.withdraw()
    assert dialog.winfo_exists()
    assert open_settings(unlocked) is dialog


def test_lock_closes_settings_dialog(unlocked):
    dialog = open_settings(unlocked)
    unlocked.lock.lock()
    assert dialog.winfo_exists() == 0
    assert unlocked.lock.try_unlock(PW)
    again = open_settings(unlocked)  # a fresh one opens after unlocking
    assert again is not dialog and again.winfo_exists()


def test_idle_lock_closes_settings_dialog(unlocked, tk_root):
    dialog = open_settings(unlocked)
    unlocked.lock.set_idle_minutes(0.002)
    assert pump(tk_root, lambda: unlocked.lock.is_locked)
    assert dialog.winfo_exists() == 0


def test_message_received_while_locked_visible_after_unlock(unlocked, tk_root):
    app = unlocked
    app.lock.lock()  # the server started at unlock and keeps running
    send_message("127.0.0.1", app.server_control.port, b"while you were away")
    assert pump(tk_root, lambda: app.store.messages())
    assert [m.text for m in app.store.messages()] == ["while you were away"]
    assert "received" in app.sounds.played
    assert app.lock.is_locked
    assert app.lock.try_unlock(PW)
    tk_root.update()
    assert "while you were away" in log_text(app)


def test_close_stops_lock_and_unbinds_ctrl_l(unlocked, tk_root):
    dialog = open_settings(unlocked)
    unlocked.close()
    assert tk_root.bind("<Control-l>") == ""
    assert tk_root.bind("<Control-L>") == ""
    assert not unlocked.lock._frame.winfo_exists()
    assert not tk_root.bind_all("<Motion>")
    assert not dialog.winfo_exists()
    unlocked.close()  # still safe twice


def lock_then_yes(app):
    """An askyesno whose dialog stays open until the idle lock has fired."""
    def ask(*args, **kwargs):
        app.lock.lock()
        return True
    return ask


def infos(dialogs):
    return [d for d in dialogs if d[0] == "showinfo"]


def test_delete_logs_confirmed_after_lock_deletes_nothing(unlocked, dialogs, monkeypatch):
    app = unlocked
    app.store.save_connection("10.0.2.1", 7000, "#FF7B72")
    app.store.save_message(Message("2026-12-07 10:00:00", "10.0.2.1", 7000, "keep me", "in"))
    app.connections.reload()
    app.select_log_filter("10.0.2.1:7000")
    monkeypatch.setattr(messagebox, "askyesno", lock_then_yes(app))
    app.delete_logs()
    assert [m.text for m in app.store.messages()] == ["keep me"]
    assert infos(dialogs) == []


def test_delete_messages_confirmed_after_lock_deletes_nothing(unlocked, dialogs, monkeypatch):
    app = unlocked
    app.store.save_message(Message("2026-12-07 10:00:00", "10.0.2.1", 7000, "keep me", "in"))
    messages = app.store.messages()
    monkeypatch.setattr(messagebox, "askyesno", lock_then_yes(app))
    app.delete_messages(messages)
    assert app.lock.try_unlock(PW)
    assert [m.text for m in app.store.messages()] == ["keep me"]
    assert infos(dialogs) == []


def test_delete_messages_while_locked_asks_nothing(unlocked, dialogs):
    app = unlocked
    app.store.save_message(Message("2026-12-07 10:00:00", "10.0.2.1", 7000, "keep me", "in"))
    messages = app.store.messages()
    app.lock.lock()
    app.delete_messages(messages)
    assert [d for d in dialogs if d[0] == "askyesno"] == []


def test_delete_connection_confirmed_after_lock_deletes_nothing(unlocked, dialogs, monkeypatch):
    app = unlocked
    app.store.save_connection("10.0.2.2", 7000, "#FF7B72")
    app.connections.reload()
    monkeypatch.setattr(messagebox, "askyesno", lock_then_yes(app))
    app.delete_connection("10.0.2.2:7000")
    assert [c.key for c in app.store.connections()] == ["10.0.2.2:7000"]
    assert infos(dialogs) == []


def test_rename_confirmed_after_lock_changes_nothing(unlocked):
    app = unlocked
    app.store.save_connection("10.0.2.4", 7000, "#FF7B72", "Old")

    def ask_then_lock(prompt, current):
        app.lock.lock()  # the idle lock fires while the dialog is open
        return "New"

    app.connections.rename("10.0.2.4:7000", ask_then_lock)
    assert app.store.connection_names() == {"10.0.2.4:7000": "Old"}


def test_no_success_dialog_while_locked(unlocked, dialogs):
    unlocked.lock.lock()
    unlocked.add_connection("10.0.2.3", "7000", "", "#FF7B72")
    assert "10.0.2.3:7000" in [c.key for c in unlocked.store.connections()]
    assert infos(dialogs) == []


def test_constructing_app_keeps_a_withdrawn_window_withdrawn(tk_root, store, dialogs):
    store.save_connection("10.0.2.4", 7000, "#FF7B72")
    store.save_message(Message("2026-12-07 10:00:00", "10.0.2.4", 7000, "secret", "in"))
    tk_root.withdraw()
    app = ChatApp(tk_root, store, StubSounds())  # draws the log (update_idletasks)
    try:
        assert tk_root.state() == "withdrawn"
        app.lock.start()
        tk_root.update_idletasks()
        assert tk_root.state() == "withdrawn"  # main() deiconifies only now
    finally:
        _close(app, tk_root)


def test_firewall_help_uses_listen_port_and_closes_on_lock(unlocked, tk_root):
    unlocked.server_control.stop()
    unlocked.prefs.server_port = 7123  # stopped: the saved port is the listen port
    dialog = unlocked.open_firewall_help()
    dialog.withdraw()
    assert dialog.port_entry.get() == "7123"
    assert unlocked.open_firewall_help() is dialog  # one at a time
    unlocked.lock.lock()
    assert not dialog.winfo_exists()


def seed(store):
    """A connection with a nickname and one message, written through the vault."""
    store.save_connection("10.0.4.1", 7000, "#FF7B72", "Alice")
    store.save_message(Message("2026-12-07 10:00:00", "10.0.4.1", 7000, "top secret", "in"))


def test_nothing_loaded_before_first_unlock(make_app, store):
    seed(store)
    app = make_app()  # the vault is closed until the lock password is entered
    assert app.connection_list.row_names() == [ALL_LOGS]
    assert log_text(app).strip() == ""
    app._poll()  # the poll loop does nothing while the vault is closed
    app.refresh()
    assert log_text(app).strip() == ""


def test_unlock_loads_data(make_app, store):
    seed(store)
    app = make_app()
    assert app.lock.try_unlock(PW)
    assert app.connection_list.row_names() == [ALL_LOGS, "Alice"]
    assert "Alice: top secret" in log_text(app)
    app.lock.lock()
    assert app.lock.try_unlock(PW)  # a later unlock does not load again
    assert app.connection_list.row_names() == [ALL_LOGS, "Alice"]


def test_unlocking_a_25_database_shows_the_notice(make_app, store):
    with LegacyDb(store.db_path, store.vault) as db:  # 2.5 tables, the same data key
        db.contact("10.0.4.5", 7000, "#FF7B72", "Old Friend")
        db.message("2026-12-07 10:00:00", "10.0.4.5", 7000, "from 2.5")
    app = make_app()
    assert app.lock.try_unlock(PW)
    text = log_text(app)
    assert "Old Friend: from 2.5" in text
    assert UPGRADED in text
    assert text.index("Old Friend: from 2.5") < text.index(UPGRADED)  # after the first redraw
    assert app.connection_list.row_names() == [ALL_LOGS, "Old Friend"]
    assert app.lock.take_notice() is None  # the app took it


def test_reset_clears_everything_decrypted(make_app, store, tk_root, monkeypatch):
    seed(store)
    store.set_password("10.0.4.1", 7000, "Alice-Password-1")  # sends derive a key the reset must drop
    gate, wire_sent = threading.Event(), []

    def held_send(ip, port, data):  # the first send is in flight until the gate opens
        wire_sent.append(data)
        gate.wait(5)

    monkeypatch.setattr(messaging, "send_message", held_send)
    app = make_app()
    assert app.lock.try_unlock(PW)
    app.select_log_filter("10.0.4.1:7000")
    assert "Alice: top secret" in log_text(app)
    assert "Alice" in app.connection_list.row_names()
    assert app.message_input.recipient_label.cget("text") == "To: Alice"
    box = app.message_input
    box._text.insert("1.0", "hello secret self")
    box.submit()  # in flight (held) when the reset happens
    assert pump(tk_root, lambda: wire_sent)
    box._text.insert("1.0", "queued behind it")
    box.submit()  # still queued at the reset: never sent afterwards
    box._text.insert("1.0", "unsent draft")
    app.connection_list.search.set("Ali")  # the filter job is still pending
    assert len(app.keyring._cache._keys) == 1  # the in-flight send's key
    app.resolver.remember("carl.test", {"127.0.0.1"})
    assert app.resolver.cached("carl.test") == frozenset({"127.0.0.1"})
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert app.lock.reset()
    assert box.text == ""
    box._navigate(SimpleNamespace(keysym="Up"))  # Up on the first line recalls nothing
    assert box.text == ""
    box._text.tk.call("catch", f"{box._text} edit undo")  # nothing to undo either
    assert box.text == ""
    assert app.connection_list.search.get() == ""
    assert app.connection_list._search_job is None
    gate.set()
    app.events.join_senders(5)  # the in-flight send finishes after the reset
    assert len(wire_sent) == 1  # the queued one was dropped, not sent as plain text
    assert not app.server.is_running
    assert log_text(app).strip() == ""
    assert app.connection_list.row_names() == [ALL_LOGS]
    assert app.target is None
    assert app.message_input.recipient_label.cget("text") == NO_RECIPIENT
    assert app.log_heading.cget("text") == "Logs for: All Messages"
    assert app.badge.label.cget("text") == ALL_TEXT
    assert not app.keyring.has_unreadable("10.0.4.1:7000") and app.keyring._snapshot().by_key == {}
    assert app.keyring._snapshot().by_address == {}
    assert len(app.keyring._cache._keys) == 0  # no old password or derived key left in memory
    assert app.resolver.cached("carl.test") == frozenset()  # no looked-up address either
    new_pw = "Brand-New-Pass-9"
    assert app.lock.create_password(new_pw, new_pw) is None
    tk_root.update()
    settle(tk_root, 0.3)  # several drain cycles under the new vault
    assert "top secret" not in log_text(app)
    names = app.connection_list.row_names()
    assert names == [ALL_LOGS]  # fresh data loaded after the reset: the contacts went with it
    assert app.store.connections() == []
    assert app.store.messages() == []  # the pre-reset send's "sent" event was dropped
    assert "hello secret self" not in log_text(app)
    assert "sent" not in app.sounds.played


def test_lock_closes_password_dialog(unlocked):
    unlocked.add_connection("10.0.4.2", "7000", "", "#FF7B72")
    dialog = unlocked.set_connection_password("10.0.4.2:7000")
    dialog.withdraw()
    assert unlocked.dialogs.get("password") is dialog
    unlocked.lock.lock()
    assert not dialog.winfo_exists()


def test_password_dialog_follows_the_connection(unlocked):
    unlocked.add_connection("10.0.4.3", "7000", "Ann", "#FF7B72")
    unlocked.add_connection("10.0.4.4", "7000", "Bob", "#79C0FF")
    first = unlocked.set_connection_password("10.0.4.3:7000")
    first.withdraw()
    assert unlocked.set_connection_password("10.0.4.3:7000") is first  # one at a time
    second = unlocked.set_connection_password("10.0.4.4:7000")
    second.withdraw()
    assert not first.winfo_exists()
    assert second.title() == "Set Password: Bob"


def test_connect_help_shows_listen_port_and_closes_on_lock(unlocked):
    port = unlocked.server_control.port  # running: the bound port
    dialog = unlocked.open_connect_help()
    dialog.withdraw()
    assert f"Server on :{port}" in dialog.text.get("1.0", "end")
    assert unlocked.open_connect_help() is dialog
    unlocked.lock.lock()
    assert not dialog.winfo_exists()


def test_lock_settings_and_help_dialogs_ignored_while_locked(unlocked):
    unlocked.lock.lock()
    assert unlocked.open_lock_settings() is None
    assert unlocked.open_connect_help() is None
    assert unlocked.open_firewall_help() is None
    assert unlocked.lock.try_unlock(PW)
    dialogs = [unlocked.open_lock_settings(), unlocked.open_connect_help(), unlocked.open_firewall_help()]
    for dialog in dialogs:
        assert dialog is not None
        dialog.withdraw()
    for dialog in dialogs:
        dialog.destroy()


def test_lock_closes_dialogs_server_keeps_running(unlocked):
    server = unlocked.open_server_dialog()
    server.withdraw()
    add = unlocked.open_add_connection()
    add.withdraw()
    port = unlocked.server_control.port
    unlocked.lock.lock()
    assert not server.winfo_exists() and not add.winfo_exists()
    assert unlocked.server_control.is_running and unlocked.server_control.port == port
    assert unlocked.server_status.cget("text") == f"Server on :{port}"
    assert unlocked.lock.try_unlock(PW)
    assert unlocked.server_control.port == port  # a later unlock leaves it alone


def test_lock_during_add_connection_message_raises_nothing(unlocked, tk_root, monkeypatch):
    raised = []
    monkeypatch.setattr(tk_root, "report_callback_exception", lambda *exc: raised.append(exc))
    dialog = unlocked.open_add_connection()
    dialog.withdraw()
    # The idle lock fires while "Success" is open: the lock destroys the dialog,
    # which then closes itself again.
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: unlocked.lock.lock())
    dialog.address_entry.insert(0, "10.0.2.9")
    dialog.port_entry.insert(0, "7000")
    dialog.add_button.invoke()
    assert not dialog.winfo_exists()
    # Same while an error is open.
    assert unlocked.lock.try_unlock(PW)
    dialog = unlocked.open_add_connection()
    dialog.withdraw()
    monkeypatch.setattr(messagebox, "showerror", lambda *a, **k: unlocked.lock.lock())
    dialog.address_entry.insert(0, "10.0.2.9")
    dialog.port_entry.insert(0, "x")
    dialog.add_button.invoke()
    assert not dialog.winfo_exists()
    assert raised == []
    assert [c.key for c in unlocked.store.connections()] == ["10.0.2.9:7000"]


def test_add_connection_menu_ignored_while_locked(make_app):
    app = make_app()  # locked, the vault not open yet
    app.settings_menu.invoke("Add Connection…")
    assert app.dialogs.get("add_connection") is None


def test_server_menu_and_status_click_ignored_while_locked(make_app):
    app = make_app()  # locked before the first unlock: the server must not start yet
    app.settings_menu.invoke("Server…")
    app.server_status._on_click()  # the label's click callback
    assert app.dialogs.get("server") is None
    assert not app.server_control.is_running
    assert app.lock.try_unlock(PW)
    port = app.server_control.port
    app.lock.lock()  # locked later: nobody can stop it or change the port
    app.settings_menu.invoke("Server…")
    app.server_status._on_click()
    assert app.dialogs.get("server") is None
    assert app.server_control.port == port


def test_reset_stops_server_and_next_unlock_starts_it(make_app, tk_root):
    app = make_app()
    assert not app.server_control.is_running  # nothing starts before the first unlock
    assert app.server_status.cget("text") == "Server off"
    assert app.lock.try_unlock(PW)
    assert app.server_control.is_running
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert app.lock.reset()
    assert not app.server_control.is_running
    assert app.server_status.cget("text") == "Server off"
    new_pw = "Brand-New-Pass-9"
    assert app.lock.create_password(new_pw, new_pw) is None
    port = app.server_control.port
    assert app.server_control.is_running and port
    assert app.server_status.cget("text") == f"Server on :{port}"
    assert f"Server listening on port {port}..." in log_text(app)
