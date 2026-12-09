# Search the chat log (v2.5.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A search box above the chat log, aligned with the Connections search, filtering the current view's whole history by message text; both boxes show a magnifying-glass icon instead of "Search:".

**Architecture:** `chatter/icons.py` gains a magnifier shape. `ChatStore.search_messages` decrypts the current view's messages and returns the newest matches plus the total count. The chat pane gets a search row; `ChatApp.refresh` uses the search when the box isn't empty, caching so the 1-second poll doesn't re-decrypt everything; `LogView` highlights matches.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, Pillow 11.1.0, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-08-log-search-design.md`

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q`, the other order `.venv/Scripts/python.exe -m pytest tests/test_app_lock.py tests/test_app.py -q`, `.venv/Scripts/python.exe -m ruff check .` (110 cols). Windows, Git Bash; LF endings (pychatter.py is CRLF — leave it). Baseline: 539 passed, 14 skipped.
- `SEARCH_DELAY_MS` (1000, chatter/connection_list.py) is reused for the log search. `LOG_SEARCH_LIMIT = 500`.
- Heading while searching: `Logs for: <view name> · N matches` (`· 1 match` for one; `· 0 matches`).
- Matching: `needle.casefold() in text.casefold()` on the decrypted message text; undecrypted / unreadable messages never match.
- No change to storage format, encryption, wire or lock code.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.5.0"` (Task 3).

## Review Focus

1. **Search active while new messages arrive every second** → matching ones appear, the poll does not re-decrypt the whole history each second (measure: a counting spy on decryption or on `search_messages` calls). Test in Task 3.
2. **A word that appears in older messages beyond the newest 100** → found. Test in Task 2.
3. **Switching contact while a search is active** → the new view is searched with the same text; the heading count updates. Test in Task 3.
4. **Light theme** → the highlight and the magnifier stay readable (contrast ≥ 3 for the icon, the highlighted text readable). Test in Task 3.
5. **Search boxes line up** at every Connections font size and log font size → same y for both entries (±1 px), and the list and log still start on one line. Test in Task 3.

---

### Task 1: Magnifier icon; Connections search uses it

**Files:**
- Modify: `chatter/icons.py`, `chatter/connection_list.py`, `tests/test_icons.py`, `tests/test_connection_list.py`

**Interfaces:**
- Produces: `magnifier_image(color: str, size: int) -> Image.Image` (RGBA, transparent, same flat-colour edge treatment as the other icons); `IconCache.get("magnifier", color, size)`; `ConnectionList.search_icon: ttk.Label` (image label before the entry; no "Search:" text anywhere in the row), recoloured/rescaled on `set_palette` / `set_font_size`.

