# widgets.py
"""Reusable tk widgets: color picker, connection dropdown, message input."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.colors import color_name_for, color_option_label, is_valid_hex
from chatter.config import CONNECTION_COLORS, LOG_BG
from chatter.history import MessageHistory
from chatter.storage import Connection

PLACEHOLDER = "Select Connection"


class ColorPicker(tk.Menubutton):
    """Menubutton listing the WCAG palette. `variable` holds the chosen hex
    value; the button shows the color's name drawn in that color."""

    def __init__(self, parent, variable: tk.StringVar):
        super().__init__(parent, relief="raised", width=12, anchor="w")
        # Configure after creation: ttkbootstrap restyles tk widgets in the constructor,
        # which would replace this background with the theme's blue and hurt contrast.
        self.configure(bg=LOG_BG, activebackground=LOG_BG, highlightthickness=0)
        self.variable = variable
        menu = tk.Menu(self, tearoff=0, bg=LOG_BG)
        self["menu"] = menu
        for name, hex_color in CONNECTION_COLORS.items():
            menu.add_command(
                label=color_option_label(name, hex_color),
                foreground=hex_color,
                activeforeground=hex_color,
                command=lambda c=hex_color: variable.set(c),
            )
        variable.trace_add("write", self._update)
        self._update()

    def _update(self, *_) -> None:
        hex_color = self.variable.get()
        self.config(text=f"■ {color_name_for(hex_color)}", fg=hex_color,
                    activeforeground=hex_color)


class ConnectionDropdown(tk.OptionMenu):
    """Dropdown of saved connections, each drawn in its own color. The text
    takes on the color of the selected connection."""

    def __init__(self, parent):
        self.variable = tk.StringVar(parent, value=PLACEHOLDER)
        super().__init__(parent, self.variable, PLACEHOLDER)
        self.config(bg=LOG_BG, activebackground=LOG_BG, highlightthickness=0, anchor="w")
        self["menu"].config(bg=LOG_BG)
        self["menu"].delete(0, "end")
        self._colors: dict[str, str] = {}
        self.variable.trace_add("write", self._recolor)
        self._recolor()

    def set_connections(self, conns: list[Connection]) -> None:
        """Rebuild the menu. Keeps the current value if it still exists,
        otherwise resets to the placeholder."""
        self._colors = {c.key: c.color for c in conns}
        menu = self["menu"]
        menu.delete(0, "end")
        for c in conns:
            menu.add_command(
                label=c.key,
                command=lambda k=c.key: self.variable.set(k),
                foreground=c.color if is_valid_hex(c.color) else "#FFFFFF",
            )
        current = self.variable.get()
        # Re-set the value so the dropdown re-colors itself.
        self.variable.set(current if current in self._colors else PLACEHOLDER)

    def selected(self) -> tuple[str, int] | None:
        """(ip, port) of the selected connection; None for the placeholder."""
        try:
            ip, port = self.variable.get().split(":")
            return ip, int(port)
        except ValueError:
            return None

    def _recolor(self, *_) -> None:
        color = self._colors.get(self.variable.get(), "#FFFFFF")
        if not is_valid_hex(color):
            color = "#FFFFFF"
        self.config(fg=color, activeforeground=color)


class MessageInput(ttk.Frame):
    """Multiline message box with scrollbar, Send button and key hint.

    Enter submits, Shift+Enter inserts a newline, Up on the first line and
    Down on the last line walk through previously sent messages."""

    def __init__(self, parent, on_send: Callable[[str], bool | None]):
        super().__init__(parent)
        self._on_send = on_send
        self._history = MessageHistory()
        self.grid_columnconfigure(0, weight=1)

        text = tk.Text(self, height=4, wrap="word", undo=True,
                       bg=LOG_BG, fg="#FFFFFF", insertbackground="#FFFFFF",
                       highlightthickness=0)
        scroll = ttk.Scrollbar(self, orient="vertical", command=text.yview)
        text["yscrollcommand"] = scroll.set
        text.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        self._text = text

        ttk.Button(self, text="Send", command=self.submit).grid(
            row=0, column=2, padx=(8, 0), sticky="ns")
        ttk.Label(self, text="Enter to send  ·  Shift+Enter for a new line",
                  font=("Helvetica", 8)).grid(row=1, column=0, columnspan=3,
                                              pady=(2, 0), sticky="w")

        text.bind("<Return>", self._on_enter)  # "break": the window-level Enter won't double-send
        text.bind("<KP_Enter>", self._on_enter)
        text.bind("<Shift-Return>", self._on_shift_enter)
        text.bind("<Up>", self._navigate)
        text.bind("<Down>", self._navigate)

    @property
    def text(self) -> str:
        return self._text.get("1.0", "end-1c")

    def clear(self) -> None:
        self._text.delete("1.0", "end")

    def focus(self) -> None:
        self._text.focus_set()

    def submit(self) -> None:
        """Send the text unless blank, then remember it and clear the box.

        If on_send returns False the text is kept (the send was refused up front)."""
        message = self.text.rstrip("\n")
        if not message.strip():
            return
        self._on_send(message)
        self._history.add(message)
        self.clear()
        self.focus()

    def _on_enter(self, event) -> str:
        self.submit()
        return "break"  # Don't also insert a newline

    def _on_shift_enter(self, event) -> str:
        self._text.insert("insert", "\n")
        self._text.see("insert")
        return "break"

    def _navigate(self, event) -> str | None:
        cursor_line = int(self._text.index("insert").split(".")[0])
        last_line = int(self._text.index("end-1c").split(".")[0])
        if not self._history:
            return None
        if event.keysym == "Up" and cursor_line != 1:
            return None
        if event.keysym == "Down" and cursor_line != last_line:
            return None
        if event.keysym == "Up":
            recalled = self._history.previous()
        else:
            recalled = self._history.next()
        self.clear()
        self._text.insert("1.0", recalled)
        return "break"
