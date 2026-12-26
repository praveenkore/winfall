"""The safety gate: every action is allowed, needs the user's confirmation, or
is refused, before any backend sees it.

Rules, in order (a much smaller cousin of Freefall's safety/gate.py, MIT):

1. Refuse anything aimed at a password field: by element id, by a click that
   lands in one, or keys/text while one has focus. Refuse to type when the
   focused field cannot be read: it could be a password field.
2. Refuse typed text that is a destructive shell command.
3. Confirm key combos that delete, send or close; confirm text with a line
   break (it presses Return mid-text, which can send).
4. Confirm when the target's own name says send, delete, pay and the like,
   however it is pressed: click, press at the cursor, drop, focus (a click in
   drive mode). Confirm a click when nothing can say what is under it.
5. Confirm Return in a text field that is not plainly a search or address
   box, Return and Space on a risky button, and both when focus is unknown.

Everything else is allowed. The gate never acts: it reads the element table
and asks the caller's read-only `probe` what is at a point.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from ..actions import ELEMENT_KINDS, Action
from ..capture.mapping import Mapping
from ..types import Element
from ..uia.tree import Snapshot

RISKY_NAME = re.compile(
    r"(?i)\b(send|reply all|forward|post|publish|tweet|submit|delete|remove|erase|discard|trash|recycle bin|empty|format|"
    r"uninstall|reset|wipe|pay|buy|purchase|order|checkout|check out|donate|transfer|subscribe|"
    r"place order|confirm|sign|authorize|authorise|approve|"
    r"envoyer|supprimer|payer|acheter|senden|löschen|bezahlen|kaufen|enviar|eliminar|borrar|pagar|comprar)\b"
)

DESTRUCTIVE_TEXT = re.compile(
    r"(?ix)(?:^|[\s;&|({\"'`])(?:"
    # Flags count wherever they stand in the same command, not only first.
    r"rm\b[^\n;|&]*\s-(?:-recursive\b|-force\b|[a-z]*[rf][a-z]*\b) |"
    r"(?:rmdir|rd|del|erase)(?:\s*|\b[^\n;|&]*\s)/[sq]\b |"
    r"(?:remove-item|ri|rmdir|rd|del|erase)\b[^\n;|&]*\s-r[a-z]*\b |"
    r"(?:powershell|pwsh)(?:\.exe)?\b[^\n;|&]*\s-e(?:c|nc[a-z]*)?\b |"
    r"format\s+[a-z]: | diskpart | clear-disk | format-volume | reg(?:\.exe)?\s+delete | vssadmin\s+delete |"
    r"cipher\s+/w | shutdown\s+/[srpf] | bcdedit | sc(?:\.exe)?\s+delete | net\s+user\s+\S+\s+/delete |"
    r"invoke-expression | iex\s*(?:[($\"']|$) | set-mppreference"
    r")"
)

# Key sets; a combo matches when it contains one.
DELETE_COMBOS = [{"shift", "delete"}]
SEND_COMBOS = [{"ctrl", "return"}, {"alt", "s"}]
CLOSE_COMBOS = [{"alt", "f4"}]

# Containers: their name is a window or page title, not what a press does.
CONTAINER_ROLES = frozenset(
    {"Window", "Pane", "Document", "Group", "List", "Tree", "Table", "DataGrid", "TitleBar", "ToolBar"}
)
MAX_LABEL = 40  # longer static text is a paragraph, not a button's label
MODIFIERS = frozenset({"ctrl", "shift", "alt", "win"})

TEXT_ROLES = frozenset({"Edit", "Document", "ComboBox"})
SAFE_RETURN_NAME = re.compile(r"(?i)\b(search|find|filter|address|url|location|file ?name|go to|run|open)\b")


@dataclass(frozen=True)
class Verdict:
    decision: str  # allow | confirm | deny
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


ALLOW = Verdict("allow")


def _describe(el: Element) -> str:
    return f'{el.role} "{el.name}"'


def _risky(el: Element) -> bool:
    if el.role in CONTAINER_ROLES or (el.role == "Text" and len(el.name) > MAX_LABEL):
        return False
    return RISKY_NAME.search(el.name) is not None


def _enters_text(action: Action) -> bool:
    """Typing, single printable keys, and paste."""
    if action.kind == "type":
        return True
    if action.kind not in ("key", "hold_key"):
        return False
    keys = set(action.keys)
    base = keys - MODIFIERS
    if keys == {"ctrl", "v"} or keys == {"shift", "insert"}:
        return True
    return keys - base <= {"shift"} and any(len(k) == 1 or k == "space" for k in base)


class SafetyGate:
    def check(
        self,
        action: Action,
        snapshot: Snapshot | None = None,
        mapping: Mapping | None = None,
        focused: Element | None = None,
        focus_known: bool = False,
        cursor: tuple[int, int] | None = None,
        probe: Callable[[int, int], list[Element]] = lambda x, y: [],
    ) -> Verdict:
        """`focused` is the element with keyboard focus when it is known
        (`focus_known`); it is read fresh by the caller before each action.
        `cursor` is the pointer in screen pixels, for clicks without a
        coordinate. `probe` lists what is at a screen point now, in any window."""
        snapshot = snapshot or Snapshot()
        target = snapshot.by_id(action.element) if action.element is not None else None
        points = self._points(action, mapping, cursor)
        under = [self._under(p, snapshot, probe) for p in points]

        # 1. Password fields.
        if action.kind in ELEMENT_KINDS and action.element is not None and target is None:
            return Verdict("deny", f"no element #{action.element} in the current table")
        if target is not None and target.is_password:
            return Verdict("deny", "the target is a password field; the user fills those in themselves")
        for point, found in zip(points, under):
            if point and (snapshot.in_password(*point) or any(e.is_password for e in found)):
                return Verdict("deny", "the target is a password field; the user fills those in themselves")
        if action.kind in ("type", "key", "hold_key") and focused is not None and focused.is_password:
            return Verdict("deny", "a password field has keyboard focus; the user fills those in themselves")
        if _enters_text(action) and not (focus_known and focused is not None):
            return Verdict("deny", "the focused field cannot be read, so it is treated as a password field; focus a field first")

        # 2. Destructive shell text.
        if action.kind in ("type", "set_value") and DESTRUCTIVE_TEXT.search(action.text or ""):
            return Verdict("deny", "the text is a destructive shell command")

        # 3. Risky key combos and line breaks.
        if action.kind in ("key", "hold_key"):
            keys = set(action.keys)
            for combos, what in ((DELETE_COMBOS, "deletes permanently"), (SEND_COMBOS, "may send"),
                                 (CLOSE_COMBOS, "closes the window")):  # fmt: skip
                if any(c <= keys for c in combos):
                    return Verdict("confirm", f"{'+'.join(action.keys)} {what}")
        if action.kind in ("type", "set_value") and re.search(r"[\r\n]", action.text or ""):
            return Verdict("confirm", "the text has a line break, which presses Return and may send")

        # 4. A target whose own name is a risky word.
        if target is not None:
            # focus and set_value click the element in drive mode; in a text
            # field that only places the caret.
            caret = action.kind in ("focus", "set_value") and target.role in TEXT_ROLES
            if not caret and RISKY_NAME.search(target.name):
                return Verdict("confirm", f"the target is {_describe(target)}")
        if points:
            # A drag acts on what it is dropped on, not on what it picks up.
            for el in reversed(under[-1]):  # the control first, then its label
                if _risky(el):
                    return Verdict("confirm", f"the target is {_describe(el)}")
            if not under[-1]:
                return Verdict("confirm", "nothing says what is at that point")

        # 5. Return, Space on a button, and Delete outside a text field.
        pressed = set(action.keys) if action.kind in ("key", "hold_key") else set()
        if pressed - {"shift"} == {"space"} and focused is not None and _risky(focused):
            return Verdict("confirm", f"Space on {_describe(focused)}")
        if "return" in pressed:
            if not focus_known or focused is None:
                return Verdict("confirm", "Return with unknown keyboard focus may send or submit")
            if RISKY_NAME.search(focused.name):
                return Verdict("confirm", f"Return on {_describe(focused)}")
            if focused.role in TEXT_ROLES and not SAFE_RETURN_NAME.search(focused.name):
                return Verdict("confirm", f"Return in {_describe(focused)} may send or submit")
        if pressed == {"delete"}:
            if not (focus_known and focused is not None and focused.role in TEXT_ROLES):
                return Verdict("confirm", "Delete outside a text field may delete an item")
        return ALLOW

    @staticmethod
    def _points(
        action: Action, mapping: Mapping | None, cursor: tuple[int, int] | None
    ) -> list[tuple[int, int] | None]:
        """Screen points the action presses or releases a button at, the one
        that takes effect last. None = at the cursor, which cannot be read."""
        if action.element is not None or action.kind not in ("click", "drag", "mouse_down", "mouse_up"):
            return []

        def at(x: float | None, y: float | None) -> tuple[int, int] | None:
            if x is None or y is None:
                return cursor
            return mapping.to_screen(x, y) if mapping else (int(x), int(y))

        first = at(action.x, action.y)
        return [first, at(action.x2, action.y2)] if action.kind == "drag" else [first]

    @staticmethod
    def _under(
        point: tuple[int, int] | None, snapshot: Snapshot, probe: Callable[[int, int], list[Element]]
    ) -> list[Element]:
        if point is None:
            return []
        listed = snapshot.at_point(*point)
        return ([listed] if listed else []) + list(probe(*point))