- [ ] **Step 1: Write failing tests:** magnifier sizes 12/16/24 RGBA with transparent corners and opaque pixels of exactly the given colour (as the existing icon tests do); a ring (centre pixel transparent at 32 px) and a handle (bottom-right quadrant has opaque pixels); `IconCache.get("magnifier", …)` cached; the Connections search row has no label whose text is "Search:", and `search_icon` has an image whose height equals the list's `icon_size()`; after `set_palette(Palette("#FFFFFF", "#000000"))` the icon is regenerated.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_icons.py tests/test_connection_list.py -q` → FAIL.
- [ ] **Step 3: Implement** (icon colour: the palette's text colour, readable on its background).
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(ui): magnifying-glass icon for the Connections search`.

### Task 2: Store search over the decrypted history

**Files:**
- Modify: `chatter/storage.py`, `tests/test_storage.py`

**Interfaces:**
- Produces: `ChatStore.search_messages(needle: str, peer: str | None = None, limit: int = LOG_SEARCH_LIMIT) -> tuple[list[Message], int]` — the newest `limit` messages (returned oldest first) of the view (`peer=None` = all) whose decrypted text contains `needle` (casefold), and the total number of matches; `needle` stripped, empty → `([], 0)`. `ChatStore.view_version(peer: str | None) -> tuple[int, int, int]` — `(max id, row count, undecrypted count)` for the view, cheap (no decryption), for the app's cache (changed by ruling during Task 2: catches an undecrypted row becoming readable).

- [ ] **Step 1: Write failing tests:** `test_search_finds_older_than_newest_100` (**Review Focus 2**): 150 messages, the word only in message #3 → found, total 1; `test_search_case_insensitive_and_per_peer`; `test_search_limit_keeps_newest_and_counts_all` (600 matches → 500 returned, newest, oldest-first order, total 600); `test_search_skips_undecrypted`; `test_view_version_changes_on_insert_and_delete`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py -q` → FAIL.
- [ ] **Step 3: Implement** (iterate the view newest-first, decrypt, match; one connection; no new columns).
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(storage): search the decrypted message history`.

### Task 3: Log search box, highlight, heading, docs

**Files:**
- Modify: `chatter/app.py`, `chatter/log_view.py`, `chatter/config.py`, `README.md`, `tests/test_app.py`, `tests/test_log_view.py`, `docs/images/chat-window.png`

**Interfaces:**
- Consumes: Task 1 (`IconCache`, `magnifier_image`), Task 2 (`search_messages`, `view_version`).
- Produces: `ChatApp.log_search: tk.StringVar`, `ChatApp.log_search_entry: ttk.Entry`, `ChatApp.log_search_icon`; `LogView.show(..., highlight: str = "")` tags every case-insensitive occurrence of `highlight` in message bodies with a `match` tag.

- [ ] **Step 1: Write failing tests:**
  - `test_log_search_filters_after_pause`: messages with and without "potato"; type "Potato", call the debounced apply (or advance via `after`) → only matching messages shown, heading `Logs for: All Messages · 2 matches`; Escape → full log, heading back.
  - `test_log_search_follows_view` (**Review Focus 3**): select a contact while searching → only that contact's matches; heading count updates.
  - `test_log_search_does_not_redecrypt_every_poll` (**Review Focus 1**): spy on `store.search_messages`; with a search active, several `_poll()` calls with no new messages → called once; after a new matching message is saved → called again and the message appears.
  - `test_matches_highlighted` and `test_highlight_readable_on_light_theme` (**Review Focus 4**; restore darkly).
  - `test_search_boxes_line_up` (**Review Focus 5**): shown window, fonts 8 / 12 / 20 for both lists → both entries' `winfo_rooty()` within 1 px; list and log tops still aligned (existing helper).
  - `test_tab_order_with_log_search`: Delete Logs, Freeze, Lock, Connections search, list, log search, message box.
  - `test_reset_clears_log_search`.
  - Existing header-fit, divider and Tab-order tests keep passing (update the Tab-order expectation only by inserting the log search where specified).
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_app.py tests/test_log_view.py -q` → FAIL.
- [ ] **Step 3: Implement.** Search row in the chat pane under the header; icon + entry; debounce with `SEARCH_DELAY_MS`; `refresh()` uses `search_messages` when the box isn't empty, cached by `(view, needle, view_version)`; heading suffix; highlight tag; reset clears the box.
- [ ] **Step 4: Docs:** `APP_VERSION = "2.5.0"`; README: describe both search boxes (magnifier; the log search covers the current view's whole history, newest 500 matches, highlights), "Changes in 2.5.0", "Working now" gains log search, "What's next" starts with privacy at rest + Erase + auto-delete; wrap ~110 cols. Regenerate the main-window screenshot with a search term typed in the log search (the session helper `shot_all.py` in `C:/Users/User/AppData/Local/Temp/claude/s/031062234625/scratchpad/` — note Add Connection's entry is `address_entry` now; run with `PYTHONPATH` set to the worktree; throwaway temp DB) and look at it.
- [ ] **Step 5: Run** touched tests, full suite, other order, ruff → PASS; focus tests in touched files once with `PYCHATTER_FOCUS_TESTS=1`.
- [ ] **Step 6: Commit** `feat(ui): search the chat log` (and a separate `docs: v2.5.0` commit if you prefer).
