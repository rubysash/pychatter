# Lock Screen Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hide the entire chat UI behind a password screen at startup, on demand (button or Ctrl+L) and after a period of inactivity.

**Architecture:** `chatter/auth.py` holds pure password logic (scrypt hashing, verification, retry back-off, validation). `chatter/lock_screen.py` holds a `LockScreen` controller that swaps `ChatApp.main_frame` out of the window (`grid_remove`) and shows a password frame in its place, so no chat widget is mapped while locked. The hash and idle setting live in the `settings` table through `ChatStore`.

**Tech Stack:** Python 3.13, tkinter + ttkbootstrap, `hashlib.scrypt` and `hmac.compare_digest` (stdlib, so no new dependency), pytest.

**Spec:** User request, 2026-12-07: *"a locking display screen that hides everything unless you enter a password."* The choices under **Decisions** were approved on 2026-12-07.

**Prerequisite:** `docs/superpowers/plans/2026-12-07-code-cleanup.md` is merged. This plan uses `ChatStore.get_setting/set_setting`, `ChatApp.main_frame`, `ChatApp.root` and the `tk_root`/`store` test fixtures from it.

## Decisions (approved by the user 2026-12-07)

- **D1, privacy screen, not encryption:** the lock hides the UI. `chat_app.db` stays readable on disk by anyone with file access. Encryption remains a separate project (README Todo).
- **D2, password required:** the first launch after upgrading shows "Create a lock password" (password plus confirm, at least 8 characters) before any chat content. There's no skip.
- **D3, when it locks:** at startup; with the **Lock** button (header, after Freeze) or Ctrl+L; and after **5 minutes** idle. Idle time is configurable in Lock Settings, where 0 turns it off.
- **D4, what keeps running while locked:** the server keeps receiving and saving, sounds still play, and the title may flash "New Message!". No message content, IPs or connection names are visible.
- **D5, wrong password:** shows "Incorrect password." and disables the field for 1, 2, 4, 8, 16 seconds, then 30 seconds for every failure after that. No lockout and no data wipe.
- **D6, forgotten password:** the README gives a one-line command that deletes the `lock_password_hash` setting (no worse than D1, since the data isn't encrypted anyway).

## Global Constraints

- Hash format, stored in setting `lock_password_hash`: `scrypt$16384$8$1$<salt b64>$<hash b64>`, with a 16-byte random salt and `dklen=32`.
- Setting `lock_idle_minutes`: an integer string, default `"5"`, where `"0"` means off.
- `MIN_PASSWORD_LENGTH = 8`. Passwords are used exactly as typed: never stripped, Unicode allowed.
- User-facing text, exactly: `"Incorrect password."`, `"Password must be at least 8 characters."`, `"Passwords don't match."`, `"Current password is incorrect."`
- While locked, `ChatApp.main_frame.winfo_ismapped()` is False.
- Run tests with `.venv/Scripts/python.exe -m pytest -q`.
- End state: `APP_VERSION = "1.3.0"`.

## Execution Rulings (pre-flight, 2026-12-07)

- **L-R1:** `LockScreen.stop()` cancels its timers, unbinds its `bind_all` sequences and destroys its frames. `ChatApp.close()` calls it; tests call it in teardown (the test Tk root is session-scoped).
- **L-R2:** The Lock Settings dialog lives in `chatter/lock_settings.py` (`LockSettingsDialog(tk.Toplevel)`), which keeps `app.py` near 300 lines.
- **L-R3:** Task 3 also fixes two leftovers from the cleanup's final review: at close, sends still queued after the join deadline are saved with status "failure"; and ChatApp removes its variable traces on close.

**Status:** ✅ Complete (2026-12-07). All 3 tasks passed review; the final review passed after one fix wave (`99464a4`, `ebe79b9`: focus goes back to the chat after unlock, README clarifications) and `a4f1c6e` (the synthetic keypad-Enter test is skipped on Windows, where Tk can't dispatch that event; physical keypad Enter arrives as Return). 171 tests passing, 12 skipped; the opt-in focus run passed 11 of 12, the 12th being that Windows-invalid test. Still to do by hand: Task 3 Step 5's manual launch check.

## Review Focus

1. **Enter in the password field** must unlock and must *not* trigger the window-level Enter→Send binding. Owned by Task 2 (`test_return_unlocks_without_reaching_window_binding`) and Task 3 (`test_enter_while_locked_does_not_send`).
2. **A half-typed message survives lock and unlock.** Owned by Task 2 (`test_content_state_preserved`).
3. **An existing user upgrading** sees the create-password view before any chat content. Owned by Task 3 (`test_upgrade_without_password_shows_create_view_first`).
4. **Idle lock firing while the Lock Settings dialog is open** also closes the dialog. Owned by Task 3 (`test_lock_closes_settings_dialog`).
5. **Messages that arrive while locked** are saved and visible after unlocking. Owned by Task 3 (`test_message_received_while_locked_visible_after_unlock`).

---

### Task 1: `auth.py`

**Files:** Create `chatter/auth.py`, `tests/test_auth.py`.

**Interfaces:**
- Produces: constants `MIN_PASSWORD_LENGTH = 8`, `PASSWORD_KEY = "lock_password_hash"`, `IDLE_KEY = "lock_idle_minutes"`, `DEFAULT_IDLE_MINUTES = 5`. Functions `hash_password(password: str) -> str`, `verify_password(password: str, stored: str | None) -> bool`, `validate_new_password(password: str, confirm: str) -> str | None` (the error text, or None) and `backoff_seconds(failures: int) -> int`.

- [x] **Step 1: Write the failing tests:**
  - `test_roundtrip`: `verify_password("correct horse", hash_password("correct horse"))` is True.
  - `test_wrong_password`: returns False.
  - `test_salted`: two hashes of the same password differ, and both verify.
  - `test_format`: the result starts with `"scrypt$16384$8$1$"` and has 6 `$`-separated parts.
  - `test_exact_unicode_and_whitespace`: `"  pässwörd 🔒  "` verifies, while `"pässwörd 🔒"` doesn't.
  - `test_malformed_stored_is_false_not_error`: `None`, `""`, `"garbage"`, `"scrypt$x"` and `"scrypt$16384$8$1$!!$!!"` all return False.
  - `test_validate`: `("short", "short")` → `"Password must be at least 8 characters."`; `("longenough", "different1")` → `"Passwords don't match."`; `("longenough", "longenough")` → None.
  - `test_backoff`: `[backoff_seconds(n) for n in range(1, 9)] == [1, 2, 4, 8, 16, 30, 30, 30]` and `backoff_seconds(0) == 0`.
- [x] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_auth.py -q`. Expected: FAIL (module missing).
- [x] **Step 3: Implement.** `verify_password` parses the stored parameters, recomputes with them and compares with `hmac.compare_digest`. Any parse or decode error returns False.
- [x] **Step 4: Run.** Expected: PASS.
- [x] **Step 5: Commit** `feat: scrypt password hashing for lock screen`

> **Done:** `60afeb9`, `6f4727b`. 103 tests passing. Added beyond the plan: tampered stored parameters (absurd n/r/p, non-ASCII digits, a 5000-digit value) return False without raising or exhausting memory; review caught the digit-length case.

### Task 2: `LockScreen`

**Files:** Create `chatter/lock_screen.py`, `tests/test_lock_screen.py`.

**Interfaces:**
- Consumes: `auth.*` (Task 1); `ChatStore.get_setting/set_setting` (cleanup plan).
- Produces: `class LockScreen(root: tk.Misc, content: tk.Widget, store: ChatStore, *, on_lock: Callable[[], None] | None = None)` with:
  - `start() -> None`: shows the create view if there's no stored hash, otherwise locks.
  - `lock() -> None`: idempotent. Calls `content.grid_remove()`, shows the lock frame, focuses the password entry and calls `on_lock()`.
  - `try_unlock(password: str) -> bool`: on success restores `content.grid()`, clears the entry and restarts the idle timer. On failure shows `"Incorrect password."` and disables the entry for `backoff_seconds(failures)`.
  - `create_password(password: str, confirm: str) -> str | None`: validates, stores the hash, unlocks and returns None, or returns the error text.
  - `change_password(current: str, new: str, confirm: str) -> str | None`: returns `"Current password is incorrect."` or a validation error, or stores the new hash and returns None.
  - `set_idle_minutes(minutes: float) -> None`: saves the setting and restarts the timer (fractions are allowed so tests can be fast).
  - `is_locked: bool` property.
- Views: the lock frame is centered in `root` at the same grid cell as `content`. It holds the title text (`APP_TITLE`), "Locked", a password entry (`show="•"`), an Unlock button and an error label. The create view has two entries and "Set Password". Return in an entry submits and returns `"break"`.
- Idle: `root.bind_all` on `<KeyPress>`, `<Motion>`, `<ButtonPress>` and `<MouseWheel>` with `add="+"` resets an `after()` timer; when it fires it calls `lock()`. No timer runs while locked or when idle is 0.

- [x] **Step 1: Write the failing tests** (`tk_root`, `store`, plus a `content` frame gridded in `tk_root` that holds a `tk.Text`):
  - `test_start_without_password_shows_create_view`: content isn't mapped and the create entries exist.
  - `test_create_password_unlocks_and_stores_hash`: returns None, `store.get_setting(PASSWORD_KEY)` starts with `"scrypt$"` and the content is mapped.
  - `test_create_password_errors_returned`: a short password gives the exact error text and stays locked.
  - `test_lock_hides_content_and_focuses_entry`: after `lock()`, content isn't mapped and `focus_get()` is the password entry.
  - `test_wrong_password_shows_error_and_backs_off`: `try_unlock("nope")` is False, the error label reads `"Incorrect password."` and the entry state is `"disabled"`; after pumping `update()` for 1.1 s it's `"normal"` again.
  - `test_right_password_unlocks`.
  - `test_lock_is_idempotent`: `lock()` twice, then one `try_unlock(right)` leaves it unlocked.
  - `test_content_state_preserved`: text typed into content's `tk.Text` before `lock()` is unchanged after unlocking.
  - `test_return_unlocks_without_reaching_window_binding`: with `tk_root.bind("<Return>", record)`, deiconify, `focus_force()`, type the password and press Return. It unlocks and `record` is empty.
  - `test_idle_locks`: `set_idle_minutes(0.002)` (120 ms), pump `update()` for up to 1 s, and `is_locked` becomes True.
  - `test_idle_zero_never_locks`: `set_idle_minutes(0)`, pump 300 ms, still unlocked.
  - `test_change_password`: the wrong current password gives the exact error; the right one gives None, and the new password unlocks while the old one doesn't.
- [x] **Step 2: Run.** Expected: FAIL (module missing).
- [x] **Step 3: Implement `LockScreen`.**
- [x] **Step 4: Run.** Expected: PASS.
- [x] **Step 5: Commit** `feat: LockScreen controller with idle lock and back-off`

> **Done:** `4d5f92e`, `ff836e1`, `6fd667b`. 128 tests passing (10 focus tests opt-in). Review hardened privacy: keypad Enter and Return on any lock-screen widget can't reach the app's Enter-to-Send; locking fails closed if storage errors (also at startup); Enter during a retry delay doesn't make the delay longer; corrupt idle settings fall back to 5 minutes; the idle delay is cached, so mouse moves don't hit the DB. `stop()` per L-R1. Test windows now open off-screen, and focus-grabbing tests need `PYCHATTER_FOCUS_TESTS=1` (commit `57f9b9a`).

### Task 3: Wire into `ChatApp`, settings dialog and docs

**Files:** Modify `chatter/app.py`, `pychatter.py`, `README.md`, `chatter/config.py`. Test: `tests/test_app_lock.py`.

**Interfaces:**
- Consumes: `LockScreen` (Task 2); `ChatApp.main_frame`, `ChatApp.root`, `ChatApp.send` (cleanup plan).
- Produces: `ChatApp.lock: LockScreen`; `ChatApp.open_lock_settings() -> tk.Toplevel`, a dialog with fields for current password, new password and confirm, an idle-minutes `Spinbox` (0–120) and Save, which reports errors in-dialog with the exact texts from Task 1/2.

- [x] **Step 1: Write the failing tests:**
  - `test_upgrade_without_password_shows_create_view_first`: a fresh store gives a `ChatApp` whose `main_frame` isn't mapped and which shows the create view.
  - `test_starts_locked_when_password_set`.
  - `test_ctrl_l_locks`: unlock, generate `<Control-l>` on root, and it's locked.
  - `test_lock_button_locks`: the header has a `"Lock"` button and invoking it locks.
  - `test_enter_while_locked_does_not_send`: stub `ChatApp.send`, lock, fire root `<Return>`, and the stub isn't called.
  - `test_lock_closes_settings_dialog`: after `open_lock_settings()` then `lock.lock()`, the dialog no longer exists (`winfo_exists() == 0`).
  - `test_message_received_while_locked_visible_after_unlock`: lock, deliver a message through `ChatServer`, pump; the DB has it; after unlocking the log text contains it.
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement.** Add the Lock button after Freeze and a "Lock Settings…" button after it. Bind Ctrl+L. In the window-level Enter handler, return early if `self.lock.is_locked`. Pass `on_lock` so locking destroys an open settings dialog. In `main()`, call `app.lock.start()` before `mainloop()`.
- [x] **Step 4: README:** add a "Lock screen" section covering what it does and doesn't protect (D1), Ctrl+L, idle setting and the forgotten-password command:
  `.venv\Scripts\python -c "import sqlite3; c=sqlite3.connect('chat_app.db'); c.execute(\"DELETE FROM settings WHERE key='lock_password_hash'\"); c.commit()"`
- [x] **Step 5:** Set `APP_VERSION = "1.3.0"`, run the full suite, and launch the app: create a password, lock with Ctrl+L, unlock with Enter, and set idle to 1 minute and let it lock.
- [x] **Step 6: Commit** `feat: lock screen in ChatApp; v1.3.0`

> **Done:** `b969c44`, `f8fe265`, `fe921be`. 167 tests passing (11 focus tests opt-in). Lock and Lock Settings… buttons, Ctrl+L, Enter guard and v1.3.0 are in. The Lock Settings dialog is in `lock_settings.py` (L-R2), and connection actions moved to `connections.py` to keep `app.py` at 295 lines. Review added: the window stays hidden until the lock is up at launch; a delete confirmed after the app has locked does nothing; sends still queued at close are saved as failures (L-R3). Step 5's manual launch is left for the user.

