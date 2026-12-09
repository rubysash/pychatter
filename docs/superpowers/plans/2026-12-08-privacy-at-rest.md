# Privacy at rest, Erase everything, auto-delete and keep (v2.6.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A copy of `chat_app.db` without the lock password no longer shows who you talk to or when; plus Erase
everything, per-contact auto-delete and "keep this message".

**Architecture:** Two HKDF sub-keys of the vault's data key: one seals each row's fields as one JSON blob (AAD =
table, row id, fingerprint), one makes keyed fingerprints so rows can be found without storing addresses
(`chatter/rows.py`). `ChatStore` moves to `connections2` / `messages2` / `seen2` with unchanged method signatures
and small caches. `chatter/upgrade.py` converts a 2.5 database at the first unlock (from the lock screen, so a
failure keeps the app locked). Keep, auto-delete (`chatter/auto_delete.py`, chunked on the Tk thread) and Erase sit
on top.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, `cryptography` (AESGCM, HKDF), sqlite3, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-08-privacy-at-rest-design.md`

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q`, the other order
  `.venv/Scripts/python.exe -m pytest tests/test_app_lock.py tests/test_app.py -q`,
  `.venv/Scripts/python.exe -m ruff check .` (110 cols). Windows, Git Bash; LF endings (pychatter.py is CRLF — leave
  it). Baseline: 562 passed, 14 skipped.
- **The user types at this machine while you work: every process can steal their focus.** Read and edit with file
  tools; batch each phase's commands into one Bash call (RED; GREEN; final full suite + other order + ruff; commit
  with `set -o pipefail`). Never set `PYCHATTER_FOCUS_TESTS=1`; never lift, focus or place a window on-screen
  (the test root sits at `+-32000+-32000`).
- Sub-keys: HKDF-SHA256 of the data key, `info` `b"pychatter:rows:v1"` (row encryption key) and
  `b"pychatter:index:v1"` (fingerprint key).
- Fingerprint = first 16 bytes of HMAC-SHA256(index key, `label|value`), hex (32 chars). Labels: `peer|<address>`,
  `conn|<key>`, `seen|<message id>`.
- Tables: `connections2 (id INTEGER PRIMARY KEY, fp TEXT UNIQUE, data TEXT)`,
  `messages2 (id INTEGER PRIMARY KEY, peer_fp TEXT, data TEXT)` + index on `peer_fp`,
  `seen2 (fp TEXT PRIMARY KEY, data TEXT)`, `settings` unchanged.
- Blob JSON keys — connections: `ip, port, color, nickname, password, old_password, send_salt` (base64),
  `pw_unreadable` (bool), `auto_delete_days` (int, 0 = Never; Task 6). Messages: `ts, ip, port, peer, dir, status,
  text` (null = unreadable), `payload` (base64 or null), `keep` (bool; Task 5). Seen: `at`. Missing keys read as
  their defaults.
- Rows display in save order (row id). No change to the wire format, network, lock-screen flow or relay plans.
- Auto-delete: per contact Never / 1–3650 days, default Never; Unknown senders setting (default Never); runs at
  unlock and every hour, also while locked; kept messages never; never blocks the window more than ~0.1 s.
- Exact text: `Couldn't secure your history: <error>. Free some disk space and unlock again.` ·
  `Auto-delete removed 12 old messages` (1 → `message`) · `Everything was erased.` · menu items `Auto-delete…`,
  `Erase everything…`, `Keep (never auto-delete)` · checkbox `Also change my lock password` · row `Unknown senders`
  · Delete Logs `…, including 3 kept messages?` · kept mark `★` in the theme's text colour.
- Erase keeps only the wrapped key and `lock_idle_minutes` in `settings`; forgotten-password reset (option A) keeps
  all settings but removes contacts too.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.6.0"` and README "Changes in 2.6.0" (Task 7).

## Review Focus

