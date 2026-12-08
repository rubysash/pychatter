import pytest

from chatter.colors import contrast_ratio, mix, readable_on
from chatter.config import CONNECTION_COLORS, DEFAULT_PORT, LOG_BG
from chatter.theme import (
    DEFAULT_FONT_SIZE,
    DEFAULT_THEME,
    FONT_SIZES,
    LOG_FONT_KEY,
    SERVER_PORT_KEY,
    THEME_KEY,
    THEMES,
    Palette,
    Preferences,
)


def test_mix():
    assert mix("#000000", "#FFFFFF", 0) == "#000000"
    assert mix("#000000", "#FFFFFF", 1) == "#FFFFFF"
    assert mix("#2f2f2f", "#ffffff", 0.2) == "#595959"


@pytest.mark.parametrize("bg", [LOG_BG, "#FFFFFF", "#002B36", "#060606", "#F8F9FA"])
def test_readable_on_reaches_aa_for_every_palette_color(bg):
    for color in CONNECTION_COLORS.values():
        assert contrast_ratio(readable_on(color, bg), bg) >= 4.5


def test_readable_on_leaves_readable_colors_alone():
    for color in CONNECTION_COLORS.values():
        assert readable_on(color, LOG_BG) == color  # the palette is AA on the dark default


def test_palette_ink_and_derived_colors():
    light = Palette(bg="#FFFFFF", fg="#212529")
    assert light.ink(None) == "#212529"
    assert light.ink("red") == "#212529"
    assert contrast_ratio(light.ink("#FFF27A"), "#FFFFFF") >= 4.5
    assert contrast_ratio(light.muted, "#FFFFFF") >= 4.5
    assert light.select_bg != light.bg


def test_preferences_defaults_roundtrip_and_corrupt_values(store):
    prefs = Preferences(store)
    assert (prefs.theme, prefs.log_font_size, prefs.list_font_size) == (
        DEFAULT_THEME, DEFAULT_FONT_SIZE, DEFAULT_FONT_SIZE)
    prefs.theme = "flatly"
    prefs.log_font_size = 14
    prefs.list_font_size = 18
    again = Preferences(store)
    assert (again.theme, again.log_font_size, again.list_font_size) == ("flatly", 14, 18)
    store.set_setting(THEME_KEY, "not-a-theme")
    store.set_setting(LOG_FONT_KEY, "huge")
    assert (again.theme, again.log_font_size) == (DEFAULT_THEME, DEFAULT_FONT_SIZE)
    with pytest.raises(ValueError):
        prefs.theme = "nope"
    with pytest.raises(ValueError):
        prefs.log_font_size = 13


def test_server_port_defaults_and_rejects_bad_values(store):
    store.delete_setting(SERVER_PORT_KEY)  # the fixture saves 0 for the app tests
    prefs = Preferences(store)
    assert prefs.server_port == DEFAULT_PORT
    for bad in ("abc", "70000", "-1"):
        store.set_setting(SERVER_PORT_KEY, bad)
        assert prefs.server_port == DEFAULT_PORT
    store.set_setting(SERVER_PORT_KEY, "0")
    assert prefs.server_port == 0
    with pytest.raises(ValueError):
        prefs.server_port = 70000
    prefs.server_port = 7123
    assert store.get_setting(SERVER_PORT_KEY) == "7123"


def test_theme_list_has_dark_and_light():
    assert DEFAULT_THEME in THEMES and "flatly" in THEMES and len(THEMES) >= 6
    assert DEFAULT_FONT_SIZE in FONT_SIZES


def test_every_theme_gives_a_usable_palette():
    import ttkbootstrap as tb

    from chatter.theme import THEMES, apply_theme, current_palette
    try:
        for name in THEMES:
            apply_theme(name)
            p = current_palette()
            assert len(p.bg) == 7 and len(p.fg) == 7, name
            assert p.ink("#79C0FF") and p.muted and p.select_bg
            assert len(tb.Style().colors.bg) in (4, 7)
    finally:
        apply_theme("darkly")
