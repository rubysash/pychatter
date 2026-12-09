"""Tests for thumbnail creation, validation of received thumbnails and image loading."""

import io
import os

from PIL import Image

from chatter.thumbs import (
    THUMB_MAX_BYTES,
    is_image_mime,
    load_image,
    load_thumbnail,
    make_thumbnail,
    png_bytes,
)


def _encode(image: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    image.save(buf, fmt, **kwargs)
    return buf.getvalue()


def test_thumbnail_of_large_png_fits(tmp_path):
    path = tmp_path / "big.png"
    Image.new("RGB", (2000, 1000), (200, 30, 30)).save(path)
    data = make_thumbnail(path)
    assert data is not None
    assert len(data) <= THUMB_MAX_BYTES
    thumb = load_thumbnail(data)
    assert thumb is not None
    assert thumb.width == 320


def test_thumbnail_of_noise_stays_under_limit():
    noise = Image.frombytes("RGB", (1000, 1000), os.urandom(1000 * 1000 * 3))
    data = make_thumbnail(_encode(noise, "PNG"))
    assert data is not None
    assert len(data) <= THUMB_MAX_BYTES


def test_thumbnail_none_for_non_image(tmp_path):
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n")
    assert make_thumbnail(path) is None
    assert make_thumbnail(b"%PDF-1.4 not an image") is None


def test_gif_uses_first_frame():
    frames = [Image.new("P", (50, 50), 0), Image.new("P", (50, 50), 1)]
    gif = _encode(frames[0], "GIF", save_all=True, append_images=frames[1:])
    assert make_thumbnail(gif) is not None


def test_load_thumbnail_rejects_png_big_and_oversize():
    small = Image.new("RGB", (20, 20), (1, 2, 3))
    assert load_thumbnail(_encode(small, "PNG")) is None
    assert load_thumbnail(_encode(Image.new("RGB", (400, 10)), "JPEG")) is None
    assert load_thumbnail(b"\xff\xd8" + b"\0" * (70 * 1024)) is None
    assert load_thumbnail(b"junk") is None
    assert load_thumbnail(_encode(small, "JPEG")) is not None


def test_png_bytes_roundtrip():
    img = Image.new("RGB", (37, 21), (9, 9, 9))
    again = load_image(png_bytes(img))
    assert again is not None
    assert again.size == img.size
    assert load_image(b"junk") is None


def test_is_image_mime():
    assert is_image_mime("image/png")
    assert not is_image_mime("application/pdf")
    assert not is_image_mime("image/svg+xml")
