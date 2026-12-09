import sqlite3
import sys
import time
import tkinter as tk

import pytest
from conftest import TEST_PW
from legacy_db import LegacyDb

from chatter import crypto
from chatter.auth import IDLE_KEY
from chatter.lock_screen import RESET_WARNING, SECURING, LockScreen, parse_idle_ms
from chatter.rows import RowCipher
from chatter.storage import V1_NOTE_SETTING, ChatStore, Connection, Message
from chatter.upgrade import UPGRADED, needs_upgrade
from chatter.vault import DB_KEY_SETTING, Vault

PW = TEST_PW
NEW = "New-Password-456"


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


def fresh(store):
    """A store with no vault yet (first run)."""
    store.reset_encrypted_data()


def test_start_without_password_shows_create_view(tk_root, parts):
    lock, content, _, store = parts
    fresh(store)
    lock.start()
    tk_root.update()
    assert not content.winfo_ismapped()
    assert len(lock._create_entries) == 2
    assert lock.is_locked


def test_create_password_unlocks_and_stores_wrapped_key(tk_root, parts):
    lock, content, _, store = parts
    fresh(store)
    lock.start()
    assert lock.create_password(PW, PW) is None
    tk_root.update()
    assert Vault.unlock(PW, store.get_setting(DB_KEY_SETTING)) is not None
    assert store.vault is not None
    assert content.winfo_ismapped()
    assert not lock.is_locked


def test_create_password_errors_returned(tk_root, parts):
    lock, content, _, store = parts
    fresh(store)
    lock.start()
    assert lock.create_password("short", "short") == crypto.PW_TOO_SHORT
    assert lock.create_password(PW, PW + "x") == crypto.PW_MISMATCH
    tk_root.update()
    assert lock.is_locked
    assert not content.winfo_ismapped()


def locked(parts, tk_root):
    lock, content, text, store = parts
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
    assert lock.change_password("bad", NEW, NEW) == "Current password is incorrect."
    assert lock.change_password(PW, "short", "short") == crypto.PW_TOO_SHORT
    assert lock.change_password(PW, NEW, NEW) is None
    assert not lock.is_locked
    lock.lock()
    assert lock.try_unlock(PW) is False
    pump(tk_root, 1.3, lambda: str(lock._entry["state"]) == "normal")
    assert lock.try_unlock(NEW) is True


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
               lock._frame, lock._forgot_btn, *lock._create_entries]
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
    lock, store = parts[0], parts[3]
    fresh(store)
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


def test_create_rejects_weak_password(tk_root, parts):
    lock, content, _, store = parts
    fresh(store)
    lock.start()
    assert lock.create_password("longbutweak", "longbutweak") == crypto.PW_TOO_SHORT
    for e in lock._create_entries:
        e.insert(0, "longbutweak")
    lock._on_enter_key()
    assert lock._create_error["text"] == crypto.PW_TOO_SHORT
    assert lock.is_locked
    assert store.vault is None
    assert store.get_setting(DB_KEY_SETTING) is None


def test_unlock_sets_vault_and_calls_on_unlock(tk_root, parts):
    lock, _, _, store = parts
    calls = []
    lock._on_unlock = lambda: calls.append(1)
    store.vault = None  # as after a restart
    lock.start()
    assert lock.try_unlock("wrong") is False
    assert calls == [] and store.vault is None
    pump(tk_root, 1.3, lambda: str(lock._entry["state"]) == "normal")
    assert lock.try_unlock(PW) is True
    assert store.vault is not None
    assert calls == [1]


def test_relock_unlock_verifies_password(tk_root, parts):
    lock, _, _, store = parts
    lock.start()
    lock.try_unlock(PW)
    vault = store.vault
    lock.lock()
    assert lock.try_unlock("wrong") is False
    assert lock.is_locked
    pump(tk_root, 1.3, lambda: str(lock._entry["state"]) == "normal")
    assert lock.try_unlock(PW) is True
    assert store.vault is vault


