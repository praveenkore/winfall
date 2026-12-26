"""Shared value types. No dependencies, so every module can import it."""

from __future__ import annotations

import base64
from dataclasses import dataclass

Rect = tuple[int, int, int, int]  # left, top, right, bottom in virtual-screen pixels


@dataclass(frozen=True)
class Display:
    """One monitor in physical virtual-screen pixels. The primary monitor's
    top-left is (0, 0); monitors left of or above it have negative origins."""

    id: int
    x: int
    y: int
    width: int
    height: int
    scale_pct: int = 100  # Windows display scaling, for information only
    primary: bool = True


@dataclass(frozen=True)
class Frame:
    """One captured, downscaled, encoded screenshot of one display."""

    data: bytes
    width: int  # pixel space the model sees
    height: int
    display: Display
    mime: str = "image/jpeg"

    def b64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.b64()}"


@dataclass(frozen=True)
class Element:
    """One row of the UI Automation element table sent to the model."""

    id: int
    role: str  # UIA control type: Button, Edit, CheckBox, ...
    name: str
    value: str | None  # never read for a password field
    enabled: bool
    rect: Rect
    patterns: tuple[str, ...] = ()  # invoke, value, toggle, select, expand
    is_password: bool = False

    @property
    def center(self) -> tuple[float, float]:
        left, top, right, bottom = self.rect
        return (left + right) / 2, (top + bottom) / 2

    def contains(self, x: float, y: float) -> bool:
        left, top, right, bottom = self.rect
        return left <= x < right and top <= y < bottom

    @property
    def area(self) -> int:
        left, top, right, bottom = self.rect
        return max(0, right - left) * max(0, bottom - top)


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    message: str = "OK"