1. **Upgrading a real 2.5 database** (legacy contacts, IPv6 and hostnames, undecrypted frames, unreadable fields,
   NULL peers) → every value identical afterwards, nothing who/when readable in the file, retry of an undecrypted
   frame still works. Test in Task 4.
2. **Conversion failing half-way** (full disk) → nothing changed, the app stays locked with the message, the next
   unlock converts. Test in Task 4.
3. **The 1-second poll** → showing the same 100 messages again decrypts nothing new; contacts aren't re-decrypted
   every poll. Tests in Tasks 2 and 3.
4. **Auto-delete over a large history** → each step scans at most `AUTO_DELETE_BATCH` rows, kept messages survive,
   a deleted contact's messages follow Unknown senders, one notice per run. Test in Task 6.
5. **Erase while messages are arriving** → queued events dropped, nothing old left in the file or in memory, the old
   key opens nothing, the server is back on the default port. Test in Task 7.

---

### Task 1: Sub-keys, fingerprints and sealed rows

**Files:**
- Modify: `chatter/crypto.py`, `chatter/vault.py`, `tests/test_crypto.py`, `tests/test_vault.py`
- Create: `chatter/rows.py`, `tests/test_rows.py`

**Interfaces:**
- Produces: `crypto.hkdf(key: bytes, info: bytes, length: int = 32) -> bytes`; `Vault.subkey(info: bytes) -> bytes`;
  `rows.ROW_KEY_INFO`, `rows.INDEX_KEY_INFO`; `class RowCipher(vault: Vault)` with
  `fingerprint(label: str, value: str) -> str`, `seal(table: str, row_id: int, fp: str, data: dict) -> str`
  (`"r1:"` + base64 of `crypto.seal`, AAD `f"{table}|{row_id}|{fp}"`, compact JSON, `ensure_ascii=False`),
  `open(table: str, row_id: int, fp: str, blob: str | None) -> dict | None` (None on any failure: wrong key or AAD,
  tampering, bad prefix/base64/JSON, not a dict). `seen2` rows use `row_id = 0`.

- [ ] **Step 1: Write failing tests:** `hkdf` deterministic, 32 bytes, differs per `info`; `Vault.subkey` ≠ the data
  key and differs per label; fingerprint 32 hex chars, stable for one vault, different for another vault and for
  `peer`/`conn` with the same value; `seal`→`open` round trip with emoji text and nested values; `open` → None for
  another table, row id, fp, vault, a flipped byte, `None`, `"r1:@@"`; the blob doesn't contain the plaintext.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_crypto.py tests/test_vault.py tests/test_rows.py -q` → FAIL.
- [ ] **Step 3: Implement** (`cryptography.hazmat.primitives.kdf.hkdf.HKDF`, salt None; `hmac.new(..., sha256)`).
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(crypto): row sub-keys, fingerprints and sealed rows`.

### Task 2: Contacts and seen ids in sealed rows

**Files:**
- Modify: `chatter/storage.py`, `chatter/lock_screen.py`, `tests/test_storage.py`, `tests/test_lock_screen.py`

**Interfaces:**
- Consumes: Task 1 `RowCipher`.
- Produces: `ChatStore.vault` becomes a property whose setter builds `self._rows: RowCipher | None` and clears every
  cache. `init_schema()` creates `connections2`, `seen2` and `settings` (no longer the old `connections` /
  `seen_ids`). All connection and seen-id methods keep their signatures; lookups use `conn|<format_key(ip, port)>`
  and `seen|<id>` fingerprints. Decrypted contacts are cached (`self._contacts`), dropped on every contact write.
  Locked: reads return `[]` / `None` / `False`, writes raise `RuntimeError("database is locked")`. A blob that
  won't open is skipped. `password_unreadable` comes from the blob's `pw_unreadable`; `set_password` clears it.
  `prune_seen(before)` decrypts each `at` (the table holds about 30 days of ids) and also removes rows that won't
  open.
  `reset_encrypted_data()` deletes all `connections2` and `seen2` rows (contacts are lost, option A) and keeps
  every setting except the wrapped key. `RESET_WARNING` says contacts are deleted too:
  `"Resetting permanently deletes all contacts, chat history, nicknames and connection passwords. They cannot be
  recovered.\n\nType RESET to continue."`