def test_create_calls_on_unlock(tk_root, parts):
    lock, _, _, store = parts
    calls = []
    lock._on_unlock = lambda: calls.append(1)
    fresh(store)
    lock.start()
    assert lock.create_password(PW, PW) is None
    assert calls == [1]


def test_change_password_rewraps_history_still_readable(tk_root, parts):
    lock, _, _, store = parts
    lock.start()
    lock.try_unlock(PW)
    store.save_message(Message("2026-01-01 10:00:00", "1.2.3.4", 5000, "secret text", "in"))
    assert lock.change_password(PW, NEW, NEW) is None
    setting = store.get_setting(DB_KEY_SETTING)
    assert Vault.unlock(PW, setting) is None
    assert Vault.unlock(NEW, setting) is not None
    assert [m.text for m in store.messages(peer="1.2.3.4")] == ["secret text"]


def test_forgot_password_reset(tk_root, parts):
    lock, content, _, store = parts
    store.save_message(Message("2026-01-01 10:00:00", "1.2.3.4", 5000, "secret text", "in"))
    lock.start()
    lock._entry.insert(0, "typed")
    lock._ask_reset = lambda: False
    assert lock.reset() is False
    assert store.vault is not None and store.get_setting(DB_KEY_SETTING)
    assert len(store.messages(peer="1.2.3.4")) == 1
    lock._ask_reset = lambda: True
    assert lock.reset() is True
    tk_root.update()
    assert store.vault is None
    assert store.get_setting(DB_KEY_SETTING) is None
    assert lock.is_locked
    assert lock._create_view.winfo_ismapped()
    assert not lock._lock_view.winfo_ismapped()
    assert lock._entry.get() == ""
    assert not content.winfo_ismapped()
    assert lock.create_password(NEW, NEW) is None
    assert store.messages(peer="1.2.3.4") == []


def test_forgot_button_calls_reset(tk_root, parts):
    lock, _, _, store = parts
    lock.start()
    lock._ask_reset = lambda: True
    lock._forgot_btn.invoke()
    assert store.vault is None
    assert str(lock._forgot_btn.cget("text")) == "Forgot password?"


def test_default_ask_reset_requires_typing_reset(tk_root, parts, monkeypatch):
    from tkinter import simpledialog
    lock = parts[0]
    seen = []

    def fake(title, prompt, **kw):
        seen.append((title, prompt, kw))
        return "RESET"

    monkeypatch.setattr(simpledialog, "askstring", fake)
    assert lock._ask_reset() is True
    assert seen == [("Reset PyChatter", RESET_WARNING, {"parent": tk_root})]
    assert "contacts" in seen[0][1]
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: "reset")
    assert lock._ask_reset() is False
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: None)
    assert lock._ask_reset() is False


def _labels(widget):
    out = []
    for w in widget.winfo_children():
        if w.winfo_class() == "TLabel":
            out.append(str(w.cget("text")))
        out += _labels(w)
    return out


def test_create_view_text(tk_root, parts):
    lock, _, _, store = parts
    fresh(store)
    texts = _labels(lock._create_view)
    assert "Create a lock password" in texts
    assert ("At least 12 characters with upper and lower case, a number and a symbol "
            "(plain keyboard characters only).") in texts
    assert ("Your chat history is encrypted with this password. If you forget it, "
            "the history can't be recovered.") in texts
    assert not any("PyChatter 2.0" in t for t in texts)


def test_v1_note_shown_then_cleared(tk_root, parts):
    lock, _, _, store = parts
    fresh(store)
    store.set_setting(V1_NOTE_SETTING, "chat_app-v1-unencrypted.db")
    lock.start()
    tk_root.update()
    note = ("PyChatter 2.0 starts with a new, encrypted history. Your old, unencrypted history was "
            "moved to chat_app-v1-unencrypted.db; delete that file if you don't need it.")
    assert note in _labels(lock._create_view)
    assert lock.create_password(PW, PW) is None
    assert store.get_setting(V1_NOTE_SETTING) is None


