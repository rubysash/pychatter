"""Starting and stopping the server, remembering its port, telling listeners."""
from collections.abc import Callable

from chatter.config import DEFAULT_PORT
from chatter.theme import Preferences


def parse_port_text(text: str) -> int:
    """A port typed by the user: blank means the default; raises ValueError
    when it is not a number."""
    text = text.strip()
    return int(text) if text else DEFAULT_PORT


class ServerControl:
    """Runs `server` (anything with start(port) -> bound port, stop() and
    is_running). A successful start saves the requested port in `prefs`; status
    lines go to `on_notice`; listeners are called after every start and stop.
    `port` is the bound port while running, else None."""

    def __init__(self, server, prefs: Preferences, on_notice: Callable[[str], None]) -> None:
        self._server = server
        self._prefs = prefs
        self._on_notice = on_notice
        self._listeners: list[Callable[[], None]] = []
        self.port: int | None = None

    @property
    def is_running(self) -> bool:
        return self._server.is_running

    @property
    def saved_port(self) -> int:
        """The port remembered from the last successful start."""
        return self._prefs.server_port

    def add_listener(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def start(self, port: int | None = None) -> str | None:
        """Start on `port` (default: the saved one). Returns an error message
        when it cannot, else None; does nothing if already running."""
        if self.is_running:
            return None
        if port is None:
            port = self._prefs.server_port
        try:
            bound = self._server.start(port)
        except (OSError, OverflowError) as e:
            return f"Could not start server on port {port}: {e}"
        self._prefs.server_port = port
        self.port = bound
        self._on_notice(f"Server listening on port {bound}...")
        self._notify()
        return None

    def stop(self) -> None:
        if not self.is_running:
            return
        self._on_notice("Server stopping...")
        self._server.stop()
        self.port = None
        self._notify()

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()
