# Server and Add Connection in the Settings menu (v2.2.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the bottom "Your Server" / "Their Connection" row; the server starts by itself at unlock on a saved port, a header label shows its state, and Settings gets `Add Connection…` and `Server…` dialogs.

**Architecture:** A widget-free `ServerControl` (chatter/server_control.py) owns start/stop, the saved port and change notifications. Two Toplevel dialogs (`ServerDialog`, `AddConnectionDialog`) and a header `ServerStatusLabel` are thin views over it and over `Connections.add`. `ChatApp` wires them into the Settings menu and header, auto-starts in `_on_unlock`, and drops `ServerPanel` / `ConnectionForm`.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-08-settings-menu-design.md`

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q` and `.venv/Scripts/python.exe -m ruff check .` (line length 110). Windows, Git Bash; keep LF endings (pychatter.py is CRLF — leave it).
- Baseline before Task 1: 378 passed, 12 skipped.
- Settings menu order: `Add Connection…`, `Server…`, separator, `Lock Settings…`, separator, `Theme`, `Log Font Size`, `Connections Font Size`.
- Saved port: settings key `"server_port"`, default `DEFAULT_PORT` (6443, chatter/config.py).
- Header label text: `Server on :{port}` / `Server off`; colors `readable_on(UI_COLORS["server_running"], frame_bg())` / `readable_on(UI_COLORS["server_stopped"], frame_bg())`.
- Error copy unchanged: `Port must be a valid number`, `Could not start server on port {port}: {e}`; notices `Server listening on port {port}...`, `Server stopping...`.
- No change to network, wire, storage schema, lock or encryption code. `chatter/connection_list.py` unchanged.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.2.0"` (Task 5).

## Review Focus

1. **Saved port already in use at startup** (a second copy of the app is running) → no pop-up, log notice `Could not start server on port N: …`, label `Server off`, rest of the app works. Test in Task 4.
2. **Corrupt or out-of-range saved port** (`"abc"`, `"70000"`, `"-1"`) → reads as 6443. Test in Task 1.
3. **App locks while Server… or Add Connection… is open** → both close, the server keeps running. Test in Task 4.
4. **Forgotten-password reset, then unlock** → reset stops the server (label `Server off`), the next unlock starts it again. Test in Task 4.
5. **New port typed in Server… while running** → Stop just stops (the typed port is kept in the field for the next Start); a Start that fails shows the error in the dialog and leaves the saved port unchanged. Test in Task 2.

---

### Task 1: ServerControl and the saved port

**Files:**
- Create: `chatter/server_control.py`, `tests/test_server_control.py`
- Modify: `chatter/theme.py` (`Preferences`), `tests/test_theme.py`

**Interfaces:**
- Produces:
  - `Preferences.server_port: int` property + setter, key `SERVER_PORT_KEY = "server_port"`. Reads: an int in `0..65535` (0 = any free port; only tests store it), anything else → `DEFAULT_PORT`. Setter raises `ValueError` outside `0..65535`.
  - `class ServerControl(server, prefs: Preferences, on_notice: Callable[[str], None])` where `server` has `start(port) -> int`, `stop()`, `is_running`.
    - `port: int | None` — bound port while running, else None. `is_running: bool` property.
    - `start(port: int | None = None) -> str | None` — no-op returning None if already running; `port` defaults to `prefs.server_port`. On success: saves the requested port to `prefs.server_port`, sets `port`, calls `on_notice("Server listening on port {bound}...")`, notifies listeners, returns None. On `(OSError, OverflowError)`: returns `"Could not start server on port {port}: {e}"`, nothing saved, no notice, no dialog.
    - `stop() -> None` — no-op if stopped; else `on_notice("Server stopping...")`, stops, `port = None`, notifies listeners.
    - `add_listener(callback: Callable[[], None])`, `remove_listener(callback)`.
  - `parse_port_text(text: str) -> int` — `""`/whitespace → `DEFAULT_PORT`; otherwise `int(text)`, raising `ValueError` (caller shows `Port must be a valid number`).

