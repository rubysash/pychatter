import tkinter as tk

import pytest

from chatter.auth import IDLE_KEY, PASSWORD_KEY, hash_password, verify_password
from chatter.lock_screen import LockScreen
from chatter.lock_settings import LockSettingsDialog

PW = "correct horse"
NEW = "new password"


@pytest.fixture
def lock(tk_root, store):
    content = tk.Frame(tk_root)
    content.grid(row=0, column=0, sticky="nsew")
    store.set_setting(PASSWORD_KEY, hash_password(PW))
    lock = LockScreen(tk_root, content, store)
    yield lock
    lock.stop()


@pytest.fixture
def dialog(tk_root, lock):
    d = LockSettingsDialog(tk_root, lock)
    d.withdraw()  # never shown on screen
    yield d
    if d.winfo_exists():
        d.destroy()


def fill(dialog, current="", new="", confirm="", idle=None):
    for entry, text in ((dialog.current_entry, current), (dialog.new_entry, new),
                        (dialog.confirm_entry, confirm)):
        entry.delete(0, "end")
        entry.insert(0, text)
    if idle is not None:
        dialog.idle_spinbox.set(str(idle))


def error(dialog):
    return dialog.error_label.cget("text")


def test_fields_and_defaults(dialog):
    assert isinstance(dialog, tk.Toplevel)
    assert dialog.title() == "Lock Settings"
    for entry in (dialog.current_entry, dialog.new_entry, dialog.confirm_entry):
        assert entry.get() == ""
        assert str(entry.cget("show")) == "•"
    spin = dialog.idle_spinbox
    assert (float(spin.cget("from")), float(spin.cget("to"))) == (0, 120)
    assert spin.get() == "5"
    assert str(dialog.save_button.cget("text")) == "Save"
    assert error(dialog) == ""


def test_shows_stored_idle_minutes(tk_root, lock):
    lock.set_idle_minutes(12)
    d = LockSettingsDialog(tk_root, lock)
    d.withdraw()
    try:
        assert d.idle_spinbox.get() == "12"
    finally:
        d.destroy()


@pytest.mark.parametrize(("current", "new", "confirm", "expected"), [
    ("wrong", NEW, NEW, "Current password is incorrect."),
    (PW, "short", "short", "Password must be at least 8 characters."),
    (PW, NEW, "different1", "Passwords don't match."),
    ("", NEW, NEW, "Current password is incorrect."),
])
def test_password_errors_shown_in_dialog(dialog, store, current, new, confirm, expected):
    fill(dialog, current, new, confirm, idle=30)
    assert dialog.save() is False
    assert error(dialog) == expected
    assert dialog.winfo_exists()
    assert verify_password(PW, store.get_setting(PASSWORD_KEY))
    assert store.get_setting(IDLE_KEY) is None  # nothing saved on error


def test_change_password_saves_and_closes(dialog, store):
    fill(dialog, PW, NEW, NEW)
    assert dialog.save() is True
    assert verify_password(NEW, store.get_setting(PASSWORD_KEY))
    assert not dialog.winfo_exists()


def test_idle_only_leaves_password_alone(dialog, store, lock):
    before = store.get_setting(PASSWORD_KEY)
    fill(dialog, idle=0)
    assert dialog.save() is True
    assert store.get_setting(IDLE_KEY) == "0"
    assert store.get_setting(PASSWORD_KEY) == before
    assert lock.idle_minutes == 0
    assert not dialog.winfo_exists()


@pytest.mark.parametrize("idle", ["abc", "121", "-1", "2.5", ""])
def test_bad_idle_value_shows_error_and_saves_nothing(dialog, store, idle):
    fill(dialog, PW, NEW, NEW, idle=idle)
    assert dialog.save() is False
    assert error(dialog) == "Idle minutes must be a whole number from 0 to 120."
    assert verify_password(PW, store.get_setting(PASSWORD_KEY))
    assert store.get_setting(IDLE_KEY) is None


def test_return_saves(dialog, store):
    fill(dialog, idle=7)
    dialog._on_return()
    assert store.get_setting(IDLE_KEY) == "7"
    assert not dialog.winfo_exists()


def test_escape_closes(tk_root, lock):
    d = LockSettingsDialog(tk_root, lock)
    d.withdraw()
    d._on_escape()
    assert not d.winfo_exists()


def test_return_and_escape_are_bound(dialog):
    for seq in ("<Return>", "<KP_Enter>", "<Escape>"):
        assert dialog.bind(seq)
