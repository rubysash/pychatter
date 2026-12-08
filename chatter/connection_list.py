"""The connections list: saved connections in their colors, with a color menu."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.colors import color_option_label, is_valid_hex
from chatter.config import CONNECTION_COLORS, HINT_FONT, LOG_BG, WHITE
from chatter.storage import Connection


class ConnectionList(ttk.Frame):
    """Saved connections, each drawn in its own color, with a hint below.

    No selection means "all messages": clicking the selected row again, or the
    empty space below the rows, clears the selection. Right-click selects the
    row under the cursor and opens the WCAG color menu for it.
    `on_select(key or None)` runs when the user changes the selection;
    `on_color(key, hex)` runs when a color is picked."""

    def __init__(self, parent, on_select: Callable[[str | None], None],
                 on_color: Callable[[str, str], None]):
        super().__init__(parent)
        self._on_select = on_select
        self._on_color = on_color
        self.listbox = tk.Listbox(self, width=30, exportselection=False,
                                  bg=LOG_BG, fg=WHITE, selectbackground="#555555",
                                  activestyle="none", highlightthickness=0)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        ttk.Label(self, text="Click again to show all  ·  Right-click for color",
                  font=HINT_FONT).grid(row=1, column=0, pady=(4, 0), sticky="w")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._menu = tk.Menu(self.listbox, tearoff=0)
        for name, hex_color in CONNECTION_COLORS.items():
            self._menu.add_command(label=color_option_label(name, hex_color),
                                   foreground=hex_color, background=LOG_BG,
                                   command=lambda c=hex_color: self._pick_color(c))

        self.listbox.bind("<<ListboxSelect>>", lambda e: self._on_select(self.selected()))
        self.listbox.bind("<Button-1>", self._on_click)
        self.listbox.bind("<Button-3>", self._on_right_click)

    def set_connections(self, conns: list[Connection]) -> None:
        """Show `conns`, keeping the selected connection selected if it is still there."""
        previous = self.selected()
        self.listbox.delete(0, "end")
        for index, conn in enumerate(conns):
            self.listbox.insert("end", conn.key)
            if is_valid_hex(conn.color):
                self.listbox.itemconfig(index, {"fg": conn.color, "selectforeground": conn.color})
            if conn.key == previous:
                self.listbox.selection_set(index)

    def selected(self) -> str | None:
        """The selected "ip:port", or None (all messages)."""
        selection = self.listbox.curselection()
        return self.listbox.get(selection[0]) if selection else None

    def select(self, key: str | None) -> None:
        """Select `key` (None or an unknown key clears the selection). Does not call on_select."""
        self.listbox.selection_clear(0, "end")
        keys = self.listbox.get(0, "end")
        if key in keys:
            self.listbox.selection_set(keys.index(key))

    def _index_at(self, y: int) -> int | None:
        """Index of the row under y, or None if y is below the last row."""
        index = self.listbox.nearest(y)
        bbox = self.listbox.bbox(index) if index >= 0 else None
        if not bbox or not (bbox[1] <= y < bbox[1] + bbox[3]):
            return None
        return index

    def _on_click(self, event) -> str | None:
        index = self._index_at(event.y)
        if index is None or self.listbox.selection_includes(index):
            self.listbox.selection_clear(0, "end")
            self._on_select(None)
            return "break"
        return None  # the default binding selects the row

    def _on_right_click(self, event) -> None:
        index = self._index_at(event.y)
        if index is None:
            return
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(index)
        self._on_select(self.selected())
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _pick_color(self, color: str) -> None:
        key = self.selected()
        if key is not None:
            self._on_color(key, color)
