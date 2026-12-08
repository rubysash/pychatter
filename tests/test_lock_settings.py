import tkinter as tk

import pytest
from conftest import TEST_PW

from chatter import crypto
from chatter.auth import IDLE_KEY
from chatter.lock_screen import LockScreen
from chatter.lock_settings import LockSettingsDialog
from chatter.vault import DB_KEY_SETTING, Vault

PW = TEST_PW
NEW = "New-Password-456"


@pytest.fixture
def lock(tk_root, store):
    content = tk.Frame(tk_root)
    content.grid(row=0, column=0, sticky="nsew")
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
    (PW, "short", "short", crypto.PW_TOO_SHORT),
    (PW, NEW, NEW + "x", crypto.PW_MISMATCH),
    ("", NEW, NEW, "Current password is incorrect."),
])
def test_password_errors_shown_in_dialog(dialog, store, current, new, confirm, expected):
    fill(dialog, current, new, confirm, idle=30)
    assert dialog.save() is False
    assert error(dialog) == expected
    assert dialog.winfo_exists()
    assert Vault.unlock(PW, store.get_setting(DB_KEY_SETTING))
    assert store.get_setting(IDLE_KEY) is None  # nothing saved on error


def test_change_password_saves_and_closes(dialog, store):
    fill(dialog, PW, NEW, NEW)
    assert dialog.save() is True
    assert Vault.unlock(NEW, store.get_setting(DB_KEY_SETTING))
    assert not dialog.winfo_exists()


def test_idle_only_leaves_password_alone(dialog, store, lock):
    before = store.get_setting(DB_KEY_SETTING)
    fill(dialog, idle=0)
    assert dialog.save() is True
    assert store.get_setting(IDLE_KEY) == "0"
    assert store.get_setting(DB_KEY_SETTING) == before
    assert lock.idle_minutes == 0
    assert not dialog.winfo_exists()


@pytest.mark.parametrize("idle", ["abc", "121", "-1", "2.5", ""])
def test_bad_idle_value_shows_error_and_saves_nothing(dialog, store, idle):
    fill(dialog, PW, NEW, NEW, idle=idle)
    assert dialog.save() is False
    assert error(dialog) == "Idle minutes must be a whole number from 0 to 120."
    assert Vault.unlock(PW, store.get_setting(DB_KEY_SETTING))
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


def test_shows_password_rules_hint(dialog):
    texts = [str(w.cget("text")) for w in dialog.winfo_children()[0].winfo_children()
             if w.winfo_class() == "TLabel"]
    assert ("At least 12 characters with upper and lower case, a number and a symbol "
            "(plain keyboard characters only).") in texts
