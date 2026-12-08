"""WCAG contrast math and palette helpers. Pure: no DB or GUI access."""
import re
from collections.abc import Iterable

from chatter.config import CONNECTION_COLORS, LOG_BG, WCAG_AA, WCAG_AAA

_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")


def relative_luminance(hex_color: str) -> float:
    """WCAG 2.x relative luminance of a #RRGGBB color."""
    h = hex_color.lstrip("#")
    channels = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(fg: str, bg: str = LOG_BG) -> float:
    """WCAG 2.x contrast ratio between two #RRGGBB colors (1.0 - 21.0)."""
    lighter, darker = sorted((relative_luminance(fg), relative_luminance(bg)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def is_valid_hex(color: str | None) -> bool:
    return bool(color) and _HEX_RE.fullmatch(color) is not None


def is_readable(color: str | None) -> bool:
    """A valid hex color that meets WCAG AA contrast against LOG_BG."""
    return is_valid_hex(color) and contrast_ratio(color) >= WCAG_AA


def mix(a: str, b: str, t: float) -> str:
    """The #RRGGBB color `t` (0..1) of the way from `a` to `b`."""
    ca = [int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ca, cb, strict=True))


def readable_on(color: str, bg: str, target: float = WCAG_AA) -> str:
    """`color`, darkened (light bg) or lightened (dark bg) just enough to reach
    `target` contrast against `bg`. Readable colors come back unchanged."""
    if contrast_ratio(color, bg) >= target:
        return color
    toward = "#000000" if relative_luminance(bg) > 0.18 else "#FFFFFF"
    for step in range(1, 21):
        adjusted = mix(color, toward, step / 20)
        if contrast_ratio(adjusted, bg) >= target:
            return adjusted
    return toward


def color_option_label(name: str, hex_color: str, bg: str = LOG_BG) -> str:
    """Menu label for a palette color, showing its WCAG contrast rating on `bg`
    (after readable_on, which is how the color is drawn there)."""
    ratio = contrast_ratio(readable_on(hex_color, bg), bg)
    level = "AAA" if ratio >= WCAG_AAA else "AA"
    return f"{name}  ({ratio:.1f}:1 {level})"


def color_name_for(hex_color: str) -> str:
    """Palette name for a hex value, or the hex itself if it is not in the palette."""
    for name, value in CONNECTION_COLORS.items():
        if value.lower() == (hex_color or "").lower():
            return name
    return hex_color


def next_unused_color(used: Iterable[str]) -> str:
    """Return the first palette color not in `used` (case-insensitive).

    If every palette color is taken, cycle through the palette by the number
    of distinct used colors.
    """
    used_lower = {(c or "").lower() for c in used}
    for value in CONNECTION_COLORS.values():
        if value.lower() not in used_lower:
            return value
    palette = list(CONNECTION_COLORS.values())
    return palette[len(used_lower) % len(palette)]
