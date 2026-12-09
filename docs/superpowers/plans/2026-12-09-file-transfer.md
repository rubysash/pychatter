# Send files (v2.7.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send photos, screenshots and other files to a password contact, Direct and end-to-end encrypted, shown as lines in the conversation and stored encrypted under the lock password.

**Architecture:** Offer / accept / decline / cancel travel as sealed control messages (a new PCE2 payload version) over the existing message path. Data goes over a separate streaming "file connection" (`PCF1` marker) to the receiver's server, in 1 MiB pieces sealed under a per-file key derived from the connection password; the receiver re-seals each piece under a random per-file storage key into `files/` next to `chat_app.db`. A file is a `messages2` row whose sealed blob carries a `FileInfo`; a Tk-thread `FileManager` owns the state machine, and network threads only post events (the app's existing threading rule).

**Tech Stack:** Python 3, Tkinter/ttkbootstrap, `cryptography` (AES-GCM, HKDF), Pillow (thumbnails, viewer, clipboard), SQLite, raw TCP sockets, pytest.

**Spec:** `docs/superpowers/specs/2026-12-09-file-transfer-design.md`

## Global Constraints

- Windows 11, Tkinter/ttkbootstrap, Pillow already a dependency; **no new dependencies**.
- Ships as **2.7.0**: `APP_VERSION = "2.7.0"`; README gets a "Send files" section and "Changes in 2.7.0".
- Threading rule (unchanged): server handler threads, upload threads and worker threads never touch Tk or the DB; they only put events on `MessageEvents.queue`. All DB writes and widget changes happen on the Tk thread.
- Files only between contacts with a connection password; senders who aren't contacts are refused.
- Received files never exist in plaintext on disk; pasted screenshots likewise. Attach… files are read from their original path (no copy).
- Auto-delete, Delete Logs, Erase and Forgot password? never send anything to the other side; only your own Decline, Cancel or Delete file on a pending / in-progress file does.
- No compatibility with 2.6.x peers is needed.
- **Process rule for this machine: never open a console window.** Run Python only through the venv's `pythonw.exe` with the no-console runner, and read the output file with the Read tool:
  `.venv/Scripts/pythonw.exe C:/Users/User/AppData/Local/Temp/claude/s/819554251955/scratchpad/quiet.py C:/Users/User/AppData/Local/Temp/claude/s/819554251955/scratchpad/out.txt pytest tests/test_x.py -q`
  Chain more commands with `--then` (e.g. `--then ruff check . --then git add … --then git commit -m "…"`); `git` and `ruff` run without a window. Batch commands into one call where possible. Below, **RUN** stands for the prefix up to and including `out.txt`. Never run `PYCHATTER_FOCUS_TESTS=1`, screenshot scripts or the app itself.
- Line length 110, ruff rules `E F W I B UP SIM`; tests use real sockets on 127.0.0.1 only.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Shared names (every task uses these exact names)

