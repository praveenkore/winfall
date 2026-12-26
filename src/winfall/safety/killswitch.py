"""Kill switch: Esc twice within a second stops everything. Pure logic + flag.

Adapted from Freefall (MIT), src/freefall/safety/killswitch.py.
"""

from __future__ import annotations

import threading


class KillSwitch:
    def __init__(self, window_s: float = 1.0):
        self.window_s = window_s
        self._last_esc: float | None = None
        self._stopped = threading.Event()
        self.reason: str | None = None

    def on_escape(self, t: float) -> bool:
        """Feed an Esc key-down at time t (seconds). True if this one stops."""
        if self._last_esc is not None and 0 <= t - self._last_esc <= self.window_s:
            self.trigger("Esc pressed twice")
            self._last_esc = None
            return True
        self._last_esc = t
        return False

    def trigger(self, reason: str) -> None:
        if not self._stopped.is_set():
            self.reason = reason
            self._stopped.set()

    def reset(self) -> None:
        """Arm again for the next task."""
        self._stopped.clear()
        self._last_esc = None
        self.reason = None

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def wait(self, seconds: float) -> bool:
        """Sleep up to `seconds`; True as soon as the switch is thrown."""
        return self._stopped.wait(seconds)
