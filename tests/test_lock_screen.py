import time
import tkinter as tk

import pytest

from chatter.auth import IDLE_KEY, PASSWORD_KEY, hash_password
from chatter.lock_screen import LockScreen

PW = "correct horse"


def pump(root, seconds=0.0, cond=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not (cond and cond()):
        root.update()
        time.sleep(0.01)
    root.update()


@pytest.fixture
def parts(tk_root, store):
    tk_root.grid_rowconfigure(0, weight=1)
    tk_root.grid_columnconfigure(0, weight=1)
    content = tk.Frame(tk_root)
    content.grid(row=0, column=0, sticky="nsew")
    text = tk.Text(content)
    text.pack()
    tk_root.deiconify()
    tk_root.update()
    lock = LockScreen(tk_root, content, store)
    yield lock, content, text, store
    lock.stop()
    tk_root.grid_rowconfigure(0, weight=0)
    tk_root.grid_columnconfigure(0, weight=0)


def entries(lock):
    return lock._entries


def test_start_without_password_shows_create_view(tk_root, parts):
    lock, content, _, _ = parts
    lock.start()
    tk_root.update()
    assert not content.winfo_ismapped()
    assert len(lock._create_entries) == 2
    assert lock.is_locked


def test_create_password_unlocks_and_stores_hash(tk_root, parts):
    lock, content, _, store = parts
    lock.start()
    assert lock.create_password(PW, PW) is None
    tk_root.update()
    assert store.get_setting(PASSWORD_KEY).startswith("scrypt$")
    assert content.winfo_ismapped()
    assert not lock.is_locked


def test_create_password_errors_returned(tk_root, parts):
    lock, content, _, _ = parts
    lock.start()
    assert lock.create_password("short", "short") == "Password must be at least 8 characters."
    assert lock.create_password(PW, PW + "x") == "Passwords don't match."
    tk_root.update()
    assert lock.is_locked
    assert not content.winfo_ismapped()


def locked(parts, tk_root):
    lock, content, text, store = parts
    store.set_setting(PASSWORD_KEY, hash_password(PW))
    lock.start()
    tk_root.update()
    return lock, content, text


@pytest.mark.focus
def test_lock_hides_content_and_focuses_entry(tk_root, parts):
    lock, content, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    tk_root.focus_force()
    lock.lock()
    pump(tk_root, 0.05)
    assert not content.winfo_ismapped()
    assert tk_root.focus_get() is lock._entry


def test_wrong_password_shows_error_and_backs_off(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    assert lock.try_unlock("nope") is False
    assert lock._error["text"] == "Incorrect password."
    assert str(lock._entry["state"]) == "disabled"
    pump(tk_root, 1.5, lambda: str(lock._entry["state"]) == "normal")
    assert str(lock._entry["state"]) == "normal"


def test_right_password_unlocks(tk_root, parts):
    lock, content, _ = locked(parts, tk_root)
    assert lock.try_unlock(PW) is True
    tk_root.update()
    assert content.winfo_ismapped()
    assert not lock.is_locked


def test_lock_is_idempotent(tk_root, parts):
    calls = []
    lock, content, _ = locked(parts, tk_root)
    lock._on_lock = lambda: calls.append(1)
    lock.try_unlock(PW)
    lock.lock()
    lock.lock()
    assert calls == [1]
    assert lock.try_unlock(PW) is True
    assert not lock.is_locked


def test_content_state_preserved(tk_root, parts):
    lock, _, text = locked(parts, tk_root)
    lock.try_unlock(PW)
    text.insert("1.0", "draft")
    lock.lock()
    lock.try_unlock(PW)
    assert text.get("1.0", "end-1c") == "draft"


@pytest.mark.focus
def test_return_unlocks_without_reaching_window_binding(tk_root, parts):
    seen = []
    tk_root.bind("<Return>", lambda e: seen.append(1))
    lock, _, _ = locked(parts, tk_root)
    tk_root.deiconify()
    lock._entry.focus_force()
    tk_root.update()
    lock._entry.insert(0, PW)
    lock._entry.event_generate("<Return>")
    tk_root.update()
    assert not lock.is_locked
    assert seen == []


def test_idle_locks(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    lock.set_idle_minutes(0.002)
    pump(tk_root, 1.0, lambda: lock.is_locked)
    assert lock.is_locked


def test_idle_zero_never_locks(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    lock.set_idle_minutes(0)
    pump(tk_root, 0.3)
    assert not lock.is_locked


def test_idle_setting_stored(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.set_idle_minutes(3)
    assert parts[3].get_setting(IDLE_KEY) == "3"


def test_change_password(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    assert lock.change_password("bad", "new password", "new password") == "Current password is incorrect."
    assert lock.change_password(PW, "short", "short") == "Password must be at least 8 characters."
    assert lock.change_password(PW, "new password", "new password") is None
    assert not lock.is_locked
    lock.lock()
    assert lock.try_unlock(PW) is False
    pump(tk_root, 1.3, lambda: str(lock._entry["state"]) == "normal")
    assert lock.try_unlock("new password") is True


def test_stop_unbinds_and_cancels(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    before = tk_root.bind_all("<KeyPress>")
    assert before
    lock.stop()
    assert not tk_root.bind_all("<KeyPress>")
    assert lock._idle_job is None
