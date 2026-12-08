# Adjustable divider between Connections and chat (v2.3.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A draggable divider between the Connections column and the chat column; the chosen width is remembered.

**Architecture:** `ChatApp._build` replaces the two-column grid in `main_frame` with a horizontal paned window: left pane = "Connections" heading + `ConnectionList`; right pane = the log header row + log + message input. The left pane's width is a saved preference restored at start and saved when the user releases the divider.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, pytest, ruff.

**Spec:** The user's request in conversation (2026-12-08): "the 2 columns (connections/chats) should have an adjustable slider between them so I can choose their width." Controller's stated design (user did not object): draggable bar, width remembered like theme/font sizes, minimum widths so neither column collapses and the header row (Lock, badge, server label) always fits.

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q` and `.venv/Scripts/python.exe -m ruff check .` (line length 110). Windows, Git Bash; keep LF endings (pychatter.py is CRLF — leave it). Baseline: 410 passed, 12 skipped.
- Saved setting key `"list_pane_width"` (pixels, int), default `DEFAULT_LIST_PANE_WIDTH = 230`; unreadable / out-of-range values read as the default.
- Left pane minimum width `MIN_LIST_PANE_WIDTH = 150`. Right pane minimum = the width the log header row needs for Delete Logs, Freeze, Lock, the encryption badge and the server label (the "Logs for: …" heading may be cut, as today). The window `minsize` (940×480) stays unless it must grow to fit default + minimums.
- Existing behaviour unchanged: Tab order (search box → list; Delete Logs, Freeze, Lock, then the list), header fit rules and tests from v2.2.0, the lock screen covering all content, theme switching (the divider follows the theme), font size changes.
- No change to network, wire, storage schema, lock or encryption code.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.3.0"`; README "Changes in 2.3.0" plus a line in the layout/usage description; screenshot regenerated.

## Review Focus

1. **Divider dragged to the far left or right** → stops at the minimums; header controls, badge and server label stay fully visible.
2. **Window resized smaller after a wide left pane was saved** → right pane keeps its minimum (left pane gives way); nothing is cut except the heading text.
3. **Corrupt or huge saved width** (`"abc"`, `"-5"`, `"99999"`) → default or clamped; the app starts normally.
4. **Lock and unlock** → the divider position is unchanged and the lock screen still covers everything.
5. **Theme switch to a light theme** → the divider and pane backgrounds follow the theme (no dark strip left behind).

---

### Task 1: Paned layout with a remembered divider

**Files:**
- Modify: `chatter/app.py` (`_build`, `_build_connections_panel`, `_build_log_panel`, `set_theme` if needed), `chatter/theme.py` (`Preferences.list_pane_width`), `tests/test_app.py`, `tests/test_theme.py`, `chatter/config.py`, `README.md`, `docs/images/chat-window.png`

**Interfaces:**
- Produces: `Preferences.list_pane_width: int` (+ setter; clamps or rejects per Global Constraints); `ChatApp.panes` (the paned window), `ChatApp.list_pane_width() -> int` (current left pane width in px) and `ChatApp.set_list_pane_width(px: int) -> None` (moves the divider, clamped to the minimums, and saves it).

- [ ] **Step 1: Write failing tests:**
  - `test_divider_moves_and_is_saved`: shown app (off-screen like the other geometry tests), `set_list_pane_width(320)` → `list_pane_width() == 320` (±2), `store.get_setting("list_pane_width") == "320"`; a fresh app on the same store starts at 320 (±2).
  - `test_divider_clamped_to_minimums` (**Review Focus 1**): `set_list_pane_width(10)` → 150; `set_list_pane_width(5000)` → header widgets (Delete Logs, Freeze, Lock, badge, server label) each fully inside the header.
  - `test_shrinking_window_keeps_right_minimum` (**Review Focus 2**): saved 500, resize window to minsize → header widgets fully visible.
  - `test_bad_saved_width_reads_default` (**Review Focus 3**): `"abc"`, `"-5"` → 230; `"99999"` → app starts and the clamp holds.
  - `test_lock_keeps_divider` (**Review Focus 4**): set 300, lock, unlock → 300 (±2).
  - `test_divider_follows_theme` (**Review Focus 5**): flatly → the paned window / sash background is the theme frame background (`frame_bg()`), restore darkly.
  - `test_dragging_divider_saves_on_release`: simulate a sash drag (`sashpos`/`sash_place` + `<ButtonRelease-1>` on the paned window) → saved.
  - Keep all existing header/Tab-order tests passing unchanged.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_app.py tests/test_theme.py -q` → FAIL.
- [ ] **Step 3: Implement.** Your call between `ttk.PanedWindow` (themed; enforce minimums yourself on release/resize) and `tk.PanedWindow` (per-pane `minsize`, but colour it from the theme). Restore the saved width once the window is mapped (e.g. `after_idle` / `<Map>`), clamped. Update the layout comment in `_build`.
- [ ] **Step 4: Run** the touched tests, the full suite, and `pytest tests/test_app_lock.py tests/test_app.py -q` (other order) → PASS; ruff clean. Run focus-marked tests in touched files once with `PYCHATTER_FOCUS_TESTS=1`.
- [ ] **Step 5: Version + docs.** `APP_VERSION = "2.3.0"`; README "Changes in 2.3.0" (draggable divider between the Connections list and the chat; the width is remembered) and mention the divider where the README describes the window layout; wrap at ~110 columns. Regenerate the screenshot like v2.2.0 (helper `shot.py` in `C:/Users/User/AppData/Local/Temp/claude/s/031062234625/scratchpad/`, throwaway temp DB, flash on, crop 1 px left/right and bottom 1 px); check: title v2.3.0, divider visible, header complete.
- [ ] **Step 6: Commit** `feat(ui): draggable divider between Connections and chat, width remembered` (one commit, or a separate `docs: v2.3.0 README and screenshot` commit).
