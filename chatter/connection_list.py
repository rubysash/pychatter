"""The connections list: a search box over saved connections, each with a lock or biohazard icon."""
import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont
from tkinter import ttk

from PIL import ImageTk

from chatter.colors import color_option_label, readable_on
from chatter.config import CONNECTION_COLORS, HINT_FONT, UI_COLORS
from chatter.encryption_badge import MUTED
from chatter.icons import IconCache
from chatter.storage import Connection
from chatter.theme import DEFAULT_FONT_SIZE, Palette, current_palette

ALL_LOGS = "All Logs Combined"
SEARCH_DELAY_MS = 1000  # typing pauses this long before the list filters
SEARCH_GAP = 4  # pixels between the search row and the list
TREE_STYLE = "Connections.Treeview"
ALL_ITEM = "all"  # item id of the All Logs Combined row; connection rows use their "ip:port"
ICON_GAP = 4  # transparent pixels between a row's icon and its name


def _without(layout: list[tuple[str, dict]], element: str) -> list[tuple[str, dict]]:
    """A ttk layout spec with `element` removed at any depth."""
    kept = []
    for name, options in layout:
        if name == element:
            continue
        if "children" in options:
            options = {**options, "children": _without(options["children"], element)}
        kept.append((name, options))
    return kept


