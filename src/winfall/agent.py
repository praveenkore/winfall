"""The agent loop: observe -> model -> safety gate -> backend, until done.

Everything that touches the outside world is injected (observer, backend,
confirmer, focus probe), so the loop runs in tests with fakes only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from .act.base import ActContext, ActionRefused, Backend
from .actions import KEYBOARD_KINDS, Action
from .capture.mapping import Mapping
from .models.base import Model, Observation
from .safety.confirm import Confirmer, DenyAll
from .safety.gate import SafetyGate
from .safety.killswitch import KillSwitch
from .types import ActionResult, Element, Frame
from .uia.tree import Snapshot

log = logging.getLogger("winfall")

CURSOR_KINDS = ("click", "mouse_down", "mouse_up")
PREVIEW_CHARS = 300  # of the text shown when asking to confirm


@dataclass
class Seen:
    """One observation of the desktop."""

    frame: Frame | None = None
    snapshot: Snapshot = field(default_factory=Snapshot)

    @property
    def mapping(self) -> Mapping | None:
        return Mapping.for_frame(self.frame) if self.frame else None


@dataclass
class RunResult:
    status: str  # done | stopped | max_steps | error
    summary: str = ""
    steps: int = 0
    log: list[str] = field(default_factory=list)


class Agent:
    def __init__(
        self,
        model: Model,
        backend: Backend,
        *,
        observe: Callable[[], Seen],
        kill: KillSwitch | None = None,
        gate: SafetyGate | None = None,
        confirmer: Confirmer | None = None,
        focus_probe: Callable[[], tuple[Element | None, bool]] | None = None,
        cursor_probe: Callable[[], tuple[int, int]] | None = None,
        point_probe: Callable[[int, int], list[Element]] = lambda x, y: [],
        say: Callable[[str], None] = lambda text: None,
        max_steps: int = 30,
    ):
        self.model = model
        self.backend = backend
        self.observe = observe
        self.kill = kill or KillSwitch()
        self.gate = gate or SafetyGate()
        self.confirmer = confirmer or DenyAll()
        # (focused element or None, whether the focus is known), read fresh
        # before every keyboard action.
        self.focus_probe = focus_probe or (lambda: (None, False))
        self.cursor_probe = cursor_probe
        self.point_probe = point_probe
        self.say = say
        self.max_steps = max_steps
        self.dry_run = backend.name == "dry-run"

    def run(self, task: str) -> RunResult:
        out = RunResult("max_steps")
        results: list[tuple[Action, ActionResult]] = []
        try:
            for step in range(1, self.max_steps + 1):
                out.steps = step
                if self.kill.stopped:
                    return self._stop(out)
                seen = self.observe()
                obs = Observation(
                    task=task,
                    mode=self.backend.name,
                    frame=seen.frame,
                    elements=seen.snapshot.to_prompt(),
                    results=results,
                )
                actions = self.model.next_actions(obs)
                results = []
                ctx = ActContext(seen.mapping, seen.snapshot)
                for action in actions:
                    if self.kill.stopped:
                        return self._stop(out)
                    if action.kind == "done":
                        out.status, out.summary = "done", action.text or ""
                        out.log.append(f"done: {out.summary}")
                        return out
                    result = self._one(action, ctx)
                    results.append((action, result))
                    out.log.append(f"{action.describe()} -> {'ok' if result.ok else 'FAILED'}: {result.message}")
                    log.info(out.log[-1])
                    if not result.ok:
                        break  # the rest of the batch assumed this worked
            return out
        except Exception as e:
            out.status, out.summary = "error", f"{type(e).__name__}: {e}"
            return out
        finally:
            self.backend.release_all()

    def _stop(self, out: RunResult) -> RunResult:
        out.status, out.summary = "stopped", self.kill.reason or "stopped"
        return out

    def _aim(self, action: Action) -> tuple[Element | None, bool, tuple[int, int] | None]:
        """Where the action lands when it names no target: (focused element,
        focus known, cursor). Only what this action depends on is read."""
        focused, known, cursor = None, False, None
        if action.kind in KEYBOARD_KINDS:
            focused, known = self.focus_probe()
        elif action.kind in CURSOR_KINDS and action.x is None and action.element is None and self.cursor_probe:
            try:
                cursor = self.cursor_probe()
            except OSError:
                pass
        return focused, known, cursor

    def _aim_is_back(self, action: Action, before: tuple) -> bool:
        """The confirm prompt takes the focus, and answering it moves the
        pointer. Give them a second to return, else the approved key or click
        would land somewhere the user never saw."""

        def key(aim: tuple) -> tuple:
            el = aim[0]
            return (el and (el.role, el.name, el.rect), aim[1], aim[2])

        for _ in range(10):
            if key(self._aim(action)) == key(before):
                return True
            if self.kill.wait(0.1):
                return False
        return False

    def _one(self, action: Action, ctx: ActContext) -> ActionResult:
        if action.kind == "say":
            self.say(action.text or "")
            return ActionResult(True)
        if action.kind == "screenshot":
            return ActionResult(True)  # the next observation carries it
        if action.kind == "wait":
            stopped = self.kill.wait(action.ms / 1000) if not self.dry_run else False
            return ActionResult(not stopped, "stopped" if stopped else "OK")
        if action.kind == "cursor_position":
            if self.cursor_probe is None or ctx.mapping is None:
                return ActionResult(False, "cursor position unavailable")
            spot = ctx.mapping.to_shot(*self.cursor_probe())
            return ActionResult(True, f"X={spot[0]}, Y={spot[1]}" if spot else "the cursor is on another display")
        if action.kind == "zoom":
            return ActionResult(False, "zoom is not implemented")

        if action.x is not None and ctx.mapping is None and not self.dry_run:
            return ActionResult(False, "no screenshot this turn, so coordinates mean nothing; try again")

        aim = self._aim(action)
        focused, focus_known, cursor = aim
        verdict = self.gate.check(action, ctx.snapshot, ctx.mapping, focused, focus_known, cursor, self.point_probe)
        if verdict.decision == "deny":
            return ActionResult(False, f"refused by the safety gate: {verdict.reason}")
        if verdict.decision == "confirm":
            if self.dry_run:
                self.say(f"(dry run) would ask to confirm: {action.describe()} - {verdict.reason}")
            else:
                text = f"\nText: {action.text[:PREVIEW_CHARS]!r}" if action.text else ""
                if not self.confirmer.ask(f"{action.describe()} - {verdict.reason}{text}"):
                    return ActionResult(False, "the user did not confirm this action")
                if not self._aim_is_back(action, aim):
                    return ActionResult(False, "the focus or pointer moved while the user was confirming; aim again")
            if self.kill.stopped:
                return ActionResult(False, "stopped")
        try:
            return ActionResult(True, self.backend.perform(action, ctx))
        except ActionRefused as e:
            return ActionResult(False, str(e))
        except OSError as e:
            return ActionResult(False, f"input failed: {e.strerror or e}")
