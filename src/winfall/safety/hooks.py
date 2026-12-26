"""Low-level keyboard hook (WH_KEYBOARD_LL): the Esc-twice kill switch and the
push-to-talk hotkey.

Listen-only: the hook always calls CallNextHookEx and never changes or blocks
a key. Events the agent injected carry OUR_TAG in dwExtraInfo and are ignored,
so the agent cannot stop itself or press its own hotkey.

`KeyRouter` is the pure part (tested). `KeyboardHook` owns the Win32 hook on
its own thread. The hook thread is adapted from Freefall (MIT),
src/freefall/act/interrupt_win.py.

Limit: Windows does not deliver keys meant for an elevated (administrator)
window to a non-elevated process's hook, so Esc twice may not arrive while
such a window has focus.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from ..keys import MODIFIERS, VK, parse_combo
from ..win32 import OUR_TAG, require_live
from .killswitch import KillSwitch

WH_KEYBOARD_LL = 13
WM_QUIT = 0x0012
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
VK_ESCAPE = 0x1B

# Left/right virtual keys the hook reports, folded to the generic modifier.
_FOLD = {0xA0: "shift", 0xA1: "shift", 0x10: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 0x11: "ctrl",
         0xA4: "alt", 0xA5: "alt", 0x12: "alt", 0x5B: "win", 0x5C: "win"}  # fmt: skip
_NAMES = {vk: name for name, vk in VK.items() if name not in MODIFIERS}

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


def key_event(wparam: int, vk: int, extra: int) -> tuple[int, bool, bool] | None:
    """(virtual key, is_down, injected_by_us) for key messages, else None."""
    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return vk, True, extra == OUR_TAG
    if wparam in (WM_KEYUP, WM_SYSKEYUP):
        return vk, False, extra == OUR_TAG
    return None


class KeyRouter:
    """Turns the user's key events into kill-switch and push-to-talk calls.

    `handle` runs inside the hook, and Windows silently removes a hook that is
    slow to return (Esc twice would stop working). The callbacks must
    therefore return at once: hand the work to another thread."""

    def __init__(
        self,
        kill: KillSwitch,
        hotkey: str | None = None,
        on_talk_start: Callable[[], None] | None = None,
        on_talk_end: Callable[[], None] | None = None,
    ):
        self.kill = kill
        self.hotkey = frozenset(parse_combo(hotkey)) if hotkey else frozenset()
        self.on_talk_start = on_talk_start
        self.on_talk_end = on_talk_end
        self._down: set[str] = set()
        self.talking = False

    def handle(self, vk: int, down: bool, ours: bool, t: float) -> None:
        if ours:
            return
        name = _FOLD.get(vk) or _NAMES.get(vk)
        if down and vk == VK_ESCAPE and "escape" not in self._down:
            self.kill.on_escape(t)  # auto-repeat of a held Esc does not count twice
        if name is None:
            return
        if down:
            self._down.add(name)
            if self.hotkey and not self.talking and self.hotkey <= self._down:
                self.talking = True
                if self.on_talk_start:
                    self.on_talk_start()
        else:
            self._down.discard(name)
            if self.talking and name in self.hotkey:
                self.talking = False
                if self.on_talk_end:
                    self.on_talk_end()


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KeyboardHook:
    """Installs the hook on its own message-pumping thread."""

    def __init__(self, router: KeyRouter):
        self.router = router
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()

    def start(self) -> None:
        require_live("the keyboard hook")
        self._thread = threading.Thread(target=self._run, name="winfall-keyhook", daemon=True)
        self._thread.start()
        if not self._ready.wait(5.0):
            raise OSError("the keyboard hook did not start in time")
        if self.error:
            raise OSError(self.error)

    def stop(self) -> None:
        if self._thread_id:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread_id = None

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HANDLE
        msg = wintypes.MSG()
        # Create this thread's message queue before anyone can post WM_QUIT.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        def proc(n_code, wparam, lparam):
            if n_code >= 0:
                try:
                    info = KBDLLHOOKSTRUCT.from_address(int(lparam))
                    parsed = key_event(int(wparam), int(info.vkCode), int(info.dwExtraInfo))
                    if parsed:
                        self.router.handle(*parsed, time.monotonic())
                except Exception:
                    pass  # a hook must never raise into Windows
            return user32.CallNextHookEx(None, n_code, wparam, lparam)

        callback = HOOKPROC(proc)  # stays referenced by this frame until unhook
        handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, kernel32.GetModuleHandleW(None), 0)
        if not handle:
            self.error = f"could not install the keyboard hook (Windows error {ctypes.get_last_error()})"
            self._ready.set()
            return
        self._thread_id = int(kernel32.GetCurrentThreadId())
        self._ready.set()
        try:
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0:
                    break
                if ret == -1:
                    # The hook is dead: without it Esc twice cannot work, so stop.
                    self.router.kill.trigger("keyboard hook failed")
                    break
        finally:
            user32.UnhookWindowsHookEx(handle)
