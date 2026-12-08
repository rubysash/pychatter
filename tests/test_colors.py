from chatter.colors import (
    color_name_for,
    color_option_label,
    contrast_ratio,
    is_readable,
    is_valid_hex,
    next_unused_color,
)
from chatter.config import CONNECTION_COLORS


def test_contrast_known_values():
    assert round(contrast_ratio("#FFFFFF"), 2) == 13.39
    assert round(contrast_ratio("#000000", "#FFFFFF"), 1) == 21.0


def test_palette_all_aa():
    for name, value in CONNECTION_COLORS.items():
        assert is_readable(value), name


def test_label_format():
    assert color_option_label("Sky", "#79C0FF") == "Sky  (6.9:1 AA)"
    assert color_option_label("Lemon", "#FFF27A").endswith("AAA)")


def test_color_name_for_is_case_insensitive():
    assert color_name_for("#ff7b72") == "Coral"
    assert color_name_for("#123456") == "#123456"


def test_next_unused_skips_used_case_insensitive():
    assert next_unused_color({"#ff7b72"}) == "#FFA657"


def test_next_unused_cycles_when_full():
    palette = list(CONNECTION_COLORS.values())
    assert next_unused_color(palette) in palette


def test_invalid_hex():
    assert not is_valid_hex(None)
    assert not is_valid_hex("red")
    assert not is_valid_hex("#12345")
    assert not is_readable(None)
    assert not is_readable("#000000")
