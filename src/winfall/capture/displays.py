"""Monitor enumeration, cursor position and the foreground window (ctypes).

Read-only. Coordinates are physical virtual-screen pixels.
Adapted from Freefall (MIT), src/freefall/capture/displays_win.py.
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

from ..types import Display
from .occlusion import WindowInfo
from ..win32 import ensure_dpi_aware

MONITORINFOF_PRIMARY = 1
MDT_EFFECTIVE_DPI = 0
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CAPTION, WS_THICKFRAME = 0x00C00000, 0x00040000
WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x20, 0x80, 0x80000, 0x08000000
LWA_COLORKEY, LWA_ALPHA = 0x1, 0x2


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


def _user32():
    ensure_dpi_aware()
    return ctypes.WinDLL("user32", use_last_error=True)


def _scale_pct(hmonitor) -> int:
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
        if shcore.GetDpiForMonitor(hmonitor, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            return round(dpi_x.value * 100 / 96)
    except OSError:
        pass
    return 100


def list_displays() -> list[Display]:
    user32 = _user32()
    enum_proc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), enum_proc, wintypes.LPARAM]
    found: list[Display] = []

    def collect(hmonitor, _hdc, _rect, _lparam):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            r = info.rcMonitor
            match = re.search(r"(\d+)$", info.szDevice or "")
            found.append(
                Display(
                    id=int(match.group(1)) if match else len(found) + 1,
                    x=r.left,
                    y=r.top,
                    width=r.right - r.left,
                    height=r.bottom - r.top,
                    scale_pct=_scale_pct(hmonitor),
                    primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                )
            )
        return True

    callback = enum_proc(collect)  # keep a reference for the duration of the call
    if not user32.EnumDisplayMonitors(None, None, callback, 0):
        raise OSError(ctypes.get_last_error(), "EnumDisplayMonitors failed")
    found.sort(key=lambda d: (not d.primary, d.x, d.y))
    return found


def cursor_position() -> tuple[int, int]:
    point = wintypes.POINT()
    if not _user32().GetCursorPos(ctypes.byref(point)):
        raise OSError(ctypes.get_last_error(), "GetCursorPos failed")
    return point.x, point.y


def foreground_window() -> int:
    """The foreground window's handle, or 0."""
    user32 = _user32()
    user32.GetForegroundWindow.restype = wintypes.HWND
    return int(user32.GetForegroundWindow() or 0)


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    user32 = _user32()
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    if not hwnd or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def is_opaque(ex_style: int, style: int, layered_alpha: int | None) -> bool:
    """Whether a window hides what is behind it, from its styles (pure).

    Conservative: only an ordinary app window with a frame counts. Click-
    through, tool and no-activate windows are often overlays, and a layered
    window counts only at full constant opacity (`layered_alpha` is None when
    it is per-pixel or colour-keyed). Treating a see-through window as opaque
    would leave a password field behind it unmasked."""
    if ex_style & (WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
        return False
    if ex_style & WS_EX_LAYERED and layered_alpha != 255:
        return False
    return bool(style & (WS_CAPTION | WS_THICKFRAME))


def _layered_alpha(user32, hwnd) -> int | None:
    key, alpha, flags = wintypes.DWORD(), ctypes.c_ubyte(), wintypes.DWORD()
    if not user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)):
        return None  # per-pixel alpha (UpdateLayeredWindow)
    if flags.value & LWA_COLORKEY or not flags.value & LWA_ALPHA:
        return None
    return alpha.value


def visible_windows() -> list[WindowInfo]:
    """Every top-level window that can be on screen (visible, not minimised,
    not cloaked onto another virtual desktop), top first, with its visible
    frame and whether it hides what is behind it."""
    user32 = _user32()
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetLayeredWindowAttributes.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
                                                   ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD)]  # fmt: skip
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    dwmapi = ctypes.WinDLL("dwmapi")
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    found: list[WindowInfo] = []

    def collect(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        cloaked = wintypes.DWORD()
        if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
            return True
        frame = wintypes.RECT()
        if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(frame), ctypes.sizeof(frame)) == 0:
            rect = (frame.left, frame.top, frame.right, frame.bottom)
        else:
            rect = window_rect(hwnd)
        if rect and rect[2] > rect[0] and rect[3] > rect[1]:
            ex = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
            style = int(user32.GetWindowLongPtrW(hwnd, GWL_STYLE))
            alpha = _layered_alpha(user32, hwnd) if ex & WS_EX_LAYERED else None
            found.append(WindowInfo(int(hwnd), rect, is_opaque(ex, style, alpha)))
        return True

    callback = enum_proc(collect)
    if not user32.EnumWindows(callback, 0):
        raise OSError(ctypes.get_last_error(), "EnumWindows failed")
    return found


def display_for_point(displays: list[Display], x: float, y: float) -> Display:
    """The display holding the point, else the primary (pure)."""
    for d in displays:
        if d.x <= x < d.x + d.width and d.y <= y < d.y + d.height:
            return d
    return next((d for d in displays if d.primary), displays[0])


def active_display() -> Display:
    """The display under the centre of the foreground window, else under the cursor."""
    displays = list_displays()
    rect = window_rect(foreground_window())
    if rect:
        return display_for_point(displays, (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
    return display_for_point(displays, *cursor_position())
