"""Wires the real desktop to the agent: observer, backend, probes.

Reading (screenshot, element table, focus, cursor) happens in every mode,
dry-run included, because the model needs to see the screen to plan. Acting
happens only in background and drive mode, and only after `consent_live`.
"""

from __future__ import annotations

import logging

from .act.base import Backend, DryRunBackend
from .agent import Agent, Seen
from .config import Config
from .models import make_model
from .safety.confirm import Confirmer
from .safety.killswitch import KillSwitch
from .types import Element
from .uia.tree import Snapshot, describe_node

log = logging.getLogger("winfall")


def make_backend(mode: str, kill: KillSwitch, consent_live: bool) -> Backend:
    if mode == "dry-run":
        return DryRunBackend()
    if not consent_live:
        raise PermissionError(f"{mode} mode acts on this computer; pass --yes-live to allow it")
    if mode == "background":
        from .act.background import BackgroundBackend
        from .capture.displays import foreground_window

        return BackgroundBackend(foreground=foreground_window)
    if mode == "drive":
        from .act.drive import DriveBackend

        return DriveBackend(should_stop=lambda: kill.stopped)
    raise ValueError(f"unknown mode {mode!r}")


class DesktopObserver:
    """Screenshot of the active display plus the foreground window's element
    table, password fields painted over. `screen=False` skips the capture
    (used with the fake model, which looks at nothing).

    Fails closed: when password fields cannot be looked for, there is no
    screenshot that turn. The next turn tries again."""

    def __init__(self, config: Config, screen: bool = True):
        self.config = config
        self.screen = screen

    def snapshot(self, display) -> Snapshot:
        from .uia.pywinauto_backend import foreground_snapshot, screen_password_rects

        snap = foreground_snapshot(self.config.max_elements)
        area = (display.x, display.y, display.x + display.width, display.y + display.height)
        snap.secret_rects = screen_password_rects(area)
        return snap

    def __call__(self) -> Seen:
        if not self.screen:
            return Seen()  # the scripted model sees nothing: read nothing
        from .capture.displays import active_display
        from .capture.screen import ScreenCapturer

        display = active_display()
        try:
            snap = self.snapshot(display)
        except ImportError as e:
            raise RuntimeError(f"{e.name or 'a package'} is missing; password fields cannot be masked without it") from None
        except Exception as e:
            log.warning("UI Automation failed (%s); no screenshot this turn, passwords could not be masked", type(e).__name__)
            return Seen()
        capturer = ScreenCapturer(self.config.max_edge, self.config.jpeg_quality)
        return Seen(capturer.grab(display, mask=snap.password_rects()), snap)


def focus_probe() -> tuple[Element | None, bool]:
    """The focused element right now, whatever its role. (None, False) when
    it cannot be read; the gate then treats the focus as unknown."""
    try:
        from .uia.pywinauto_backend import focused_node

        node = focused_node()
        if node is None:
            return None, False
        return describe_node(node), True
    except Exception:
        return None, False


def point_probe(x: int, y: int) -> list[Element]:
    """What is at a screen point right now; empty when it cannot be read."""
    try:
        from .uia.pywinauto_backend import elements_at

        return elements_at(x, y)
    except Exception:
        return []


# The scripted demo reads nothing from the desktop; it acts on a pretend field.
DEMO_FIELD = Element(0, "Edit", "demo field", None, True, (0, 0, 1, 1))


def build_agent(
    config: Config,
    kill: KillSwitch,
    confirmer: Confirmer,
    *,
    consent_live: bool = False,
    say=print,
) -> Agent:
    scripted = config.model.startswith("fake:")
    if scripted and config.mode != "dry-run":
        raise ValueError(f"{config.model} is a scripted demo and only runs in dry-run; choose a real --model for {config.mode}")
    model = make_model(config.model, config)
    backend = make_backend(config.mode, kill, consent_live)
    cursor = None
    try:
        from .capture.displays import cursor_position as cursor
    except Exception:
        pass
    return Agent(
        model,
        backend,
        observe=DesktopObserver(config, screen=not scripted),
        kill=kill,
        confirmer=confirmer,
        focus_probe=(lambda: (DEMO_FIELD, True)) if scripted else focus_probe,
        point_probe=(lambda x, y: [DEMO_FIELD]) if scripted else point_probe,
        cursor_probe=cursor,
        say=say,
        max_steps=config.max_steps,
    )