def _lock_with(tk_root, store, **kwargs):
    content = tk.Frame(tk_root)
    content.grid(row=0, column=0, sticky="nsew")
    text = tk.Text(content)
    text.pack()
    tk_root.update()
    return LockScreen(tk_root, content, store, **kwargs), content, text


def test_on_reset_called_once_on_confirmed_reset_only(tk_root, store):
    calls = []
    answers = iter([False, True])
    lock, _, _ = _lock_with(tk_root, store, on_reset=lambda: calls.append(1),
                            ask_reset=lambda: next(answers))
    try:
        lock.start()
        assert lock.reset() is False
        assert calls == []
        assert lock.reset() is True
        assert calls == [1]
    finally:
        lock.stop()


def test_before_reset_runs_after_confirming_and_before_the_wipe(tk_root, store, monkeypatch):
    calls = []
    real = store.reset_encrypted_data
    monkeypatch.setattr(store, "reset_encrypted_data", lambda: calls.append("wipe") or real())
    answers = iter([False, True])
    lock, _, _ = _lock_with(tk_root, store, before_reset=lambda: calls.append("before"),
                            on_reset=lambda: calls.append("after"), ask_reset=lambda: next(answers))
    try:
        lock.start()
        assert lock.reset() is False
        assert calls == []  # not confirmed: nothing stops
        assert lock.reset() is True
        assert calls == ["before", "wipe", "after"]
    finally:
        lock.stop()


def test_reset_clears_content_before_it_can_be_unlocked(tk_root, store):
    def clear():
        text.delete("1.0", "end")

    lock, content, text = _lock_with(tk_root, store, on_reset=clear, ask_reset=lambda: True)
    try:
        lock.start()
        assert lock.try_unlock(PW)
        text.insert("1.0", "owner's decrypted history")
        lock.lock()
        assert lock.reset() is True
        assert lock.create_password(NEW, NEW) is None
        assert content.winfo_manager() == "grid"  # content is shown again
        assert text.get("1.0", "end-1c") == ""
    finally:
        lock.stop()


def test_reset_whose_scrub_fails_still_finishes(tk_root, store, monkeypatch):
    def disk_full(self):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ChatStore, "_vacuum", disk_full)
    calls = []
    lock, content, _ = _lock_with(tk_root, store, on_reset=lambda: calls.append(1), ask_reset=lambda: True)
    try:
        lock.start()
        assert lock.reset() is True
        tk_root.update()
        assert calls == [1]  # the app dropped its decrypted state and stopped the server
        assert store.vault is None
        assert lock._create_view.winfo_manager() == "grid" and lock._lock_view.winfo_manager() == ""
        error = str(lock._create_error.cget("text"))
        assert "disk is full" in error
        assert lock.create_password(NEW, NEW) is None
        assert content.winfo_manager() == "grid"
    finally:
        lock.stop()


FAILED = "Couldn't secure your history: disk full. Free some disk space and unlock again."


def disk_full(*args, **kwargs):
    raise sqlite3.OperationalError("disk full")


def write_25(store):
    """2.5 tables with one contact, written with the store's data key, as before upgrading."""
    with LegacyDb(store.db_path, store.vault) as db:
        db.contact("10.0.7.1", 7000, "#FF7B72", "Old Friend")
        db.message("2026-12-07 10:00:00", "10.0.7.1", 7000, "from 2.5")


def test_unlocking_a_25_database_converts_it(tk_root, parts, monkeypatch):
    lock, content, _, store = parts
    write_25(store)
    store.vault = None  # as after a restart
    shown, real_open = [], store.open

    def open_(vault):  # what the message line says while the conversion runs
        shown.append(str(lock._error.cget("text")))
        return real_open(vault)

    monkeypatch.setattr(store, "open", open_)
    lock.start()
    assert lock.try_unlock(PW) is True
    tk_root.update()
    assert shown == [SECURING] and SECURING == "Securing your history…"
    assert content.winfo_ismapped() and not lock.is_locked
    assert lock.take_notice() == UPGRADED
    assert lock.take_notice() is None  # once
    assert [c.nickname for c in store.connections()] == ["Old Friend"]
    assert not needs_upgrade(store.db_path)
    lock.lock()
    assert lock.try_unlock(PW) is True  # later unlocks don't open the store again
    assert shown == [SECURING] and lock.take_notice() is None


