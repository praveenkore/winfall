"""Confirmation with a countdown, for actions the gate marks `confirm`.

The user sees what is about to happen and a countdown. They approve or
cancel; when the countdown ends the action is cancelled, unless the user set
confirm_on_timeout = "proceed" ("sending in 5... press Esc to cancel").
The kill switch cancels at once.

`CountdownConfirmer` is pure (clock, poll and display are injected).
`console_confirmer` wires it to the terminal; the tray has a Tk dialog.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Callable
from typing import Protocol

from .killswitch import KillSwitch


class Confirmer(Protocol):
    def ask(self, prompt: str) -> bool: ...


class DenyAll:
    """For runs with nobody to ask."""

    def ask(self, prompt: str) -> bool:
        return False


class CountdownConfirmer:
    def __init__(
        self,
        seconds: int,
        poll: Callable[[], bool | None],
        *,
        on_timeout: str = "deny",
        kill: KillSwitch | None = None,
        show: Callable[[str, int], None] = lambda prompt, left: None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        tick_s: float = 0.1,
    ):
        if on_timeout not in ("deny", "proceed"):
            raise ValueError("on_timeout must be 'deny' or 'proceed'")
        self.seconds = seconds
        self.poll = poll  # True = approve, False = cancel, None = no answer yet
        self.on_timeout = on_timeout
        self.kill = kill
        self.show = show
        self.clock = clock
        self.sleep = sleep
        self.tick_s = tick_s

    def ask(self, prompt: str) -> bool:
        end = self.clock() + self.seconds
        shown = None
        while True:
            if self.kill is not None and self.kill.stopped:
                return False
            answer = self.poll()
            if answer is not None:
                return answer
            left = end - self.clock()
            if left <= 0:
                return self.on_timeout == "proceed"
            whole = math.ceil(left)
            if whole != shown:
                shown = whole
                self.show(prompt, whole)
            self.sleep(self.tick_s)


def _console_poll() -> bool | None:
    import msvcrt

    while msvcrt.kbhit():
        ch = msvcrt.getwch().lower()
        if ch in ("y", "\r"):
            return True
        if ch in ("n", "\x1b"):
            return False
    return None


class _FreshConsole(CountdownConfirmer):
    def ask(self, prompt: str) -> bool:
        while self.poll() is not None:
            pass  # a key pressed before the question is not an answer to it
        return super().ask(prompt)


def console_confirmer(seconds: int, on_timeout: str, kill: KillSwitch) -> Confirmer:
    if not sys.stdin or not sys.stdin.isatty():
        return DenyAll()
    after = "goes ahead" if on_timeout == "proceed" else "is cancelled"

    def show(prompt: str, left: int) -> None:
        print(f"\rCONFIRM: {prompt}  [y = yes, n/Esc = no; {after} in {left:2d}s] ", end="", flush=True)

    return _FreshConsole(seconds, _console_poll, on_timeout=on_timeout, kill=kill, show=show)
