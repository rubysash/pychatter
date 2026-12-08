"""The header server status label and the Server dialog (start, stop, port)."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.colors import readable_on
from chatter.config import HINT_FONT, UI_COLORS
from chatter.lock_screen import ERROR_FG
from chatter.server_control import ServerControl, parse_port_text
from chatter.theme import Palette, frame_bg

BAD_PORT_ERROR = "Port must be a valid number"


class ServerStatusLabel(ttk.Label):
    """"Server on :PORT" (green) or "Server off" (red); a click calls `on_click`."""

    def __init__(self, parent, control: ServerControl, on_click: Callable[[], object]) -> None:
        super().__init__(parent, cursor="hand2")
        self._control = control
        self._on_click = on_click
        self.bind("<Button-1>", lambda _e: self._on_click())
        control.add_listener(self._refresh)
        self.bind("<Destroy>", self._on_destroy)
        self._refresh()

    def set_palette(self, palette: Palette) -> None:
        self._refresh()

    def _refresh(self) -> None:
        if self._control.is_running:
            text, key = f"Server on :{self._control.port}", "server_running"
        else:
            text, key = "Server off", "server_stopped"
        self.configure(text=text, foreground=readable_on(UI_COLORS[key], frame_bg()))

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._control.remove_listener(self._refresh)


class ServerDialog(tk.Toplevel):
    """Port entry plus one Start / Stop button. Typing a new port while running
    and pressing Stop only stops; press Start to run on the new port."""

    def __init__(self, master: tk.Misc, control: ServerControl) -> None:
        super().__init__(master)
        self._control = control
        self.title("Server")
        self.resizable(False, False)
        self.transient(master)
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Port:").grid(row=0, column=0, padx=(0, 10), pady=4, sticky="w")
        self.port_entry = ttk.Entry(body, width=8)
        initial = control.port if control.is_running else control.saved_port
        self.port_entry.insert(0, str(initial))
        self.port_entry.grid(row=0, column=1, pady=4, sticky="w")
        self.status_label = ttk.Label(body, text="")
        self.status_label.grid(row=1, column=0, columnspan=2, pady=(6, 0), sticky="w")
        self.error_label = ttk.Label(body, text="", foreground=ERROR_FG, font=HINT_FONT, wraplength=320)
        self.error_label.grid(row=2, column=0, columnspan=2, pady=(8, 0), sticky="w")
        self.button = ttk.Button(body, text="Start", command=self._toggle)
        self.button.grid(row=3, column=1, pady=(10, 0), sticky="e")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", self._on_escape)
        control.add_listener(self._refresh)
        self.bind("<Destroy>", self._on_destroy)
        self._refresh()
        self.port_entry.focus_set()

    def _refresh(self) -> None:
        if self._control.is_running:
            self.button.configure(text="Stop")
            self.status_label.configure(text=f"Listening on port {self._control.port}")
        else:
            self.button.configure(text="Start")
            self.status_label.configure(text="Stopped")

    def _toggle(self) -> None:
        self.error_label.configure(text="")
        if self._control.is_running:
            self._control.stop()
            return
        try:
            port = parse_port_text(self.port_entry.get())
        except ValueError:
            self.error_label.configure(text=BAD_PORT_ERROR)
            return
        error = self._control.start(port)
        if error:
            self.error_label.configure(text=error)

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.button.invoke()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._control.remove_listener(self._refresh)