def test_unlock_without_old_tables_has_no_notice(tk_root, parts):
    lock, _, _, store = parts
    store.vault = None
    lock.start()
    assert lock.try_unlock(PW) is True
    assert store.vault is not None
    assert lock.take_notice() is None


def test_failed_conversion_stays_locked(tk_root, parts, monkeypatch):
    lock, content, _, store = parts
    write_25(store)
    store.vault = None
    real_seal = RowCipher.seal
    monkeypatch.setattr(RowCipher, "seal", disk_full)
    lock.start()
    assert lock.try_unlock(PW) is False
    tk_root.update()
    assert lock.is_locked and not content.winfo_ismapped()
    assert str(lock._error.cget("text")) == FAILED
    assert str(lock._entry["state"]) == "normal"  # no back-off: the password was right
    assert lock._failures == 0 and lock._backoff_job is None
    assert lock._entry.get() == ""
    assert store.vault is None and lock.take_notice() is None
    assert needs_upgrade(store.db_path)
    monkeypatch.setattr(RowCipher, "seal", real_seal)
    assert lock.try_unlock(PW) is True  # the next unlock converts
    assert lock.take_notice() == UPGRADED
    assert [c.nickname for c in store.connections()] == ["Old Friend"]


def test_create_password_converts_a_reset_25_database(tk_root, parts):
    lock, _, _, store = parts
    fresh(store)
    with LegacyDb(store.db_path) as db:  # what 2.5's "Forgot password?" left: addresses and colors
        db.contact("10.0.7.2", 7000, "#FF7B72")
        db.contact("example.org", 7001, "#79C0FF")
    lock.start()
    assert lock._create_view.winfo_manager() == "grid"
    assert lock.create_password(PW, PW) is None
    assert not lock.is_locked
    assert store.connections() == [Connection("10.0.7.2", 7000, "#FF7B72"),
                                   Connection("example.org", 7001, "#79C0FF")]
    assert lock.take_notice() == UPGRADED
    assert not needs_upgrade(store.db_path)


def test_create_password_whose_conversion_fails_asks_to_unlock_again(tk_root, parts, monkeypatch):
    lock, content, _, store = parts
    fresh(store)
    with LegacyDb(store.db_path) as db:
        db.contact("10.0.7.2", 7000, "#FF7B72")
    real_seal = RowCipher.seal
    monkeypatch.setattr(RowCipher, "seal", disk_full)
    lock.start()
    assert lock.create_password(PW, PW) == FAILED
    tk_root.update()
    assert lock.is_locked and not content.winfo_ismapped() and store.vault is None
    # The password is set, so the lock view asks for it, as after a restart.
    assert lock._lock_view.winfo_manager() == "grid" and lock._create_view.winfo_manager() == ""
    assert str(lock._error.cget("text")) == FAILED
    monkeypatch.setattr(RowCipher, "seal", real_seal)
    assert lock.try_unlock(PW) is True
    assert lock.take_notice() == UPGRADED
    assert [c.key for c in store.connections()] == ["10.0.7.2:7000"]


def test_reset_failing_before_anything_is_deleted_stays_locked(tk_root, store, monkeypatch):
    def fail():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "reset_encrypted_data", fail)
    calls = []
    lock, _, _ = _lock_with(tk_root, store, on_reset=lambda: calls.append(1), ask_reset=lambda: True)
    try:
        lock.start()
        assert lock.reset() is False
        tk_root.update()
        assert calls == []
        assert lock._lock_view.winfo_manager() == "grid"
        assert "disk I/O error" in str(lock._error.cget("text"))
        assert lock.try_unlock(PW)  # nothing was lost
    finally:
        lock.stop()
