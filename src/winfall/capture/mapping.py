"""Screenshot pixels <-> virtual-screen pixels. Pure math.

The model sees a downscaled screenshot of one display. Input and UI
Automation use physical virtual-screen pixels: origin at the primary
monitor's top-left, Y down, other monitors offset (possibly negative). The
process is per-monitor DPI aware, so no scaling factor enters here.

Adapted from Freefall (MIT), src/freefall/act/mapping.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..types import Display, Frame, Rect


@dataclass(frozen=True)
class Mapping:
    shot_w: int
    shot_h: int
    origin_x: int
    origin_y: int
    width: int
    height: int

    @classmethod
    def for_frame(cls, frame: Frame) -> "Mapping":
        d = frame.display
        return cls(frame.width, frame.height, d.x, d.y, d.width, d.height)

    @classmethod
    def identity(cls, display: Display) -> "Mapping":
        return cls(display.width, display.height, display.x, display.y, display.width, display.height)

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Screenshot pixel -> the centre of the matching screen pixels."""
        x = min(max(x, 0), self.shot_w - 1)
        y = min(max(y, 0), self.shot_h - 1)
        sx = self.origin_x + (x + 0.5) * self.width / self.shot_w
        sy = self.origin_y + (y + 0.5) * self.height / self.shot_h
        return int(sx), int(sy)

    def to_shot(self, sx: float, sy: float) -> tuple[int, int] | None:
        """Screen pixel -> screenshot pixel, or None when off this display."""
        lx, ly = sx - self.origin_x, sy - self.origin_y
        if not (0 <= lx < self.width and 0 <= ly < self.height):
            return None
        return int(lx * self.shot_w / self.width), int(ly * self.shot_h / self.height)

    def rect_to_shot(self, rect: Rect) -> Rect | None:
        """A screen rect clipped to this display, in screenshot pixels."""
        left = max(rect[0], self.origin_x)
        top = max(rect[1], self.origin_y)
        right = min(rect[2], self.origin_x + self.width)
        bottom = min(rect[3], self.origin_y + self.height)
        if right <= left or bottom <= top:
            return None
        fx, fy = self.shot_w / self.width, self.shot_h / self.height
        return (
            math.floor((left - self.origin_x) * fx),
            math.floor((top - self.origin_y) * fy),
            math.ceil((right - self.origin_x) * fx),
            math.ceil((bottom - self.origin_y) * fy),
        )


def fit_size(width: int, height: int, max_edge: int, max_pixels: int = 3_750_000) -> tuple[int, int]:
    """The screenshot size for a display: never upscaled, long edge at most
    max_edge, area at most max_pixels, aspect ratio kept."""
    scale = min(1.0, max_edge / max(width, height), math.sqrt(max_pixels / (width * height)))
    return max(1, int(width * scale)), max(1, int(height * scale))
