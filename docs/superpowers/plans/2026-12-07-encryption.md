# Encryption (v2.0.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Encrypt chat history at rest under the lock password and messages on the wire under an optional per-connection password, failing gracefully, with a flashing "not encrypted" warning and an All Logs Combined row.

**Architecture:** A random data key, wrapped by scrypt(lock password), encrypts sensitive SQLite columns (`Vault`). Each message to a connection with a password is AES-GCM sealed with scrypt(connection password, salt) in a `PCE2` frame. Network threads never touch the DB: a thread-safe `KeyRing` snapshot of connection passwords does sealing/opening off the Tk thread; replay checks and saving stay on the Tk thread.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, SQLite, `cryptography` (AESGCM), `hashlib.scrypt`, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-07-encryption-design.md` (read it first; this plan argues from it).

## Global Constraints

- Run everything with the venv: `.venv/Scripts/python.exe -m pytest -q`, `.venv/Scripts/python.exe -m ruff check .` (line length 110).
- AEAD AES-256-GCM, 12-byte random nonce, 16-byte tag. KDF scrypt n=2^15, r=8, p=1, 32-byte key, 16-byte salt.
- DB field format `"e1:" + base64(nonce ‖ ct‖tag)`; AAD `connections.<col>|<ip>:<port>` and `messages.<col>|<timestamp>|<ip>:<port>|<direction>`.
- Wire frame `b"PCE2" ‖ salt(16) ‖ nonce(12) ‖ ct‖tag`, AAD `b"PCE2" ‖ salt`; plaintext JSON `{"v": 2, "id": "<32 hex>", "ts": <unix s>, "text": "..."}`; anything not starting with `PCE2` is plain text.
- Password rules (lock and connection): ≥ 12 chars, printable ASCII 0x20–0x7E, ≥ 1 upper, 1 lower, 1 digit, 1 `string.punctuation`; space allowed, not a symbol.
- Exact copy: `[invalid decryption, right-click the user]`, `[invalid decryption, add this IP as a connection]`, `  (not encrypted)` (two leading spaces), `All chats encrypted`, `Some chats NOT encrypted`, `All Logs Combined`, `Ignored a repeated message from <name>`, `Ignored an old (replayed?) message from <name>`, `Can't read the saved password for <name>: right-click the user and set it again`.
- Flash period 2 s on / 2 s off, one shared timer. Replay window / seen-id pruning 30 days.
- Threading rule (existing): server handler and send worker threads never touch Tk or the DB.
- `APP_VERSION = "2.0.0"`; README gets "Changes in 2.0.0". No v1 migration: a v1 DB is renamed to `chat_app-v1-unencrypted.db`, never deleted.
- Tests set `chatter.crypto.KDF_N = 2**10` (autouse fixture) so scrypt stays fast. Wrapped keys store their N; wire frames use the current `KDF_N` on both sides.

## Review Focus

1. **Garbage or truncated `PCE2` frame** (e.g. `b"PCE2abc"`) from any IP → saved as undecrypted, no exception in the handler thread. Test in Task 3.
2. **Two connections on one IP with different passwords** → the frame is attributed to the connection whose password opens it (not the first by id). Test in Task 3.
3. **Plain bytes that aren't UTF-8** → shown with replacement characters, as today. Test in Task 4.
4. **Non-ASCII password typed in Set Password** (e.g. `Pässword-1234`) → rejected with the ASCII message, nothing saved. Test in Task 8.
5. **Locking while Set Password is open** → the dialog closes (it is opened through `Dialogs`). Test in Task 9.

---

### Task 1: Crypto primitives and password rules

**Files:**
- Create: `chatter/crypto.py`, `tests/test_crypto.py`
- Modify: `requirements.txt` (add `cryptography==51.0.1`), `requirements-dev.txt` (drop its `cryptography` line; it comes via `-r requirements.txt`), `tests/conftest.py`

