"""The UI Automation tree as a numbered element table.

Pure logic over the small `Node` interface, so it is tested with fake nodes.
The pywinauto adapter is in pywinauto_backend.py.

Password fields: listed (so the model can tell the user to fill one in
themselves) but flagged, their value is never read, and nothing below them
is walked. The safety gate and both backends refuse to act on one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from ..capture.occlusion import WindowInfo, clip, exposed
from ..types import Element, Rect

MAX_DEPTH = 40
MAX_TEXT = 200
PROMPT_VALUE_CHARS = 60

# Control types worth a row: things a user can act on.
ACTIONABLE = frozenset(
    {
        "Button", "SplitButton", "CheckBox", "RadioButton", "ComboBox", "Edit", "Document",
        "Hyperlink", "ListItem", "MenuItem", "TabItem", "TreeItem", "Slider", "Spinner", "DataItem",
    }
)  # fmt: skip


class Node(Protocol):
    """One UI Automation element. Reading is side-effect free; the action
    methods are only called by BackgroundBackend."""

    role: str
    name: str
    enabled: bool
    visible: bool
    rect: Rect

    def is_password(self) -> bool: ...
    def value(self) -> str | None: ...
    def patterns(self) -> tuple[str, ...]: ...
    def children(self) -> Iterable["Node"]: ...
    def invoke(self) -> None: ...
    def set_value(self, text: str) -> None: ...
    def toggle(self) -> None: ...
    def select(self) -> None: ...
    def expand(self) -> None: ...
    def set_focus(self) -> None: ...


def _clip(text: str | None) -> str:
    return " ".join((text or "").split())[:MAX_TEXT]


@dataclass
class Snapshot:
    """One reading of the tree: the table, and the live node behind each id."""

    elements: list[Element] = field(default_factory=list)
    nodes: dict[int, Node] = field(default_factory=dict)
    truncated: bool = False
    # Password fields found by a separate search of every visible window. The
    # table is capped and covers one window only, so it cannot be relied on.
    secret_rects: list[Rect] = field(default_factory=list)

    def by_id(self, element_id: int | None) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def at_point(self, x: float, y: float) -> Element | None:
        """The smallest element containing the screen point."""
        hits = [e for e in self.elements if e.contains(x, y)]
        return min(hits, key=lambda e: e.area) if hits else None

    def password_rects(self) -> list[Rect]:
        return [e.rect for e in self.elements if e.is_password] + list(self.secret_rects)

    def in_password(self, x: float, y: float) -> bool:
        return any(left <= x < right and top <= y < bottom for left, top, right, bottom in self.password_rects())

    def to_prompt(self) -> str:
        if not self.elements:
            return "(no accessibility elements)"
        lines = []
        for e in self.elements:
            if e.is_password:
                lines.append(f'#{e.id} {e.role} "{e.name}" [password field: never read, never typed into]')
                continue
            parts = [f'#{e.id} {e.role} "{e.name}"']
            if e.value:
                parts.append(f'value="{e.value[:PROMPT_VALUE_CHARS]}"')
            if not e.enabled:
                parts.append("disabled")
            if e.patterns:
                parts.append("[" + ",".join(e.patterns) + "]")
            lines.append(" ".join(parts))
        if self.truncated:
            lines.append("(more elements not listed)")
        return "\n".join(lines)


def describe_node(node: Node, element_id: int = 0) -> Element:
    """One node as an Element, whatever its role or size. The value is not read."""
    secret = node.is_password()
    return Element(
        id=element_id,
        role=node.role,
        name=_clip(node.name),
        value=None,
        enabled=node.enabled,
        rect=node.rect,
        is_password=secret,
    )


def collect_password_rects(
    windows: Iterable[WindowInfo], find: Callable[[int], list[Rect]], area: Rect | None = None
) -> list[Rect]:
    """Password-field rects in every window that shows inside `area`, cut to
    the parts that show. Windows hidden behind opaque ones are not searched.
    A window that cannot be searched is returned whole (its showing parts),
    so it is masked rather than shown."""
    rects: list[Rect] = []
    for window, pieces in exposed(windows, area):
        try:
            rects += clip(find(window.hwnd), pieces)
        except Exception:
            rects += pieces
    return rects


def build_snapshot(roots: Iterable[Node], limit: int = 150) -> Snapshot:
    """Walk the trees depth-first into a numbered table of at most `limit` rows."""
    snap = Snapshot()

    def visit(node: Node, depth: int) -> None:
        if len(snap.elements) >= limit:
            snap.truncated = True
            return
        if not node.visible:
            return
        secret = node.is_password()
        left, top, right, bottom = node.rect
        if (secret or node.role in ACTIONABLE) and right > left and bottom > top:
            element_id = len(snap.elements) + 1
            snap.elements.append(
                Element(
                    id=element_id,
                    role=node.role,
                    name=_clip(node.name),
                    value=None if secret else (_clip(node.value()) or None),
                    enabled=node.enabled,
                    rect=(left, top, right, bottom),
                    patterns=() if secret else tuple(node.patterns()),
                    is_password=secret,
                )
            )
            snap.nodes[element_id] = node
        if secret or depth >= MAX_DEPTH:
            return
        for child in node.children():
            visit(child, depth + 1)

    for root in roots:
        visit(root, 0)
    return snap
