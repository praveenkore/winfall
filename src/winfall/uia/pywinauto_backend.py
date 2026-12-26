"""pywinauto (UIA backend) adapter for the Node interface in tree.py.

Written against the pywinauto 0.6.9 API. NOT exercised by the test suite and
not yet run on a real desktop: treat it as the first thing to verify (see
README, "Not verified yet"). Reading never changes anything; the action
methods call require_live() first.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..types import Element, Rect
from ..win32 import require_live
from .tree import ACTIONABLE, Node, Snapshot, build_snapshot, collect_password_rects, describe_node

UIA_IS_PASSWORD_PROPERTY = 30019
TREE_SCOPE_SUBTREE = 7
MAX_CLIMB = 4  # parents looked at to find the control around a label or icon

_PATTERN_PROPS = {
    "invoke": "UIA_IsInvokePatternAvailablePropertyId",
    "value": "UIA_IsValuePatternAvailablePropertyId",
    "toggle": "UIA_IsTogglePatternAvailablePropertyId",
    "select": "UIA_IsSelectionItemPatternAvailablePropertyId",
    "expand": "UIA_IsExpandCollapsePatternAvailablePropertyId",
}


def _uia():
    from pywinauto.uia_defines import IUIA

    return IUIA()


class PywinautoNode:
    """Wraps a pywinauto UIAElementInfo."""

    def __init__(self, info) -> None:
        self._info = info

    @property
    def role(self) -> str:
        return self._info.control_type or ""

    @property
    def name(self) -> str:
        return self._info.name or ""

    @property
    def enabled(self) -> bool:
        return bool(self._info.enabled)

    @property
    def visible(self) -> bool:
        return bool(self._info.visible)

    @property
    def rect(self) -> Rect:
        r = self._info.rectangle
        return (r.left, r.top, r.right, r.bottom)

    def is_password(self) -> bool:
        try:
            return bool(self._info.element.CurrentIsPassword)
        except Exception:
            # Fail closed: an element we cannot classify is treated as secret.
            return True

    def _available(self, pattern: str) -> bool:
        try:
            prop = getattr(_uia().UIA_dll, _PATTERN_PROPS[pattern])
            return bool(self._info.element.GetCurrentPropertyValue(prop))
        except Exception:
            return False

    def patterns(self) -> tuple[str, ...]:
        return tuple(p for p in _PATTERN_PROPS if self._available(p))

    def value(self) -> str | None:
        if self.is_password() or not self._available("value"):
            return None
        try:
            return self._wrapper().iface_value.CurrentValue
        except Exception:
            return None

    def children(self) -> Iterable["PywinautoNode"]:
        try:
            return [PywinautoNode(c) for c in self._info.children()]
        except Exception:
            return []

    def _wrapper(self):
        from pywinauto.controls.uiawrapper import UIAWrapper

        return UIAWrapper(self._info)

    # Actions: UI Automation patterns only. The pointer never moves.
    def invoke(self) -> None:
        require_live("UI Automation Invoke")
        self._wrapper().iface_invoke.Invoke()

    def set_value(self, text: str) -> None:
        require_live("UI Automation SetValue")
        self._wrapper().iface_value.SetValue(text)

    def toggle(self) -> None:
        require_live("UI Automation Toggle")
        self._wrapper().iface_toggle.Toggle()

    def select(self) -> None:
        require_live("UI Automation Select")
        self._wrapper().iface_selection_item.Select()

    def expand(self) -> None:
        require_live("UI Automation Expand")
        self._wrapper().iface_expand_collapse.Expand()

    def set_focus(self) -> None:
        require_live("UI Automation SetFocus")
        self._info.element.SetFocus()


def foreground_snapshot(limit: int = 150) -> Snapshot:
    """The element table of the foreground window only."""
    from pywinauto.uia_element_info import UIAElementInfo

    from ..capture.displays import foreground_window

    hwnd = foreground_window()
    if not hwnd:
        return Snapshot()
    return build_snapshot([PywinautoNode(UIAElementInfo(hwnd))], limit=limit)


def screen_password_rects(area: Rect | None = None) -> list[Rect]:
    """Every password field that can show inside `area` (a display), found by
    a UI Automation search of each window rather than the capped table walk.
    Windows wholly behind opaque windows are skipped, which keeps a slow app
    in the background from slowing every step. Raises when no search can be
    made at all."""
    from ..capture.displays import visible_windows

    iuia = _uia().iuia
    condition = iuia.CreatePropertyCondition(UIA_IS_PASSWORD_PROPERTY, True)

    def find(hwnd: int) -> list[Rect]:
        found = iuia.ElementFromHandle(hwnd).FindAll(TREE_SCOPE_SUBTREE, condition)
        if not found:
            return []
        rects = []
        for i in range(found.Length):
            r = found.GetElement(i).CurrentBoundingRectangle
            if r.right > r.left and r.bottom > r.top:
                rects.append((r.left, r.top, r.right, r.bottom))
        return rects

    return collect_password_rects(visible_windows(), find, area)


def elements_at(x: int, y: int) -> list[Element]:
    """What is at a screen point right now, in any window: the innermost
    element, then its parents up to the first actionable control."""
    from pywinauto.uia_element_info import UIAElementInfo

    info = UIAElementInfo.from_point(x, y)
    out: list[Element] = []
    for _ in range(MAX_CLIMB + 1):
        if info is None:
            break
        element = describe_node(PywinautoNode(info))
        out.append(element)
        if element.is_password or element.role in ACTIONABLE:
            break
        info = info.parent
    return out


def focused_node() -> Node | None:
    """The element with keyboard focus right now, or None."""
    from pywinauto.uia_element_info import UIAElementInfo

    try:
        return PywinautoNode(UIAElementInfo(_uia().iuia.GetFocusedElement()))
    except Exception:
        return None
