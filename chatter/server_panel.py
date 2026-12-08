"""The "Your Server" group: Port entry and a Server on/off button, on one row."""
from collections.abc import Callable
from tkinter import messagebox, ttk

from chatter.config import DEFAULT_PORT, UI_COLORS, WHITE
from chatter.network import ChatServer

STOPPED = "Server"
RUNNING = "Server On"


class ServerPanel(ttk.Labelframe):
    """Starts and stops `server` on the entered port. Bad or busy ports show an
    error dialog and leave the button at "Server" (red; "Server On", green, while running). Status lines go to
    `on_notice`. `port` is the bound port while the server runs, else None."""

    def __init__(self, parent, server: ChatServer, on_notice: Callable[[str], None]):
        super().__init__(parent, text=" Your Server ", padding=10)
        self._server = server
        self._on_notice = on_notice
        self.port: int | None = None
        self.restyle()

        ttk.Label(self, text="Port:").grid(row=0, column=0, padx=(0, 5), sticky="w")
        self.port_entry = ttk.Entry(self, width=7)
        self.port_entry.insert(0, DEFAULT_PORT)
        self.port_entry.grid(row=0, column=1, sticky="ew")
        self.button = ttk.Button(self, text=STOPPED, style="ServerStopped.TButton", width=10,
                                 command=self.toggle)
        self.button.grid(row=0, column=2, padx=(10, 0), sticky="ew")
        self.grid_columnconfigure(1, weight=1)

    @staticmethod
    def restyle() -> None:
        """(Re)define the button styles; a theme change drops them."""
        style = ttk.Style()
        style.configure("ServerStopped.TButton", background=UI_COLORS["server_stopped"], foreground=WHITE)
        style.configure("ServerRunning.TButton", background=UI_COLORS["server_running"], foreground=WHITE)

    def toggle(self) -> None:
        if self._server.is_running:
            self._on_notice("Server stopping...")
            self._server.stop()
            self.port = None
            self.button.config(text=STOPPED, style="ServerStopped.TButton")
            return
        raw_port = self.port_entry.get()
        try:
            port = int(raw_port) if raw_port else DEFAULT_PORT
        except ValueError:
            messagebox.showerror("Error", "Port must be a valid number")
            return
        try:
            self.port = self._server.start(port)
        except (OSError, OverflowError) as e:
            messagebox.showerror("Error", f"Could not start server on port {port}: {e}")
            return
        self._on_notice(f"Server listening on port {self.port}...")
        self.button.config(text=RUNNING, style="ServerRunning.TButton")
