# Code Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the 1,250-line `pychatter.py` into a small, tested package with no module globals, no parameter soup and none of the bugs listed under Findings, keeping the v1.1.0 UI and wire protocol unchanged.

**Architecture:** A `chatter/` package split by responsibility: storage (SQLite), colors (pure WCAG math), network (server/client), sound, message history, widgets, log view, and one `ChatApp` class that owns the widgets and replaces `create_gui()` plus the 12 functions that pass `connections_listbox, log_text, current_log_label, custom_dropdown` around. Background threads never touch Tk; they post to a `queue.Queue` that the UI drains with `after()`.

**Tech Stack:** Python 3.13, tkinter + ttkbootstrap 1.10.1, pygame 2.6.1, sqlite3, pytest, ruff.

**Spec:** User request, 2026-12-07: *"review the code for slop, errors, bloat, huge functions, bizarre and hard to manage class/definition/variables _helpers etc so the code is cleaned up and more professional."* The review's results are the **Findings** section below; every finding maps to a task.

**Prerequisite:** ✅ Done. The v1.1.0 UI work is committed (`44558f6`); the work runs on branch `cleanup-and-lock`.

**Status:** ✅ Complete (2026-12-07). All 8 tasks passed review; the final whole-branch review passed after one fix wave (`4f03f2e`..`ce50033`): atomic direction migration, single FIFO send worker (in-order delivery), Freeze refreshes when unchecked, slop removal, shared `WHITE`/`HINT_FONT`, README 1.2.0 notes. 93 tests passing, ruff clean. Two leftovers carry into lock-screen Task 3: at close, save sends still queued behind a dead host as failures; remove ChatApp's variable traces on close.

## Global Constraints

- Python 3.13; Windows 11 is the primary platform.
- UI must look and behave like v1.1.0 (same layout, labels, colors, key bindings). The only behavior changes allowed are the bug fixes in Findings.
- Wire protocol unchanged: one TCP connection per message, UTF-8 bytes, sender closes after `sendall`. Old clients must still interoperate.
- An existing `chat_app.db` from v1.1.0 must open and migrate in place with no data loss.
- Runtime dependencies stay `ttkbootstrap==1.10.1`, `pygame==2.6.1`, `pillow==11.1.0`. Dev/tool deps go in `requirements-dev.txt`.
- DB and `.wav` files resolve relative to the app folder (`Path(__file__).resolve().parent`), never the current working directory.
- No mutable module-level globals. Modules ≤ ~300 lines, functions ≤ ~40 lines.
- Run tests with `.venv/Scripts/python.exe -m pytest -q`; lint with `.venv/Scripts/python.exe -m ruff check .`
- End state: `APP_VERSION = "1.2.0"`.

## Findings (the review)

**Errors**

