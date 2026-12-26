"""What a backend is, and the dry-run backend (the default).

Three modes:
  dry-run     nothing is touched; every action is recorded as text.
  background  UI Automation patterns only (Invoke, Value, Toggle, ...). The
              pointer never moves and no key is injected.
  drive       SendInput: the real pointer and keyboard, visibly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..actions import Action
from ..capture.mapping import Mapping
from ..uia.tree import Snapshot


class ActionRefused(RuntimeError):
    """The backend will not do this action (told to the model as an error)."""


class NeedsDrive(ActionRefused):
    """Background mode cannot do this; it needs drive mode."""


@dataclass
class ActContext:
    """What an action is interpreted against: the screenshot mapping and the
    element table from the same observation."""

    mapping: Mapping | None = None
    snapshot: Snapshot = field(default_factory=Snapshot)

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return self.mapping.to_screen(x, y) if self.mapping else (int(x), int(y))


class Backend(Protocol):
    name: str

    def perform(self, action: Action, ctx: ActContext) -> str:
        """Do the action; return a short result line. Raise ActionRefused or
        OSError when it cannot be done."""
        ...

    def release_all(self) -> None:
        """Let go of anything held (keys, buttons). Called on stop."""
        ...


class DryRunBackend:
    name = "dry-run"

    def __init__(self) -> None:
        self.log: list[str] = []

    def perform(self, action: Action, ctx: ActContext) -> str:
        line = f"would {action.describe()}"
        self.log.append(line)
        return f"dry run: {line}"

    def release_all(self) -> None:
        pass
