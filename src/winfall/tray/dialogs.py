"""Small Tk dialogs for the tray app (tkinter is in the standard library).

Each dialog builds its own Tk root on the calling thread and tears it down
before returning. Known limit: the confirm dialog takes keyboard focus while
it is open, so in drive mode the target window has to regain focus after it
closes; a no-activate overlay is the proper fix (TODO).
"""

from __future__ import annotations

from ..safety.killswitch import KillSwitch


def ask_text(prompt: str) -> str | None:
    import tkinter as tk
    from tkinter import simpledialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return simpledialog.askstring("winfall", prompt, parent=root)
    finally:
        root.destroy()


def ask_yes_no(prompt: str) -> bool:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return bool(messagebox.askyesno("winfall", prompt, parent=root, default="no"))
    finally:
        root.destroy()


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
