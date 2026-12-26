"""Background mode: act through UI Automation patterns only.

The pointer never moves and no key is injected. The target app may still bring
its own window to the front when a pattern is used (WPF windows do, on
Invoke, SetValue and Toggle), and Windows does not let winfall hand the
foreground back. Only the foreground window is read, so this matters when the
user has switched windows since the observation; the result line then says so.
A coordinate click is resolved to the element under the point
and invoked; what has no pattern (free pointer moves, drags, shortcuts,
typing into a control without a Value pattern) raises NeedsDrive.

Each action re-reads `is_password` on the live element first: the table may
be a moment old.
"""

from __future__ import annotations

from typing import Callable

from ..actions import Action
from ..types import Element
from ..uia.tree import Node
from .base import ActContext, ActionRefused, NeedsDrive


FRONT_NOTE = " (this brought its window to the front, so your keys now go to it)"


class BackgroundBackend:
    name = "background"

    def __init__(self, foreground: Callable[[], int] = lambda: 0) -> None:
        self._foreground = foreground  # the foreground window's handle, 0 if unknown

    def perform(self, action: Action, ctx: ActContext) -> str:
        before = self._foreground()
        result = self._perform(action, ctx)
        after = self._foreground()
        return result + FRONT_NOTE if before and after and after != before else result

    def _perform(self, action: Action, ctx: ActContext) -> str:
        kind = action.kind
        if kind in ("invoke", "toggle", "focus", "set_value"):
            element, node = self._lookup(action.element, ctx)
        elif kind == "click":
            if action.button != "left" or action.modifiers:
                raise NeedsDrive("right, middle and modified clicks need drive mode")
            if action.x is None or action.y is None:
                raise NeedsDrive("a click at the cursor needs drive mode")
            hit = ctx.snapshot.at_point(*ctx.to_screen(action.x, action.y))
            if hit is None:
                raise NeedsDrive("no accessibility element at that point; use an element id or drive mode")
            element, node = self._lookup(hit.id, ctx)
        else:
            raise NeedsDrive(f"{kind} needs drive mode")

        if node.is_password():
            raise ActionRefused("the target is a password field")
        if not element.enabled:
            raise ActionRefused(f"#{element.id} is disabled")

        if kind == "focus":
            node.set_focus()
            return f"focused #{element.id}"
        if kind == "set_value":
            if "value" not in element.patterns:
                raise NeedsDrive(f"#{element.id} has no Value pattern; typing into it needs drive mode")
            node.set_value(action.text or "")
            return f"set #{element.id}"
        if kind == "toggle":
            if "toggle" not in element.patterns:
                raise ActionRefused(f"#{element.id} cannot be toggled")
            node.toggle()
            return f"toggled #{element.id}"
        # invoke, or a left click resolved to an element: the first pattern that fits.
        for pattern, call in (("invoke", node.invoke), ("toggle", node.toggle),
                              ("select", node.select), ("expand", node.expand)):  # fmt: skip
            if pattern in element.patterns:
                call()
                return f"{pattern} #{element.id} {element.role} \"{element.name}\""
        if element.role in ("Edit", "Document", "ComboBox"):
            node.set_focus()
            return f"focused #{element.id}"
        raise NeedsDrive(f"#{element.id} has no pattern to press it with; it needs drive mode")

    @staticmethod
    def _lookup(element_id: int | None, ctx: ActContext) -> tuple[Element, Node]:
        element = ctx.snapshot.by_id(element_id)
        node = ctx.snapshot.nodes.get(element_id) if element_id is not None else None
        if element is None or node is None:
            raise ActionRefused(f"no element #{element_id} in the current table")
        return element, node

    def release_all(self) -> None:
        pass  # nothing is ever held