- [ ] **Step 1: Write failing tests** (`tests/test_server_control.py`, using a `FakeServer` like tests/test_server_panel.py plus one real `ChatServer` test):
  - `test_start_saves_port_and_notifies`: real ChatServer, `start(0)` → None, `port > 0`, `prefs.server_port == 0`, notices == [`f"Server listening on port {port}..."`], listener called once.
  - `test_start_defaults_to_saved_port`: FakeServer, `prefs.server_port = 7123`, `start()` → `server.started_on == 7123`.
  - `test_start_failure_returns_error_and_saves_nothing`: occupy a port with a bound socket, `prefs.server_port = 7000`, `start(busy)` → returns string starting `f"Could not start server on port {busy}: "`, `prefs.server_port == 7000`, no notices, `not is_running`, listener not called. Same for `start(70000)` (OverflowError).
  - `test_stop_notifies_and_clears_port`; `test_start_twice_and_stop_twice_are_noops`; `test_removed_listener_not_called`.
  - `test_parse_port_text`: `""`→6443, `" 80 "`→80, `"abc"` raises ValueError.
  - In the Preferences tests: `test_server_port_defaults_and_rejects_bad_values` (**Review Focus 2**): unset → 6443; stored `"abc"`, `"70000"`, `"-1"` → 6443; `"0"` → 0; setter `70000` raises ValueError; setter `7123` stores `"7123"`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_server_control.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `Preferences.server_port` in chatter/theme.py and chatter/server_control.py.
- [ ] **Step 4: Run** the new tests → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(server): ServerControl with a saved port`.

### Task 2: Server… dialog and header status label

**Files:**
- Create: `chatter/server_dialog.py`, `tests/test_server_dialog.py`

**Interfaces:**
- Consumes: Task 1 `ServerControl`, `parse_port_text`.
- Produces:
  - `class ServerStatusLabel(ttk.Label)`: `ServerStatusLabel(parent, control: ServerControl, on_click: Callable[[], object])`; shows `Server on :{control.port}` / `Server off` in the Global Constraints colors, `cursor="hand2"`, `<Button-1>` calls `on_click`; follows `control` through a listener; `set_palette(palette: Palette) -> None` recomputes the color (frame background may have changed with the theme).
  - `class ServerDialog(tk.Toplevel)`: `ServerDialog(master, control: ServerControl)`; title `"Server"`, not resizable, transient; `port_entry` prefilled with `control.port` if running else `prefs.server_port`; `button` text `"Stop"` while running else `"Start"`; `status_label` text `Listening on port {port}` / `Stopped`; `error_label` (`ERROR_FG` from chatter/lock_screen.py, `HINT_FONT`); Enter invokes the button, Escape closes. Start: `parse_port_text` (ValueError → error `Port must be a valid number`), then `control.start(port)`; an error string goes to `error_label`. Stop: `control.stop()`. Follows outside changes via a listener, removed when the dialog is destroyed. Layout in the style of `LockSettingsDialog` (chatter/lock_settings.py).

- [ ] **Step 1: Write failing tests** (`tests/test_server_dialog.py`, FakeServer-backed control except where noted):
  - `test_label_follows_control`: stopped → `Server off`; `control.start(7123)` → `Server on :7123` and foreground equals `readable_on(UI_COLORS["server_running"], frame_bg())`; stop → `Server off`, red color.
  - `test_label_click_calls_back`: generate `<Button-1>` → callback called.
  - `test_label_recolors_on_palette` : after `apply_theme("flatly")` + `set_palette(current_palette())`, foreground contrast on `frame_bg()` ≥ 4.5 (`contrast_ratio`); restore `darkly` at the end.
  - `test_dialog_start_and_stop`: real ChatServer, type `0`, invoke button → running, button `Stop`, status `Listening on port {port}`; invoke → stopped, `Start`, `Stopped`.
  - `test_dialog_bad_port_text`: type `abc`, invoke → error_label `Port must be a valid number`, not running.
  - `test_dialog_new_port_while_running` (**Review Focus 5**): running on 7123 (FakeServer) → entry shows `7123`, button `Stop`. Type `8000`, invoke → stopped, entry still `8000`, `prefs.server_port` still 7123. Make the FakeServer raise `OSError("busy")` on start, invoke → error_label starts `Could not start server on port 8000: `, still stopped, `prefs.server_port` still 7123.
  - `test_dialog_follows_outside_change`: dialog open while stopped; `control.start(7123)` outside → button `Stop`, status updated; destroy dialog; `control.stop()` raises nothing (listener removed).
  - `test_enter_invokes_and_escape_closes`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_server_dialog.py -q` → FAIL.
