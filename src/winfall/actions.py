"""The action model every part shares, and the line grammar text models write.

The grammar is a subset of Freefall's (MIT, src/freefall/commands.py and
brain/prompt.py) plus element commands for the UI Automation table:

    click X Y [left|right|middle]     double X Y        move X Y
    drag X1 Y1 X2 Y2                  scroll X Y DX DY  (DY > 0 scrolls down, in wheel clicks)
    type "text"                       press KEY[+KEY]   wait MS
    invoke #N                         set #N "text"     focus #N      toggle #N
    say "text"                        done "summary"

Coordinates are pixels in the screenshot the model was given.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .keys import parse_combo

POINTER_KINDS = frozenset({"click", "move", "drag", "scroll", "mouse_down", "mouse_up"})
ELEMENT_KINDS = frozenset({"invoke", "set_value", "focus", "toggle"})
KEYBOARD_KINDS = frozenset({"type", "key", "hold_key"})
PASSIVE_KINDS = frozenset({"wait", "say", "done", "screenshot", "zoom", "cursor_position"})
KINDS = POINTER_KINDS | ELEMENT_KINDS | KEYBOARD_KINDS | PASSIVE_KINDS

MAX_WAIT_MS = 10_000


@dataclass(frozen=True)
class Action:
    kind: str
    x: float | None = None
    y: float | None = None
    x2: float | None = None
    y2: float | None = None
    button: str = "left"
    count: int = 1  # clicks, or key repeats
    text: str | None = None
    keys: tuple[str, ...] = ()
    modifiers: tuple[str, ...] = ()  # held during a click or scroll
    element: int | None = None
    dx: int = 0  # scroll, wheel clicks; positive = right / down
    dy: int = 0
    ms: int = 0
    call_id: str | None = None  # the model's tool call this answers, if any

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown action kind {self.kind!r}")

    def describe(self) -> str:
        k = self.kind
        if k == "click":
            where = f"#{self.element}" if self.element is not None else _pt(self.x, self.y)
            mods = "+".join(self.modifiers) + "+" if self.modifiers else ""
            times = f" x{self.count}" if self.count != 1 else ""
            return f"{mods}{self.button} click {where}{times}"
        if k == "move":
            return f"move {_pt(self.x, self.y)}"
        if k == "drag":
            return f"drag {_pt(self.x, self.y)} -> {_pt(self.x2, self.y2)}"
        if k == "scroll":
            return f"scroll {_pt(self.x, self.y)} by ({self.dx}, {self.dy})"
        if k == "type":
            return f"type {len(self.text or '')} characters"
        if k in ("key", "hold_key"):
            combo = "+".join(self.keys)
            return f"press {combo}" + (f" x{self.count}" if self.count != 1 else "")
        if k == "set_value":
            return f"set #{self.element} to {len(self.text or '')} characters"
        if k in ELEMENT_KINDS:
            return f"{k} #{self.element}"
        if k == "wait":
            return f"wait {self.ms} ms"
        if k in ("say", "done"):
            return f"{k}: {self.text or ''}"
        return k


def _pt(x: float | None, y: float | None) -> str:
    return "(cursor)" if x is None or y is None else f"({x:g}, {y:g})"


class ParseError(ValueError):
    pass


_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"\s*$')
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}


def _unquote(body: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)), body)


def _split_text(rest: str, line: str) -> tuple[str, str]:
    """'#3 "hello"' -> ('#3', 'hello'). The quoted text must end the line."""
    m = _QUOTED.search(rest)
    if not m:
        raise ParseError(f"expected quoted text: {line!r}")
    return rest[: m.start()].strip(), _unquote(m.group(1))


def _nums(args: list[str], n: int, line: str) -> list[float]:
    if len(args) < n:
        raise ParseError(f"expected {n} numbers: {line!r}")
    try:
        return [float(a) for a in args[:n]]
    except ValueError:
        raise ParseError(f"not a number in {line!r}") from None


def _element_id(token: str, line: str) -> int:
    if not re.fullmatch(r"#\d+", token):
        raise ParseError(f"expected an element id like #12: {line!r}")
    return int(token[1:])


def parse_line(line: str) -> Action:
    line = line.strip()
    word, _, rest = line.partition(" ")
    word, rest = word.lower(), rest.strip()
    args = rest.split()
    if word in ("click", "double"):
        x, y = _nums(args, 2, line)
        button = args[2].lower() if len(args) > 2 else "left"
        if button not in ("left", "right", "middle"):
            raise ParseError(f"unknown button in {line!r}")
        return Action("click", x=x, y=y, button=button, count=2 if word == "double" else 1)
    if word == "move":
        x, y = _nums(args, 2, line)
        return Action("move", x=x, y=y)
    if word == "drag":
        x, y, x2, y2 = _nums(args, 4, line)
        return Action("drag", x=x, y=y, x2=x2, y2=y2)
    if word == "scroll":
        x, y, dx, dy = _nums(args, 4, line)
        return Action("scroll", x=x, y=y, dx=int(dx), dy=int(dy))
    if word == "type":
        head, text = _split_text(rest, line)
        if head:
            raise ParseError(f"unexpected {head!r} before the text: {line!r}")
        return Action("type", text=text)
    if word == "press":
        try:
            return Action("key", keys=parse_combo(rest))
        except ValueError as e:
            raise ParseError(str(e)) from None
    if word == "wait":
        (ms,) = _nums(args, 1, line)
        return Action("wait", ms=int(min(max(ms, 0), MAX_WAIT_MS)))
    if word in ("invoke", "focus", "toggle"):
        return Action(word, element=_element_id(rest, line))
    if word == "set":
        head, text = _split_text(rest, line)
        return Action("set_value", element=_element_id(head, line), text=text)
    if word in ("say", "done"):
        head, text = _split_text(rest, line) if rest else ("", "")
        if head:
            raise ParseError(f"unexpected {head!r} before the text: {line!r}")
        return Action(word, text=text)
    raise ParseError(f"unknown command: {line!r}")


COMMANDS = frozenset(
    {"click", "double", "move", "drag", "scroll", "type", "press", "wait", "invoke", "focus", "toggle", "set", "say", "done"}
)


def parse_lines(text: str) -> tuple[list[Action], list[str]]:
    """The commands up to the first broken one, and what was wrong.

    Later lines assume the earlier ones worked, so nothing after a malformed
    command (or after prose in the middle) is returned. Prose before the
    first command, blank lines and code fences are skipped."""
    actions: list[Action] = []
    errors: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("```"):
            continue
        try:
            actions.append(parse_line(line))
        except ParseError as e:
            errors.append(str(e))
            if actions or line.split()[0].lower() in COMMANDS:
                break
    return actions, errors
