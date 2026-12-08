"""Themes, font sizes and the colors widgets draw with under the current theme."""
from dataclasses import dataclass

import ttkbootstrap as tb

from chatter.colors import is_valid_hex, mix, readable_on
from chatter.config import DEFAULT_PORT
from chatter.storage import ChatStore

DEFAULT_THEME = "darkly"
THEME_GROUPS = (
    ("Dark", (("darkly", "Darkly"), ("superhero", "Superhero"), ("cyborg", "Cyborg"),
              ("solar", "Solar"))),
    ("Light", (("flatly", "Flatly"), ("litera", "Litera"), ("cosmo", "Cosmo"),
               ("yeti", "Yeti"))),
)
THEMES = tuple(name for _group, entries in THEME_GROUPS for name, _label in entries)

FONT_SIZES = (8, 9, 10, 11, 12, 14, 16, 18, 20)
DEFAULT_FONT_SIZE = 10

THEME_KEY = "theme"
LOG_FONT_KEY = "log_font_size"
LIST_FONT_KEY = "list_font_size"
SERVER_PORT_KEY = "server_port"
LIST_PANE_KEY = "list_pane_width"

# Width of the Connections pane, left of the divider, in pixels. A saved width
# outside MIN..MAX reads as the default; the window clamps it further so the chat
# side keeps room for its header.
DEFAULT_LIST_PANE_WIDTH = 230
MIN_LIST_PANE_WIDTH = 150
MAX_LIST_PANE_WIDTH = 10000

_NOTICE = "#ADB5BD"


@dataclass(frozen=True)
class Palette:
    """Colors for the app's text areas (log, connection list, message box)."""
    bg: str
    fg: str

    @property
    def select_bg(self) -> str:
        return mix(self.bg, self.fg, 0.2)

    @property
    def muted(self) -> str:
        return readable_on(_NOTICE, self.bg)

    def ink(self, color: str | None) -> str:
        """A connection color as drawn on `bg`: adjusted until readable. Plain
        text color for anything that is not a #RRGGBB color."""
        return readable_on(color, self.bg) if is_valid_hex(color) else self.fg


def normalize_hex(color: str) -> str:
    """#rgb -> #rrggbb (some ttkbootstrap themes define 3-digit colors)."""
    if len(color) == 4 and color.startswith("#"):
        return "#" + "".join(ch * 2 for ch in color[1:])
    return color


def frame_bg() -> str:
    """The window/frame background of the current theme, as #RRGGBB."""
    return normalize_hex(tb.Style().colors.bg)


def current_palette() -> Palette:
    colors = tb.Style().colors
    return Palette(bg=normalize_hex(colors.inputbg), fg=normalize_hex(colors.inputfg))


def apply_theme(name: str) -> None:
    """Switch ttkbootstrap to `name` (no-op when it is already in use)."""
    style = tb.Style()
    if style.theme_use() != name:
        style.theme_use(name)


class Preferences:
    """Theme, font sizes, server port and the Connections pane width, saved in the
    settings table as soon as they change.
    Unknown or corrupt saved values read as the defaults."""

    def __init__(self, store: ChatStore) -> None:
        self._store = store

    @property
    def theme(self) -> str:
        name = self._store.get_setting(THEME_KEY)
        return name if name in THEMES else DEFAULT_THEME

    @theme.setter
    def theme(self, name: str) -> None:
        if name not in THEMES:
            raise ValueError(f"unknown theme {name!r}")
        self._store.set_setting(THEME_KEY, name)

    @property
    def log_font_size(self) -> int:
        return self._size(LOG_FONT_KEY)

    @log_font_size.setter
    def log_font_size(self, size: int) -> None:
        self._set_size(LOG_FONT_KEY, size)

    @property
    def list_font_size(self) -> int:
        return self._size(LIST_FONT_KEY)

    @list_font_size.setter
    def list_font_size(self, size: int) -> None:
        self._set_size(LIST_FONT_KEY, size)

    @property
    def server_port(self) -> int:
        """The port the server last started on (0 = any free port)."""
        raw = self._store.get_setting(SERVER_PORT_KEY)
        try:
            port = int(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return DEFAULT_PORT
        return port if 0 <= port <= 65535 else DEFAULT_PORT

    @server_port.setter
    def server_port(self, port: int) -> None:
        if not 0 <= port <= 65535:
            raise ValueError(f"port out of range {port!r}")
        self._store.set_setting(SERVER_PORT_KEY, str(port))

    @property
    def list_pane_width(self) -> int:
        saved = self.saved_list_pane_width
        return DEFAULT_LIST_PANE_WIDTH if saved is None else saved

    @property
    def saved_list_pane_width(self) -> int | None:
        """The saved Connections pane width; None when none is saved or it is unreadable
        or out of range (the window then picks a width that suits the list font)."""
        raw = self._store.get_setting(LIST_PANE_KEY)
        try:
            width = int(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return width if MIN_LIST_PANE_WIDTH <= width <= MAX_LIST_PANE_WIDTH else None

    @list_pane_width.setter
    def list_pane_width(self, width: int) -> None:
        if not MIN_LIST_PANE_WIDTH <= width <= MAX_LIST_PANE_WIDTH:
            raise ValueError(f"list pane width out of range {width!r}")
        self._store.set_setting(LIST_PANE_KEY, str(width))

    def _size(self, key: str) -> int:
        raw = self._store.get_setting(key)
        try:
            size = int(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return DEFAULT_FONT_SIZE
        return size if size in FONT_SIZES else DEFAULT_FONT_SIZE

    def _set_size(self, key: str, size: int) -> None:
        if size not in FONT_SIZES:
            raise ValueError(f"unsupported font size {size!r}")
        self._store.set_setting(key, str(size))
