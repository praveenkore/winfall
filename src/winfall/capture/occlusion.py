"""Which parts of which windows can show on screen. Pure rectangle math.

Windows come top first (z-order). A window counts as covering what is behind
it only when the caller marks it opaque; anything else (see-through overlays,
tool windows) covers nothing, so what is behind it is still searched and
masked. Getting this wrong in the other direction would leave a password
field unmasked, so `opaque` must be decided conservatively.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import NamedTuple

from ..types import Rect


class WindowInfo(NamedTuple):
    hwnd: int
    rect: Rect  # the visible frame, not the invisible resize borders
    opaque: bool


def intersect(a: Rect, b: Rect) -> Rect | None:
    left, top, right, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (left, top, right, bottom) if right > left and bottom > top else None


def subtract(pieces: Iterable[Rect], cut: Rect) -> list[Rect]:
    """The parts of `pieces` outside `cut`, as non-overlapping rectangles."""
    out: list[Rect] = []
    for a in pieces:
        i = intersect(a, cut)
        if i is None:
            out.append(a)
            continue
        for piece in (
            (a[0], a[1], a[2], i[1]),  # above
            (a[0], i[3], a[2], a[3]),  # below
            (a[0], i[1], i[0], i[3]),  # left
            (i[2], i[1], a[2], i[3]),  # right
        ):
            if piece[2] > piece[0] and piece[3] > piece[1]:
                out.append(piece)
    return out


def exposed(windows: Iterable[WindowInfo], area: Rect | None = None) -> Iterator[tuple[WindowInfo, list[Rect]]]:
    """Each window with any part showing inside `area`, and the parts that show."""
    covers: list[Rect] = []
    for w in windows:
        start = intersect(w.rect, area) if area else w.rect
        pieces = [start] if start else []
        for cut in covers:
            if not pieces:
                break
            pieces = subtract(pieces, cut)
        if pieces:
            yield w, pieces
        if w.opaque:
            covers.append(w.rect)


def clip(rects: Iterable[Rect], pieces: list[Rect]) -> list[Rect]:
    """The parts of `rects` that fall inside `pieces`."""
    return [i for r in rects for p in pieces if (i := intersect(r, p))]
