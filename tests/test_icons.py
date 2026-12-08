"""Tests for the drawn lock and biohazard icon images and their PhotoImage cache."""
from collections import Counter

import pytest

from chatter.icons import IconCache, biohazard_image, blank_image, lock_image


@pytest.mark.parametrize("size", [12, 16, 24])
def test_lock_and_biohazard_sizes_and_transparent_corners(size):
    for img in (lock_image("#00FF00", size), biohazard_image("#FF0000", size), blank_image(size)):
        assert img.mode == "RGBA"
        assert img.size == (size, size)
        assert img.getpixel((0, 0))[3] == 0


def _dominant(img):
    opaque = [p for p in img.getdata() if p[3] == 255]
    assert opaque
    return Counter(opaque).most_common(1)[0][0]


def test_shapes_use_the_color():
    r, g, b, _ = _dominant(lock_image("#00FF00", 16))
    assert g > r and g > b
    r, g, b, _ = _dominant(biohazard_image("#FF0000", 16))
    assert r > g and r > b


def test_keyhole_is_transparent():
    img = lock_image("#000000", 32)
    assert img.getpixel((16, 20))[3] < 128
    assert img.getpixel((6, 26))[3] > 200


def test_icon_cache_reuses_photoimages(tk_root):
    cache = IconCache(tk_root)
    first = cache.get("lock", "#00FF00", 16)
    assert cache.get("lock", "#00FF00", 16) is first
    assert cache.get("lock", "#FF0000", 16) is not first
    assert len(cache) == 2
    cache.clear()
    assert len(cache) == 0


def test_icon_cache_pad_adds_a_transparent_right_margin(tk_root):
    cache = IconCache(tk_root)
    plain = cache.get("lock", "#00FF00", 16)
    padded = cache.get("lock", "#00FF00", 16, pad=4)
    assert padded is not plain
    assert (plain.width(), plain.height()) == (16, 16)
    assert (padded.width(), padded.height()) == (20, 16)
    assert cache.get("blank", "", 16, pad=4).width() == 20
    assert cache.get("lock", "#00FF00", 16, pad=4) is padded