- [ ] **Step 1: Write failing tests** (update the existing connection, seen-id and reset tests that read the old
  tables through `raw()`):
  - `test_contacts_not_readable_on_disk`: save `1.2.3.4:6443` nicknamed "Alice" with a password, `add_seen("m-1",
    "2026-01-01 00:00:01")`, VACUUM → the file's bytes contain none of `1.2.3.4`, `Alice`, `#FF7B72`, `m-1`,
    `2026-01-01`.
  - `test_contact_blob_bound_to_its_row`: copy one row's `data` onto another with `raw()` → that contact is skipped,
    the other still reads.
  - `test_contacts_not_redecrypted_every_call` (**Review Focus 3**): spy on `RowCipher.open`; a second
    `connections()` opens nothing; after `set_nickname` it opens again.
  - `test_legacy_key_kept_as_saved`: `save_connection("MyPC", 70000, ...)` → `endpoint("MyPC:70000") == ("MyPC", 70000)`.
  - `test_reset_removes_contacts_keeps_settings`: theme setting survives; `connections() == []` after a new vault.
  - lock screen: the reset prompt text contains "contacts".
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py tests/test_lock_screen.py -q` → FAIL.
- [ ] **Step 3: Implement.** Writes run in one transaction: find the row by fp; insert `(fp, '')` to get an id if
  new; then write the sealed blob with that id.
- [ ] **Step 4: Run** → PASS; full suite, other order, ruff → PASS.
- [ ] **Step 5: Commit** `feat(storage): contacts and seen ids in sealed rows`.

### Task 3: Messages in sealed rows

**Files:**
- Modify: `chatter/storage.py`, `tests/test_storage.py`, `tests/test_app.py` (order expectations only)

**Interfaces:**
- Consumes: Task 2's `vault` property and caches.
- Produces: `messages2`; every message method keeps its signature. `peer_fp` = fingerprint `peer|<msg.peer or
  msg.ip>`; "newest N" and search use row-id order. `view_version(peer) -> tuple[int, int, int]` becomes
  `(max id, row count, self._generation)`; `_generation` goes up on `resolve_message`, `delete_message` and (later)
  `set_keep` / expired deletes. Decrypted messages cached by id (`MESSAGE_CACHE_SIZE = 5000`, oldest dropped),
  entries removed when their row changes. Unreadable text (blob `text` null) shows as `UNREADABLE_TEXT` and never
  matches a search. `resolve_message` re-seals the row with the new port/peer/text, status `success`, no payload,
  and updates `peer_fp`. `reset_encrypted_data()` also deletes every `messages2` row.

- [ ] **Step 1: Write failing tests** (update the tests that read `messages` through `raw()` or assert timestamp order):
  - `test_messages_not_readable_on_disk`: an incoming, an outgoing and an undecrypted message (payload
    `b"FRAME-BYTES"`) → after VACUUM the file contains none of the IP, peer, timestamp, text, `FRAME-BYTES`.
  - `test_messages_in_save_order`: save `ts 00:00:05` then `ts 00:00:01` → `messages()` returns them in that order.
  - `test_messages_not_redecrypted_every_poll` (**Review Focus 3**): spy on `RowCipher.open`; `messages(limit=100)`
    twice over 100 rows → the second call opens 0; one new message → opens 1.
  - `test_view_version_changes_on_resolve_and_delete` (generation) and `test_message_blob_bound_to_its_row`.
  - Existing search, undecrypted, resolve, delete-for-peer and IPv6 tests pass.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py -q` → FAIL.
