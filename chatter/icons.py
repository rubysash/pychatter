"""Lock, biohazard and magnifier icons drawn as transparent RGBA images, and a PhotoImage cache."""
import tkinter as tk
from typing import Literal

from PIL import Image, ImageDraw, ImageTk

SCALE = 4  # draw at 4x, then downsample for smooth edges
UNITS = 16  # the badge's canvas is 16 units square
CLEAR = (0, 0, 0, 0)

Kind = Literal["lock", "biohazard", "magnifier", "blank"]


def blank_image(size: int) -> Image.Image:
    return Image.new("RGBA", (size, size), CLEAR)


def _canvas(size: int) -> tuple[Image.Image, ImageDraw.ImageDraw, float]:
    """A 4x canvas, a drawer on it, and pixels per 16-unit badge unit. The drawer
    is in plain mode, so fills replace pixels and CLEAR cuts see-through holes."""
    big = size * SCALE
    img = Image.new("RGBA", (big, big), CLEAR)
    return img, ImageDraw.Draw(img), big / UNITS


def _finish(img: Image.Image, size: int, color: str) -> Image.Image:
    """Downsample, keeping only the alpha: resampling blends in the colour of the clear
    pixels, so the RGB is put back as the flat `color`."""
    alpha = img.resize((size, size), Image.LANCZOS).getchannel("A")
    out = Image.new("RGBA", (size, size), color)
    out.putalpha(alpha)
    return out


def lock_image(color: str, size: int) -> Image.Image:
    """A padlock, as `EncryptionBadge._draw_lock`, with a see-through keyhole."""
    img, d, k = _canvas(size)
    w = max(1, round(2 * k))
    d.arc((4 * k, 1 * k, 12 * k, 9 * k), start=180, end=360, fill=color, width=w)
    d.line((4.5 * k, 5 * k, 4.5 * k, 8 * k), fill=color, width=w)
    d.line((11.5 * k, 5 * k, 11.5 * k, 8 * k), fill=color, width=w)
    d.rectangle((2 * k, 7 * k, 14 * k - 1, 15 * k - 1), fill=color)
    d.ellipse((7 * k, 9 * k, 9 * k - 1, 11 * k - 1), fill=CLEAR)
    d.line((8 * k, 10 * k, 8 * k, 13 * k), fill=CLEAR, width=max(1, round(k)))
    return _finish(img, size, color)


def biohazard_image(color: str, size: int) -> Image.Image:
    """Three open rings and a centre dot, as `EncryptionBadge._draw_biohazard`."""
    img, d, k = _canvas(size)
    w = max(1, round(2 * k))
    for x, y in ((8, 4.5), (4.5, 10.5), (11.5, 10.5)):
        d.ellipse(((x - 3.5) * k, (y - 3.5) * k, (x + 3.5) * k, (y + 3.5) * k), outline=color, width=w)
    d.ellipse((5.5 * k, 6.5 * k, 10.5 * k, 11.5 * k), fill=CLEAR)
    d.ellipse((6.5 * k, 7.5 * k, 9.5 * k, 10.5 * k), fill=color)
    return _finish(img, size, color)


def magnifier_image(color: str, size: int) -> Image.Image:
    """A magnifying glass: a ring and a diagonal handle to the bottom-right."""
    img, d, k = _canvas(size)
    w = max(1, round(2 * k))
    d.ellipse((2 * k, 2 * k, 11 * k, 11 * k), outline=color, width=w)
    d.line((10 * k, 10 * k, 14 * k, 14 * k), fill=color, width=max(1, round(2.4 * k)))
    return _finish(img, size, color)


class IconCache:
    """One PhotoImage per (kind, color, size, pad). Tk drops an image when its Python
    object is collected, so the cache keeps every reference alive."""

    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self._images: dict[tuple[str, str, int, int], ImageTk.PhotoImage] = {}

    def get(self, kind: Kind, color: str, size: int, pad: int = 0) -> ImageTk.PhotoImage:
        """The `size` px icon, followed by `pad` transparent pixels on its right."""
        key = (kind, color, size, pad)
        photo = self._images.get(key)
        if photo is None:
            if kind == "lock":
                img = lock_image(color, size)
            elif kind == "biohazard":
                img = biohazard_image(color, size)
            elif kind == "magnifier":
                img = magnifier_image(color, size)
            else:
                img = blank_image(size)
            if pad:
                padded = Image.new("RGBA", (size + pad, size), CLEAR)
                padded.paste(img, (0, 0))
                img = padded
            photo = self._images[key] = ImageTk.PhotoImage(img, master=self._master)
        return photo

    def clear(self) -> None:
        self._images.clear()

    def __len__(self) -> int:
        return len(self._images)
