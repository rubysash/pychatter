# Per-connection encryption icons (v2.1.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a drawn green lock or red/muted biohazard icon in front of every connection in the Connections list (keeping the header badge), by rebuilding the list on `ttk.Treeview`.

**Architecture:** A pure Pillow drawing module (`chatter/icons.py`) renders the badge's lock and biohazard shapes at any size on a transparent background. `ConnectionList` swaps its `tk.Listbox` for a single-column `ttk.Treeview` with per-row images and color tags, keeping its public API so `chatter/app.py` doesn't change.

**Tech Stack:** Python 3.13, Tkinter + ttkbootstrap 1.10.1, Pillow 11.1.0 (`PIL.Image`, `ImageDraw`, `ImageTk`), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-08-connection-icons-design.md`

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q` and `.venv/Scripts/python.exe -m ruff check .` (line length 110). Windows, Git Bash; keep LF endings (pychatter.py is CRLF — leave it).
- Baseline before Task 1: 356 passed, 12 skipped.
- Colors: lock `readable_on(UI_COLORS["server_running"], palette.bg)`; biohazard `readable_on(UI_COLORS["server_stopped"], palette.bg)` while flash is on, `readable_on(MUTED, palette.bg)` while off (`MUTED = "#ADB5BD"` from `chatter/encryption_badge.py`). `readable_on` is in `chatter/colors.py`; `UI_COLORS` in `chatter/config.py`.
- "Encrypted" means `Connection.encrypted` (password set and readable). No password or `password_unreadable` → biohazard.
- Exact copy unchanged: `All Logs Combined`, `Right-click for options`, menu `Rename…`, `Set Password…`, `Color`, `Delete Connection…`.
- `chatter/app.py`, the badge, storage, wire and lock code are not changed by this plan.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.1.0"` (Task 3).

## Review Focus

1. **Theme switch to a light theme (Flatly) and back** → icons and names are redrawn with readable colors and the list background follows the theme. Test in Task 2.
2. **Font size 8 and 20** → icons scale (≥ 12 px) and rows don't clip. Test in Task 2.
3. **Selected unencrypted row while flashing** → the row stays selected and its icon/name keep flashing (flash never rebuilds the list or moves the selection). Test in Task 2.
4. **Connection whose saved password can't be read** (`password_unreadable=True`) → biohazard, not lock. Test in Task 2.
5. **Search filters out every connection** → only All Logs Combined remains, no errors on click/right-click there. Test in Task 2.

---

### Task 1: Icon drawing module

**Files:**
- Create: `chatter/icons.py`, `tests/test_icons.py`

**Interfaces:**
- Produces:
  - `lock_image(color: str, size: int) -> PIL.Image.Image` and `biohazard_image(color: str, size: int) -> PIL.Image.Image`: RGBA, `size × size`, transparent background, the same shapes as `EncryptionBadge._draw_lock` / `_draw_biohazard` (16-unit geometry scaled to `size`; keyhole and biohazard centre gap are transparent, not filled), drawn at 4× and downsampled with `Image.LANCZOS`.
  - `blank_image(size: int) -> PIL.Image.Image` (fully transparent).
  - `class IconCache`: `IconCache(master: tk.Misc)`; `get(kind: Literal["lock", "biohazard", "blank"], color: str, size: int) -> ImageTk.PhotoImage` — creates once per (kind, color, size) and keeps the reference (Tk images are garbage-collected otherwise); `clear() -> None`.

- [ ] **Step 1: Write failing tests** in `tests/test_icons.py`:
  - `test_lock_and_biohazard_sizes_and_transparent_corners`: for sizes 12, 16, 24 both images are RGBA, that size, and pixel `(0, 0)` has alpha 0.
  - `test_shapes_use_the_color`: the most common opaque pixel of `lock_image("#00FF00", 16)` is greenish (G > R and G > B) and the image has opaque pixels; same for biohazard with `"#FF0000"`.
  - `test_keyhole_is_transparent`: in `lock_image("#000000", 32)` the pixel at the keyhole centre (16-unit point (8, 10) scaled ×2 → (16, 20)) has alpha < 128 while a body pixel (16-unit (3, 13) → (6, 26)) has alpha > 200.
  - `test_icon_cache_reuses_photoimages(tk_root)`: two `get("lock", "#00FF00", 16)` calls return the same object; a different color returns a different one; `clear()` empties it.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_icons.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement `chatter/icons.py`.** Draw with `ImageDraw` on a `4*size` canvas using the badge's coordinates multiplied by `4*size/16` (arc → `draw.arc`, lines with width scaled, rectangle, ellipses); cut the keyhole / centre gap by drawing with `(0, 0, 0, 0)` fill.
- [ ] **Step 4: Run** the tests → PASS; ruff clean.
- [ ] **Step 5: Commit** `feat(icons): draw lock and biohazard icons at any size`.

### Task 2: Connections list on ttk.Treeview with per-row icons

**Files:**
- Modify: `chatter/connection_list.py`, `tests/test_connection_list.py`, `tests/test_app.py`, `tests/test_app_lock.py`

**Interfaces:**
- Consumes: Task 1 `IconCache`; `Connection.encrypted`, `Connection.color`, `Connection.key`, `Connection.name` (chatter/storage.py); `Palette` (`bg`, `fg`, `select_bg`, `ink`) from chatter/theme.py.
- Produces (public API kept; `listbox` attribute replaced):
  - `ConnectionList.tree: ttk.Treeview` — `show="tree"`, `selectmode="browse"`, one column, style name `"Connections.Treeview"`; item ids: `"all"` for All Logs Combined and the connection key (`"ip:port"`) for each connection row.
  - `row_names() -> list[str]` — every row's text top to bottom, including `ALL_LOGS` first.
  - `row_icon(key: str) -> str` — `"lock"`, `"biohazard"` (flash on) or `"biohazard-dim"` (flash off) for a visible connection row; `""` for `"all"`.
  - `row_color(key: str) -> str` — the text color currently applied to that row (`#RRGGBB`).
  - `icon_size() -> int` — current icon pixel size: `max(12, font.metrics("linespace") - 4)`.
  - Unchanged: `ALL_LOGS`, `SEARCH_DELAY_MS`, constructor signature, `set_connections`, `apply_filter`, `clear_search`, `visible_names`, `set_flash`, `set_palette`, `set_font_size`, `selected`, `select`, `search`, `search_entry`, `menu`, `font`, `palette`.