- [ ] **Step 3: Implement** (same insert-then-seal pattern as Task 2).
- [ ] **Step 4: Run** → PASS; full suite, other order, ruff → PASS.
- [ ] **Step 5: Commit** `feat(storage): messages in sealed rows`.

### Task 4: Convert a 2.5 database at the first unlock

**Files:**
- Create: `chatter/upgrade.py`, `tests/legacy_db.py`, `tests/test_upgrade.py`
- Modify: `chatter/storage.py`, `chatter/lock_screen.py`, `chatter/app.py`, `tests/test_lock_screen.py`,
  `tests/test_app_lock.py`

**Interfaces:**
- Consumes: Tasks 2–3 sealing.
- Produces: `upgrade.needs_upgrade(db_path: Path) -> bool` (any of the old `connections`, `messages`, `seen_ids`
  tables exists); `upgrade.UpgradeError(Exception)`; `ChatStore.open(vault: Vault) -> str | None` — sets the
  vault, converts if needed and returns a notice for the log (`UPGRADED = "Your history is now encrypted on
  disk."`, or `UPGRADE_SCRUB` with the VACUUM error when only the scrub failed), None when nothing was converted;
  on failure it leaves `vault` None and raises `UpgradeError`. `LockScreen.try_unlock` and `create_password` open
  the store with `store.open` (on the first open only); during a conversion the lock view's message line shows
  `"Securing your history…"`; on `UpgradeError` it shows `UPGRADE_FAILED.format(error=e)` and stays locked, without
  counting a failed attempt or starting the back-off. `LockScreen.take_notice() -> str | None`; `ChatApp._on_unlock`
  appends it to the log after the first redraw. Tests that assign `store.vault` directly keep working.
