"""Small Tk dialogs for the tray app (tkinter is in the standard library).

Each dialog builds its own Tk root on the calling thread and tears it down
before returning. The tray calls them from a thread of their own, never from
the tray menu's handler, so the menu keeps working while one is open. Known limit: the confirm dialog takes keyboard focus while
it is open, so in drive mode the target window has to regain focus after it
closes; a no-activate overlay is the proper fix (TODO).
"""

from __future__ import annotations

from ..safety.killswitch import KillSwitch


def _front(root, widget) -> None:
    """Raise the dialog and give `widget` the keyboard. Windows lets the tray
    process take the foreground because the user has just clicked its menu.
    Asked twice: the first request can land before the window is mapped."""

    def grab() -> None:
        try:
            root.lift()
            root.focus_force()
            widget.focus_force()
        except Exception:
            pass  # the dialog was already closed

    root.after(50, grab)
    root.after(300, grab)


def _dialog(prompt: str, entry: bool, ok_text: str, cancel_text: str) -> tuple[bool, str]:
    """A small window of its own: no hidden parent window, which on Windows
    leaves a dialog that cannot become active or receive keys.
    Enter answers with the focused button (or OK from the text box); Esc cancels."""
    import tkinter as tk

    answer: list[tuple[bool, str]] = []
    root = tk.Tk()
    root.title("winfall")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    tk.Label(root, text=prompt, wraplength=420, justify="left", padx=16, pady=12).pack(anchor="w")
    box = None
    if entry:
        box = tk.Entry(root, width=52)
        box.pack(padx=16, fill="x")

    def finish(ok: bool) -> None:
        if not answer:
            answer.append((ok, box.get() if (ok and box is not None) else ""))
        root.destroy()

    row = tk.Frame(root, pady=12)
    row.pack()
    ok_button = tk.Button(row, text=ok_text, width=12, command=lambda: finish(True))
    ok_button.pack(side="left", padx=6)
    cancel = tk.Button(row, text=cancel_text, width=12, command=lambda: finish(False))
    cancel.pack(side="left", padx=6)
    for button, value in ((ok_button, True), (cancel, False)):
        button.bind("<Return>", lambda _e, v=value: finish(v))
    if box is not None:
        box.bind("<Return>", lambda _e: finish(True))
    root.bind("<Escape>", lambda _e: finish(False))
    root.protocol("WM_DELETE_WINDOW", lambda: finish(False))
    root.update_idletasks()  # centre on the primary screen
    x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
    y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
    root.geometry(f"+{x}+{y}")
    # A question about acting for real starts on "No", so Enter never says yes.
    _front(root, box if box is not None else cancel)
    root.mainloop()
    return answer[0] if answer else (False, "")


def ask_text(prompt: str) -> str | None:
    ok, text = _dialog(prompt, entry=True, ok_text="OK", cancel_text="Cancel")
    return text if ok else None


def ask_yes_no(prompt: str) -> bool:
    return _dialog(prompt, entry=False, ok_text="Yes", cancel_text="No")[0]


class TkConfirmer:
    """The confirm countdown as a small always-on-top window."""

    def __init__(self, seconds: int, on_timeout: str, kill: KillSwitch):
        self.seconds, self.on_timeout, self.kill = seconds, on_timeout, kill

    def ask(self, prompt: str) -> bool:
        import tkinter as tk

        answer: list[bool] = []
        left = [self.seconds * 10]  # tenths of a second
        after = "goes ahead" if self.on_timeout == "proceed" else "is cancelled"
        root = tk.Tk()
        root.title("winfall: confirm")
        root.attributes("-topmost", True)
        tk.Label(root, text=prompt, wraplength=420, justify="left", padx=16, pady=12).pack()
        timer = tk.Label(root, padx=16)
        timer.pack()

        def finish(value: bool) -> None:
            answer.append(value)
            root.destroy()

        row = tk.Frame(root, pady=12)
        row.pack()
        tk.Button(row, text="Do it", width=12, command=lambda: finish(True)).pack(side="left", padx=6)
        cancel = tk.Button(row, text="Cancel", width=12, command=lambda: finish(False))
        cancel.pack(side="left", padx=6)
        cancel.focus_set()  # Enter or Space on the default never approves
        root.protocol("WM_DELETE_WINDOW", lambda: finish(False))

        def tick() -> None:
            if self.kill.stopped:
                return finish(False)
            if left[0] <= 0:
                return finish(self.on_timeout == "proceed")
            timer.config(text=f"This {after} in {-(-left[0] // 10)} s")
            left[0] -= 1
            root.after(100, tick)

        tick()
        root.mainloop()
        return bool(answer and answer[0])
