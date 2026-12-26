"""Screen capture with mss: one display, downscaled, password fields painted
over, JPEG encoded. mss and Pillow are imported when first used."""

from __future__ import annotations

import io
from collections.abc import Iterable

from ..types import Display, Frame, Rect
from .mapping import Mapping, fit_size


def encode(image, display: Display, *, max_edge: int, quality: int, mask: Iterable[Rect] = ()) -> Frame:
    """A full-resolution PIL image of `display` -> the Frame the model sees.

    `mask` holds screen rects (password fields) painted black before
    scaling, so their pixels never leave this computer.
    """
    from PIL import Image, ImageDraw

    full = Mapping.identity(display)
    draw = ImageDraw.Draw(image)
    for rect in mask:
        local = full.rect_to_shot(rect)
        if local:
            draw.rectangle(local, fill=(0, 0, 0))
    width, height = fit_size(display.width, display.height, max_edge)
    if (width, height) != image.size:
        image = image.resize((width, height), Image.LANCZOS)
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=quality)
    return Frame(out.getvalue(), width, height, display)


class ScreenCapturer:
    def __init__(self, max_edge: int = 1568, quality: int = 75):
        self.max_edge = max_edge
        self.quality = quality

    def grab(self, display: Display, mask: Iterable[Rect] = ()) -> Frame:
        import mss
        from PIL import Image

        from ..win32 import ensure_dpi_aware

        ensure_dpi_aware()
        region = {"left": display.x, "top": display.y, "width": display.width, "height": display.height}
        with mss.mss() as sct:
            shot = sct.grab(region)
        image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return encode(image, display, max_edge=self.max_edge, quality=self.quality, mask=mask)