class ConnectionList(ttk.Frame):
    """Saved connections by name (nickname, else "ip:port"), each in its own color
    after an icon: a green lock when its password is readable, else a biohazard.

    Typing in the search box hides, after a pause, every connection whose name
    does not contain the text (case ignored); Escape clears it. No selection
    means "all messages": clicking the selected row again, or the empty space
    below the rows, clears it. A connection hidden by the search stays selected.
    Row 0 is always "All Logs Combined" (the no-selection row, never filtered,
    no menu, no icon). Right-click selects a row and opens a menu: Rename…,
    Set Password…, Auto-delete…, Color, Delete…. `on_select(key or None)` runs when
    the user changes the selection, and `on_color(key, hex)`, `on_rename(key)`,
    `on_set_password(key)`, `on_auto_delete(key)`, `on_delete(key)` from the menu. `set_flash(on)`
    turns unencrypted rows' names and biohazards red (on) or back (off)."""

    def __init__(self, parent, on_select: Callable[[str | None], None],
                 on_color: Callable[[str, str], None],
                 on_rename: Callable[[str], None] | None = None,
                 on_delete: Callable[[str], None] | None = None,
                 on_set_password: Callable[[str], None] | None = None,
                 on_auto_delete: Callable[[str], None] | None = None):
        super().__init__(parent)
        self._on_select = on_select
        self._on_color = on_color
        self._on_rename = on_rename or (lambda key: None)
        self._on_delete = on_delete or (lambda key: None)
        self._on_set_password = on_set_password or (lambda key: None)
        self._on_auto_delete = on_auto_delete or (lambda key: None)
        self._flash = False
        self._connections: list[Connection] = []
        self._visible: list[Connection] = []
        self._selected: str | None = None
        self._search_job: str | None = None
        self._icons = IconCache(self)
        self._row_icons: dict[str, str] = {}
        self.palette = current_palette()
        self.font = tkfont.Font(self, **tkfont.nametofont("TkDefaultFont").actual())
        self.font.configure(size=DEFAULT_FONT_SIZE)

        search_row = self.search_row = ttk.Frame(self)
        search_row.grid(row=0, column=0, pady=(0, SEARCH_GAP), sticky="ew")
        self.search_icon = ttk.Label(search_row)
        self.search_icon.pack(side="left")
        self.search = tk.StringVar(self)
        self.search_entry = ttk.Entry(search_row, textvariable=self.search)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", self._schedule_filter)
        self.search_entry.bind("<Escape>", lambda e: self.clear_search())

        self.tree = ttk.Treeview(self, show="tree", selectmode="browse")
        # Set after construction: ttkbootstrap swaps a constructor style it did not build for its own.
        self.tree.configure(style=TREE_STYLE)
        self.tree.grid(row=1, column=0, sticky="nsew")
        ttk.Label(self, text="Right-click for options",
                  font=HINT_FONT).grid(row=2, column=0, pady=(4, 0), sticky="w")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.menu = tk.Menu(self.tree, tearoff=0)
        self._restyle()
        self._redraw()

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Button-3>", self._on_right_click)

    # Contents
    def set_connections(self, conns: list[Connection]) -> None:
        """Show `conns`, keeping the selected connection selected if it is still there."""
        self._connections = list(conns)
        if self._selected not in {c.key for c in conns}:
            self._selected = None
        self._redraw()

    def apply_filter(self) -> None:
        """Filter by the search text now, without waiting for the typing pause."""
        if self._search_job is not None:
            self.after_cancel(self._search_job)
            self._search_job = None
        self._redraw()

    def clear_search(self) -> None:
        """Empty the search box and show every connection at once."""
        self.search.set("")
        self.apply_filter()

    def _redraw(self) -> None:
        needle = self.search.get().strip().casefold()
        self._visible = [c for c in self._connections if needle in c.name.casefold()]
        self.tree.delete(*self.tree.get_children())
        self.tree.insert("", "end", iid=ALL_ITEM, text=ALL_LOGS, tags=(ALL_ITEM,))
        for conn in self._visible:
            self.tree.insert("", "end", iid=conn.key, text=conn.name, tags=(conn.key,))
        self._show_selection()
        self._paint_rows()

    def _paint_rows(self) -> None:
        """Give every row its icon and text color: a lock for encrypted connections,
        else a biohazard, red (and the name too) while flashing, muted otherwise."""
        size, bg = self.icon_size(), self.palette.bg
        red = self.palette.ink(UI_COLORS["server_stopped"])
        self._row_icons = {ALL_ITEM: ""}
        self._paint(ALL_ITEM, self._icons.get("blank", bg, size, ICON_GAP), self.palette.fg)
        for conn in self._visible:
            if conn.encrypted:
                icon, image_color, ink = "lock", UI_COLORS["server_running"], self.palette.ink(conn.color)
            elif self._flash:
                icon, image_color, ink = "biohazard", UI_COLORS["server_stopped"], red
            else:
                icon, image_color, ink = "biohazard-dim", MUTED, self.palette.ink(conn.color)
            kind = "lock" if icon == "lock" else "biohazard"
            self._row_icons[conn.key] = icon
            self._paint(conn.key, self._icons.get(kind, readable_on(image_color, bg), size, ICON_GAP), ink)

    def _paint(self, item: str, image: ImageTk.PhotoImage, ink: str) -> None:
        self.tree.item(item, image=image)
        self.tree.tag_configure(item, foreground=ink)

    def set_flash(self, on: bool) -> None:
        """Show unencrypted connections in red (on) or their own color (off)."""
        self._flash = on
        self._paint_rows()

    def visible_names(self) -> list[str]:
        return [c.name for c in self._visible]

    def row_names(self) -> list[str]:
        """Every row's text, top to bottom, All Logs Combined first."""
        return [self.tree.item(item, "text") for item in self.tree.get_children()]

    def row_icon(self, key: str) -> str:
        """"lock", "biohazard" (flashing), "biohazard-dim" or "" (All Logs) for a shown row."""
        return self._row_icons[key]

    def row_color(self, key: str) -> str:
        """The text color the row is drawn in."""
        return str(self.tree.tag_configure(key, "foreground"))

    def _schedule_filter(self, *_) -> None:
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(SEARCH_DELAY_MS, self.apply_filter)

    # Appearance
    def icon_size(self) -> int:
        """Icon pixels: the font's line height less 4, at least 12."""
        return max(12, self.font.metrics("linespace") - 4)

    def _restyle(self) -> None:
        """(Re)define the list's style for the palette and font size, and drop
        icons drawn for the old ones. A theme change drops the style too."""
        style = ttk.Style(self)
        p = self.palette
        style.configure(TREE_STYLE, background=p.bg, fieldbackground=p.bg, foreground=p.fg,
                        font=self.font, borderwidth=0,
                        rowheight=max(self.font.metrics("linespace"), self.icon_size()) + 4)
        # No selected-foreground mapping, so a selected row keeps its own (tag) text color.
        style.map(TREE_STYLE, background=[("selected", p.select_bg)], foreground=[])
        # Rows have no children, so drop the expand indicator and the empty strip it leaves.
        style.layout(TREE_STYLE + ".Item", _without(style.layout("Treeview.Item"), "Treeitem.indicator"))
        self.tree.column("#0", width=30 * self.font.measure("0"))
        self._icons.clear()
        photo = self._icons.get("magnifier", readable_on(p.fg, p.bg), self.icon_size(), ICON_GAP)
        self.search_icon.configure(image=photo)

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self._restyle()
        self._paint_rows()

    def set_font_size(self, size: int) -> None:
        self.font.configure(size=size)
        self._restyle()
        self._paint_rows()

    # Selection
    def selected(self) -> str | None:
        """The selected "ip:port", or None (all messages)."""
        return self._selected

    def select(self, key: str | None) -> None:
        """Select `key` (None or an unknown key clears the selection). Does not call on_select."""
        self._selected = key if key in {c.key for c in self._connections} else None
        self._show_selection()

    def _show_selection(self) -> None:
        """Highlight the selected row: All Logs for None, no row if the search hides it."""
        item = ALL_ITEM if self._selected is None else self._selected
        if self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.focus(item)
        else:
            self.tree.selection_set(())

    def _on_tree_select(self, _event) -> None:
        """A selection change from the keyboard or a click. Changes made by this
        class arrive here too (Tk queues the event); they already match."""
        rows = self.tree.selection()
        if not rows:
            return
        key = None if rows[0] == ALL_ITEM else rows[0]
        if key != self._selected:
            self._selected = key
            self._on_select(key)

    def _on_click(self, event) -> str | None:
        item = self.tree.identify_row(event.y)  # "" below the last row
        if item in ("", ALL_ITEM) or item == self._selected:
            self._selected = None
            self._show_selection()
            self._on_select(None)
            return "break"
        return None  # the default binding selects the row

    def _on_right_click(self, event) -> None:
        item = self.tree.identify_row(event.y)
        if item in ("", ALL_ITEM):
            return
        self._selected = item
        self._show_selection()
        self._on_select(item)
        self._build_menu(item)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _build_menu(self, key: str) -> None:
        """Rename…, Set Password…, Auto-delete…, a Color submenu of the palette as drawn on
        this theme, Delete…."""
        self.menu.delete(0, "end")
        for child in self.menu.winfo_children():
            child.destroy()
        self.menu.add_command(label="Rename…", command=lambda: self._on_rename(key))
        self.menu.add_command(label="Set Password…", command=lambda: self._on_set_password(key))
        self.menu.add_command(label="Auto-delete…", command=lambda: self._on_auto_delete(key))
        colors = tk.Menu(self.menu, tearoff=0, background=self.palette.bg)
        for name, hex_color in CONNECTION_COLORS.items():
            ink = self.palette.ink(hex_color)
            colors.add_command(label=color_option_label(name, hex_color, self.palette.bg),
                               foreground=ink, activeforeground=ink,
                               command=lambda c=hex_color: self._on_color(key, c))
        self.menu.add_cascade(label="Color", menu=colors)
        self.menu.add_separator()
        self.menu.add_command(label="Delete Connection…", command=lambda: self._on_delete(key))
