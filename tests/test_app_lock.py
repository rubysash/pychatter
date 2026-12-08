"""ChatApp with the lock screen wired in (Task 3)."""
import re
from tkinter import messagebox

import pytest
from conftest import TEST_PW as PW
from test_app import StubSounds, _close, log_text, pump, show, start_server_on_free_port

from chatter.app import ChatApp
from chatter.network import send_message
from chatter.storage import Message
from chatter.vault import DB_KEY_SETTING


@pytest.fixture
def make_app(tk_root, store, dialogs):
    apps = []

    def make(password=PW):
        if not password:
            store.reset_encrypted_data()  # no vault yet: the create view comes first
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
    texts = [str(w.cget("text")) for w in unlocked.log_heading.master.winfo_children()]
    assert texts[-2:] == ["Freeze", "Lock"]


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
    again = open_settings(unlocked)  # a fresh one opens after unlocking
    assert again is not dialog and again.winfo_exists()


def test_idle_lock_closes_settings_dialog(unlocked, tk_root):
    dialog = open_settings(unlocked)
    unlocked.lock.set_idle_minutes(0.002)
    assert pump(tk_root, lambda: unlocked.lock.is_locked)
    assert dialog.winfo_exists() == 0


def test_message_received_while_locked_visible_after_unlock(unlocked, tk_root):
    app = unlocked
    start_server_on_free_port(app)
    app.lock.lock()
    send_message("127.0.0.1", app.server_panel.port, b"while you were away")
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
    unlocked.server_panel.port_entry.delete(0, "end")
    unlocked.server_panel.port_entry.insert(0, "7123")
    dialog = unlocked.open_firewall_help()
    dialog.withdraw()
    assert dialog.port_entry.get() == "7123"
    assert unlocked.open_firewall_help() is dialog  # one at a time
    unlocked.lock.lock()
    assert not dialog.winfo_exists()


def test_connect_help_shows_listen_port_and_closes_on_lock(unlocked):
    unlocked.server_panel.port_entry.delete(0, "end")
    unlocked.server_panel.port_entry.insert(0, "7123")
    dialog = unlocked.open_connect_help()
    dialog.withdraw()
    assert ":7123" in dialog.text.get("1.0", "end")
    assert unlocked.open_connect_help() is dialog
    unlocked.lock.lock()
    assert not dialog.winfo_exists()
