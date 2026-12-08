import sys
import time
import tkinter as tk

import pytest

from chatter.auth import IDLE_KEY, PASSWORD_KEY, hash_password
from chatter.lock_screen import LockScreen, parse_idle_ms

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


def _root_enter_recorder(tk_root):
    seen = []
    tk_root.bind("<Return>", lambda e: seen.append("r"))
    tk_root.bind("<KP_Enter>", lambda e: seen.append("kp"))
    return seen


def test_all_lock_widgets_carry_enter_tag(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    widgets = [lock._entry, lock._unlock_btn, lock._error, lock._lock_view,
               lock._frame, *lock._create_entries]
    for w in widgets:
        assert lock._keys_tag in w.bindtags()
    for seq in ("<Return>", "<KP_Enter>"):
        assert tk_root.bind_class(lock._keys_tag, seq)


def test_enter_handler_submits_and_breaks(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock._entry.insert(0, PW)
    assert lock._on_enter_key() == "break"
    assert not lock.is_locked


def test_enter_handler_in_create_view(tk_root, parts):
    lock, _, _ = parts[0], 0, 0
    lock.start()
    for e in lock._create_entries:
        e.insert(0, PW)
    assert lock._on_enter_key() == "break"
    assert not lock.is_locked


@pytest.mark.focus
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Tk on Windows never dispatches synthetic <KP_Enter>; "
    "the physical keypad Enter key arrives as Return, which is tested",
)
def test_keypad_enter_unlocks_without_reaching_root(tk_root, parts):
    seen = _root_enter_recorder(tk_root)
    lock, _, _ = locked(parts, tk_root)
    tk_root.deiconify()
    lock._entry.focus_force()
    tk_root.update()
    lock._entry.insert(0, PW)
    lock._entry.event_generate("<KP_Enter>")
    tk_root.update()
    assert not lock.is_locked
    assert seen == []
    tk_root.unbind("<KP_Enter>")


@pytest.mark.focus
def test_return_on_unlock_button_does_not_reach_root(tk_root, parts):
    seen = _root_enter_recorder(tk_root)
    lock, _, _ = locked(parts, tk_root)
    tk_root.deiconify()
    lock._unlock_btn.focus_force()
    tk_root.update()
    lock._unlock_btn.event_generate("<Return>")
    tk_root.update()
    assert seen == []
    tk_root.unbind("<KP_Enter>")


def test_lock_fails_closed_when_store_raises(tk_root, parts, monkeypatch):
    lock, content, _ = locked(parts, tk_root)
    lock.try_unlock(PW)

    def boom(*a, **k):
        raise RuntimeError("db")

    monkeypatch.setattr(parts[3], "get_setting", boom)
    lock.lock()
    tk_root.update()
    assert not content.winfo_ismapped()
    assert lock.is_locked


def test_submit_during_backoff_does_not_escalate(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock("nope")
    assert lock._failures == 1
    assert lock._submit_unlock() == "break"
    assert lock._on_enter_key() == "break"
    assert lock._failures == 1


def test_lock_frame_uses_content_cell(tk_root, store):
    content = tk.Frame(tk_root)
    content.grid(row=1, column=2, rowspan=2, columnspan=3)
    lock = LockScreen(tk_root, content, store)
    try:
        store.set_setting(PASSWORD_KEY, hash_password(PW))
        lock.start()
        info = lock._frame.grid_info()
        assert (int(info["row"]), int(info["column"])) == (1, 2)
        assert (int(info["rowspan"]), int(info["columnspan"])) == (2, 3)
        lock.try_unlock(PW)
        assert (int(content.grid_info()["row"]), int(content.grid_info()["column"])) == (1, 2)
    finally:
        lock.stop()


@pytest.mark.parametrize("raw,expected", [
    ("abc", 300_000), ("-5", 300_000), ("nan", 300_000), ("inf", 300_000),
    ("1e999", 300_000), ("1e-9", 300_000), ("5000", 300_000), (None, 300_000),
    ("0", 0), ("2", 120_000),
])
def test_parse_idle_ms(raw, expected):
    assert parse_idle_ms(raw) == expected


def test_corrupt_idle_setting_does_not_raise(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    parts[3].set_setting(IDLE_KEY, "1e999")
    lock.start()
    assert lock.try_unlock(PW) is True


def test_activity_does_not_query_store(tk_root, parts, monkeypatch):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    calls = []
    real = parts[3].get_setting
    monkeypatch.setattr(parts[3], "get_setting",
                        lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(5):
        lock._on_activity(None)
    assert calls == []


def test_storage_errors_at_construction_and_start_fail_closed(tk_root, store, monkeypatch):
    content = tk.Frame(tk_root)
    content.grid(row=0, column=0)
    tk.Label(content, text="x").pack()
    tk_root.update()

    def boom(*a, **k):
        raise RuntimeError("db")

    monkeypatch.setattr(store, "get_setting", boom)
    lock = LockScreen(tk_root, content, store)
    try:
        lock.start()
        tk_root.update()
        assert not content.winfo_ismapped()
        assert lock.is_locked
    finally:
        lock.stop()


def focus_path(root):
    return str(root.tk.call("focus", "-lastfor", root))


def test_focus_leaves_lock_entry_after_unlock(tk_root, parts):
    lock, content, text = locked(parts, tk_root)
    lock.try_unlock(PW)
    tk_root.update()
    assert focus_path(tk_root) != str(lock._entry)
    assert focus_path(tk_root).startswith(str(content))
    lock.lock()
    lock._entry.insert(0, "stray")
    lock.try_unlock(PW)
    assert lock._entry.get() == ""


def test_focus_restored_to_previous_widget(tk_root, parts):
    lock, _, text = locked(parts, tk_root)
    lock.try_unlock(PW)
    tk_root.update()
    text.focus_set()
    lock.lock()
    lock.try_unlock(PW)
    assert focus_path(tk_root) == str(text)


def test_lock_clears_leftover_entry_text(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    lock._entry.insert(0, "leftover")
    lock.lock()
    assert lock._entry.get() == ""


def test_enter_handler_is_noop_when_unlocked(tk_root, parts):
    lock, _, _ = locked(parts, tk_root)
    lock.try_unlock(PW)
    lock._on_enter_key()
    lock._submit_unlock()
    assert lock._failures == 0
    assert str(lock._entry["state"]) == "normal"
    assert lock._error["text"] == ""


@pytest.mark.focus
def test_typing_after_unlock_lands_in_content(tk_root, parts):
    lock, _, text = locked(parts, tk_root)
    tk_root.focus_force()
    lock.try_unlock(PW)
    pump(tk_root, 0.05)
    tk_root.focus_get().event_generate("<KeyPress>", keysym="a")
    pump(tk_root, 0.05)
    assert lock._entry.get() == ""