- Conversion rules: old AAD helpers (`_conn_aad`, `_msg_aad`) move to `upgrade.py`; messages are written in the old
  display order (`timestamp, id`), so row-id order shows the same history; a NULL peer becomes the ip (this replaces
  `init_schema`'s peer fill); unreadable nickname / old password → `""`; unreadable password → `password ""`,
  `pw_unreadable true`; unreadable text → `text null`; unreadable payload → `null`; NULL status → `success`;
  duplicate contact keys → the first by id. Everything in one transaction with `PRAGMA secure_delete = ON`, the old
  tables dropped inside it; VACUUM after the commit.

- [ ] **Step 1: Write failing tests.** `tests/legacy_db.py` writes the 2.5 schema and rows on its own (its own copy
  of the old AAD format and `Vault.encrypt`), never through `chatter.upgrade`.
  - `test_upgrade_keeps_every_value` (**Review Focus 1**): contacts `1.2.3.4:6443` (nickname, password, old
    password, salt), `[2001:db8::1]:6443`, `example.org:7000`, legacy `MyPC:70000`, one with a garbage password;
    messages in / out / failure / unencrypted / undecrypted-with-payload / garbage text / NULL peer; two seen ids
    → `open()` returns `UPGRADED`; `connections()`, `messages(limit=1000)`, `is_seen`, `prune_seen` give exactly
    the expected values in the old order; the old tables are gone; the file contains none of the addresses,
    hostnames, nicknames or timestamps; `resolve_message` on the converted undecrypted row works.
  - `test_upgrade_failure_changes_nothing` (**Review Focus 2**): make `RowCipher.seal` raise
    `sqlite3.OperationalError("disk full")` on its 5th call → `UpgradeError`, `store.vault is None`, old tables and
    rows identical, no `*2` rows; the next `open()` converts.
  - lock screen: unlocking a legacy database unlocks and `take_notice() == UPGRADED`; a failing conversion keeps it
    locked with `"Couldn't secure your history: disk full. Free some disk space and unlock again."`, the entry
    still enabled; `create_password` on a 2.5 post-reset database (contacts with only ip/port/color, no wrapped key)
    converts those contacts.
  - app: after unlocking a legacy database the log shows the notice.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_upgrade.py tests/test_lock_screen.py tests/test_app_lock.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite, other order, ruff → PASS.
- [ ] **Step 5: Commit** `feat(storage): convert 2.5 history to sealed rows at unlock`.

### Task 5: Keep a message

**Files:**
- Modify: `chatter/storage.py`, `chatter/log_view.py`, `chatter/app.py`, `tests/test_storage.py`,
  `tests/test_log_view.py`, `tests/test_app.py`

**Interfaces:**
- Produces: `Message.keep: bool = False` (blob `keep`); `ChatStore.set_keep(msg_id: int, keep: bool) -> None`
  (re-seals, bumps the generation; missing or unreadable row → no-op); `ChatStore.count_kept(peer: str) -> int`;
  `LogView(..., on_keep: Callable[[Message, bool], None] | None = None)`, `LogView.message_menu(message: Message) ->
  tk.Menu` (one checkbutton `KEEP_LABEL = "Keep (never auto-delete)"`), opened on `<Button-3>` over a message with
  `tk_popup` + `grab_release` as `ConnectionList` does; `KEEP_MARK = "★ "` before the arrow and name, tag `keep`
  in `palette.fg`; the redraw key includes each message's keep flag. `ChatApp.set_keep(message, keep)` saves and
  refreshes. Delete Logs asks
  `f"Are you sure you want to delete all logs for {label}, including {n} kept message{'' if n == 1 else 's'}?"`
  when `n > 0` (the old question otherwise).

- [ ] **Step 1: Write failing tests:** keep round trip and generation change; `count_kept` per peer; kept line starts
  with `★` and its tag's foreground is the palette text colour, unkept has no mark; toggling keep redraws;
  `message_menu` checkbutton reflects `keep` and invoking it calls `on_keep(message, True)`; Delete Logs question
  with 3 kept (`dialogs` fixture) and without; a kept message found by the log search still shows `★`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py tests/test_log_view.py tests/test_app.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite, other order, ruff → PASS.
- [ ] **Step 5: Commit** `feat(ui): keep messages from auto-delete`.

### Task 6: Auto-delete

**Files:**
- Create: `chatter/auto_delete.py`, `chatter/auto_delete_dialog.py`, `tests/test_auto_delete.py`,
  `tests/test_auto_delete_dialog.py`
- Modify: `chatter/storage.py`, `chatter/connection_list.py`, `chatter/menus.py`, `chatter/app.py`,
  `tests/test_storage.py`, `tests/test_connection_list.py`, `tests/test_menus.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: Task 5 `Message.keep`.
- Produces:
  - `TIME_FORMAT` moves from `chatter/app.py` to `chatter/config.py` (app imports it from there; storage can't
    import app).
  - `Connection.auto_delete_days: int = 0`; `MAX_AUTO_DELETE_DAYS = 3650`; `AUTO_DELETE_UNKNOWN_KEY =
    "auto_delete_unknown_days"` (plain setting); `AUTO_DELETE_BATCH = 1000`.
  - `ChatStore.set_auto_delete(ip: str, port: int, days: int) -> None`; `unknown_auto_delete_days() -> int`;
    `set_unknown_auto_delete_days(days: int) -> None`.
  - `ChatStore.delete_expired(now: datetime.datetime, after_id: int = 0, batch: int = AUTO_DELETE_BATCH) ->
    tuple[int | None, int]`: looks at up to `batch` rows with `id > after_id` in id order and deletes those older
    than their rule's days (`ts < (now - days).strftime(TIME_FORMAT)`), except kept ones, rows whose `ts` doesn't
    parse, and blobs that won't open; returns (last id looked at, or None when no rows are left, number deleted).
    Rule (spec detail 2): the contact whose key is `format_key(peer, port)`, else the first contact by id with that
    address, else Unknown senders. Deletes run with `secure_delete` on.
  - `auto_delete.AUTO_DELETE_INTERVAL_MS = 3_600_000`; `auto_delete.removed_notice(n: int) -> str`;
    `class AutoDelete(root, store, on_done: Callable[[int], None])` with `start()` (run now, then every interval),
    `run()` (no-op while a run is in progress; each `delete_expired` step is scheduled with `root.after(0, ...)`;
    calls `on_done(total)` once at the end), `stop()`.
  - `ContactAutoDeleteDialog(master, name: str, days: int, on_save: Callable[[int], None])` and
    `AutoDeleteDialog(master, contacts: list[tuple[str, str, int]], unknown_days: int,
    on_save: Callable[[dict[str, int], int], None])` (key, name, days rows; an `Unknown senders` row; a `Set all to`
    spinbox + button that fills every row, Unknown senders included). Spinboxes 0–3650 with the hint `0 = never`
    (like the idle minutes); Save refuses anything else with
    `AUTO_DELETE_ERROR = "Days must be a whole number from 0 (never) to 3650."` and closes on success.
  - `ConnectionList(..., on_auto_delete: Callable[[str], None] | None)`: menu item `Auto-delete…` after
    `Set Password…`. `SettingsMenu(..., on_auto_delete)`: `Auto-delete…` after `Lock Settings…`.
  - `ChatApp.auto_delete` started at the first unlock (after `_on_unlock`'s redraw), stopped by `_on_reset` and
    `close()`; `ChatApp.open_contact_auto_delete(key)` / `open_auto_delete()` return None while locked; saving runs
    `auto_delete.run()`; `on_done(n > 0)` refreshes (unless frozen) and appends `removed_notice(n)`.

- [ ] **Step 1: Write failing tests:**
  - `test_delete_expired_rules`: contact A 7 days, contact B Never, Unknown senders 30 days; messages 10 and 3 days
    old for each, plus a 40-day-old one from an unknown IP and one from a deleted contact → exactly A's 10-day,
    the unknown 40-day and the deleted contact's (Unknown rule) go; a kept 10-day A message stays; a row with
    `ts "yesterday"` stays.
  - `test_delete_expired_bounded_batches` (**Review Focus 4**): 2500 old rows, `batch=1000` → three calls
    (ids advance, last returns None), each looks at ≤ 1000 rows (spy on `RowCipher.open`), all deleted.
  - `AutoDelete`: one run over several batches calls `on_done` once with the total; `run()` during a run does
    nothing; `start()` schedules the next run after `AUTO_DELETE_INTERVAL_MS`; `stop()` cancels.
    `removed_notice(12) == "Auto-delete removed 12 old messages"`, `removed_notice(1)` ends in `message`.
  - Dialogs: validation (`-1`, `3651`, `x` → error, nothing saved), Set all fills every row, Save passes the values.
  - Menus: the two `Auto-delete…` entries exist; app: unlocking starts the runner, `_on_reset` stops it, open_* is
    None while locked, a run that deleted something adds the notice.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py tests/test_auto_delete.py tests/test_auto_delete_dialog.py tests/test_connection_list.py tests/test_menus.py tests/test_app.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite, other order, ruff → PASS.
- [ ] **Step 5: Commit** `feat: auto-delete old messages per contact`.

### Task 7: Erase everything; docs and v2.6.0

**Files:**
- Create: `chatter/erase_dialog.py`, `tests/test_erase_dialog.py`
- Modify: `chatter/storage.py`, `chatter/resolver.py`, `chatter/menus.py`, `chatter/app.py`, `chatter/config.py`,
  `README.md`, `tests/test_storage.py`, `tests/test_resolver.py`, `tests/test_menus.py`, `tests/test_app.py`

**Interfaces:**
- Produces:
  - `ChatStore.erase_everything(new_vault: Vault, wrapped: str) -> None`: one transaction with `secure_delete` on:
    delete every `connections2`, `messages2`, `seen2` row, drop any old-format table, delete every setting except
    `DB_KEY_SETTING` and `auth.IDLE_KEY`, store `wrapped`; then `self.vault = new_vault`; then VACUUM (a failure
    there raises `ResetScrubError`; a failure before the commit changes nothing).
  - `storage.delete_v1_backups(db_path: Path) -> list[str]`: removes `chat_app-v1-unencrypted*.db` next to the
    database; returns a description per file it couldn't remove.
  - `Resolver.forget() -> None`: drops every cached answer.
  - `EraseDialog(master, on_erase: Callable[[str, str, str], str | None], v1_present: bool)`: what is erased
    (contacts, history, saved passwords, settings, and the old unencrypted v1 backup when present), what stays (the
    lock password), one line that on SSDs fragments of old data can survive inside the drive but can't be read
    without the destroyed key, a lock-password field, an `Also change my lock password` checkbox that shows new /
    confirm fields, an error line and a red `Erase` button (`bootstyle="danger"`). It closes when `on_erase` returns
    None and shows the returned text otherwise.
  - `SettingsMenu(..., on_erase)`: `Erase everything…` after `Auto-delete…`. `ChatApp.open_erase()` returns None
    while locked.
  - `ChatApp.erase_everything(password: str, new_password: str = "", confirm: str = "") -> str | None`: locked →
    returns `""`, nothing done; wrong password → `INCORRECT`; with a new password, `crypto.validate_password`'s error;
    then `Vault.create(new_password or password)`; stop the auto-delete runner and the server; `events.forget_sends()`;
    `store.erase_everything`; `delete_v1_backups`; clear the key ring, `resolver.forget()`, the log, the list, both
    search boxes, the draft / Up history (`message_input.forget()`), the recipient; start the server (the saved
    port is gone, so the default port) and the runner; log `"Everything was erased."` plus any scrub or v1 problem.
    Theme, fonts and divider keep their look until the next start (they are no longer saved).
  - `APP_VERSION = "2.6.0"`.

- [ ] **Step 1: Write failing tests:**
  - store: after `erase_everything` no contacts / messages / seen ids, settings are exactly the new wrapped key and
    the idle minutes, the file contains none of the old addresses, nicknames or timestamps, and the old vault can't
    open the new wrapped key's rows (new key ≠ old key; `Vault.unlock(password, new_setting)` works);
    `delete_v1_backups` removes `chat_app-v1-unencrypted.db` and `-2.db` and leaves `chat_app.db`.
  - app (`test_erase_while_receiving`, **Review Focus 5**): a received event queued but not drained, a contact, a
    search typed, a draft → `erase_everything(TEST_PW)` returns None; draining saves nothing; list, log search,
    draft, target empty; the log shows `Everything was erased.`; the server runs on `DEFAULT_PORT`.
  - app: wrong password → `"Incorrect password."` and nothing changed; `new_password` given → the new password
    unlocks the stored key and the old one doesn't; `open_erase()` is None while locked.
  - dialog: the v1 line appears only with `v1_present`; the checkbox shows the extra fields; an error from
    `on_erase` is shown and the dialog stays.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py tests/test_erase_dialog.py tests/test_resolver.py tests/test_menus.py tests/test_app.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Docs.** README: the Privacy section says what is encrypted on disk now (contacts, times, directions,
  addresses, ports, colours, seen ids) and what still shows (how many rows, rough sizes, which rows share an
  unnamed contact); Erase everything, auto-delete, keep; the reset wording (contacts are removed too); "Changes in
  2.6.0"; "Working now"; "What's next" starts with file transfer. Wrap ~110 cols.
- [ ] **Step 5: Run** touched tests, full suite, other order, ruff → PASS.
- [ ] **Step 6: Commit** `feat: erase everything` and `docs: v2.6.0`.