**Interfaces:**
- Produces:
  - `KDF_N: int = 2**15`, `KDF_R = 8`, `KDF_P = 1`, `SALT_LEN = 16`, `NONCE_LEN = 12`
  - `class DecryptionError(Exception)`
  - `derive_key(password: str, salt: bytes, n: int | None = None) -> bytes` (n defaults to current `KDF_N`)
  - `seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes` (nonce ‖ ct‖tag)
  - `open_(key: bytes, blob: bytes, aad: bytes) -> bytes` (any failure → `DecryptionError`)
  - `validate_password(password: str, confirm: str) -> str | None`, messages:
    `PW_TOO_SHORT = "Password must be at least 12 characters."`,
    `PW_NOT_ASCII = "Use only plain keyboard characters (printable ASCII)."`,
    `PW_CLASSES = "Password needs an uppercase letter, a lowercase letter, a number and a symbol."`,
    `PW_MISMATCH = "Passwords don't match."` — checked in that order.
  - conftest autouse fixture `fast_kdf` that monkeypatches `chatter.crypto.KDF_N` to `2**10`.

- [ ] **Step 1: Write failing tests** in `tests/test_crypto.py`:
  - `test_seal_open_roundtrip`: `open_(k, seal(k, b"hi", b"a"), b"a") == b"hi"`; two seals of the same input differ.
  - `test_open_rejects_wrong_key_aad_and_garbage`: wrong key, wrong aad, `b""`, `b"short"`, a flipped byte → each raises `DecryptionError`.
  - `test_derive_key_deterministic_and_salted`: same (pw, salt) → same 32 bytes; different salt → different.
  - `test_validate_password` parametrized: `"Short-1a"`→PW_TOO_SHORT; `"Pässword-12345"`→PW_NOT_ASCII; `"alllowercase-123"`→PW_CLASSES; `"NoSymbols12345"`→PW_CLASSES; `"Has Space 12a"`→PW_CLASSES (space isn't a symbol); `("Good-Password-1", "other")`→PW_MISMATCH; `"Good-Password-1"`→None; `"Good Password-1"`→None.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_crypto.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement `chatter/crypto.py`** with `cryptography.hazmat.primitives.ciphers.aead.AESGCM` and `hashlib.scrypt` (`maxmem=64 * 1024 * 1024`). Catch `cryptography.exceptions.InvalidTag` and `ValueError` into `DecryptionError`. Add the `fast_kdf` fixture to `tests/conftest.py`.
- [ ] **Step 4: Run** the tests → PASS; ruff clean.
- [ ] **Step 5: Commit** `feat(crypto): AES-GCM/scrypt primitives and password rules`.

### Task 2: Vault (data key wrapped by the lock password)

**Files:**
- Create: `chatter/vault.py`, `tests/test_vault.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `DB_KEY_SETTING = "db_key"`
  - `class Vault`: `Vault(key: bytes)`; `@classmethod create(cls, password: str) -> tuple["Vault", str]` (random 32-byte key; returns the setting string `scrypt$n$r$p$<salt b64>$<wrapped b64>`); `@classmethod unlock(cls, password: str, setting: str | None) -> "Vault | None"` (None for wrong password, missing or malformed setting; validate n is a power of two in 2..2^20 and 1 ≤ r,p ≤ 16 before deriving, like `auth._params_ok`); `wrap(self, password: str) -> str` (same key, new salt); `encrypt(self, plaintext: str | bytes, aad: bytes) -> str` (`"e1:"…`); `decrypt(self, field: str, aad: bytes) -> bytes` (raises `DecryptionError` for a missing prefix, bad base64 or bad tag).

- [ ] **Step 1: Write failing tests**: `test_create_then_unlock`; `test_wrong_password_and_bad_settings_return_none` (wrong pw, `None`, `""`, `"scrypt$3$8$1$x$y"`, `"scrypt$1024$99$1$..."`); `test_wrap_keeps_same_key` (data encrypted before `wrap(new)` decrypts after `unlock(new, wrapped)`; old password no longer unlocks the new setting); `test_field_roundtrip_and_aad_binding` (decrypt with other aad raises); `test_decrypt_rejects_plain_and_garbage` (`"hello"`, `"e1:!!!"`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `chatter/vault.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(vault): data key wrapped by the lock password`.

### Task 3: Wire frames and the thread-safe KeyRing

**Files:**
- Create: `chatter/wire.py`, `chatter/keyring.py`, `tests/test_wire.py`, `tests/test_keyring.py`

**Interfaces:**
- Consumes: Task 1; `storage.Connection` fields added in Task 5 (`password`, `old_password`, `send_salt`, `password_unreadable`) — define the KeyRing against duck-typed objects with those attributes and the existing `ip`, `port`, `key`.
- Produces:
  - `wire.MAGIC = b"PCE2"`, `wire.MAX_AGE_SECONDS = 30 * 86400`
  - `class wire.KeyCache`: thread-safe; `get(password: str, salt: bytes) -> bytes` (derive once per (password, salt)).
  - `wire.is_sealed(data: bytes) -> bool`
  - `wire.seal_message(text: str, password: str, salt: bytes, cache: KeyCache, msg_id: str, ts: int) -> bytes`
  - `@dataclass(frozen=True) wire.Candidate(conn_key: str, password: str, is_old: bool)`
  - `@dataclass(frozen=True) wire.Opened(conn_key: str, used_old: bool, msg_id: str, ts: int, text: str)`
  - `wire.open_message(data: bytes, candidates: list[Candidate], cache: KeyCache) -> Opened | None` (tries in order; None if none opens or the JSON is malformed / `v != 2`)
  - `@dataclass(frozen=True) keyring.Decoded(status: Literal["success", "undecrypted", "unencrypted", "too_old"], text: str, conn_key: str | None, msg_id: str | None, used_old: bool = False)`
  - `class keyring.KeyRing`: `update(connections: list) -> None`; `encode(conn_key: str, text: str) -> tuple[bytes, str | None]` (sealed + new id when the connection has a readable password, else UTF-8 plain + None; never called for `password_unreadable` — app blocks that); `decode(ip: str, data: bytes, now: float) -> Decoded`; `has_unreadable(conn_key: str) -> bool`. Candidates for an IP: every connection with that IP, current passwords first (by id order), then old passwords. Plain data from an IP with any password → `"unencrypted"`; sealed that opens with `ts < now - MAX_AGE_SECONDS` → `"too_old"`; sealed that doesn't open → `"undecrypted"` with `text=""`; `"success"` sets `conn_key` to the opener. Plain text decodes UTF-8 with `errors="replace"`.

- [ ] **Step 1: Write failing tests** (`test_wire.py`): seal/open roundtrip returns the same text, id and ts; `test_open_tries_candidates_in_order` (wrong first, right second → that conn_key, `used_old` from the candidate); `test_truncated_and_garbage_frames_return_none` (`b"PCE2"`, `b"PCE2abc"`, valid header + random bytes) — **Review Focus 1**; `test_key_cache_derives_once` (monkeypatch `crypto.derive_key` counter: two seals with same salt → 1 call).
  (`test_keyring.py`, using a small `SimpleNamespace` connection factory): encode plain vs sealed; `test_decode_statuses` covering all four statuses; `test_two_connections_same_ip_attributed_to_opener` — **Review Focus 1/2** (conns `10.0.0.1:5000` pw A and `10.0.0.1:6000` pw B; frame sealed with B → `conn_key == "10.0.0.1:6000"`); `test_old_password_opens_with_used_old`; `test_update_from_another_thread_is_safe` (update in a thread while decoding in a loop; no exception).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** both modules. `seal_message` uses `crypto.KDF_N` at seal time and the receiver derives with the same constant (both peers run the same release; tests patch it globally).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(wire): PCE2 frames and thread-safe KeyRing`.

### Task 4: Bytes on the network; messaging seals and opens off the Tk thread

**Files:**
- Modify: `chatter/network.py`, `chatter/messaging.py`, `tests/test_network.py`, `tests/test_messaging.py`

**Interfaces:**
- Consumes: Task 3 `KeyRing`, `Decoded`.
- Produces:
  - `network.send_message(ip: str, port: int, data: bytes, timeout: float = 5.0) -> None`
  - `ChatServer(on_message: Callable[[str, int, bytes], None], on_error)`; `_handle` passes raw bytes (no decode; empty payload still ignored).
  - `MessageEvents(keyring: KeyRing)`. Events: `("received", Message, Decoded)`, `("sent", Message, msg_id: str | None)`, `("send_failed", Message, error)`, `("server_error", text)`.
  - `received(ip, port, data: bytes)`: decode via `keyring.decode(ip, data, time.time())`; the `Message` gets `status = decoded.status` (`"too_old"` too — the app drops it), `text = decoded.text`, `port = int(conn_key port)` when `success`, else the source port, and `payload = data` when `undecrypted`.
  - Worker `_send`: `data, msg_id = keyring.encode(f"{ip}:{port}", text)` then `send_message(ip, port, data)`. An encode error is reported as `send_failed`.

- [ ] **Step 1: Update tests**: existing messaging tests construct `MessageEvents(KeyRing())` and assert on bytes (`calls == [("1.2.3.4", 5555, b"hi")]`); network tests send/receive bytes. Add `test_received_plain_non_utf8_replaced` (**Review Focus 3**: `b"caf\xe9"` → text `"caf�"`, status success); `test_received_sealed_with_known_password` (KeyRing with one connection; sealed frame → `("received", msg, decoded)` with text and `msg.port` = the connection's port); `test_send_to_password_connection_is_sealed` (captured bytes start with `b"PCE2"`, event carries a 32-hex id).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests/test_network.py tests/test_messaging.py` → PASS. In this task `ChatApp.__init__` just passes a fresh `KeyRing()` so the app still runs; the full suite should stay green.
- [ ] **Step 5: Commit** `feat(network): bytes on the wire; seal/open in worker threads`.

### Task 5: Storage v2 — encrypted columns, passwords, undecrypted messages, seen ids, reset, v1 set-aside

**Files:**
- Modify: `chatter/storage.py`, `tests/conftest.py`, `tests/test_storage.py`

**Interfaces:**
- Consumes: Task 2 `Vault`.
- Produces:
  - Schema (fresh DBs only, no migration): `connections(id, ip, port, color, nickname TEXT, password TEXT, old_password TEXT, send_salt BLOB, UNIQUE(ip, port))`; `messages(id, timestamp, ip, port, message TEXT, delivery_status TEXT DEFAULT 'success', direction TEXT NOT NULL DEFAULT 'in', payload TEXT)`; `settings`; `seen_ids(id TEXT PRIMARY KEY, at TEXT)`. Drop the v1.1 `direction` backfill code and its tests.
  - `Connection(ip, port, color, nickname="", password="", old_password="", send_salt=b"", password_unreadable=False)`; properties `key`, `name`, `encrypted -> bool` (`bool(password) and not password_unreadable`).
  - `Message(..., status: str = "success", id=None, payload: bytes | None = None)`; statuses: `success`, `failure`, `undecrypted`, `unencrypted`.
  - `ChatStore.vault: Vault | None` (public attribute, default None). Writing an encrypted column with no vault raises `RuntimeError("database is locked")`; reading returns `""` (nickname/password) / `"[unreadable]"` (message text) on any `DecryptionError` or missing vault. `password_unreadable=True` only when a stored password exists but fails to decrypt.
  - `save_connection(ip, port, color, nickname: str | None = None)` (unchanged contract).
  - `set_password(ip: str, port: int, password: str) -> None`: `""` clears password, old_password and send_salt; otherwise old_password ← current (if non-empty and different), password ← new, send_salt ← `os.urandom(16)`.
  - `forget_old_password(ip: str, port: int) -> None`
  - `undecrypted_messages(ip: str) -> list[Message]`; `resolve_message(msg_id: int, text: str, port: int) -> None` (status → success, payload → NULL, message re-encrypted with the new port's AAD).
  - `is_seen(msg_id: str) -> bool`; `add_seen(msg_id: str, at: str) -> None`; `prune_seen(before: str) -> int`.
  - `reset_encrypted_data() -> None`: delete all messages and seen_ids, NULL nickname/password/old_password/send_salt, delete the `db_key` setting, `self.vault = None`.
  - Module function `set_aside_v1(db_path: Path) -> Path | None`: if the file exists, has no `db_key` setting and has a `lock_password_hash` setting, any message or any connection → rename to `db_path.with_name("chat_app-v1-unencrypted.db")` (if that exists, append `-2`, `-3`, …) and return the new path; else None. A missing/new file → None.
  - `V1_NOTE_SETTING = "v1_backup"` (the app stores the returned file name there after `init_schema`).
  - conftest `store` fixture: `s.vault = Vault.create(TEST_PW)[0]` and `s.set_setting(DB_KEY_SETTING, setting)`, `TEST_PW = "Test-Password-123"` exported from conftest for other tests.

- [ ] **Step 1: Update/write tests**: keep existing connection/message/settings tests (they now run with the vault fixture); add `test_sensitive_columns_encrypted_on_disk` (raw `sqlite3` read of `message`, `nickname`, `password` starts with `"e1:"`; IP/timestamp plain); `test_row_binding` (copy one connection's encrypted `nickname` into another row via raw SQL → reads `""`); `test_locked_store_reads_blank_and_refuses_writes`; `test_set_password_moves_current_to_old_and_new_salt` (and `""` clears all three); `test_unreadable_password_flag` (corrupt the password column → `password_unreadable`, `encrypted is False`); `test_undecrypted_roundtrip_and_resolve` (payload bytes preserved; resolve changes port and status, text readable); `test_seen_ids_and_prune`; `test_reset_encrypted_data`; `test_set_aside_v1` (build a v1-style DB with `lock_password_hash` → renamed, returns path, original gone; second call on fresh path → None; existing backup name → `-2`).
- [ ] **Step 2: Run** `tests/test_storage.py` → FAIL.
- [ ] **Step 3: Implement.** AAD helpers `_conn_aad(col, ip, port)` / `_msg_aad(col, ts, ip, port, direction)` per Global Constraints. `payload` stored as `vault.encrypt(data)` text.
- [ ] **Step 4: Run** `tests/test_storage.py` → PASS; run the whole suite and fix fixtures only (app/lock tests are reworked in Tasks 6 and 9).
- [ ] **Step 5: Commit** `feat(storage): encrypted columns, connection passwords, undecrypted messages, seen ids`.

### Task 6: Lock screen on the vault; rules; Forgot password; v1 note

**Files:**
- Modify: `chatter/lock_screen.py`, `chatter/lock_settings.py`, `chatter/auth.py`, `pychatter.py`, `tests/test_lock_screen.py`, `tests/test_lock_settings.py`, `tests/test_auth.py`, `tests/test_main.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 5.
- Produces:
  - `auth.py` keeps only `IDLE_KEY`, `DEFAULT_IDLE_MINUTES`, `backoff_seconds` (remove hashing and `validate_new_password`; delete their tests).
  - `LockScreen(root, content, store, *, on_lock=None, on_unlock: Callable[[], None] | None = None, ask_reset: Callable[[], bool] | None = None)`. `creating = not store.get_setting(DB_KEY_SETTING)`. `try_unlock` → `Vault.unlock`; on success sets `store.vault` if None, unlocks, calls `on_unlock`. `create_password` → `validate_password`, `Vault.create`, saves the setting, sets `store.vault`, deletes `V1_NOTE_SETTING`, unlocks, calls `on_unlock`. `change_password(current, new, confirm)` → `CURRENT_WRONG` unless `Vault.unlock(current, …)`; `validate_password`; saves `vault.wrap(new)`.
  - `reset() -> bool`: if `ask_reset()` is true → `store.reset_encrypted_data()`, show the create view, return True. Default `ask_reset` = `simpledialog.askstring("Reset PyChatter", RESET_WARNING, parent=root) == "RESET"` with `RESET_WARNING = "Resetting permanently scrambles all chat history, nicknames and connection passwords. They cannot be recovered.\n\nType RESET to continue."`
  - Lock view gains a `ttk.Button(text="Forgot password?", bootstyle="link", command=self.reset)`.
  - Create view text: `"Create a lock password"`, rules hint `"At least 12 characters with upper and lower case, a number and a symbol (plain keyboard characters only)."`, encryption hint `"Your chat history is encrypted with this password. If you forget it, the history can't be recovered."`; when `V1_NOTE_SETTING` is set, an extra label: `"PyChatter 2.0 starts with a new, encrypted history. Your old, unencrypted history was moved to <name>; delete that file if you don't need it."`
  - `LockSettingsDialog` shows the same rules hint instead of the "8 characters" wording.
  - `pychatter.main()`: `moved = set_aside_v1(DB_PATH)` before `init_schema()`; if moved, `store.set_setting(V1_NOTE_SETTING, moved.name)`.

- [ ] **Step 1: Update tests**: replace `PW = "correct horse"` with `TEST_PW` / `NEW = "New-Password-456"`; lock fixtures create the setting with `Vault.create`. New tests: `test_create_rejects_weak_password` (`"longbutweak"` → PW_TOO_SHORT shown, still locked); `test_unlock_sets_vault_and_calls_on_unlock`; `test_change_password_rewraps_history_still_readable` (save a message, change, `Vault.unlock(NEW, setting)` decrypts it); `test_forgot_password_reset` (inject `ask_reset=lambda: True` → messages gone, create view shown, `store.vault is None`; `lambda: False` → nothing changes); `test_v1_note_shown_then_cleared`; `tests/test_main.py`: a v1 DB at a temp `DB_PATH` gets renamed and the note setting is written (monkeypatch `pychatter.DB_PATH`, stub mainloop as today's tests do).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** lock/auth/main tests → PASS.
- [ ] **Step 5: Commit** `feat(lock): lock password unlocks the encrypted history; reset; v1 set-aside`.

### Task 7: Log view statuses

**Files:**
- Modify: `chatter/log_view.py`, `tests/test_log_view.py`

**Interfaces:**
- Consumes: Task 5 statuses.
- Produces: rendering only. `undecrypted` body = `[invalid decryption, right-click the user]` when the message's IP has a connection (in `colors`), else `[invalid decryption, add this IP as a connection]`; `unencrypted` appends `"  (not encrypted)"`; `failure` keeps `" (FAILED)"`. The name part is unchanged (nickname, else IP, in the connection color).

- [ ] **Step 1: Write failing tests**: `test_undecrypted_known_and_unknown_ip` (exact lines `Bob: [invalid decryption, right-click the user]` and `9.9.9.9: [invalid decryption, add this IP as a connection]`); `test_unencrypted_suffix` (`Bob: hello  (not encrypted)`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(log): show invalid-decryption and not-encrypted messages`.

### Task 8: Connections list (All Logs Combined, flash, Set Password menu), Set Password dialog, encryption badge

**Files:**
- Create: `chatter/password_dialog.py`, `chatter/encryption_badge.py`, `tests/test_password_dialog.py`, `tests/test_encryption_badge.py`
- Modify: `chatter/connection_list.py`, `tests/test_connection_list.py`

**Interfaces:**
- Consumes: Task 1 `validate_password`; Task 5 `Connection.encrypted`.
- Produces:
  - `connection_list.ALL_LOGS = "All Logs Combined"`; listbox row 0 is always it (theme fg, never filtered, ignored by right-click). Clicking it → `on_select(None)`; `select(None)` highlights it; `visible_names()` excludes it. Hint text `"Right-click for options"`. New constructor kwarg `on_set_password: Callable[[str], None] | None`. Menu order: `Rename…`, `Set Password…`, `Color`, separator, `Delete Connection…`. `set_flash(on: bool) -> None`: rows whose connection is not `encrypted` use `palette.ink(UI_COLORS["server_stopped"])` while on, their own color while off.
  - `PasswordDialog(tk.Toplevel)`: `PasswordDialog(master, name: str, on_save: Callable[[str], None], confirm_remove: Callable[[str], bool] | None = None)`; fields `password_entry`, `confirm_entry` (`show="•"`), `error_label`, `save_button`; rules hint (same text as Task 6). `save() -> bool`: both empty → `confirm_remove(name)` (default `messagebox.askyesno("Remove Password", f"Messages with {name} will no longer be encrypted. Remove the password?")`); yes → `on_save("")`, close. Otherwise `validate_password`; error → shown, kept open, `False`. Success → `on_save(password)`, close, `True`. Enter = save, Escape = close.
  - `EncryptionBadge(ttk.Frame)`: `set_state(all_encrypted: bool) -> None`, `set_flash(on: bool) -> None`, `set_palette(palette) -> None`; attributes `label` (ttk.Label) and `canvas` (16×16). Green (`UI_COLORS["server_running"]`) lock + `"All chats encrypted"`; red (`UI_COLORS["server_stopped"]`) biohazard + `"Some chats NOT encrypted"`; when not all encrypted and flash is off, icon and text use `palette.muted`. Icons drawn with canvas primitives.

- [ ] **Step 1: Write failing tests**: list — `test_all_logs_row_first_and_never_filtered`; `test_clicking_all_logs_selects_none`; `test_menu_has_set_password` (invoke → `on_set_password(key)`); `test_flash_turns_unencrypted_rows_red` (connection with `password=""` row fg alternates; one with a password doesn't). Dialog — `test_weak_password_shows_error_and_keeps_open`; `test_non_ascii_rejected` (**Review Focus 4**: `"Pässword-1234"` → PW_NOT_ASCII, `on_save` not called); `test_good_password_saves_and_closes`; `test_empty_asks_to_remove` (inject `confirm_remove` True → `on_save("")`; False → nothing). Badge — texts and that `set_flash(False)` only dims in the not-all-encrypted state. Update existing list tests for the row-0 offset.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(ui): All Logs Combined, flashing unencrypted rows, Set Password dialog, encryption badge`.

### Task 9: App integration

**Files:**
- Modify: `chatter/app.py`, `chatter/connections.py`, `tests/test_app.py`, `tests/test_app_lock.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `ChatApp.__init__`: creates `self.keyring = KeyRing()`, `MessageEvents(self.keyring)`, `LockScreen(..., on_unlock=self._on_unlock)`. If `store.vault` is None, it builds widgets but does not call `repair_colors`, `reload`, `select_log_filter` or `refresh`; `_poll`/`refresh` return early while `store.vault is None`. `_on_unlock()` does that loading the first time only (`self._loaded` flag).
  - `Connections.reload()` also calls `keyring.update(connections)` (pass the keyring to `Connections.__init__` as `keyring=`), then the app recomputes the badge: `badge.set_state(all(c.encrypted for c in conns))`.
  - Flash timer `FLASH_MS = 2000` in the app toggles `self._flash_on` and calls `connection_list.set_flash` and `badge.set_flash`; cancelled in `close()`.
  - Badge packed in the log header right after the Lock button.
  - `send()`: if `keyring.has_unreadable(target)` → `messagebox.showerror("Error", f"Can't read the saved password for {name}: right-click the user and set it again")`, return False.
  - `_apply_events` for `"received"`: `too_old` → notice `Ignored an old (replayed?) message from <name>`, skip; if `decoded.msg_id` and `store.is_seen(id)` → notice `Ignored a repeated message from <name>`, skip; else `add_seen`. If `success` and not `used_old` and that connection has an `old_password` → `forget_old_password` + reload. `"sent"` with an id → `add_seen`. Prune seen ids older than 30 days once at load.
  - `set_connection_password(key)` opens `PasswordDialog` through `self.dialogs.open("password", …)`; `on_save` → `connections.set_password(key, pw)` → `store.set_password`, reload, then `retry_undecrypted(ip)`: for each `store.undecrypted_messages(ip)`, `keyring.decode(ip, payload, now)`; `success` → `store.resolve_message(id, text, port)`; refresh once.

- [ ] **Step 1: Update/write tests**: migrate `test_app_lock.py` to the vault (`make_app` uses `TEST_PW`). New: `test_nothing_loaded_before_first_unlock` (store with data but `vault=None` → list shows only `All Logs Combined`, log empty, `_poll()` raises nothing); `test_unlock_loads_data`; `test_send_sealed_end_to_end` (connection with a password; monkeypatch `messaging.send_message` to capture bytes; captured bytes start with `PCE2`; feeding a *new* frame sealed with the same password through `app.events.received(ip, 5555, frame)` puts the text in the log — a captured outgoing frame itself is dropped as a repeat, which `test_replay_dropped_with_notice` covers); `test_wrong_password_shows_invalid_then_retry_opens` (receive a frame sealed with `"Other-Password-1"` → log shows `[invalid decryption, right-click the user]`; `set_connection_password` path with that password → log shows the text, status success); `test_replay_dropped_with_notice`; `test_unreadable_password_blocks_send`; `test_badge_and_flash_follow_passwords` (no connections → `All chats encrypted`; one without a password → `Some chats NOT encrypted`; set it → `All chats encrypted`); `test_lock_closes_password_dialog` (**Review Focus 5**); `test_close_cancels_flash_timer`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** the full suite → PASS; ruff clean.
- [ ] **Step 5: Commit** `feat(app): encrypted chats end to end with graceful failure`.

### Task 10: Version, help text, README, screenshot

**Files:**
- Modify: `chatter/config.py` (`APP_VERSION = "2.0.0"`), `chatter/connect_help.py`, `tests/test_connect_help.py`, `README.md`, `docs/images/chat-window.png`

- [ ] **Step 1:** `connect_steps` adds a step after "Add their connection": `"4. Agree on a password\n   Pick a password together (in person or by phone, not over this chat), then right-click them and choose Set Password…. Until you both have it, their row flashes red.\n\n"`; renumber Send to 5. Test asserts `"Set Password" in text`.
- [ ] **Step 2:** README: replace "What it does not protect" and the SQL reset command with what 2.0 encrypts (message text, nicknames, connection passwords) and what it doesn't (IPs, ports, timestamps; keys in memory while running), the Forgot password? reset warning, Set Password and the badge, password rules, and "Changes in 2.0.0" (breaking: new wire format, fresh encrypted database, v1 file set aside). Remove `encryption` from Todo.
- [ ] **Step 3:** Regenerate the screenshot with the scratchpad script approach from v1.5 (seed one connection without a password so a red row and the red badge show; others with passwords), crop the desktop sliver, save to `docs/images/chat-window.png`.
- [ ] **Step 4:** Full suite + ruff → PASS.
- [ ] **Step 5: Commit** `docs: v2.0.0 encryption README, help text and screenshot`.
