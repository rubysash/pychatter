"""The connections list: a search box over saved connections drawn in their colors."""
import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont
from tkinter import ttk

from chatter.colors import color_option_label
from chatter.config import CONNECTION_COLORS, HINT_FONT, UI_COLORS
from chatter.storage import Connection
from chatter.theme import DEFAULT_FONT_SIZE, Palette, current_palette

ALL_LOGS = "All Logs Combined"
SEARCH_DELAY_MS = 1000  # typing pauses this long before the list filters


class ConnectionList(ttk.Frame):
    """Saved connections by name (nickname, else "ip:port"), each in its own color.

    Typing in the search box hides, after a pause, every connection whose name
    does not contain the text (case ignored); Escape clears it. No selection
    means "all messages": clicking the selected row again, or the empty space
    below the rows, clears it. A connection hidden by the search stays selected.
    Row 0 is always "All Logs Combined" (the no-selection row, never filtered,
    no menu). Right-click selects a row and opens a menu: Rename…, Set Password…,
    Color, Delete…. `on_select(key or None)` runs when the user changes the
    selection, and `on_color(key, hex)`, `on_rename(key)`, `on_set_password(key)`,
    `on_delete(key)` from the menu. `set_flash(on)` recolors unencrypted rows red."""

    def __init__(self, parent, on_select: Callable[[str | None], None],
                 on_color: Callable[[str, str], None],
                 on_rename: Callable[[str], None] | None = None,
                 on_delete: Callable[[str], None] | None = None,
                 on_set_password: Callable[[str], None] | None = None):
        super().__init__(parent)
        self._on_select = on_select
        self._on_color = on_color
        self._on_rename = on_rename or (lambda key: None)
        self._on_delete = on_delete or (lambda key: None)
        self._on_set_password = on_set_password or (lambda key: None)
        self._flash = False
        self._connections: list[Connection] = []
        self._visible: list[Connection] = []
        self._selected: str | None = None
        self._search_job: str | None = None
        self.palette = current_palette()
        self.font = tkfont.Font(self, **tkfont.nametofont("TkDefaultFont").actual())
        self.font.configure(size=DEFAULT_FONT_SIZE)

        search_row = ttk.Frame(self)
        search_row.grid(row=0, column=0, pady=(0, 4), sticky="ew")
        ttk.Label(search_row, text="Search:").pack(side="left", padx=(0, 5))
        self.search = tk.StringVar(self)
        self.search_entry = ttk.Entry(search_row, textvariable=self.search)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", self._schedule_filter)
        self.search_entry.bind("<Escape>", lambda e: self.clear_search())

        self.listbox = tk.Listbox(self, width=30, exportselection=False, font=self.font,
                                  activestyle="none", highlightthickness=0)
        self.listbox.grid(row=1, column=0, sticky="nsew")
        ttk.Label(self, text="Right-click for options",
                  font=HINT_FONT).grid(row=2, column=0, pady=(4, 0), sticky="w")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.menu = tk.Menu(self.listbox, tearoff=0)
        self.set_palette(self.palette)

        self.listbox.bind("<<ListboxSelect>>", self._on_listbox_select)
        self.listbox.bind("<Button-1>", self._on_click)
        self.listbox.bind("<Button-3>", self._on_right_click)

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
        self.listbox.delete(0, "end")
        self.listbox.insert("end", ALL_LOGS)
        self.listbox.itemconfig(0, {"fg": self.palette.fg, "selectforeground": self.palette.fg})
        if self._selected is None:
            self.listbox.selection_set(0)
        for index, conn in enumerate(self._visible, start=1):
            self.listbox.insert("end", conn.name)
            if conn.key == self._selected:
                self.listbox.selection_set(index)
        self._paint_rows()

    def _paint_rows(self) -> None:
        """Color every connection row (red for unencrypted ones while flashing)."""
        red = self.palette.ink(UI_COLORS["server_stopped"])
        for index, conn in enumerate(self._visible, start=1):
            ink = red if self._flash and not conn.encrypted else self.palette.ink(conn.color)
            self.listbox.itemconfig(index, {"fg": ink, "selectforeground": ink})

    def set_flash(self, on: bool) -> None:
        """Show unencrypted connections in red (on) or their own color (off)."""
        self._flash = on
        self._paint_rows()

    def visible_names(self) -> list[str]:
        return [c.name for c in self._visible]

    def _schedule_filter(self, *_) -> None:
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(SEARCH_DELAY_MS, self.apply_filter)

    # Appearance
    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.listbox.configure(bg=palette.bg, fg=palette.fg, selectbackground=palette.select_bg)
        self._redraw()

    def set_font_size(self, size: int) -> None:
        self.font.configure(size=size)

    # Selection
    def selected(self) -> str | None:
        """The selected "ip:port", or None (all messages)."""
        return self._selected

    def select(self, key: str | None) -> None:
        """Select `key` (None or an unknown key clears the selection). Does not call on_select."""
        self._selected = key if key in {c.key for c in self._connections} else None
        self.listbox.selection_clear(0, "end")
        if self._selected is None:
            self.listbox.selection_set(0)
        for index, conn in enumerate(self._visible, start=1):
            if conn.key == self._selected:
                self.listbox.selection_set(index)

    def _on_listbox_select(self, _event) -> None:
        rows = [i for i in self.listbox.curselection() if i > 0]  # row 0 is All Logs
        self._selected = self._visible[rows[0] - 1].key if rows else None
        self._on_select(self._selected)

    def _index_at(self, y: int) -> int | None:
        """Index of the row under y, or None if y is below the last row."""
        index = self.listbox.nearest(y)
        bbox = self.listbox.bbox(index) if index >= 0 else None
        if not bbox or not (bbox[1] <= y < bbox[1] + bbox[3]):
            return None
        return index

    def _on_click(self, event) -> str | None:
        index = self._index_at(event.y)
        if index is None or index == 0 or self.listbox.selection_includes(index):
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(0)
            self._selected = None
            self._on_select(None)
            return "break"
        return None  # the default binding selects the row

    def _on_right_click(self, event) -> None:
        index = self._index_at(event.y)
        if index is None or index == 0:
            return
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(index)
        self._selected = self._visible[index - 1].key
        self._on_select(self._selected)
        self._build_menu(self._selected)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _build_menu(self, key: str) -> None:
        """Rename…, Set Password…, a Color submenu of the palette as drawn on this theme, Delete…."""
        self.menu.delete(0, "end")
        for child in self.menu.winfo_children():
            child.destroy()
        self.menu.add_command(label="Rename…", command=lambda: self._on_rename(key))
        self.menu.add_command(label="Set Password…", command=lambda: self._on_set_password(key))
        colors = tk.Menu(self.menu, tearoff=0, background=self.palette.bg)
        for name, hex_color in CONNECTION_COLORS.items():
            ink = self.palette.ink(hex_color)
            colors.add_command(label=color_option_label(name, hex_color, self.palette.bg),
                               foreground=ink, activeforeground=ink,
                               command=lambda c=hex_color: self._on_color(key, c))
        self.menu.add_cascade(label="Color", menu=colors)
        self.menu.add_separator()
        self.menu.add_command(label="Delete Connection…", command=lambda: self._on_delete(key))
