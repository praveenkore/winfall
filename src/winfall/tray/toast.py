"""winfall's own on-screen notifications.

Windows drops tray balloons (pystray's `notify`) from some Python builds,
such as the Microsoft Store one, which runs as an app package: on the test
machine they were accepted by Shell_NotifyIcon but never shown, not even in
the notification centre, while a plain PowerShell balloon was. So the tray
shows its messages itself: a small always-on-top window at the bottom right
of the primary screen's work area, which never takes focus and hides itself
after a few seconds. The newest message replaces the last.

Two things seen live keep it from stealing focus. Tk's own deiconify activates
a window even when it has WS_EX_NOACTIVATE, so the toast is shown and hidden
with SetWindowPos (SWP_NOACTIVATE) and ShowWindow(SW_HIDE). And a process's
first Tk window takes the foreground as soon as it is created, even withdrawn,
so the toast is built once at start and the foreground handed straight back
to the window that had it.
"""

from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading

log = logging.getLogger("winfall")

GWL_EXSTYLE = -20
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000008, 0x00000080, 0x08000000
HWND_TOPMOST = -1
SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0010, 0x0040
SW_HIDE = 0
SPI_GETWORKAREA = 0x0030
MARGIN = 16
WIDTH = 380


def place(work_area: tuple[int, int, int, int], size: tuple[int, int], margin: int = MARGIN) -> tuple[int, int]:
    """Top-left corner for a window of `size` in the bottom right of `work_area`
    (left, top, right, bottom), kept inside it."""
    left, top, right, bottom = work_area
    w, h = size
    return max(left, right - w - margin), max(top, bottom - h - margin)


def _work_area() -> tuple[int, int, int, int] | None:
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    rect = wintypes.RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return None
    return rect.left, rect.top, rect.right, rect.bottom


class Toast:
    """Thread-safe: `show` may be called from any thread. Tk runs on the
    toast's own thread for the life of the tray."""

    def __init__(self, seconds: float = 6.0, title: str = "winfall"):
        self.seconds = seconds
        self.title = title
        self._messages: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="winfall-toast", daemon=True)
        self._thread.start()

    def show(self, text: str) -> None:
        log.info("%s", text)
        self._messages.put(text)

    def close(self) -> None:
        self._messages.put(None)

    def _run(self) -> None:
        try:
            import tkinter as tk
        except ImportError:
            return
        before = ctypes.windll.user32.GetForegroundWindow() if sys.platform == "win32" else 0
        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)  # no title bar, no taskbar button
        root.attributes("-topmost", True)
        root.configure(bg="#202020")
        tk.Label(root, text=self.title, fg="#9cc4ff", bg="#202020", anchor="w",
                 font=("Segoe UI", 9, "bold"), padx=12, pady=6).pack(fill="x")  # fmt: skip
        body = tk.Label(root, fg="white", bg="#202020", anchor="w", justify="left",
                        wraplength=WIDTH - 24, font=("Segoe UI", 10), padx=12)  # fmt: skip
        body.pack(fill="x", pady=(0, 10))
        root.update_idletasks()
        hwnd = self._no_activate(root)
        user32 = ctypes.windll.user32 if hwnd else None
        if user32 and before:
            self._give_back(user32, before)
        if user32:
            user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_uint]  # fmt: skip
            user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        hide_job: list[str] = []

        def hide() -> None:
            hide_job.clear()
            if user32:
                user32.ShowWindow(hwnd, SW_HIDE)
            else:
                root.withdraw()

        def poll() -> None:
            try:
                while True:
                    text = self._messages.get_nowait()
                    if text is None:
                        root.destroy()
                        return
                    body.config(text=text)
                    root.update_idletasks()
                    size = (WIDTH, root.winfo_reqheight())
                    area = _work_area() or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
                    x, y = place(area, size)
                    root.geometry(f"{size[0]}x{size[1]}+{x}+{y}")
                    if user32:
                        user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, size[0], size[1],
                                            SWP_NOACTIVATE | SWP_SHOWWINDOW)  # fmt: skip
                    else:
                        root.deiconify()
                        root.lift()
                    if hide_job:
                        root.after_cancel(hide_job.pop())
                    hide_job.append(root.after(int(self.seconds * 1000), hide))
            except queue.Empty:
                pass
            root.after(100, poll)

        poll()
        root.mainloop()

    @staticmethod
    def _give_back(user32, before: int) -> None:
        """If creating the toast took the foreground, return it to `before`."""
        import os

        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        if pid.value == os.getpid():
            user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            user32.SetForegroundWindow(before)

    @staticmethod
    def _no_activate(root) -> int:
        """Give the toast window styles that keep it from ever taking focus."""
        if sys.platform != "win32":
            return 0
        try:
            hwnd = int(root.wm_frame(), 16)
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.restype = ctypes.c_long
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
            return hwnd
        except Exception:
            return 0