| # | Where | Problem | Task |
|---|---|---|---|
| F1 | `start_server.server_thread` | Assigns `server_socket_instance` without `global`, so `stop_server()` never closes the socket; stop only works because of the 1 s accept timeout. | 3 |
| F2 | `start_server` / `stop_server` | Stop then Start within 1 s: Start clears the stop event before the old thread exits, so two threads run, the second bind fails ("Fatal server error") and the button still says Running. | 3 |
| F3 | `handle_client` + `queue.Queue(maxsize=10)` | Nothing reads the queue, so from the 11th received message on every handler blocked and the message was never saved. **Reproduced: 15 sent, 10 saved.** Hot-fixed on 2026-12-07 with `put_nowait`; the queue gets a real consumer in Task 7. | 3, 7 |
| F4 | `log_callback`, `start_flashing_title` | Called from server threads but touch Tk widgets and the title. Tkinter isn't thread-safe, so this can hang or crash at random. | 7 |
| F5 | `create_gui`, `toggle_server_status` | `poll_logs` is started at launch and again on every Start, so each restart adds another once-a-second redraw loop. | 7 |
| F6 | `fetch_and_display_logs` | Redraws the whole log every second: the scroll jumps to the bottom, selected text is lost, and the 500-row load on scroll is replaced by 100 rows a second later. | 6 |
| F7 | `log_callback` | Received messages play the *sent* sound: the `ip:port$` regex never matches a log line. | 4, 7 |
| F8 | `__main__` | `if init_sound(): create_gui()` means a missing `.wav` stops the app from opening at all. | 4 |
| F9 | `send_message` | No timeout, and it runs on the UI thread, so an unreachable host freezes the window for about 21 s. | 3, 7 |
| F10 | `create_gui` | Sets `log_text` to `state="normal"` "to keep it read-only", so the log is editable until the next redraw. | 6 |
| F11 | `fetch_and_display_logs` | Yours vs theirs is guessed from "port is a saved connection's port", which breaks when an incoming port matches or a connection is deleted. Store a `direction` column instead. | 1, 6 |
| F12 | `flash_taskbar`, `stop_flashing_taskbar` | Use `ctypes`, `FLASHWINFO` and `win32gui`, which are never imported. Dead code that would raise NameError. | 7 |
| F13 | `start_flashing_title`, `stop_flashing_on_focus` | Depend on a global `app` that only exists under `__main__`. | 7 |
| F14 | 11 call sites | `"chat_app.db"` and `.wav` paths are relative to the working directory, so launching from another folder silently creates a new empty DB. | 1, 4 |
| F15 | `db_manager.py` | Imports `cryptography` (not in requirements), isn't used by the app, and uses AES-CBC with no authentication. | 8 |
| F16 | `__main__` | `except Exception: print("Unhandled exception")` hides tracebacks. | 7 |

**Bloat:** unused `play_background_music`, `stop_background_music`, `set_volume`, `update_db_schema`, `latest_log_timestamp` and the `total_messages` query; `message_queue` threaded through 4 signatures; two queries in `fetch_and_display_logs` that both reduce to `WHERE ip = ?`; open/commit/close boilerplate copied into about 10 DB functions; scratch scripts (`testcolors.py`, `makebase64.py`) at the repo root.

**Structure and naming:** a ~220-line `create_gui` full of closures; 7 globals mutated via `global`; one value called `custom_dropdown` / `ip_dropdown` / `custom_dropdown_var`; `selected_connection` meaning a StringVar in one function and a str in another; names that hide what they do (`log_callback` appends to the UI, `fetch_and_display_logs` does DB + rendering, `modified_poll_logs`); leftover comments ("# go boldly forth", "# Tag configuration remains the same...", "# Increased default limit", a duplicated "# Log controls").

## Execution Rulings (pre-flight, 2026-12-07)

