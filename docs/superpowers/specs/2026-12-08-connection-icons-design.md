# Per-connection encryption icons (v2.1.0) — design

Status: approved in conversation · 2026-12-08

## Intent

v2.0.0 shows one badge next to Lock ("All chats encrypted" / "Some chats NOT encrypted") and flashes the
names of unencrypted connections red. The user wants the same lock / biohazard icon **on each connection in
the Connections list as well**, so it is clear at a glance which chats are protected. The badge stays.

## Decisions (user)

- Keep the header badge; add an icon in front of every connection name in the Connections list.
- Approach 2 (picked over a text-symbol prefix): rebuild the list so each row can carry a small **drawn**
  picture, matching the badge, while the name keeps its own connection color.

## Design

- **Widget:** the Connections list becomes a `ttk.Treeview` (`show="tree"`, single selection) instead of a
  `tk.Listbox`, because a Treeview row can show an image next to its text and color its text per row (tags).
  The class stays `chatter.connection_list.ConnectionList` with the same public API (`set_connections`,
  `select`, `selected`, `apply_filter`, `clear_search`, `visible_names`, `set_flash`, `set_palette`,
  `set_font_size`, the `on_*` callbacks, `search`, `search_entry`, `menu`).
- **Icons:** a new pure-drawing module `chatter/icons.py` renders the lock and biohazard shapes (the same
  geometry as `chatter/encryption_badge.py`) with Pillow (already a requirement, `pillow==11.1.0`) onto a
  transparent background, supersampled for smooth edges, at any pixel size.
  - Connection with a readable password (`Connection.encrypted`): green lock,
    `readable_on(UI_COLORS["server_running"], palette.bg)`.
  - Connection without one (no password, or a password that can't be read): biohazard,
    `readable_on(UI_COLORS["server_stopped"], palette.bg)` while the shared 2 s flash is on, and
    `readable_on(MUTED, palette.bg)` while it is off — in sync with the badge and the red name.
  - "All Logs Combined" row: no icon (a transparent spacer of the same size keeps names aligned).
- **Names:** unchanged rules — connection color via `palette.ink`, red (`palette.ink(UI_COLORS["server_stopped"])`)
  for unencrypted rows while flashing; All Logs Combined in the theme text color. Names stay readable when the
  row is selected.
- **Size:** icon size follows the Connections font size (line height − 4 px, at least 12 px); row height fits
  icon and text. Changing font size or theme redraws the icons.
- **Behaviour kept:** search with 1 s pause and Escape; All Logs Combined as row 0 (never filtered, no menu);
  clicking the selected row again, or empty space, shows all; a connection hidden by search stays selected;
  right-click selects and opens Rename… / Set Password… / Color / Delete Connection…; Enter in the list sends
  (window-level binding); Tab order search box → list.
- **Version:** 2.1.0; README "Connections" section and screenshot updated; "Changes in 2.1.0".

## Non-goals

- No change to the badge, the flash timer, storage, wire or lock code.
- No icons anywhere else (log, menus).
