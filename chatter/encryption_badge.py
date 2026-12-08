"""The encryption badge: a drawn lock or biohazard sign and a status line."""
import tkinter as tk
from tkinter import ttk

from chatter.colors import readable_on
from chatter.config import UI_COLORS
from chatter.theme import Palette, current_palette, frame_bg

SIZE = 16
MUTED = "#ADB5BD"
ALL_TEXT = "All chats encrypted"
SOME_TEXT = "Some chats NOT encrypted"


class EncryptionBadge(ttk.Frame):
    """Green lock and "All chats encrypted", or a red biohazard sign and
    "Some chats NOT encrypted". `set_flash(on)` alternates the second state
    between red (on) and muted (off); it changes nothing in the first."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.palette = current_palette()
        self._all_encrypted = True
        self._flash = False
        self._bg = frame_bg()
        self.canvas = tk.Canvas(self, width=SIZE, height=SIZE, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", padx=(0, 1))  # one space-ish gap before the text
        self.label = ttk.Label(self, text=ALL_TEXT)
        self.label.pack(side="left")
        self._refresh()

    def set_state(self, all_encrypted: bool) -> None:
        self._all_encrypted = all_encrypted
        self._refresh()

    def set_flash(self, on: bool) -> None:
        self._flash = on
        self._refresh()

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self._refresh()

    def _color(self, bg: str) -> str:
        """Icon and text color, adjusted to be readable on the frame background."""
        if self._all_encrypted:
            return readable_on(UI_COLORS["server_running"], bg)
        return readable_on(UI_COLORS["server_stopped"] if self._flash else MUTED, bg)

    def _refresh(self) -> None:
        self._bg = bg = frame_bg()
        color = self._color(bg)
        self.canvas.configure(bg=bg, highlightbackground=bg)
        self.canvas.delete("all")
        (self._draw_lock if self._all_encrypted else self._draw_biohazard)(color)
        self.label.configure(text=ALL_TEXT if self._all_encrypted else SOME_TEXT, foreground=color)

    def _draw_lock(self, color: str) -> None:
        c = self.canvas
        c.create_arc(4, 1, 12, 9, start=0, extent=180, style="arc", outline=color, width=2)
        c.create_line(4.5, 5, 4.5, 8, fill=color, width=2)
        c.create_line(11.5, 5, 11.5, 8, fill=color, width=2)
        c.create_rectangle(2, 7, 14, 15, fill=color, outline=color)
        c.create_oval(7, 9, 9, 11, fill=self._bg, outline=self._bg)
        c.create_line(8, 10, 8, 13, fill=self._bg, width=1)

    def _draw_biohazard(self, color: str) -> None:
        c = self.canvas
        # Three open rings around the centre, as on the biohazard sign.
        for x, y in ((8, 4.5), (4.5, 10.5), (11.5, 10.5)):
            c.create_oval(x - 3.5, y - 3.5, x + 3.5, y + 3.5, outline=color, width=2)
        c.create_oval(5.5, 6.5, 10.5, 11.5, fill=self._bg, outline=self._bg)
        c.create_oval(6.5, 7.5, 9.5, 10.5, fill=color, outline=color)