- [ ] **Step 3: Implement** chatter/server_dialog.py.
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(server): Server dialog and header status label`.

### Task 3: Add Connection… dialog

**Files:**
- Create: `chatter/add_connection_dialog.py`, `tests/test_add_connection_dialog.py`

**Interfaces:**
- Consumes: `ColorPicker` (chatter/widgets.py), `Palette`.
- Produces: `class AddConnectionDialog(tk.Toplevel)`: `AddConnectionDialog(master, color: str, on_add: Callable[[str, str, str, str], bool])`; title `"Add Connection"`, not resizable, transient; rows `IP:`, `Port:`, `Nickname:`, `Color:` (labels left, fields right) with `ip_entry`, `port_entry`, `nickname_entry`, `color` (`tk.StringVar`, initial `color`), `color_picker`; `add_button` text `"Add"`. Add calls `on_add(ip, port, nickname, color)`; True → the dialog destroys itself; False → stays open, fields kept. Enter in any text field adds (and returns "break"); Escape closes. Focus starts in `ip_entry`.

- [ ] **Step 1: Write failing tests**:
  - `test_add_calls_back_and_closes_on_success`: fill fields, invoke → callback got `("10.0.0.5", "7000", "Bob", <color>)`, dialog no longer exists.
  - `test_failed_add_keeps_dialog_and_fields`: callback returns False → dialog exists, fields unchanged.
  - `test_enter_in_field_adds`: Enter generated on `port_entry` → callback called once.
  - `test_rows_and_labels`: the four label texts are present in grid order; `add_button` text is `Add`; initial color is the one passed.
  - `test_escape_closes`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_add_connection_dialog.py -q` → FAIL.
- [ ] **Step 3: Implement** chatter/add_connection_dialog.py.
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(ui): Add Connection dialog`.

### Task 4: Wire into the window; remove the bottom row; auto-start

**Files:**
- Modify: `chatter/app.py`, `chatter/menus.py`, `chatter/connections.py`, `chatter/connect_help.py`, `tests/conftest.py`, `tests/test_app.py`, `tests/test_app_lock.py`, `tests/test_menus.py`, `tests/test_connect_help.py`
- Delete: `chatter/server_panel.py`, `chatter/connection_form.py`, `tests/test_server_panel.py`, `tests/test_connection_form.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces (ChatApp attributes tests use): `server_control: ServerControl`, `server_status: ServerStatusLabel` (packed in the log header after the badge), `open_server_dialog() -> ServerDialog` (dialogs key `"server"`), `open_add_connection() -> AddConnectionDialog` (dialogs key `"add_connection"`, color `connections.next_free_color()`), `add_connection(ip, port_text, nickname="", color="") -> bool`. Removed: `server_panel`, `connection_form`, `toggle_server`.
- `SettingsMenu(..., on_add_connection: Callable[[], object], on_server: Callable[[], object], ...)` — menu order per Global Constraints.
- `Connections.attach(connection_list)` (form dropped); `Connections.add(...) -> bool` (True when saved; still shows the same error / success messageboxes; no form clearing).

