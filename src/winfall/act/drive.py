"""Drive mode: the real pointer and keyboard through SendInput (ctypes).

Every event carries OUR_TAG in dwExtraInfo so the keyboard hook can tell the
agent's input from the user's. Coordinates are physical virtual-screen
pixels (the process is per-monitor DPI aware), normalised to SendInput's
0..65535 space over the whole virtual desktop, so every monitor is reachable.

`plan()` turns an action into plain event tuples (pure, tested); only
`_send_real` calls the OS, and DriveBackend cannot be built with it unless
require_live() passes.

Adapted from Freefall (MIT), src/freefall/act/windows.py.
"""

from __future__ import annotations

import ctypes
import time
from collections.abc import Callable, Iterator
from ctypes import wintypes

from ..actions import Action
from ..keys import EXTENDED_VKS, VK
from ..win32 import OUR_TAG, ensure_dpi_aware, require_live
from .base import ActContext, ActionRefused

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
BUTTON_DOWN = {"left": 0x0002, "right": 0x0008, "middle": 0x0020}
BUTTON_UP = {"left": 0x0004, "right": 0x0010, "middle": 0x0040}
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
WHEEL_DELTA = 120

# One character per SendInput call with this pause: the value Freefall's
# Windows client measured as exact in Windows 11 Notepad; bursts drop and
# repeat characters.
TYPE_GAP_S = 0.015
SLEEP_SLICE_S = 0.05
MAX_TYPE_CHARS = 1_000  # about 15 s of typing; longer text must be split

# Event tuples: ("move", x, y) | ("button", flag) | ("wheel", flag, delta)
#             | ("vk", vk, up) | ("char", utf16_unit, up) | ("sleep", seconds)
Event = tuple


def normalize_absolute(x: float, y: float, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    """Virtual-screen pixel -> SendInput ABSOLUTE|VIRTUALDESK 0..65535."""

    def axis(value: float, origin: int, span: int) -> int:
        if span <= 1:
            return 0
        return max(0, min(65535, round((value - origin) * 65535 / (span - 1))))

    return axis(x, left, width), axis(y, top, height)


def _press(keys: tuple[str, ...]) -> list[Event]:
    downs = [("vk", VK[k], False) for k in keys]
    ups = [("vk", VK[k], True) for k in reversed(keys)]
    return downs + ups


def _chars(text: str) -> list[Event]:
    events: list[Event] = []
    for n, ch in enumerate(text.replace("\r\n", "\n")):
        if n:
            events.append(("sleep", TYPE_GAP_S))
        # Most controls ignore a KEYEVENTF_UNICODE newline or tab: send the key.
        named = "return" if ch in "\r\n" else "tab" if ch == "\t" else None
        if named:
            events += _press((named,))
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):  # a surrogate pair stays together
            unit = units[i] | (units[i + 1] << 8)
            events += [("char", unit, False), ("char", unit, True)]
    return events


