"""Small Win32 helpers shared by the Windows-only parts, and the live-input guard.

Adapted from Freefall (MIT), src/freefall/_win32.py. ctypes only.
"""

from __future__ import annotations

import ctypes
import os
import sys

# Marks our own injected events in dwExtraInfo so the keyboard hook can tell
# agent input from real user input ("WINF").
OUR_TAG = 0x57494E46

_DPI_AWARE = False


class LiveInputDisabled(RuntimeError):
    """Real input, hooks or UI Automation actions were asked for while disabled."""


def live_disabled() -> bool:
    return os.environ.get("WINFALL_DISABLE_LIVE") == "1"


def require_live(what: str) -> None:
    """Every code path that can touch the real desktop calls this first.

    The test suite sets WINFALL_DISABLE_LIVE=1, so a test that reaches real
    input by mistake fails here instead of clicking or typing.
    """
    if live_disabled():
        raise LiveInputDisabled(f"{what} is disabled (WINFALL_DISABLE_LIVE=1)")
    if sys.platform != "win32":
        raise LiveInputDisabled(f"{what} needs Windows")


def ensure_dpi_aware() -> None:
    """Put the process in per-monitor DPI-aware mode (v2, else v1), once.

    Monitor rects, cursor positions, UI Automation rects, mss captures and
    SendInput coordinates then share one space: physical virtual-screen pixels.
    """
    global _DPI_AWARE
    if _DPI_AWARE or sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    set_context = getattr(user32, "SetProcessDpiAwarenessContext", None)
    if set_context is not None:
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_int
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 (Windows 10 1703+)
        if set_context(ctypes.c_void_p(-4)):
            _DPI_AWARE = True
            return
    # Older builds, or the host already chose a mode (Windows then refuses a
    # change): accept only if the current mode is per-monitor.
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
    per_monitor = 2
    if shcore.SetProcessDpiAwareness(per_monitor) != 0:
        current = ctypes.c_int()
        if shcore.GetProcessDpiAwareness(None, ctypes.byref(current)) != 0 or current.value != per_monitor:
            raise RuntimeError("per-monitor DPI awareness unavailable; start winfall in a fresh Python process")
    _DPI_AWARE = True
