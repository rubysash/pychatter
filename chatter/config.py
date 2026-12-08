# config.py
from pathlib import Path

# DB and sound files live next to the app, never relative to the cwd.
APP_DIR = Path(__file__).resolve().parent.parent
DB_PATH = APP_DIR / "chat_app.db"
SOUND_DIR = APP_DIR

APP_VERSION = "1.2.0"
APP_NAME = "Chat Application"
APP_TITLE = f"{APP_NAME} v{APP_VERSION}"

DEFAULT_PORT = 6443

# Background used for the log and connection list. Connection colors are
# checked for WCAG contrast against this value.
LOG_BG = "#2f2f2f"  # darkly theme "inputbg"

# WCAG 2.x contrast thresholds for normal-size text
WCAG_AA = 4.5
WCAG_AAA = 7.0

# Connection ("speaker") colors. Every entry meets WCAG AA (>= 4.5:1) against
# LOG_BG. White is deliberately excluded: it is reserved for your own outgoing
# messages, which are drawn in white bold.
CONNECTION_COLORS = {
    "Coral": "#FF7B72",
    "Tangerine": "#FFA657",
    "Amber": "#F2CC60",
    "Lemon": "#FFF27A",
    "Lime": "#A5D66B",
    "Mint": "#56D364",
    "Teal": "#39D0C8",
    "Aqua": "#7EE7FF",
    "Sky": "#79C0FF",
    "Periwinkle": "#A5A5FF",
    "Lavender": "#D2A8FF",
    "Orchid": "#F778BA",
    "Pink": "#FFA7C4",
    "Sand": "#E3B98A",
    "Silver": "#C9D1D9",
}

# Colors for UI chrome (not used for connections)
UI_COLORS = {
    "server_stopped": "#e74c3c",  # darkly "danger"
    "server_running": "#00bc8c",  # darkly "success"
    "own_message": "#FFFFFF",
}

# Back-compat aliases for older code/tools
COLOR_MAPPINGS = CONNECTION_COLORS
AVAILABLE_COLORS = list(CONNECTION_COLORS.keys())