| Name | Where | Value / meaning |
|---|---|---|
| `PIECE_SIZE` | `chatter/file_store.py` | `1 << 20`; read it as `file_store.PIECE_SIZE` at call time (tests monkeypatch it) |
| `FILE_MAGIC` | `chatter/transfer.py` | `b"PCF1"` |
| control kinds | `chatter/files.py` | `"file_offer"`, `"file_accept"`, `"file_decline"`, `"file_cancel"` |
| out states | `FileInfo.state` | `preparing`, `offered`, `sending`, `interrupted`, `done`, `declined`, `cancelled`, `failed`, `not_accepted`, `deleted` |
| in states | `FileInfo.state` | `offered`, `receiving`, `interrupted`, `done`, `declined`, `cancelled`, `failed`, `deleted` |
| line actions | `chatter/file_line.py` | `"accept"`, `"decline"`, `"cancel"`, `"resume"`, `"save"`, `"view"` |
| file events | `MessageEvents.queue` | `("file_progress", file_id, pieces_done, gen)`, `("file_finished", file_id, outcome, reason, gen)`, `("file_prepared", file_id, sha256, thumb, error, gen)`, `("file_save_progress", file_id, done_bytes, gen)`, `("file_saved", file_id, dest, error, gen)`, `("control_sent", ctl, msg_id, gen)`, `("control_failed", ctl, error, gen)` |
| upload/receive outcomes | `file_finished` | `done`, `interrupted`, `failed` (the other side reported it), `source_failed` (sender can't read its file: tell the receiver), `refused` (receiver no longer expects it) |

## Review Focus

1. **The sender's file changes or disappears** between offer and accept, or between Resume attempts → the sender line reads `failed: the file changed` / `failed: the file is gone`, and the receiver gets a `file_cancel` with that reason and shows the same `failed: …`. (Test in Task 9.)
2. **A hostile or broken offer from a contact**: name `..\..\evil.exe`, `CON`, control characters, a 500-char name; negative, non-integer or > 32 GiB size; a bad SHA-256; a thumbnail over 64 KB or not a JPEG → the name is made safe, a bad offer is dropped with the notice `Ignored a broken file offer from <name>`, nothing crashes, nothing is written outside `files/`. (Tests in Task 8 and Task 3.)
3. **A zero-byte file** → offered, transferred with 0 pieces, verified, `done`; Save as… writes an empty file. (Test in Task 6 and Task 9.)
4. **The disk fills while receiving** (write raises `OSError`) → the receiver line reads `failed: couldn't save the file (…)`, the partial file is deleted, the sender reads `failed: the other side couldn't save it`. (Test in Task 6.)
5. **Lock reset, Erase, auto-delete or Delete Logs during an active transfer** → the transfer stops, no event from it is acted on afterwards (generation check), nothing is sent to the other side, and `files/` holds no orphan after the next sweep. (Tests in Task 8 and Task 12.)

---

### Task 1: Sealed control messages and file keys

**Files:**
- Modify: `chatter/wire.py`, `chatter/keyring.py`
- Test: `tests/test_wire.py`, `tests/test_keyring.py`

**Interfaces:**
- Produces:
  - `wire.seal_control(ctl: dict, password: str, salt: bytes, cache: KeyCache, msg_id: str, ts: int) -> bytes` — payload `{"v": 3, "id", "ts", "ctl": ctl}`; same frame layout and AAD as `seal_message`.
  - `wire.Opened` gains `control: dict | None = None` (text is `""` for a control frame). `_parse` accepts v2 (text) and v3 (`ctl` must be a dict); anything else → `None`.
  - `keyring.Decoded` gains `control: dict | None = None`, filled from `Opened.control` (also for `too_old`: `control=None`, text `""`).
  - `KeyRing.encode_control(conn_key: str, ctl: dict) -> tuple[bytes, str]` — raises `UnknownConnectionError`, `UnreadablePasswordError`, or `ValueError("no password")` when the contact has no password (never plain text).
  - `KeyRing.file_send_key(conn_key: str) -> tuple[bytes, bytes]` — `(salt, key)`: the contact's `send_salt` and `cache.get(password, salt)`; same raises as `encode_control`.
  - `KeyRing.open_file_header(conn_keys: Iterable[str], salt: bytes, aad: bytes, blob: bytes) -> tuple[str, bytes, bytes] | None` — tries each listed connection's current then old password (`cache.get(pw, salt)`, `crypto.open_(key, blob, aad)`); returns `(conn_key, key, plaintext)` of the first that opens.
  - `wire.file_piece_key(key: bytes, file_id: str) -> bytes` — `crypto.hkdf(key, b"pychatter:file:v1|" + file_id.encode())`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_wire.py
def test_control_roundtrip():
    cache = wire.KeyCache()
    data = wire.seal_control({"kind": "file_accept", "file_id": "ab", "first": 3}, "pw-Aa1!xxxxxx",
                             b"s" * 16, cache, "id1", 1700000000)
    opened = wire.open_message(data, [wire.Candidate("k", "pw-Aa1!xxxxxx", False)], cache)
    assert opened.control == {"kind": "file_accept", "file_id": "ab", "first": 3}
    assert opened.text == "" and opened.msg_id == "id1"

def test_v3_without_dict_ctl_is_rejected():  # seal a payload {"v":3,...,"ctl":"x"} by hand → open_message returns None

def test_text_message_has_no_control():  # seal_message(...) opens with control None

def test_file_piece_key_differs_per_file():
    k = b"k" * 32
    assert wire.file_piece_key(k, "a") != wire.file_piece_key(k, "b")
    assert len(wire.file_piece_key(k, "a")) == 32
```

```python
# tests/test_keyring.py  (use the module's existing connection fakes)
def test_encode_control_decodes_with_control():  # encode_control → decode(ip, data, now) has status "success",
                                                   # control == the dict, conn_key set, text ""
def test_encode_control_refuses_without_password():  # contact with password "" → pytest.raises(ValueError)
def test_encode_control_refuses_unreadable_and_unknown():  # UnreadablePasswordError / UnknownConnectionError
def test_file_send_key_and_open_file_header_roundtrip():
    # salt, key = ring.file_send_key(k); blob = crypto.seal(key, b"hdr", b"PCF1" + salt)
    # ring.open_file_header([k], salt, b"PCF1" + salt, blob) == (k, key, b"hdr")
def test_open_file_header_tries_old_password():  # key derived from old_password opens, returns that conn_key
def test_open_file_header_none_for_other_keys():  # conn_keys not containing the contact → None
```

- [ ] **Step 2: Run them to see them fail** — `RUN pytest tests/test_wire.py tests/test_keyring.py -q`; expected: failures on the missing names.
- [ ] **Step 3: Implement** the interfaces above in `wire.py` and `keyring.py`. `_parse` returns `(msg_id, ts, text, control)`.
- [ ] **Step 4: Run** the same command; expected: all pass.
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/wire.py chatter/keyring.py tests/test_wire.py tests/test_keyring.py --then git commit -m "feat: sealed control messages and file keys"`

---

### Task 2: Encrypted file store

**Files:**
- Create: `chatter/file_store.py`
- Test: `tests/test_file_store.py`

**Interfaces:**
- Produces (`chatter/file_store.py`):
  - `PIECE_SIZE = 1 << 20`; `RECORD_OVERHEAD = crypto.NONCE_LEN + 16` (28).
  - `piece_count(size: int) -> int` (ceil; 0 for 0) and `piece_len(size: int, index: int) -> int`.
  - `hash_file(path: Path, cancel: threading.Event | None = None) -> str` — streaming SHA-256 hex; raises `OSError`; returns `""` if cancelled.
  - `class EncryptedFile(path: Path, key: bytes, file_id: str)` — record `i` = `crypto.seal(key, piece_i, f"{file_id}|{i}".encode())` at offset `i * (PIECE_SIZE + RECORD_OVERHEAD)`:
    - `pieces_on_disk(size: int) -> int` — complete, correctly sized records (a short trailing record counts only if it is the full last piece).
    - `truncate(pieces: int, size: int) -> None` — cut the file to that many records (creates it if missing).
    - `append(index: int, data: bytes) -> None` — writes record `index` at its offset; `OSError` propagates.
    - `read_piece(index: int) -> bytes` — raises `crypto.DecryptionError` on a damaged record.
    - `sha256(size: int) -> str`; `export(dest: Path, size: int, progress: Callable[[int], None] | None = None, cancel: threading.Event | None = None) -> None` (decrypts piece by piece; on any error or cancel deletes `dest` and re-raises / returns).
    - `write_all(data: bytes) -> None` (whole content, e.g. a pasted screenshot); `delete() -> None` (`unlink(missing_ok=True)`).

- [ ] **Step 1: Write the failing tests** (monkeypatch `chatter.file_store.PIECE_SIZE` to `1024` except where noted)

```python
def test_piece_count_and_len():
    assert piece_count(0) == 0 and piece_count(1024) == 1 and piece_count(1025) == 2
    assert piece_len(1025, 1) == 1
def test_write_all_roundtrip_and_sha(tmp_path):  # 3.5 pieces of os.urandom: read_piece each == slice,
                                                 # sha256(size) == hashlib.sha256(data).hexdigest()
def test_disk_never_holds_plaintext(tmp_path):  # a recognisable 4 KiB pattern is not a substring of the file bytes
def test_record_bound_to_file_id_and_index(tmp_path):  # same path opened with another file_id → DecryptionError;
                                                        # records 0 and 1 swapped on disk → DecryptionError
def test_pieces_on_disk_and_truncate_after_partial_write(tmp_path):
    # append 0,1,2 then append half a record of 3 by hand → pieces_on_disk(size) == 3; truncate(3, size) leaves
    # exactly 3 records; append(3, …) then completes the file and sha256 matches
def test_export_writes_plaintext_and_reports_progress(tmp_path):
def test_export_deletes_dest_on_damage(tmp_path):  # flip a byte in record 1 → export raises DecryptionError, dest gone
def test_hash_file_matches_hashlib_with_real_piece_size(tmp_path):  # PIECE_SIZE NOT patched; 3.5 MiB file
def test_zero_byte_file(tmp_path):  # write_all(b"") → pieces_on_disk(0) == 0, sha256(0) == sha256(b""), export → empty file
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_file_store.py -q`.
- [ ] **Step 3: Implement** `chatter/file_store.py` per the interfaces.
- [ ] **Step 4: Run to pass** — same command.
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/file_store.py tests/test_file_store.py --then git commit -m "feat: encrypted piece store for files"`

---

### Task 3: Thumbnails and images

**Files:**
- Create: `chatter/thumbs.py`
- Test: `tests/test_thumbs.py`

**Interfaces:**
- Produces (`chatter/thumbs.py`):
  - `THUMB_SIDE = 320`, `THUMB_MAX_BYTES = 64 * 1024`, `IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"})`.
  - `is_image_mime(mime: str) -> bool`.
  - `make_thumbnail(src: Path | bytes) -> bytes | None` — Pillow open, first frame, `ImageOps.exif_transpose`, RGB, `thumbnail((320, 320))`, JPEG at quality 85 stepping down by 10 to 35 until ≤ 64 KB; `None` when it isn't an image Pillow opens, or on `Image.DecompressionBombError`/`OSError`/`ValueError`.
  - `load_thumbnail(data: bytes) -> Image.Image | None` — accepts only a JPEG ≤ 64 KB whose size is ≤ 320×320 (untrusted input from the offer); else `None`.
  - `load_image(data: bytes) -> Image.Image | None` — first frame, loaded (`.load()`), `None` on any Pillow error.
  - `png_bytes(image: Image.Image) -> bytes`.

- [ ] **Step 1: Write the failing tests**

```python
def test_thumbnail_of_large_png_fits(tmp_path):  # 2000x1000 PNG → JPEG bytes, load_thumbnail → width 320, ≤ 64 KB
def test_thumbnail_of_noise_stays_under_limit():  # 1000x1000 random-noise image → len ≤ THUMB_MAX_BYTES
def test_thumbnail_none_for_non_image(tmp_path):  # b"%PDF-1.4…" → None
def test_gif_uses_first_frame():  # 2-frame GIF → thumbnail not None
def test_load_thumbnail_rejects_png_big_and_oversize():
    # a PNG → None; a JPEG 400x10 → None; 70 KB of bytes → None; b"junk" → None
def test_png_bytes_roundtrip():  # load_image(png_bytes(img)).size == img.size
def test_is_image_mime():  # "image/png" True, "application/pdf" False, "image/svg+xml" False
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_thumbs.py -q`.
- [ ] **Step 3: Implement** `chatter/thumbs.py`.
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/thumbs.py tests/test_thumbs.py --then git commit -m "feat: thumbnails and image loading"`

---

### Task 4: Storage — file rows, counters, settings, `files/` cleanup

**Files:**
- Modify: `chatter/storage.py`, `.gitignore` (add `files/`)
- Test: `tests/test_storage.py`

**Interfaces:**
- Produces (`chatter/storage.py`):
  - `@dataclass(frozen=True) class FileInfo` with fields: `id: str`, `name: str`, `size: int`, `sha256: str`, `mime: str = "application/octet-stream"`, `thumb: bytes | None = None`, `state: str = "offered"`, `reason: str = ""`, `key: bytes | None = None` (per-file storage key), `disk: str = ""` (name in `files/`), `path: str = ""` (sender's original), `mtime_ns: int = 0`, `offered_at: str = ""`.
  - `Message` gains a last field `file: FileInfo | None = None`; a file message's `text` is the file name (so log search matches names). `_message_data` stores it under `"file"` (bytes as base64); `_message_from` reads it back (a malformed `file` dict → `file=None`, row still opens).
  - `Connection` gains `auto_files_day: str = ""` and `auto_files_count: int = 0` (stored in the sealed contact row as `"auto_files_day"`, `"auto_files_count"`).
  - `ChatStore.note_auto_file(ip: str, port: int, day: str) -> None` — count 1 when `day` differs from the saved day, else +1.
  - `ChatStore.message(row_id: int) -> Message | None`.
  - `ChatStore.update_file(row_id: int, file: FileInfo) -> Message | None` — re-seals the row with the new `FileInfo` (keep, text, everything else unchanged); `None` if the row is gone or isn't a file.
  - `ChatStore.file_messages() -> list[Message]` — every file row in id order, read with `_peek_message` (does not fill the cache); `[]` while locked.
  - `ChatStore.files_dir -> Path` (property: `db_path.parent / "files"`) and `ChatStore.stored_path(name: str) -> Path`.
  - `ChatStore.sweep_files() -> int` — deletes every file in `files_dir` not named by a file row's `disk` (errors ignored, retried next sweep); returns how many it deleted; does nothing while locked.
  - `FILE_AUTO_MB_KEY = "file_auto_mb"`, `FILE_DAILY_KEY = "file_daily_auto"`, `DEFAULT_AUTO_MB = 200`, `DEFAULT_DAILY_AUTO = 10`, `MAX_AUTO_MB = 100_000`, `MAX_DAILY_AUTO = 1000`; `ChatStore.file_settings() -> tuple[int, int]` (bad or missing values read as the defaults) and `ChatStore.set_file_settings(auto_mb: int, daily: int) -> None` (`ValueError` outside `0..MAX_*`).
  - Deleting rows deletes their stored files after the commit (best effort; leftovers go at the next sweep): `delete_expired`, `delete_messages_for_peer`; `reset_encrypted_data` and `erase_everything` remove the whole `files_dir` (`shutil.rmtree(..., ignore_errors=True)`) after their commit.

- [ ] **Step 1: Write the failing tests**

```python
def _file_msg(store, name="a.jpg", disk="", **kw):  # helper: Message(now, "10.0.0.2", 6443, name, "in",
    # peer="10.0.0.2", file=FileInfo("f" * 32, name, 10, "0" * 64, disk=disk, key=b"k" * 32 if disk else None, **kw))

def test_file_message_roundtrip(store):  # save → message(id).file == the FileInfo (thumb/key bytes intact)
def test_search_matches_file_name(store):  # search_messages("a.jp") finds it
def test_update_file_keeps_keep_and_text(store):  # set_keep(id, True); update_file(id, replace(f, state="done"))
                                                   # → keep True, text "a.jpg", state "done"
def test_update_file_on_text_row_is_none(store):
def test_file_messages_lists_only_files(store):
def test_auto_file_counter_rolls_per_day(store):  # note_auto_file x2 on "2026-12-09" → 2; once on "2026-12-10" → 1
def test_counter_survives_set_password(store):
def test_file_settings_defaults_and_bounds(store):  # (200, 10); set (0, 0) ok; set (-1, 5) → ValueError; garbage setting → default
def test_delete_logs_removes_stored_file(store):  # stored_path(disk) exists; delete_messages_for_peer → gone
def test_auto_delete_removes_stored_file_but_not_kept(store):  # one expired kept, one expired not kept
def test_erase_and_reset_remove_files_dir(store):  # both paths: files_dir no longer exists
def test_sweep_removes_orphans_only(store):  # referenced disk file stays, orphan goes, returns 1
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_storage.py -q`.
- [ ] **Step 3: Implement** the interfaces; add `files/` to `.gitignore` under "Local data".
- [ ] **Step 4: Run** `RUN pytest tests/test_storage.py tests/test_upgrade.py tests/test_auto_delete.py -q`; all pass.
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add .gitignore chatter/storage.py tests/test_storage.py --then git commit -m "feat: file rows, auto-download counter and files/ cleanup"`

---

### Task 5: File connections in the server

**Files:**
- Modify: `chatter/network.py`
- Test: `tests/test_network.py`

**Interfaces:**
- Produces: `ChatServer(on_message, on_error, on_file: Callable[[socket.socket, str, int, bytes], None] | None = None)`. `_handle` reads until it has 4 bytes (or EOF); if they start with `b"PCF1"` and `on_file` is set it calls `on_file(conn, normalized_ip, port, initial_bytes)` (still inside `with conn`, so the socket closes when it returns) and does **not** call `on_message`; otherwise it carries on reading the whole message as today, keeping the bytes already read. The 10 s `READ_TIMEOUT_SECONDS` applies only to the first read and to message connections; `on_file` sets its own timeout. `network.py` holds the literal `b"PCF1"` as `FILE_PREFIX` (no import from `transfer.py`).

- [ ] **Step 1: Write the failing tests**

```python
def test_file_connection_goes_to_on_file(inbox):  # on_file records (ip, initial) and reads 5 more bytes, echoes b"ok";
    # client sends b"PCF1hello" + b"world" and reads b"ok"; inbox stays empty
def test_message_starting_like_pcf_is_a_message_without_on_file(make_server, inbox):  # b"PCF1x" arrives in inbox
def test_short_message_still_delivered(make_server, inbox):  # b"hi" (fewer than 4 bytes) still arrives
def test_on_file_error_reported(inbox):  # on_file raises → on_error called with "Error handling client"
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_network.py -q`.
- [ ] **Step 3: Implement** in `network.py`.
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/network.py tests/test_network.py --then git commit -m "feat: route PCF1 file connections to a streaming handler"`

---

### Task 6: Transfer engine

**Files:**
- Create: `chatter/transfer.py`
- Test: `tests/test_transfer.py`

**Interfaces:**
- Consumes: `KeyRing.file_send_key`, `KeyRing.open_file_header`, `wire.file_piece_key` (Task 1); `EncryptedFile`, `piece_count`, `piece_len`, `file_store.PIECE_SIZE` (Task 2); `ChatServer(on_file=…)` (Task 5).
- Produces (`chatter/transfer.py`):
  - Constants: `FILE_MAGIC = b"PCF1"`, `FILE_IDLE_SECONDS = 60.0`, `CONNECT_SECONDS = 10.0`, `RETRY_DELAYS = (2.0, 10.0, 30.0)`, `MAX_UPLOADS = 3`, `MAX_HEADER = 4096`; reply codes `NEXT = 0`, `DONE = 1`, `REFUSED = 2`, `FAILED = 3`.
  - Protocol (all integers big-endian):
    1. sender → `PCF1 || salt(16) || u32 len || seal(key, json{"v":1,"file_id","size","count"}, aad=PCF1||salt)` where `(salt, key) = keyring.file_send_key(conn_key)`.
    2. receiver → 8-byte reply `pack(">II", code, value)`: `NEXT(first missing piece)`, or `DONE`/`FAILED` at once when nothing is missing (verification as in 4), or `REFUSED` (no expectation, wrong contact, size/count mismatch, already active).
    3. sender → per piece `u32 len || seal(file_piece_key(key, file_id), piece, aad=f"{file_id}|{i}|{count}".encode())`; receiver opens it, re-seals into `EncryptedFile`, replies `NEXT(i+1)` (or `FAILED` on a bad seal or a write error).
    4. after the last piece the receiver checks `EncryptedFile.sha256(size)` against the expected SHA-256 and replies `DONE` or `FAILED`.
    Frames longer than `PIECE_SIZE + 64` (or a header longer than `MAX_HEADER`) end the connection.
  - `class PieceSource(Protocol)`: `problem() -> str | None`; `read(index: int) -> bytes`.
  - `PlainSource(path: Path, size: int, mtime_ns: int)` — `problem()`: `"the file is gone"` when missing, `"the file changed"` when size or `st_mtime_ns` differ. `StoredSource(ef: EncryptedFile)` — `problem()`: `"the stored copy is gone"` when missing.
  - `@dataclass class Expected`: `file_id: str`, `conn_key: str`, `size: int`, `sha256: str`, `file_key: bytes`, `path: Path`, `post: Callable[..., None]`, `cancel: threading.Event = field(default_factory=threading.Event)`.
  - `class InboundRegistry(keyring: KeyRing)` (thread-safe): `expect(e: Expected) -> None` (replaces and cancels an older entry for the same id), `cancel(file_id: str) -> None` (sets `cancel`, shuts the active socket, drops the entry), `cancel_all() -> None`, `is_active(file_id) -> bool`, `handle_connection(conn: socket.socket, ip: str, port: int, initial: bytes) -> None` (the `on_file` callback; tries `open_file_header` with the conn keys of all expected entries).
  - Receiver posts through `Expected.post`: `("file_progress", file_id, pieces_done)` after each stored piece; `("file_finished", file_id, outcome, reason)` once at the end: `done`; `failed` with `"checksum mismatch"`, `"received damaged data"` or `f"couldn't save the file ({e})"`; `interrupted` (connection lost / idle timeout); nothing when cancelled.
  - `@dataclass class UploadJob`: `file_id: str`, `conn_key: str`, `address: str`, `port: int`, `size: int`, `source: PieceSource`, `post: Callable[..., None]`, `cancel: threading.Event`.
  - `upload(job: UploadJob, keyring: KeyRing, slots: threading.Semaphore, delays: tuple[float, ...] = RETRY_DELAYS) -> None` — runs on its own thread; waits for a slot (checking `cancel` every 0.5 s); before each attempt checks `source.problem()` (→ `source_failed` with that reason; an `OSError` from `read` → `source_failed` `f"can't read the file ({e})"`); connection errors retry after `cancel.wait(delay)` for each delay, then `interrupted`; `REFUSED` → `refused`; `FAILED` → `failed` `"the other side couldn't save it"`; `DONE` → `done`. Posts `file_progress` after each acknowledged piece. Nothing is posted after `cancel` is set.

- [ ] **Step 1: Write the failing tests** (fixture: a real `ChatServer` with `on_file=registry.handle_connection` on port 0; a fake keyring = a real `KeyRing` updated with one `Connection` with a password on both sides; `PIECE_SIZE` patched to 1024; events collected from `post` into a `queue.Queue`; `delays=(0.05, 0.05)`)

```python
def test_multi_piece_transfer_completes(tmp_path):  # 10.5 pieces; finished done; stored EncryptedFile decrypts
                                                     # to the source bytes; progress reached 11
def test_real_piece_size_file(tmp_path):  # PIECE_SIZE unpatched, 3.5 MiB → done
def test_zero_byte_file(tmp_path):  # size 0 → done; no file_progress events
def test_resume_from_pieces_on_disk(tmp_path):  # pre-write 4 pieces into the target EncryptedFile; upload → the
                                                 # sender's source.read is called only for 4..10; done
def test_unexpected_file_refused(tmp_path):  # no expect() → sender finished "refused"
def test_wrong_password_refused(tmp_path):  # receiver's contact has another password → refused
def test_checksum_mismatch_fails(tmp_path):  # Expected.sha256 wrong → receiver failed "checksum mismatch",
                                              # sender failed "the other side couldn't save it"
def test_write_error_fails_both_sides(tmp_path, monkeypatch):  # EncryptedFile.append raises OSError(28, "No space")
    # → receiver reason starts "couldn't save the file", sender "the other side couldn't save it"
def test_source_changed_before_attempt(tmp_path):  # touch the source (mtime) → source_failed "the file changed"
def test_source_gone(tmp_path):  # delete it → source_failed "the file is gone"
def test_server_down_retries_then_interrupted(tmp_path):  # closed port; delays (0.05, 0.05) → 3 connect attempts, interrupted
def test_cancel_by_receiver_stops_sender(tmp_path):  # registry.cancel mid-transfer (slow source) → sender
                                                      # retries/interrupts, receiver posts nothing after cancel
def test_cancel_by_sender_posts_nothing(tmp_path):  # job.cancel set mid-transfer → no file_finished from the sender
def test_second_connection_for_active_file_refused(tmp_path):
def test_tampered_piece_fails(tmp_path):  # hand-written client sends a header then a piece with a flipped byte
                                           # → reply FAILED, receiver failed "received damaged data"
def test_oversized_frame_closes(tmp_path):  # header length 1 << 30 → connection closed, nothing posted but
                                             # (if expected) interrupted
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_transfer.py -q`.
- [ ] **Step 3: Implement** `chatter/transfer.py`. A small `_Stream(sock, initial)` with `read_exact(n)` and `send(b)` serves both sides.
- [ ] **Step 4: Run to pass** — and `RUN pytest tests/test_network.py tests/test_file_store.py -q`.
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/transfer.py tests/test_transfer.py --then git commit -m "feat: file transfer engine with resume and cancel"`

---

### Task 7: Messaging — control sends and file events

**Files:**
- Modify: `chatter/messaging.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Consumes: `KeyRing.encode_control` (Task 1).
- Produces:
  - `MessageEvents.send_control(address: str, port: int, ctl: dict) -> None` — same outbox and worker as `send` (submission order kept), encoded with `keyring.encode_control(format_key(address, port), ctl)`; outcomes `("control_sent", ctl, msg_id, gen)` / `("control_failed", ctl, error, gen)`; `_hand_back_unsent` reports queued controls as `control_failed` with `TimeoutError("not sent before closing")`.
  - `MessageEvents.poster() -> Callable[..., None]` — returns `post(kind, *args)` that puts `(kind, *args, gen)` with the generation current when `poster()` was called; safe from any thread.
  - `take()` drops stale events of the kinds `sent`, `send_failed`, `resolved`, and every file event kind in the Shared names table (`FILE_EVENT_KINDS` constant in `messaging.py`).
  - `received()` is unchanged apart from passing `decoded` (which now carries `control`).

- [ ] **Step 1: Write the failing tests**

```python
def test_send_control_reaches_server_and_reports_sent():  # real ChatServer; receiving KeyRing decodes control dict;
                                                            # sender queue gets ("control_sent", ctl, msg_id)
def test_send_control_without_password_fails():  # ("control_failed", ctl, ValueError)
def test_poster_events_dropped_after_forget_sends():  # post = events.poster(); events.forget_sends(); post("file_progress", "id", 1)
                                                       # → take() == []
def test_poster_events_kept_in_same_generation():  # take() == [("file_progress", "id", 1)]
def test_controls_and_texts_keep_order():  # send, send_control, send → server receives them in that order
def test_unsent_control_handed_back_on_close():
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_messaging.py -q`.
- [ ] **Step 3: Implement** in `messaging.py` (outbox items become `(address, port, text_or_ctl, timestamp, generation)`; a `dict` means a control).
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/messaging.py tests/test_messaging.py --then git commit -m "feat: queue sealed control messages and file events"`

---

### Task 8: FileManager — receiving, and the line text

**Files:**
- Create: `chatter/files.py`, `chatter/file_line.py`
- Test: `tests/test_files.py`, `tests/test_file_line.py`

**Interfaces:**
- Consumes: Tasks 1–7.
- Produces (`chatter/file_line.py`, pure functions):
  - `format_size(n: int) -> str` — `"0 B"`…`"999 B"`, then 1024-based: KB without decimals (`"380 KB"`), MB and GB with one decimal (`"2.4 MB"`, `"1.8 GB"`).
  - `describe(m: Message, contact: str, live: tuple[str, int] | None) -> list[tuple[str, str | None]]` — the segments after `"name: "`; first segment `f"📎 {name} · {format_size(size)}"`, then `(" · ", None)` and, by state (out / in):
    - `preparing`: `"preparing…"`, `"Cancel"`→cancel · out `offered`: `f"waiting for {contact} to accept"`, `"Cancel"` · in `offered`: `"Accept"`→accept, `" · "`, `"Decline"`→decline
    - `sending`/`receiving`: `f"sending {p}%"` / `f"receiving {p}%"` (p from `live`, else 0), `"Cancel"` · `interrupted`: `"interrupted"`, `"Resume"`→resume
    - `declined`, `cancelled`, `not_accepted` → `"not accepted"`, `deleted`, `failed` → `f"failed: {reason}"`
    - in `done`: `"Save as…"`→save, or `f"saving {p}%"` while `live == ("saving", p)` · out `done`: `"sent"`
  - `show_thumbnail(m: Message) -> bool` — `m.file.thumb` is set and state is not `deleted`.
- Produces (`chatter/files.py`):
  - Constants: `DISK_MARGIN = 1 << 30`, `OFFER_DAYS = 30`, `MAX_FILE_SIZE = 32 << 30`, `MAX_NAME = 200`, `BROKEN_OFFER = "Ignored a broken file offer from {name}"`.
  - `safe_name(name: str) -> str` — last path component (split on `/` and `\`), control characters and `<>:"|?*` removed, outer spaces and dots stripped, Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, any extension) prefixed with `_`, cut to `MAX_NAME` keeping the extension, `"file"` if empty.
  - `@dataclass(frozen=True) class Offer`: `file_id, name, size, sha256, mime, thumb: bytes | None`; `parse_offer(ctl: dict) -> Offer | None` — `file_id` 32 lowercase hex, `size` int (not bool) in `0..MAX_FILE_SIZE`, `sha256` 64 lowercase hex, `mime` str ≤ 100 chars (else octet-stream), `thumb` base64 ≤ `THUMB_MAX_BYTES` decoded (bad → `None` thumb, offer still fine), name through `safe_name`.
  - `auto_accept(contact: Connection, size: int, day: str, auto_mb: int, daily: int, free: int) -> bool` — all of: `contact.encrypted`; `size <= auto_mb * 1024 * 1024`; today's count (`contact.auto_files_count` if `contact.auto_files_day == day` else 0) `< daily`; `free >= size + DISK_MARGIN`.
  - `class FileManager(store: ChatStore, keyring: KeyRing, events: MessageEvents, name_for: Callable[[str], str], disk_free: Callable[[Path], int] = <shutil.disk_usage(...).free of the nearest existing parent>)`, Tk thread only:
    - `registry: InboundRegistry` (the app passes `registry.handle_connection` to `ChatServer(on_file=…)`).
    - `load() -> None` — index every file row by id (`file_messages()`); in `receiving` → `interrupted` (row updated); register an `Expected` for each in `interrupted`; out `preparing` → `failed` `"not sent"`; out `sending` → `interrupted`; then `expire(now)` and `store.sweep_files()`.
    - `on_control(message: Message, decoded: Decoded) -> bool` — True when it should sound like a received message (a new offer). Unknown kinds, unknown file ids and controls from a connection without a password are ignored. Receive side:
      - `file_offer`: `parse_offer` fails → notice `BROKEN_OFFER`; an id already indexed → ignored; else save a row `replace(message, text=offer.name, status="success", payload=None, file=FileInfo(…, state="offered"))`; if `auto_accept(...)` → `store.note_auto_file(...)` and `accept(file_id)`.
      - `file_cancel` on an in row in `offered`/`receiving`/`interrupted`: registry.cancel, delete the partial file, state `cancelled`, or `failed` with `ctl["reason"]` (≤ 200 chars) when given.
    - `accept(file_id) -> None` — in `offered` only; free space `< size + DISK_MARGIN` → notice `f"Not enough disk space for {name}"` and stays `offered`; else new random `key` (32 bytes) and `disk` (`secrets.token_hex(16)`), creates `files_dir`, state `receiving`, `registry.expect(Expected(..., post=events.poster()))`, `events.send_control(addr, port, {"kind": "file_accept", "file_id": id, "first": 0})`.
    - `decline(file_id) -> None` — in `offered` only: state `declined`, sends `file_decline`.
    - `cancel(file_id) -> None` (in side here; Task 9 adds the out side) — in `receiving`/`interrupted`: registry.cancel, delete partial, state `cancelled`, sends `file_cancel`.
    - `resume(file_id) -> None` (in side) — in `interrupted`: re-register `Expected`, state `receiving`, sends `file_accept` with `"first": EncryptedFile(...).pieces_on_disk(size)`.
    - `delete_file(file_id) -> None` — any state but `deleted`: first declines (in `offered`) or cancels (in `receiving`/`interrupted`; out side in Task 9) **with** the usual message to the other side; then deletes the stored file and saves `replace(file, state="deleted", key=None, disk="", path="", thumb=None)`.
    - `on_event(kind: str, *args) -> None` — `file_progress` updates `live`; `file_finished` for an in row: `done` → state `done`; `failed` → delete partial, state `failed` + reason; `interrupted` → state `interrupted`; `control_failed` for a `file_accept` → state `interrupted` (Resume sends it again), for decline/cancel → notice `f"Couldn't tell {contact} about {name}: {error}"`. Events for unknown ids are ignored.
    - `live() -> dict[str, tuple[str, int]]` — file id → (`"sending"`/`"receiving"`/`"saving"`, percent 0–100) for running transfers and saves.
    - `save_as(file_id, dest: Path) -> None` — in `done` with a stored copy (or an out row with a stored screenshot): a thread runs `EncryptedFile.export` posting `file_save_progress` / `file_saved`; on `file_saved` a notice `f"Saved {name}"` or `f"Couldn't save {name}: {error}"`.
    - `open_bytes(file_id) -> bytes | None` — the whole decrypted content (stored copy) or the original file for an out row whose `PlainSource.problem()` is `None`; `None` above 64 MiB (`MAX_PREVIEW_BYTES = 64 << 20`) or on any error.
    - `prune() -> None` — ids whose row is gone (`store.message(row_id) is None`): cancel their transfer, drop them; then `store.sweep_files()`. Sends nothing.
    - `forget() -> None` — cancel every transfer and save, clear the index and `live`. Sends nothing.
    - `take_notices() -> list[str]` — notices since the last call (the app shows them after redrawing the log).

- [ ] **Step 1: Write the failing tests** (`tests/test_file_line.py` pure; `tests/test_files.py` uses the `store` fixture, a real `KeyRing` with one password contact, a fake `events` object recording `send_control` calls and giving a recording `poster()`, `disk_free=lambda p: 10 << 40`)

```python
# test_file_line.py
def test_format_size():  # 0 → "0 B", 380*1024 → "380 KB", 2.4 MiB → "2.4 MB", 1.8 GiB → "1.8 GB"
def test_describe_incoming_offer():  # texts == ["📎 trip.mp4 · 1.8 GB", " · ", "Accept", " · ", "Decline"],
                                      # actions [None, None, "accept", None, "decline"]
def test_describe_waiting_and_receiving_percent():  # "waiting for 1977Mustang to accept"; live ("receiving", 63) → "receiving 63%"
def test_describe_failed_and_saving():  # "failed: checksum mismatch"; in done + live ("saving", 20) → "saving 20%"
def test_show_thumbnail_hidden_when_deleted():

# test_files.py
def test_safe_name_cases():
    assert safe_name(r"..\..\evil.exe") == "evil.exe"
    assert safe_name("CON.txt") == "_CON.txt"
    assert safe_name("a\x00b\x1fc?.png") == "abc.png"
    assert safe_name(" .. ") == "file"
    assert len(safe_name("x" * 500 + ".jpg")) == 200 and safe_name("x" * 500 + ".jpg").endswith(".jpg")
def test_parse_offer_rejects_bad_fields():  # size -1, size True, size 33 GiB, sha "xyz", file_id "ZZ" → None
def test_parse_offer_drops_oversized_thumb():  # 70 KB thumb → Offer with thumb None
def test_auto_accept_rules():  # under limit → True; over limit → False; 10th today → False; new day → True;
                               # free < size + 1 GiB → False; no password → False
def test_small_offer_auto_accepts_and_counts():  # on_control(offer) → row state "receiving", file_accept sent with
                                                  # first 0, contact auto_files_count 1, registry has the id
def test_big_offer_waits_then_accept():  # 300 MB offer → "offered", nothing sent; accept() → "receiving", file_accept sent
def test_eleventh_file_waits_and_manual_accept_does_not_count():
def test_low_disk_space_keeps_waiting_with_notice():
def test_broken_offer_notice():  # {"kind":"file_offer","size":-1,…} → take_notices() == ["Ignored a broken file offer from Bob"]
def test_duplicate_offer_ignored():
def test_decline_sends_and_marks():
def test_finished_done_and_failed():  # on_event("file_finished", id, "done", "") → "done";
                                       # "failed" → "failed", reason kept, partial file deleted
def test_interrupted_then_resume_sends_first_missing_piece():  # 3 pieces on disk → file_accept first 3
def test_delete_file_on_receiving_cancels_and_tells_sender():  # sends file_cancel, state "deleted", stored file gone, thumb None
def test_delete_kept_done_file():  # keep stays True, state "deleted"
def test_cancel_from_sender_marks_failed_with_reason():
def test_load_marks_receiving_interrupted_and_registers():
def test_prune_after_delete_logs_cancels_quietly():  # delete_messages_for_peer; prune → registry cancelled, no send_control
def test_forget_clears_everything_quietly():  # forget() → registry has no entries, live() == {}, no send_control
def test_accept_failed_to_send_becomes_interrupted():
def test_save_as_exports_plaintext(tmp_path):  # pump the recorded events until file_saved; dest bytes == content
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_file_line.py tests/test_files.py -q`.
- [ ] **Step 3: Implement** `chatter/file_line.py` and the receive side of `chatter/files.py`.
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/files.py chatter/file_line.py tests/test_files.py tests/test_file_line.py --then git commit -m "feat: receive files: offers, accept rules, storage states"`

---

### Task 9: FileManager — sending, and two apps end to end

**Files:**
- Modify: `chatter/files.py`
- Create: `tests/file_nodes.py` (a two-node harness, no Tk)
- Test: `tests/test_files_send.py`

**Interfaces:**
- Consumes: Task 8's `FileManager`, Task 6's `upload`/`PlainSource`/`StoredSource`, Task 3's `make_thumbnail`/`is_image_mime`, Task 2's `hash_file`.
- Produces (added to `FileManager`):
  - `send_file(conn_key: str, path: Path) -> str | None` — error text or None. Refuses: unknown contact or no password → `f"Set a password for {name} to send files"`; not a regular file → `"Pick a file to send"`; size > `MAX_FILE_SIZE` → `"Files can be at most 32 GB"`. Saves an out row (`Message(now, address, port, name, "out", peer=address, file=FileInfo(id, safe_name(path.name), size, "", mime=mimetypes.guess_type(...)[0] or octet-stream, state="preparing", path=str(path), mtime_ns=st.st_mtime_ns))`) and starts a thread that hashes the file and, for image MIME types, makes the thumbnail, posting `file_prepared`.
  - `send_screenshot(conn_key: str, png: bytes) -> str | None` — name `f"screenshot-{%Y%m%d-%H%M%S}.png"`, stored with `EncryptedFile.write_all` under a new key/disk, thumbnail and SHA-256 computed inline, row saved straight in `offered` with `offered_at`, offer sent.
  - On `file_prepared` for a `preparing` row: error, or `PlainSource.problem()` not None → `failed` with the reason; else `sha256`, `thumb`, `offered_at=now`, state `offered`, send `file_offer` (`{"kind", "file_id", "name", "size", "sha256", "mime", "thumb": base64 or None}`).
  - Out side of `on_control`: `file_accept` for an out row in `offered`/`interrupted`/`sending` (not uploading) → state `sending`, start `upload` on a thread (`UploadJob` with `PlainSource` or `StoredSource`, `post=events.poster()`, a shared `threading.Semaphore(MAX_UPLOADS)`); for an out row in `done`/`declined`/`cancelled`/`failed`/`not_accepted`/`deleted` → reply `file_cancel` with reason `"no longer available"`. `file_decline` → cancel upload, delete a stored screenshot, state `declined`. `file_cancel` → cancel upload, state `cancelled` (or `failed` + reason), delete a stored screenshot.
  - Out side of `on_event("file_finished")`: `done` → `done`; `interrupted` → `interrupted`; `refused` → `failed` `"the other side stopped the transfer"`; `failed` → `failed` + reason; `source_failed` → `failed` + reason **and** send `file_cancel` with that reason. `control_failed` for a `file_offer` → `failed` `"couldn't reach {contact}"`.
  - Out side of `cancel` (`preparing`/`offered`/`sending`/`interrupted`): stop the hash/upload thread, send `file_cancel`, delete a stored screenshot, state `cancelled`. Out side of `resume` (`interrupted`): start the upload again. `delete_file` on an out row cancels first (with message) when unfinished.
  - `expire(now: datetime.datetime) -> None` — out `offered` rows whose `offered_at` is more than `OFFER_DAYS` days old → `not_accepted`, `path=""`, stored screenshot deleted.
  - `close(timeout: float) -> None` — cancel every thread and wait up to `timeout` in total.
- `tests/file_nodes.py`: `Node(tmp_path, name)` = `ChatStore` + vault, `KeyRing`, `MessageEvents`, `ChatServer(events.received, events.server_error, on_file=files.registry.handle_connection)` on port 0, `FileManager`; `pair(a, b, password)` saves each as the other's contact on 127.0.0.1 with the same password; `pump(*nodes, until, timeout=5)` drains each node's `events.take()` and dispatches like the app will (`received` with `decoded.control` → `on_control`, `control_sent` → `store.add_seen`, file event kinds and `control_failed` → `on_event`).

- [ ] **Step 1: Write the failing tests** (`PIECE_SIZE` patched to 1024 unless noted; transfers over real sockets)

```python
def test_send_small_file_end_to_end(tmp_path):  # a sends 10.5-piece file to b → b auto-accepts, both "done",
                                                 # b's stored copy exports to the same bytes, a's line "done"
def test_send_image_carries_thumbnail(tmp_path):  # a PNG → b's row has thumb, load_thumbnail(thumb) not None
def test_big_file_waits_for_accept_then_completes(tmp_path):  # b's auto_mb 0 → offered on both; b.accept → done
def test_decline_reaches_sender(tmp_path):  # a's state "declined"
def test_receiver_cancel_mid_transfer(tmp_path):  # slow source (monkeypatched read sleeps) → a "cancelled", b "cancelled"
def test_sender_cancel_mid_transfer(tmp_path):  # b "cancelled", partial file gone from b's files/
def test_file_changed_before_accept(tmp_path):  # b auto_mb 0; a's file rewritten; b.accept → a "failed: the file changed",
                                                 # b "failed: the file changed"
def test_interrupted_then_resume_after_restart(tmp_path):  # stop b's server mid-transfer, delays tiny → a interrupted;
    # rebuild b's FileManager from its store (load) and restart its server on the same port; a.resume → both done
def test_screenshot_send_stored_encrypted_on_sender(tmp_path):  # a.send_screenshot(png) → a's files/ has the copy
    # (no PNG signature in its bytes), b done, a.open_bytes(id) == png
def test_zero_byte_file_end_to_end(tmp_path):
def test_offer_expires_after_30_days(tmp_path):  # b auto_mb 0; a.expire(now + 31 days) → "not_accepted", path ""
def test_accept_after_expiry_gets_cancelled(tmp_path):  # then b.accept → b "failed: no longer available"
def test_no_password_contact_refused(tmp_path):  # send_file → "Set a password for … to send files"
def test_messages_flow_during_transfer(tmp_path):  # a.events.send text during a slow transfer → b receives it first
def test_real_piece_size_end_to_end(tmp_path):  # PIECE_SIZE unpatched, 3.5 MiB → done
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_files_send.py -q`.
- [ ] **Step 3: Implement** the send side in `chatter/files.py` and the harness in `tests/file_nodes.py`.
- [ ] **Step 4: Run to pass** — `RUN pytest tests/test_files_send.py tests/test_files.py tests/test_transfer.py -q`.
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/files.py tests/file_nodes.py tests/test_files_send.py --then git commit -m "feat: send files and screenshots with resume, cancel and expiry"`

---

### Task 10: File lines in the log, and the image viewer

**Files:**
- Modify: `chatter/log_view.py`
- Create: `chatter/file_viewer.py`
- Test: `tests/test_log_view.py`, `tests/test_file_viewer.py`

**Interfaces:**
- Consumes: `file_line.describe`, `file_line.show_thumbnail` (Task 8); `thumbs.load_thumbnail`, `thumbs.load_image` (Task 3).
- Produces:
  - `LogView(parent, on_peer_click, on_need_more=None, on_keep=None, on_file_action: Callable[[Message, str], None] | None = None, on_delete_file: Callable[[Message], None] | None = None)`.
  - `LogView.show(messages, colors, names=None, addresses=None, highlight="", live: dict[str, tuple[str, int]] | None = None)` — the redraw key also includes each message's `(file.state, file.reason)` and `live`. A file message draws `★`/arrow/name as today, then the `describe(...)` segments (`contact` = the name drawn on the line); a segment with an action gets the tags `FILE_ACTION_TAG = "fileaction"` and `f"fa:{action}"` (underlined, bold), plus the line's `msg{i}` tag. When `show_thumbnail(m)`, a newline and an indented embedded image follow (`ImageTk.PhotoImage` of `load_thumbnail(thumb)`, cached by file id in `self._thumbs`, cleared by `clear()`), tagged `fa:view` and `msg{i}`; an undecodable thumbnail is skipped. Search highlighting applies to the file name.
  - Clicking a `fileaction` segment calls `on_file_action(message, action)` (and not `on_peer_click`).
  - `message_menu(message)` for a file message: Keep checkbutton as today, then `DELETE_FILE_LABEL = "Delete file"` → `on_delete_file(message)`, disabled when the state is `deleted`.
  - `chatter/file_viewer.py`: `ImageViewer(master, title: str, image: Image.Image, on_save: Callable[[], None])` (`tk.Toplevel`): the image scaled to fit 80% of the screen (never enlarged), a **Save as…** button calling `on_save`, Escape closes. Nothing written to disk.

- [ ] **Step 1: Write the failing tests** (`tk_root` fixture; build messages with `FileInfo`)

```python
def test_file_offer_line_text(tk_root):  # "Bob: 📎 trip.mp4 · 1.8 GB · Accept · Decline"
def test_click_accept_calls_file_action(tk_root):  # find the "fa:accept" range; event at its bbox → ("accept") recorded,
                                                    # on_peer_click not called
def test_live_progress_redraws(tk_root):  # show(..., live={id: ("receiving", 10)}) then 63 → text has "receiving 63%"
def test_state_change_redraws_same_ids(tk_root):  # same message ids, file state offered → done → "Save as…"
def test_thumbnail_embedded_and_clickable(tk_root):  # text.image_names() has one image; its index carries "fa:view"
def test_bad_thumbnail_skipped(tk_root):  # thumb b"junk" → no image, line still drawn
def test_menu_has_delete_file(tk_root):  # labels == ["Keep (never auto-delete)", "Delete file"]; deleted → entry disabled
def test_text_message_menu_unchanged(tk_root):  # only the Keep entry
def test_search_highlights_file_name(tk_root):
# tests/test_file_viewer.py
def test_viewer_scales_down_large_image(tk_root):  # 5000x4000 → displayed size ≤ 80% of the screen, aspect kept
def test_viewer_save_button_calls_back(tk_root):
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_log_view.py tests/test_file_viewer.py -q`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/log_view.py chatter/file_viewer.py tests/test_log_view.py tests/test_file_viewer.py --then git commit -m "feat: file lines with thumbnails and actions; image viewer"`

---

### Task 11: Attach, paste, Settings > Files… and the screenshot question

**Files:**
- Modify: `chatter/widgets.py`, `chatter/menus.py`
- Create: `chatter/file_dialogs.py`
- Test: `tests/test_widgets.py`, `tests/test_menus.py`, `tests/test_file_dialogs.py`

**Interfaces:**
- Consumes: `storage.MAX_AUTO_MB`, `storage.MAX_DAILY_AUTO` (Task 4).
- Produces:
  - `MessageInput(parent, on_send, on_attach: Callable[[], None] | None = None, on_paste: Callable[[], bool] | None = None)`: a `📎 Attach…` button (`self.attach_button`) left of Send calling `on_attach`; `set_attach_state(enabled: bool, tip: str = "") -> None` — disabled shows `tip` in a `Tooltip` on hover. `<<Paste>>` on the text box calls `on_paste()` first; True → `"break"` (the default paste is skipped).
  - `SettingsMenu(..., on_files: Callable[[], object])` — `"Files…"` right after `"Auto-delete…"`.
  - `chatter/file_dialogs.py`:
    - `FilesDialog(master, auto_mb: int, daily: int, on_save: Callable[[int, int], None])` (`tk.Toplevel`, title `"Files"`): two spinboxes labelled `"Download automatically up to (MB)"` and `"Automatic downloads per contact per day"`, hint `"Bigger files, and files past the daily number, wait for Accept."`, error `FILES_ERROR = f"Use whole numbers: 0-{MAX_AUTO_MB} MB and 0-{MAX_DAILY_AUTO} per day."`; `save() -> bool` (Return saves, Escape closes) as `_AutoDeleteBase` does.
    - `ScreenshotDialog(master, name: str, image: Image.Image, on_send: Callable[[], None])`: title `"Send screenshot"`, text `f"Send this screenshot to {name}?"`, a preview at most 320×320, **Send** (calls `on_send`, closes) and **Cancel**; Return sends, Escape cancels.

- [ ] **Step 1: Write the failing tests**

```python
def test_attach_button_calls_back(tk_root):  # invoke() → called
def test_attach_disabled_with_tip(tk_root):  # set_attach_state(False, "Set a password…") → state disabled, tip text kept
def test_paste_hook_breaks_when_handled(tk_root):  # on_paste returns True → event_generate("<<Paste>>") leaves the box empty
def test_paste_falls_through(tk_root):  # on_paste False and clipboard "hi" → box contains "hi"
def test_settings_menu_has_files_after_auto_delete(tk_root):
def test_files_dialog_saves_values(tk_root):  # set 50 / 3 → on_save(50, 3), window gone
def test_files_dialog_rejects_bad_values(tk_root):  # "-1" or "abc" or 1001 per day → FILES_ERROR shown, not saved
def test_screenshot_dialog_send_and_cancel(tk_root):
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_widgets.py tests/test_menus.py tests/test_file_dialogs.py -q`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run to pass.**
- [ ] **Step 5: Commit** — `RUN ruff check . --then git add chatter/widgets.py chatter/menus.py chatter/file_dialogs.py tests/test_widgets.py tests/test_menus.py tests/test_file_dialogs.py --then git commit -m "feat: attach button, screenshot paste, Settings > Files"`

---

### Task 12: Wire it into the app; README and 2.7.0

**Files:**
- Modify: `chatter/app.py`, `chatter/config.py` (`APP_VERSION = "2.7.0"`), `README.md`
- Test: `tests/test_app_files.py` (new; reuses `test_app`'s `app` fixture, `pump`, `log_text` by import)

**Interfaces:**
- Consumes: everything above.
- Produces (in `ChatApp`):
  - `self.files = FileManager(store, self.keyring, self.events, self.connections.name_for)`, created before `self.server`; `ChatServer(self.events.received, self.events.server_error, on_file=self.files.registry.handle_connection)`.
  - `_apply_events`: a `received` event whose `decoded.control` is set goes through `_check_received` (repeat / too old → notice, dropped), then `files.on_control`; a True result plays `received` and flashes the title; never saved as a text row. File event kinds and `control_failed` go to `files.on_event`; `control_sent` → `_remember_id(msg_id, now)`. Any of these marks the log for a redraw; after the redraw, `files.take_notices()` join the batch's notices.
  - `_retry_undecrypted`: a decoded frame with `control` set is deleted (`store.delete_message`), not resolved.
  - `_on_unlock` (first load): `files.load()` after `connections.reload()`.
  - `_on_auto_deleted(removed)`: always first `files.prune()` and `files.expire(datetime.datetime.now())`, then as today.
  - `delete_logs`: `files.prune()` after `delete_messages_for_peer`.
  - `erase_everything`: `files.forget()` just before `store.erase_everything`; on an erase failure `files.load()` again. `_on_reset`: `files.forget()`. `close()`: `files.close(SEND_JOIN_SECONDS)` after `events.join_senders`; saves-only pass skips control/file events.
  - `refresh()`: `log_view.show(..., live=self.files.live())`; while any transfer or save is live, the 1 s poll redraw shows progress (no extra timer).
  - `attach() -> None` — no target → the existing "Select who to send to…" error; else `filedialog.askopenfilename(parent=root)`; a chosen path → `files.send_file`; an error text → `messagebox.showerror("Error", text)`.
  - `paste_image() -> bool` — `PIL.ImageGrab.grabclipboard()`; not an `Image` → False; no target or no password → the matching error, True; else `ScreenshotDialog(root, name, image, on_send=lambda: <files.send_screenshot(target, png_bytes(image)), error shown>)` via `self.dialogs.open("screenshot", …)`, True.
  - `_update_recipient` also calls `message_input.set_attach_state(contact.encrypted, "" if encrypted else f"Set a password for {name} to send files")`; no target → `(False, "Select a connection first")`.
  - `on_file_action(message, action)`: `accept`/`decline`/`cancel`/`resume` → the `FileManager` method; `save` → `filedialog.asksaveasfilename(parent=root, initialfile=file.name)` → `files.save_as`; `view` → `files.open_bytes` → `thumbs.load_image` → `ImageViewer` via `self.dialogs.open("viewer", …)` with **Save as…** doing the `save` action; nothing happens when the bytes or image are `None`. Then `refresh()` and show `take_notices()`. Nothing while locked.
  - `on_delete_file(message)`: kept → `messagebox.askyesno("Delete file", f"Delete the kept file {name}? The line stays.")`; then `files.delete_file`, `refresh()`.
  - `open_files_settings() -> FilesDialog | None` (nothing while locked) → `store.set_file_settings`.
- README: a **Send files** section (Attach…, Ctrl+V screenshots, the line states, Accept rules with the 200 MB / 10 per day defaults and **Settings > Files…**, Save as…, viewer, Delete file, Keep; files stored encrypted in `files/` next to `chat_app.db`, covered by auto-delete, Delete Logs, Erase and Forgot password?; only password contacts; Direct only; what the other side is told), **Changes in 2.7.0** at the top of the changes list, "What's next" item 1 removed (renumber), "Working now" gains a files bullet, the Layout list gains the new modules, the Privacy section notes what file rows reveal (a file row is larger; `files/` holds one opaque file per stored file, its size showing roughly the file's size).

- [ ] **Step 1: Write the failing tests** (`app` fixture; `PIECE_SIZE` patched to 1024; offers and file events injected through `app.events.queue` the way the network would, or with a second `file_nodes.Node` as the peer on 127.0.0.1)

```python
def test_incoming_offer_shows_accept_line(app):  # peer Node offers a 300 MB-declared file → log_text has "Accept · Decline",
                                                  # sound "received" played
def test_accept_click_receives_file(app, tmp_path):  # peer Node sends a real small file with auto_mb 0; on_file_action(m, "accept")
                                                      # → pump until "Save as…" in log_text
def test_repeated_offer_dropped(app):  # same sealed frame twice → "Ignored a repeated message from …" notice, one row
def test_attach_disabled_without_password(app):  # target without password → attach_button disabled
def test_attach_sends(app, monkeypatch, tmp_path):  # askopenfilename patched → files.send_file called with that path
def test_paste_screenshot_opens_dialog(app, monkeypatch):  # grabclipboard → Image; paste_image() True, dialog "screenshot" open
def test_paste_text_falls_through(app, monkeypatch):  # grabclipboard → None → False
def test_delete_logs_removes_received_file(app):  # after a done receive: delete_logs → stored file gone, nothing sent to the peer
def test_erase_cancels_transfer_and_removes_files(app):  # mid-transfer: erase_everything(TEST_PW) → files_dir gone,
                                                          # later events from that transfer change nothing
def test_reset_forgets_files(app):  # _on_reset path → files.live() == {}
def test_auto_delete_prunes_file_rows(app):  # contact rule 1 day, old file row → run → stored file gone
def test_files_settings_dialog_saves(app):  # open_files_settings() → save 50/3 → store.file_settings() == (50, 3)
def test_delete_kept_file_asks(app, dialogs):  # askyesno recorded with "Delete the kept file"
def test_title_shows_version():  # APP_TITLE ends with "v2.7.0"
```

- [ ] **Step 2: Run to fail** — `RUN pytest tests/test_app_files.py -q`.
- [ ] **Step 3: Implement** the app wiring, bump `APP_VERSION`, write the README sections.
- [ ] **Step 4: Run the whole suite** — `.venv/Scripts/pythonw.exe C:/Users/User/AppData/Local/Temp/claude/s/819554251955/scratchpad/quiet.py --keep-going C:/Users/User/AppData/Local/Temp/claude/s/819554251955/scratchpad/out.txt pytest -q --then ruff check .`; expected: everything passes (the previous baseline was 683 passed, 14 skipped, plus the new tests), ruff clean.
- [ ] **Step 5: Commit** — `RUN git add chatter/app.py chatter/config.py README.md tests/test_app_files.py --then git commit -m "feat: send files (v2.7.0)"`

---

## Execution notes

- Branch: `feat/file-transfer`, from `main` once the 2.6.1 follow-ups are merged (sole coder: finished branches merge into `main` and are pushed).
- Every subagent dispatch repeats the process rule (pythonw + `quiet.py`, no console windows, no focus tests, no screenshots, no running the app).
- Not run here: real two-PC transfer and the on-screen look of file lines; ask the user to try both (and a screenshot for the README) at a time they choose.
