"""Thumbnails for file offers, and image loading for the viewer and clipboard screenshots."""

import io
from pathlib import Path

from PIL import Image, ImageOps

THUMB_SIDE = 320
THUMB_MAX_BYTES = 64 * 1024
IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"})

_QUALITY_START = 85
_QUALITY_FLOOR = 35
_QUALITY_STEP = 10

# Everything Pillow can raise on a corrupt, truncated or hostile image.
_IMAGE_ERRORS = (Image.DecompressionBombError, OSError, ValueError, SyntaxError, EOFError)


def is_image_mime(mime: str) -> bool:
    """True for the image types the viewer and thumbnails support (SVG is deliberately excluded)."""
    return mime in IMAGE_MIMES


def make_thumbnail(src: Path | bytes) -> bytes | None:
    """A JPEG of at most 320x320 and 64 KB for a file offer, or None if `src` isn't an image Pillow opens."""
    try:
        with Image.open(src if isinstance(src, Path) else io.BytesIO(src)) as image:
            image.seek(0)  # first frame of an animation
            image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((THUMB_SIDE, THUMB_SIDE))
        data = b""
        for quality in range(_QUALITY_START, _QUALITY_FLOOR - 1, -_QUALITY_STEP):
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=quality)
            data = buf.getvalue()
            if len(data) <= THUMB_MAX_BYTES:
                return data
        return None
    except _IMAGE_ERRORS:
        return None


def load_thumbnail(data: bytes) -> Image.Image | None:
    """Validate a thumbnail received in an offer (untrusted): only a small JPEG is accepted."""
    if len(data) > THUMB_MAX_BYTES:
        return None
    try:
        image = Image.open(io.BytesIO(data))
        if image.format != "JPEG" or image.width > THUMB_SIDE or image.height > THUMB_SIDE:
            return None
        image.load()
        return image
    except _IMAGE_ERRORS:
        return None


def load_image(data: bytes) -> Image.Image | None:
    """Decode the first frame of an image fully into memory, or None if it can't be decoded."""
    try:
        image = Image.open(io.BytesIO(data))
        image.seek(0)
        image.load()
        return image
    except _IMAGE_ERRORS:
        return None


def png_bytes(image: Image.Image) -> bytes:
    """Encode an image as PNG."""
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()
