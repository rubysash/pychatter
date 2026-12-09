"""Reusable tk widgets: color picker and message input."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.colors import color_name_for, color_option_label
from chatter.config import CONNECTION_COLORS, HINT_FONT
from chatter.history import MessageHistory
from chatter.theme import Palette, current_palette
from chatter.tooltip import Tooltip

NO_RECIPIENT = "To: (select a connection)"


class ColorPicker(tk.Menubutton):
    """Menubutton listing the WCAG palette. `variable` holds the chosen hex
    value; the button shows the color's name drawn in that color."""

    def __init__(self, parent, variable: tk.StringVar):
        super().__init__(parent, relief="raised", width=12, anchor="w")
        self.variable = variable
        self.menu = tk.Menu(self, tearoff=0)
        self["menu"] = self.menu
        variable.trace_add("write", self._update)
        # Configure after creation: ttkbootstrap restyles tk widgets in the constructor,
        # which would replace this background with the theme's blue and hurt contrast.
        self.set_palette(current_palette())

    def set_palette(self, palette: Palette) -> None:
        """Redraw the button and menu for a theme's background."""
        self.palette = palette
        self.configure(bg=palette.bg, activebackground=palette.bg, highlightthickness=0)
        self.menu.configure(bg=palette.bg)
        self.menu.delete(0, "end")
        for name, hex_color in CONNECTION_COLORS.items():
            ink = palette.ink(hex_color)
            self.menu.add_command(
                label=color_option_label(name, hex_color, palette.bg),
                foreground=ink,
                activeforeground=ink,
                command=lambda c=hex_color: self.variable.set(c),
            )
        self._update()

    def _update(self, *_) -> None:
        hex_color = self.variable.get()
        ink = self.palette.ink(hex_color)
        self.config(text=f"■ {color_name_for(hex_color)}", fg=ink, activeforeground=ink)


class MessageInput(ttk.Frame):
    """Multiline message box with scrollbar, Send button, key hint and the
    name of who the message goes to.

    Enter submits, Shift+Enter inserts a newline, Up on the first line and
    Down on the last line walk through previously sent messages."""

    def __init__(self, parent, on_send: Callable[[str], bool | None],
                 on_attach: Callable[[], None] | None = None,
                 on_paste: Callable[[], bool] | None = None):
        super().__init__(parent)
        self._on_send = on_send
        self._on_attach = on_attach
        self._on_paste = on_paste
        self._attach_tip = Tooltip(self)
        self._attach_tip_text = ""
        self._history = MessageHistory()
        self.grid_columnconfigure(0, weight=1)

        text = tk.Text(self, height=4, wrap="word", undo=True, highlightthickness=0)
        scroll = ttk.Scrollbar(self, orient="vertical", command=text.yview)
        text["yscrollcommand"] = scroll.set
        text.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        self._text = text

        self.attach_button = ttk.Button(self, text="📎 Attach…", command=self._attach)
        self.attach_button.grid(row=0, column=2, padx=(8, 0), sticky="ns")
        self.attach_button.bind("<Enter>", self._show_attach_tip, add="+")
        self.attach_button.bind("<Leave>", lambda _e: self._attach_tip.hide(), add="+")
        self.attach_button.bind("<ButtonPress>", lambda _e: self._attach_tip.hide(), add="+")
        ttk.Button(self, text="Send", command=self.submit).grid(
            row=0, column=3, padx=(8, 0), sticky="ns")
        ttk.Label(self, text="Enter to send  ·  Shift+Enter for a new line",
                  font=HINT_FONT).grid(row=1, column=0, pady=(2, 0), sticky="w")
        self.recipient_label = ttk.Label(self, text=NO_RECIPIENT)
        self.recipient_label.grid(row=1, column=0, columnspan=4, pady=(2, 0), sticky="e")
        self.palette = current_palette()
        self.set_palette(self.palette)

        text.bind("<Return>", self._on_enter)  # "break": the window-level Enter won't double-send
        text.bind("<KP_Enter>", self._on_enter)
        text.bind("<Shift-Return>", self._on_shift_enter)
        text.bind("<Up>", self._navigate)
        text.bind("<Down>", self._navigate)
        text.bind("<<Paste>>", self._on_paste_event)  # Ctrl+V and the Paste menu: images first

    def _attach(self) -> None:
        if self._on_attach is not None:
            self._on_attach()

    def set_attach_state(self, enabled: bool, tip: str = "") -> None:
        """Enable or disable Attach…; a disabled button explains why (`tip`) while hovered."""
        self.attach_button.configure(state="normal" if enabled else "disabled")
        self._attach_tip_text = "" if enabled else tip
        if enabled:
            self._attach_tip.hide()

    def _show_attach_tip(self, event: tk.Event) -> None:
        if self._attach_tip_text:
            self._attach_tip.show(self._attach_tip_text, event.x_root, event.y_root)

    def _on_paste_event(self, _event: tk.Event) -> str | None:
        """Let on_paste take a clipboard image; "break" skips the text paste when it did."""
        if self._on_paste is not None and self._on_paste():
            return "break"
        return None

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self._text.configure(bg=palette.bg, fg=palette.fg, insertbackground=palette.fg)

    def set_recipient(self, name: str | None, color: str | None = None) -> None:
        """Show who Send goes to ("To: name" in its color); None for nobody."""
        if name is None:
            self.recipient_label.configure(text=NO_RECIPIENT, foreground="")
        else:
            self.recipient_label.configure(text=f"To: {name}", foreground=self.palette.ink(color))

    @property
    def text(self) -> str:
        return self._text.get("1.0", "end-1c")

    def clear(self) -> None:
        self._text.delete("1.0", "end")

    def forget(self) -> None:
        """Drop the draft, the sent-message history and the undo stack (lock reset)."""
        self.clear()
        self._history = MessageHistory()
        self._text.edit_reset()

    def focus(self) -> None:
        self._text.focus_set()

    def submit(self) -> None:
        """Send the text unless blank, then remember it and clear the box.

        If on_send returns False the text is kept (the send was refused up front)."""
        message = self.text.rstrip("\n")
        if not message.strip():
            return
        if self._on_send(message) is False:  # e.g. no recipient chosen: keep the text
            return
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
        recalled = self._history.previous() if event.keysym == "Up" else self._history.next()
        self.clear()
        self._text.insert("1.0", recalled)
        return "break"