- [ ] **Step 1: Test setup.** In `tests/conftest.py`'s `store` fixture, `s.set_setting("server_port", "0")` so every test app auto-starts on a free port (no clash with a running copy of the app). Migrate app tests: `server_panel.port` → `server_control.port`; "set port entry + toggle_server" helpers → `server_control.stop(); server_control.start(0)` (or a port where the test needs one, e.g. 7123 in test_app_lock.py); `test_toggle_server_twice_fast` / `test_single_poll_loop` → stop/start twice via `server_control`; `connection_form` uses → `open_add_connection()` dialog fields + `add_button.invoke()`.
- [ ] **Step 2: Write failing tests** (test_app.py / test_app_lock.py):
  - `test_server_starts_at_unlock`: a fresh app with the fixture store → `server_control.is_running`, `server_status` text `Server on :{port}`, log text contains `Server listening on port {port}...` (the notice must survive `_on_unlock`'s log redraw: start the server after `select_log_filter(None)`).
  - `test_busy_saved_port_at_startup` (**Review Focus 1**): occupy a port with a socket, save it as `server_port`, build the app → not running, no `showerror` recorded, log contains `Could not start server on port {busy}: `, label `Server off`.
  - `test_settings_menu_items`: menu labels in order start `Add Connection…`, `Server…`, (separator), `Lock Settings…`; invoking them opens `ServerDialog` / `AddConnectionDialog`; invoking twice keeps one of each.
  - `test_status_label_click_opens_server_dialog`.
  - `test_add_connection_dialog_adds_and_selects`: fill + Add → connection saved, `target` is its key, dialog closed; invalid port → dialog still open (`showerror` recorded).
  - `test_lock_closes_dialogs_server_keeps_running` (**Review Focus 3**).
  - `test_reset_stops_server_and_next_unlock_starts_it` (**Review Focus 4**) in test_app_lock.py, following the existing reset tests.
  - `test_no_bottom_row`: no widget in `main_frame` grid row 2 (or: no `ttk.Labelframe` children of `main_frame`).
  - `test_theme_switch_recolors_status_label`: flatly → label color readable on `frame_bg()`; back to darkly.
  - Connect-help text: contains `Settings > Server…` and `Settings > Add Connection…`, not `Your Server` / `Their Connection`.
- [ ] **Step 3: Run** `.venv/Scripts/python.exe -m pytest tests/test_app.py tests/test_app_lock.py -q` → FAIL.
- [ ] **Step 4: Implement.**
  - app.py: drop `_build_server_group` / `_build_connection_group` and row 2 (update the layout comment); build `server_control` before `_build`; `server_status` after the badge; Settings menu callbacks; `_on_unlock` ends with `if not self.server_control.is_running: error = self.server_control.start()` and, on an error, `self.log_view.append_notice(error)`; `_on_reset` stops via `server_control` and drops the `connection_form` lines; `set_theme` calls `server_status.set_palette(palette)` (no `restyle()`); `_listen_port()` → `server_control.port or prefs.server_port or DEFAULT_PORT`; window `minsize` height may shrink (your call, keep ≥ 480).
  - connect_help.py steps 1 and 3 — exact copy:
    - `"1. Your server is running\n"`, `"   It starts when you unlock. \"Server on :{port}\" at the top shows it; Settings >\n"`, `"   Server… changes the port or stops it.\n\n"` (with the real port substituted).
    - step 3 ends: `"   server Port, not yours). Ask them for it. Choose Settings > Add Connection…, enter\n"`, `"   their IP and Port, a Nickname if you like, pick a color, and click Add.\n\n"`.
  - Delete server_panel.py, connection_form.py and their tests; fix imports.
- [ ] **Step 5: Run** the touched test files, then the full suite → PASS; ruff clean. Run the focus-marked tests in the touched files once with `PYCHATTER_FOCUS_TESTS=1`.
- [ ] **Step 6: Commit** `feat(ui): server and Add Connection move to Settings; server starts at unlock`.

### Task 5: Version 2.2.0, README, screenshot

**Files:**
- Modify: `chatter/config.py` (`APP_VERSION = "2.2.0"`), `README.md`, `docs/images/chat-window.png`

- [ ] **Step 1:** README: replace every "Your Server" / "Their Connection" reference (module list line ~25 drops `connection_form.py` / `server_panel.py` and names `server_control.py`, `server_dialog.py`, `add_connection_dialog.py`; Connections "Add" bullet ~74; layout line ~143; getting-started step ~178; firewall paragraph ~194) with the Settings menu items, the auto-start at unlock and the `Server on :port` label; add "Changes in 2.2.0" above 2.1.0 (bottom row removed for more room; server starts at unlock on the saved port; Settings > Server… and Settings > Add Connection…; header shows server state). Wrap at ~110 columns like the rest.
- [ ] **Step 2:** Regenerate the screenshot like v2.1.0 (helpers in `C:/Users/User/AppData/Local/Temp/claude/s/031062234625/scratchpad/`, throwaway DB in a temp dir, flash on, crop 1 px left/right and bottom 1 px). Check the PNG: title v2.2.0, no bottom row, `Server on :6443` next to the badge, icons as before.
- [ ] **Step 3:** Full suite + ruff → PASS.
- [ ] **Step 4: Commit** `docs: v2.2.0 README and screenshot for the Settings menu`.