- **R1:** If creating and destroying `tb.Window` across tests proves unstable (ttkbootstrap's Style is a singleton), `tk_root` becomes session-scoped with per-test cleanup.
- **R2:** All DB writes happen on the Tk thread in `ChatApp._drain_events`; server and send threads only `events.put(...)`. Before Task 7, the code saves where it does today.
- **R3:** `LogView` colors a line by exact `ip:port`, then by any saved color for that IP, then white (keeps v1.1.0's look for incoming ephemeral ports).
- **R4:** `ChatApp` grids `main_frame` at root row 0, column 0, both with weight 1.
- **R5:** `ChatApp.__init__` calls `self._repair_colors()`; `main()` doesn't call private methods.
- **R6:** Ruff excludes `tools/` (`extend-exclude = ["tools"]`).
- **R7** (added during Task 3): pytest runs with `addopts = "--capture=sys"` in `pyproject.toml`, because fd-level capture intermittently breaks Tcl init on Windows. Task 8 adds ruff config to the existing file.
- **R8** (added during Task 3): `pychatter.py` keeps CRLF line endings; new files use LF.
- **R9** (Task 5): `MessageInput` owns the input row (Text, scrollbar, Send, hint) and exposes `submit()`. `on_send` returning False keeps the text.
- **R10** (Task 6): `LogView.limit` (default 100) becomes 500 when the scrollbar is released near the top and calls `on_need_more()`. Callers query with `log_view.limit` and reset it to 100 when the filter changes.
- **R11** (Task 7): `ChatApp.close()` cancels its `after()` loops, stops the server and unbinds its root bindings. `main()` and tests call it.
- **R12** (Task 7): Add Connection stops after a "Database Error" instead of also showing "Success".
- **R13** (Task 7): `app.py` was trimmed to about 300 lines by extracting classes rather than accepting about 400.
- **R14** (Task 8): Task 8 also fixes the leftover `network.py` items: close the socket on `OverflowError`; close before joining in `stop()`; join live handler threads with a bounded timeout.
- **Testing note** (Task 5): `tk_root` is session-scoped. Tests must clean up any root bindings, grid configuration and `after()` callbacks they create.

## Target Layout

```
pychatter.py            main() only
chatter/__init__.py
chatter/config.py       moved from ./config.py, plus APP_DIR, DB_PATH, SOUND_DIR
chatter/colors.py       WCAG math and palette helpers (pure)
chatter/storage.py      ChatStore: all SQLite access, schema and migration, settings
chatter/network.py      send_message(), ChatServer
chatter/sound.py        Sounds
chatter/history.py      MessageHistory (pure)
chatter/widgets.py      ColorPicker, ConnectionDropdown, MessageInput
chatter/log_view.py     LogView
chatter/app.py          ChatApp
tests/                  one test module per chatter module, plus conftest.py
tools/                  db_dumper.py, db_manager.py, make_wavs.py, sound_presets_wavemaker.py, makebase64.py
```

## Review Focus

1. **Upgrading a v1.1.0 database** (no `direction` column, legacy color names like `"red"`) opens, migrates, and your old messages still show as yours. Owned by Task 1 (`test_migrates_v110_database`).
2. **Launching from another folder** (a shortcut or `start.bat`) uses the same DB. Owned by Task 1 (`test_db_path_independent_of_cwd`).
3. **A peer on the old version** (raw socket, `sendall`, close) is still received. Owned by Task 3 (`test_receives_from_legacy_client`).
4. **Rapid Start/Stop clicks** never leave two servers or a stuck "Running" button. Owned by Task 3 (`test_restart_same_port_immediately`) and Task 7 (`test_toggle_server_twice_fast`).
5. **Sending to an unreachable host** doesn't freeze the window. Owned by Task 7 (`test_send_does_not_block_ui`).

---

### Task 1: Test harness, paths and `ChatStore`

**Files:**
- Create: `chatter/__init__.py`, `chatter/storage.py`, `tests/conftest.py`, `tests/test_storage.py`, `requirements-dev.txt`
- Move: `config.py` → `chatter/config.py` (add `APP_DIR = Path(__file__).resolve().parent.parent`, `DB_PATH = APP_DIR / "chat_app.db"`, `SOUND_DIR = APP_DIR`)
- Modify: `pychatter.py`: replace every `sqlite3` call with `ChatStore` methods (the app keeps working between tasks)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Connection: ip: str; port: int; color: str` with `key` property → `"ip:port"`
  - `@dataclass(frozen=True) class Message: timestamp: str; ip: str; port: int; text: str; direction: Literal["in", "out"]; status: str = "success"; id: int | None = None`
  - `class ChatStore(db_path: Path)` with `init_schema() -> None`, `connections() -> list[Connection]`, `connection_colors() -> dict[str, str]`, `save_connection(ip: str, port: int, color: str) -> None` (upsert), `delete_connection(ip: str, port: int) -> None`, `save_message(msg: Message) -> int` (returns the new id), `messages(ip: str | None = None, limit: int = 100) -> list[Message]` (oldest first), `latest_message_id() -> int` (0 when empty), `delete_messages_for_ip(ip: str) -> int`, `key_for_ip(ip: str) -> str | None`, `get_setting(key: str, default: str | None = None) -> str | None`, `set_setting(key: str, value: str) -> None`
- Fixtures in `conftest.py`: `store` (a `ChatStore` on `tmp_path / "chat.db"`, schema initialized) and `tk_root` (a `tb.Window(themename="darkly")`, withdrawn, destroyed after the test)

- [x] **Step 1: Create `requirements-dev.txt`** with `-r requirements.txt`, `pytest`, `ruff`, `numpy==2.2.1`, `colorama==0.4.6`, `cryptography`, then install it.
- [x] **Step 2: Write the failing tests** in `tests/test_storage.py`:
  - `test_save_and_list_connections`: save two, `connections()` returns both, `key == "1.2.3.4:6443"`.
  - `test_upsert_changes_color`: saving the same ip:port twice leaves one row with the new color.
  - `test_delete_connection_keeps_messages`: messages for that IP survive the delete.
  - `test_messages_filter_and_order`: `messages(ip)` returns only that IP, oldest first; `limit=2` returns the newest 2.
  - `test_latest_message_id`: 0 when empty, and equals the id `save_message` returned.
  - `test_delete_messages_for_ip_returns_count`.
  - `test_settings_roundtrip`: `get_setting("x") is None`, then `set_setting("x", "1")` and `get_setting("x") == "1"`.
  - `test_migrates_v110_database`: build a DB with the v1.1.0 `CREATE TABLE` statements (copy them from the current `init_db`), insert connection `("10.0.0.1", 6443, "red")`, one row on port 6443 and one on port 51000; after `init_schema()` the 6443 row has `direction == "out"` and the 51000 row `"in"`.
  - `test_db_path_independent_of_cwd`: `os.chdir(tmp_path)`, then `config.DB_PATH.is_absolute()` and `DB_PATH.parent == APP_DIR`.
- [x] **Step 3: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py -q`. Expected: FAIL (`ModuleNotFoundError: chatter.storage`).
- [x] **Step 4: Implement `ChatStore`.** Use one `_connect()` context manager (commit on success, always close) for every method. `init_schema()` creates `connections`, `messages` (with `direction TEXT NOT NULL DEFAULT 'in'`) and `settings(key TEXT PRIMARY KEY, value TEXT)`. If `messages` lacks `direction`, add it and backfill `'out'` where `port` is a saved connection's port (today's rule, applied once).
- [x] **Step 5: Switch `pychatter.py` to `ChatStore`**: one module-level `store = ChatStore(DB_PATH)` for now (Task 7 removes it); `handle_client` saves `direction="in"` and `send_message` saves `direction="out"`.
- [x] **Step 6: Run** the full suite plus `python pychatter.py` (send one message to yourself). Expected: PASS, and the message appears.
- [x] **Step 7: Commit** `refactor: add ChatStore with direction column and absolute DB path`

> **Done:** `b77a624`, `e8e558a`. 13 tests passing. R1 check: creating a `tb.Window` per test is stable, so `tk_root` stays per-test. Deviation: `pychatter.save_connection` keeps the v1.1.0 "Database Error" dialog around `ChatStore.save_connection` (which raises); Task 7 must preserve that behavior. Deferred minors are in the ledger for the final review.

### Task 2: `colors.py`

**Files:** Create `chatter/colors.py`, `tests/test_colors.py`. Modify `pychatter.py` (import from here and delete the moved functions).

**Interfaces:**
- Produces: `relative_luminance(hex_color: str) -> float`, `contrast_ratio(fg: str, bg: str = LOG_BG) -> float`, `is_valid_hex(color: str | None) -> bool`, `is_readable(color: str | None) -> bool` (valid and ≥ `WCAG_AA`), `color_option_label(name: str, hex_color: str) -> str`, `color_name_for(hex_color: str) -> str`, `next_unused_color(used: Iterable[str]) -> str`

- [x] **Step 1: Write the failing tests:**
  - `test_contrast_known_values`: `round(contrast_ratio("#FFFFFF"), 2) == 13.39` and `round(contrast_ratio("#000000", "#FFFFFF"), 1) == 21.0`.
  - `test_palette_all_aa`: every `CONNECTION_COLORS` value satisfies `is_readable`.
  - `test_label_format`: `color_option_label("Sky", "#79C0FF") == "Sky  (6.9:1 AA)"`, and Lemon's label ends with `"AAA)"`.
  - `test_next_unused_skips_used_case_insensitive`: with `used={"#ff7b72"}` it returns `"#FFA657"`.
  - `test_next_unused_cycles_when_full`: with all 15 used it returns a palette color.
  - `test_invalid_hex`: `None`, `"red"` and `"#12345"` are all invalid.
- [x] **Step 2: Run.** Expected: FAIL (module missing).
- [x] **Step 3: Move the functions** from `pychatter.py`. `next_unused_color` takes `used` instead of querying the DB.
- [x] **Step 4: Run the suite.** Expected: PASS.
- [x] **Step 5: Commit** `refactor: extract WCAG color helpers`

> **Done:** `05ad0fe`. 20 tests passing. `pychatter.py` has a temporary `next_free_color()` wrapper that passes the DB's used colors; it goes away in Task 7.

### Task 3: `network.py`

**Files:** Create `chatter/network.py`, `tests/test_network.py`. Modify `pychatter.py` (use `ChatServer`; delete `start_server`, `stop_server`, `start_server_with_default` and the server globals).

**Interfaces:**
- Produces:
  - `send_message(ip: str, port: int, text: str, timeout: float = 5.0) -> None`: raises `OSError` on failure.
  - `class ChatServer(on_message: Callable[[str, int, str], None], on_error: Callable[[str], None])` with `start(port: int) -> int` (binds synchronously, returns the bound port so 0 means ephemeral, raises `OSError` if busy), `stop() -> None` (closes the socket and joins the accept thread, 2 s max), and an `is_running: bool` property. `on_message(ip, port, text)` runs on a handler thread.

- [x] **Step 1: Write the failing tests** (each uses `start(0)`):
  - `test_roundtrip_multiline_unicode`: send `"line1\nlïne2 🔒" + "x" * 5000`; `on_message` receives it exactly.
  - `test_fifteen_messages_all_delivered` (F3): send 15 and receive 15.
  - `test_receives_from_legacy_client`: raw `socket.create_connection`, `sendall(b"hi")`, close; receives `"hi"`.
  - `test_restart_same_port_immediately` (F2): `p = s.start(0); s.stop(); s.start(p)` doesn't raise and a message still arrives.
  - `test_start_on_busy_port_raises`: a second server on the same port raises `OSError`.
  - `test_send_to_closed_port_raises_fast`: `send_message("127.0.0.1", <unused port>, "x", timeout=1)` raises `OSError` within 2 s.
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement.** Bind and listen in `start()` with `SO_REUSEADDR` off (on Windows it allows double binds). Accept with a 0.5 s timeout until a per-start `threading.Event` is set. Read handler data until EOF with a 10 s timeout and decode UTF-8 with `errors="replace"`.
- [x] **Step 4: Run.** Expected: PASS.
- [x] **Step 5: Commit** `refactor: ChatServer with synchronous bind and clean restart`

> **Done:** `33c6a77`, `e071080`, `c2f2308`, `db6a78b`. 27 tests passing. Added beyond the plan: the accept loop survives transient errors such as WSAECONNRESET (found in review). `pyproject.toml` was created early with pytest `--capture=sys` (ruling R7: pytest's fd capture intermittently broke Tcl init on Windows, failing 5 of 12 runs; with sys capture, 0 of 20). The server is a temporary module-level object in `pychatter.py` until Task 7. Note for Task 7: `stop()` can block up to 0.5 s; close the socket before joining.

### Task 4: `sound.py`

**Files:** Create `chatter/sound.py`, `tests/test_sound.py`. Modify `pychatter.py` (delete the sound globals, the music and volume functions, and the `init_sound` gate in `__main__`).

**Interfaces:** Produces `class Sounds(sound_dir: Path, cooldown: float = 0.1)` with `load() -> bool`, `play(kind: Literal["sent", "received"]) -> None` (a no-op if not loaded) and `close() -> None`.

- [x] **Step 1: Write the failing tests:** `test_missing_files_load_false_and_play_is_noop` (an empty `tmp_path` gives `load() is False`, and `play("received")` doesn't raise); `test_loads_repo_sounds` (`Sounds(SOUND_DIR).load()` is True, or skip if the mixer can't open an audio device).
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement.** Any `pygame.error` or `FileNotFoundError` in `load()` prints one warning and returns False.
- [x] **Step 4: Run.** Expected: PASS. Then rename `received.wav` temporarily and launch: the window opens (F8).
- [x] **Step 5: Commit** `refactor: Sounds class; app starts without audio`

> **Done:** `b691218`. 30 tests passing. F7 (received messages played the "sent" sound) was fixed here instead of Task 7: "received" plays in the server's message handler and "sent" only after a successful send. F8 is fixed: the app opens without audio. The temporary module-level `sounds` object is removed in Task 7.

### Task 5: `history.py` and `widgets.py`

**Files:** Create `chatter/history.py`, `chatter/widgets.py`, `tests/test_history.py`, `tests/test_widgets.py`. Modify `pychatter.py` (use the widgets; delete `create_color_picker`, `create_custom_dropdown`, `navigate_history`, `get_message_text`, `set_message_text` and the history globals).

**Interfaces:**
- Produces:
  - `class MessageHistory` with `add(text: str) -> None`, `previous() -> str | None` (None when empty) and `next() -> str` (`""` past the newest).
  - `class ColorPicker(tk.Menubutton)` with `(parent, variable: tk.StringVar)`, where the variable holds a hex value.
  - `class ConnectionDropdown(tk.OptionMenu)` with `(parent)`, `variable: tk.StringVar`, `set_connections(conns: list[Connection]) -> None` (keeps the current value if it still exists, otherwise resets to `"Select Connection"`) and `selected() -> tuple[str, int] | None`. Its text color follows the selected connection.
  - `class MessageInput(ttk.Frame)` with `(parent, on_send: Callable[[str], None])`, `text: str` property, `clear()` and `focus()`. Enter calls `on_send(text)` and returns `"break"`; Shift+Enter inserts a newline; Up on the first line and Down on the last line move through `MessageHistory`.

- [x] **Step 1: Write the failing tests:**
  - `test_history_navigation`: after `add("a"); add("b")`, the calls go `previous()=="b"`, `previous()=="a"`, `previous()=="a"`, `next()=="b"`, `next()==""`.
  - `test_enter_sends_and_shift_enter_newlines(tk_root)`: deiconify and `focus_force()` (key events need a mapped, focused window), type `"a"`, Shift+Return, `"b"`, Return; `on_send` was called with `"a\nb"`.
  - `test_enter_does_not_reach_window_binding(tk_root)`: with `tk_root.bind("<Return>", record)`, Return in `MessageInput` leaves `record` empty.
  - `test_dropdown_selected_and_color(tk_root)`: after `set_connections([...])` and `variable.set("1.2.3.4:6443")`, `selected() == ("1.2.3.4", 6443)` and `cget("fg")` is that connection's color.
  - `test_dropdown_resets_when_selection_deleted(tk_root)`.
  - `test_color_picker_shows_name_in_color(tk_root)`: with the variable set to `"#79C0FF"`, the text is `"■ Sky"` and `fg` is `"#79C0FF"`.
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement.** Port today's widget code, including the "configure the background after construction" workaround for ttkbootstrap's restyling.
- [x] **Step 4: Run.** Expected: PASS.
- [x] **Step 5: Commit** `refactor: extract MessageHistory and widget classes`

> **Done:** `6202463`, `08af0fa`. 40 tests passing. Ruling R1's fallback was triggered: `tk_root` is session-scoped with per-test cleanup, because ttkbootstrap's Style singleton breaks when windows are created and destroyed repeatedly. Ruling R9: `MessageInput` owns the whole input row and `submit()`. A refused send (`on_send` returns False, e.g. no recipient selected) keeps the text, as v1.1.0 did; review caught that this wasn't implemented at first.

### Task 6: `log_view.py`

**Files:** Create `chatter/log_view.py`, `tests/test_log_view.py`. Modify `pychatter.py` (use `LogView`; delete `fetch_and_display_logs`, `make_links_clickable`, `initialize_color_tags`, `bind_log_click` and `log_callback`).

**Interfaces:**
- Consumes: `Message`, `connection_colors()` (Task 1).
- Produces: `class LogView(ttk.Frame)` with `(parent, on_ip_click: Callable[[str], None])`, `show(messages: list[Message], colors: dict[str, str]) -> bool` (True if it redrew) and `append_notice(text: str) -> None` (server status lines, drawn in grey).

- [x] **Step 1: Write the failing tests:**
  - `test_skips_redraw_when_unchanged`: the same messages and colors twice give `True` then `False`.
  - `test_redraws_when_color_changes`.
  - `test_outgoing_white_bold_incoming_colored`: the `"out"` line carries tag `"own"` and the `"in"` line carries that connection's color tag.
  - `test_stays_read_only`: `text.cget("state") == "disabled"` after `show` (F10).
  - `test_links_tagged`: `"see https://example.com"` puts `"hyperlink"` on the URL range.
  - `test_keeps_scroll_when_scrolled_up`: show 200 messages, `yview_moveto(0)`, show 201; `yview()[0] < 0.1` (F6).
  - `test_follows_bottom_when_at_bottom`: when already at the bottom, a new message keeps `yview()[1] == 1.0`.
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement.** Compare `(tuple(m.id for m in messages), tuple(sorted(colors.items())))` with the last render and return False when they match. Remember whether `yview()[1] == 1.0` before redrawing; restore the old position if it wasn't.
- [x] **Step 4: Run.** Expected: PASS.
- [x] **Step 5: Commit** `refactor: LogView with change detection and stable scroll`

> **Done:** `d462410`. 51 tests passing. F6 and F10 are fixed. Ruling R10 (load-more window) is implemented through `refresh_log`. `LogView.clear()` was added for Delete Logs.

### Task 7: `ChatApp` and the entry point

**Files:** Create `chatter/app.py`, `tests/test_app.py`. Rewrite `pychatter.py` as `main()` only.

**Interfaces:**
- Consumes: everything above.
- Produces: `class ChatApp(root: tb.Window, store: ChatStore, sounds: Sounds)` with public attributes `root`, `main_frame` (the one `ttk.Frame` holding all UI, gridded at row 0, column 0 of `root`; the lock-screen plan depends on it), `store` and `server`. Methods: `send(text: str) -> None`, `add_connection(ip: str, port_text: str, color: str) -> None`, `delete_selected_connection() -> None`, `set_connection_color(key: str, color: str) -> None`, `select_log_filter(key: str | None) -> None` (None means all messages), `toggle_server() -> None` and `refresh() -> None`. Also `pychatter.main() -> None`.
- Threading rule: server and send threads only call `self.events.put(...)`. `_drain_events()` runs every 100 ms on the Tk thread and handles `("received", Message)`, `("sent", Message)`, `("send_failed", target, error)` and `("server_error", text)`. One `_poll()` loop (1000 ms) starts in `__init__` and nowhere else (F5).

- [x] **Step 1: Write the failing tests** (in `tk_root` with a temp `store` and a stub `Sounds` that records `play` calls):
  - `test_builds_and_shows_all_messages`: the heading reads `"Logs for: All Messages"`.
  - `test_received_message_saved_logged_and_plays_received`: start the server on port 0 and send to it with `send_message`, then pump `root.update()` until the message is in the log (2 s max); the DB has it with `direction == "in"` and sounds recorded `"received"` (F7).
  - `test_send_does_not_block_ui`: monkeypatch `chatter.app.send_message` to sleep 2 s; `app.send("x")` returns in under 0.2 s and `("sent", …)` arrives later.
  - `test_send_failure_shows_error_once`: patch to raise `OSError`; one error dialog (patch `messagebox.showerror`), and the message is saved with status `"failure"`.
  - `test_toggle_server_twice_fast`: toggle, toggle, toggle; `server.is_running` is True with no `server_error` event.
  - `test_color_change_updates_heading_list_dropdown_and_chat`: port the assertions from today's manual check. After `set_connection_color` the heading `foreground`, the list item `fg`, the dropdown `fg` and the chat line tag all equal the new color, and the selection is kept.
  - `test_delete_connection_resets_send_to_and_shows_all`.
  - `test_click_selected_again_shows_all`.
  - `test_enter_in_ip_field_adds_connection_not_send`.
  - `test_main_frame_contains_all_ui`: every widget except `root` is a descendant of `main_frame`.
- [x] **Step 2: Run.** Expected: FAIL.
- [x] **Step 3: Implement `ChatApp`**: split building into `_build_connections_panel`, `_build_log_panel`, `_build_server_group` and `_build_connection_group` (each under 40 lines). Move title flashing in as methods. Delete the dead `flash_taskbar` and `stop_flashing_taskbar` (F12).
- [x] **Step 4: Rewrite `pychatter.py`** as `main()`: create the store, run `init_schema()`, repair unreadable connection colors (today's `ensure_connection_colors` logic as `ChatApp._repair_colors()`), create `Sounds`, build `ChatApp` and run `mainloop()`, with `sounds.close()` and `server.stop()` in `finally`. No blanket `except` (F16).
- [x] **Step 5: Run** the suite, then launch the app and compare it with the v1.1.0 screenshot. Expected: PASS, and it looks the same.
- [x] **Step 6: Commit** `refactor: ChatApp class; thread-safe event queue; single poll loop`

> **Done:** `4b4ae59`, `9bbd842`. 90 tests passing. `pychatter.py` is now `main()` only. Ruling R13 split `ChatApp` (309 lines) into `connection_list.py`, `connection_form.py`, `server_panel.py`, `title_flasher.py` and `messaging.py` (event queue and send threads). Added beyond the plan: `close()` waits for in-flight sends and saves every queued message, so nothing is lost at shutdown (found in review). Tab order and widget geometry match v1.1.0 exactly. Ruling R12: Add Connection no longer shows "Success" after a database error.

### Task 8: Repo hygiene and release

**Files:** Move tools into `tools/`; delete `testcolors.py`; extend `pyproject.toml` (created in Task 3); modify `README.md`, `requirements.txt`, `chatter/config.py`, `chatter/network.py` (R14) and `tests/test_network.py`.

- [x] **Step 0 (R14):** In `chatter/network.py`, close the socket on `OverflowError` in `start()`; close the listening socket before joining in `stop()`; track handler threads and join them in `stop()` with a bounded timeout (≤ the 10 s read timeout; 2 s is enough). Add tests: `test_start_out_of_range_port_raises_and_closes`, `test_stop_returns_quickly` (< 0.2 s), `test_stop_waits_for_in_flight_handler` (a slow raw-socket client that finishes its message within the join timeout is delivered).

- [x] **Step 1:** `git mv` `db_dumper.py`, `db_manager.py`, `make_wavs.py`, `sound_presets_wavemaker.py` and `makebase64.py` into `tools/`; fix any paths they assume; add a one-line docstring to `db_manager.py`: "Experimental, not used by the app; AES-CBC without authentication; see README Todo: encryption" (F15).
- [x] **Step 2:** Remove `numpy` and `colorama` from `requirements.txt` (they're tools-only and already in dev).
- [x] **Step 3:** In `pyproject.toml`, set `[tool.ruff] line-length = 110`, `[tool.ruff.lint] select = ["E", "F", "W", "I", "B", "UP", "SIM"]` and `[tool.pytest.ini_options] testpaths = ["tests"]`.
- [x] **Step 4:** Run `ruff check . --fix` and then `ruff check .`. Expected: `All checks passed!`
- [x] **Step 5:** README: add the project layout, "Run tests" and "Lint" sections.
- [x] **Step 6:** Set `APP_VERSION = "1.2.0"`, run the full suite, launch once and confirm the title reads `Chat Application v1.2.0`.
- [x] **Step 7: Commit** `chore: move tools, add ruff/pytest config, v1.2.0`

> **Done:** `f5b3862`, `9f9b65a`. 93 tests passing; `ruff check .` reports "All checks passed!" (7 findings before, none ignored). R14 network leftovers are fixed. Tools are in `tools/` with paths based on the repo root. Version 1.2.0.