- Behaviour: as today (see the module docstring and the spec's "Behaviour kept"), plus the icon per row. Style: `Connections.Treeview` `background`/`fieldbackground` = `palette.bg`, `foreground` = `palette.fg`, `font` = `self.font`, `rowheight` = `max(font linespace, icon_size()) + 4`, `borderwidth=0`; `style.map("Connections.Treeview", background=[("selected", palette.select_bg)])` and make sure per-row tag foregrounds still show on selected rows (if ttk's selected-foreground mapping hides tag colors, map `foreground` for `selected` to an empty list so tags win). One tag per row (e.g. the key) configured with that row's foreground. `set_flash` only re-applies icons/tag colors (never deletes/reinserts items, never changes selection). `set_palette` and `set_font_size` restyle, clear the icon cache and repaint.

- [ ] **Step 1: Rewrite `tests/test_connection_list.py` for the Treeview** keeping every existing behaviour test (translate `listbox.get`/`bbox`/`curselection`/`itemcget` to `row_names()`, `tree.bbox(item)`, `tree.selection()`, `row_color()`), and add:
  - `test_icons_follow_encryption_and_flash`: connections A (password "x", encrypted) and B (no password); `row_icon(A) == "lock"`, `row_icon(B) == "biohazard-dim"`; after `set_flash(True)` → `"biohazard"` for B, A unchanged; `row_icon("all") == ""`.
  - `test_unreadable_password_shows_biohazard` (**Review Focus 4**): a connection with `password="x", password_unreadable=True` → `"biohazard-dim"`.
  - `test_flash_keeps_selection_and_items` (**Review Focus 3**): select B, record `tree.get_children()`, toggle flash twice → same children (same order), `tree.selection() == (B.key,)`, `row_color(B)` alternates between B's ink and the red ink.
  - `test_font_size_scales_icons` (**Review Focus 2**): `set_font_size(8)` → `icon_size() >= 12`; `set_font_size(20)` → larger `icon_size()`; style `rowheight` ≥ icon size + 4 in both.
  - `test_light_theme_redraws_icons_and_colors` (**Review Focus 1**): `set_palette(Palette(bg="#FFFFFF", fg="#000000"))` → style `fieldbackground` is `#FFFFFF`, `row_color(B)` has contrast ≥ 4.5 on white (`chatter.colors.contrast_ratio`), icons regenerated (cache size > 0 after repaint).
  - `test_search_hiding_everything_leaves_all_logs` (**Review Focus 5**): search `"zzz"`, `apply_filter()` → `row_names() == [ALL_LOGS]`; a generated click and right-click on the All Logs row raise nothing and call `on_select(None)` / no menu.
- [ ] **Step 2: Update the app tests** that reach into the list (`tests/test_app.py` lines using `connection_list.listbox` — itemcget fg, bbox click, focus + `<Return>`, tab order `search_entry.tk_focusNext() is ...listbox`, `listbox.get(1)`, theme `cget("bg")`; `tests/test_app_lock.py` lines using `listbox.get(0, "end")`) to the new API (`row_names()`, `row_color()`, `tree`, style lookup for background).
- [ ] **Step 3: Run** `tests/test_connection_list.py tests/test_app.py tests/test_app_lock.py` → FAIL.
- [ ] **Step 4: Implement** the Treeview list in `chatter/connection_list.py` (keep the docstring accurate). Clicks: map `event.y` to an item with `tree.identify_row(y)` (empty string = empty space → All); a click on the already-selected row → All (return "break"); right-click on a connection row selects it and opens the menu; right-click on `"all"` or empty space does nothing. Selection changes from the user arrive via `<<TreeviewSelect>>` (ignore the ones your own code triggers, e.g. with a guard flag).
- [ ] **Step 5: Run** the three test files, then the full suite → PASS; ruff clean.
- [ ] **Step 6: Commit** `feat(ui): lock / biohazard icon on every connection in the list`.

### Task 3: Version 2.1.0, README, screenshot

**Files:**
- Modify: `chatter/config.py` (`APP_VERSION = "2.1.0"`), `README.md`, `docs/images/chat-window.png`

- [ ] **Step 1:** README: in the Connections section, say each connection shows a green lock (encrypted) or a biohazard sign that flashes red with its name (not encrypted), in addition to the badge next to Lock; add "Changes in 2.1.0" (per-connection icons; the list is now a tree view, same behaviour).
- [ ] **Step 2:** Regenerate the screenshot (sample data like v2.0: four connections with passwords, one without; capture while flash is on). The v2.0 helper scripts live in `C:/Users/User/AppData/Local/Temp/claude/s/465838389363/scratchpad/` (`screenshot3.py` uses PrintWindow, which works even when the desktop is locked); copy and adapt, keep scratch files out of the repo; crop 1 px left/right and the bottom 1 px. Check the PNG shows title v2.1.0, a lock icon before each encrypted name and a red biohazard before the unencrypted one, plus the header badge.
- [ ] **Step 3:** Full suite + ruff → PASS.
- [ ] **Step 4: Commit** `docs: v2.1.0 README and screenshot for connection icons`.