def plan(action: Action, ctx: ActContext) -> list[Event]:
    """The events for one action. Element actions become a click on the
    element's centre. Raises ActionRefused for what drive cannot express."""
    kind = action.kind
    held = [("vk", VK[m], False) for m in action.modifiers]
    released = [("vk", VK[m], True) for m in reversed(action.modifiers)]

    def point() -> list[Event]:
        if action.element is not None:
            el = ctx.snapshot.by_id(action.element)
            if el is None:
                raise ActionRefused(f"no element #{action.element} in the current table")
            if el.is_password:
                raise ActionRefused("the target is a password field")
            return [("move", *map(int, el.center))]
        if action.x is None or action.y is None:
            return []  # act at the cursor
        return [("move", *ctx.to_screen(action.x, action.y))]

    def clicks(button: str, count: int) -> list[Event]:
        out: list[Event] = []
        for n in range(count):
            if n:
                out.append(("sleep", 0.05))
            out += [("button", BUTTON_DOWN[button]), ("button", BUTTON_UP[button])]
        return out

    if kind == "click":
        return held + point() + clicks(action.button, action.count) + released
    if kind in ("invoke", "toggle", "focus"):
        return point() + clicks("left", 1)
    if kind == "set_value":
        text = action.text or ""
        if len(text) > MAX_TYPE_CHARS:
            raise ActionRefused(f"text over {MAX_TYPE_CHARS} characters; split it")
        return point() + clicks("left", 1) + [("sleep", 0.05)] + _press(("ctrl", "a")) + _chars(text)
    if kind == "move":
        return point()
    if kind == "mouse_down":
        return point() + [("button", BUTTON_DOWN[action.button])]
    if kind == "mouse_up":
        return point() + [("button", BUTTON_UP[action.button])]
    if kind == "drag":
        if None in (action.x, action.y, action.x2, action.y2):
            raise ActionRefused("drag needs both points")
        start = ctx.to_screen(action.x, action.y)  # type: ignore[arg-type]
        end = ctx.to_screen(action.x2, action.y2)  # type: ignore[arg-type]
        mid = ((start[0] + end[0]) // 2, (start[1] + end[1]) // 2)
        return held + [("move", *start), ("button", BUTTON_DOWN["left"]), ("sleep", 0.05), ("move", *mid),
                       ("sleep", 0.05), ("move", *end), ("sleep", 0.05), ("button", BUTTON_UP["left"])] + released  # fmt: skip
    if kind == "scroll":
        out = held + point()
        if action.dy:
            out.append(("wheel", MOUSEEVENTF_WHEEL, -action.dy * WHEEL_DELTA))  # wheel: negative = down
        if action.dx:
            out.append(("wheel", MOUSEEVENTF_HWHEEL, action.dx * WHEEL_DELTA))
        return out + released
    if kind == "type":
        text = action.text or ""
        if len(text) > MAX_TYPE_CHARS:
            raise ActionRefused(f"text over {MAX_TYPE_CHARS} characters; split it")
        return _chars(text)
    if kind == "key":
        out = []
        for n in range(max(1, action.count)):
            if n:
                out.append(("sleep", 0.03))
            out += _press(action.keys)
        return out
    if kind == "hold_key":
        downs = [("vk", VK[k], False) for k in action.keys]
        ups = [("vk", VK[k], True) for k in reversed(action.keys)]
        return downs + [("sleep", min(action.ms, 10_000) / 1000)] + ups
    raise ActionRefused(f"drive mode has no way to {kind}")


# ---- the only part that touches Windows ------------------------------------

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]  # fmt: skip


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]  # fmt: skip


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send_real(events: list[Event]) -> None:
    """Post events with SendInput, one call per event so pacing holds."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    metrics = user32.GetSystemMetrics
    for ev in events:
        inp = INPUT()
        if ev[0] == "sleep":
            time.sleep(ev[1])
            continue
        if ev[0] == "move":
            desk = (metrics(76), metrics(77), metrics(78), metrics(79))  # SM_*VIRTUALSCREEN
            nx, ny = normalize_absolute(ev[1], ev[2], *desk)
            inp.type = 0
            inp.mi = MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, OUR_TAG)
        elif ev[0] == "button":
            inp.type = 0
            inp.mi = MOUSEINPUT(0, 0, 0, ev[1], 0, OUR_TAG)
        elif ev[0] == "wheel":
            inp.type = 0
            inp.mi = MOUSEINPUT(0, 0, ev[2] & 0xFFFFFFFF, ev[1], 0, OUR_TAG)
        elif ev[0] == "vk":
            flags = (KEYEVENTF_KEYUP if ev[2] else 0) | (KEYEVENTF_EXTENDEDKEY if ev[1] in EXTENDED_VKS else 0)
            scan = int(user32.MapVirtualKeyW(ev[1], 0)) & 0xFF
            inp.type = 1
            inp.ki = KEYBDINPUT(ev[1], scan, flags, 0, OUR_TAG)
        elif ev[0] == "char":
            inp.type = 1
            inp.ki = KEYBDINPUT(0, ev[1], KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if ev[2] else 0), 0, OUR_TAG)
        else:
            raise ValueError(f"unknown event {ev!r}")
        if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise OSError(ctypes.get_last_error() or 1, "SendInput was blocked; the target window may be elevated")


def _sliced(events: list[Event]) -> Iterator[Event]:
    """Long sleeps as short ones, so the kill switch is seen while a key is held."""
    for ev in events:
        if ev[0] != "sleep" or ev[1] <= SLEEP_SLICE_S:
            yield ev
            continue
        left = ev[1]
        while left > 1e-9:
            yield ("sleep", min(left, SLEEP_SLICE_S))
            left -= SLEEP_SLICE_S


class DriveBackend:
    name = "drive"

    def __init__(
        self,
        send: Callable[[list[Event]], None] | None = None,
        should_stop: Callable[[], bool] = lambda: False,
    ):
        """`send` is injected by tests. Without it the real SendInput is used,
        which require_live() must allow. `should_stop` (the kill switch) is
        checked before every single event, so Esc twice stops mid-word."""
        if send is None:
            require_live("SendInput (drive mode)")
            ensure_dpi_aware()
            send = _send_real
        self._send = send
        self._should_stop = should_stop
        self._held: list[Event] = []  # release events for what is down now

    def perform(self, action: Action, ctx: ActContext) -> str:
        events = plan(action, ctx)
        try:
            for ev in _sliced(events):
                if self._should_stop():
                    raise ActionRefused("stopped by the kill switch")
                self._track(ev)
                self._send([ev])
        except Exception:
            self.release_all()  # never leave a key or button down
            raise
        return "OK"

    def _track(self, ev: Event) -> None:
        if ev[0] == "vk":
            up = ("vk", ev[1], True)
            if ev[2]:
                if up in self._held:
                    self._held.remove(up)
            else:
                self._held.append(up)
        elif ev[0] == "button":
            for name, down in BUTTON_DOWN.items():
                up = ("button", BUTTON_UP[name])
                if ev[1] == down:
                    self._held.append(up)
                elif ev[1] == BUTTON_UP[name] and up in self._held:
                    self._held.remove(up)

    def release_all(self) -> None:
        held, self._held = list(reversed(self._held)), []
        if held:
            self._send(held)
