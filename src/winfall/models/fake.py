"""A scripted model for dry runs and tests. No network."""

from __future__ import annotations

from ..actions import Action, parse_lines
from .base import Observation

DEMO = [
    'say "Dry-run demo: nothing is touched."\nclick 400 300\ntype "hello from winfall"',
    "press ctrl+s\nscroll 400 300 0 3",
    'done "demo finished"',
]


class FakeModel:
    """Replays one batch of command lines per turn, then says done."""

    def __init__(self, script: list[str] | None = None, name: str = "fake:demo"):
        self.name = name
        self.script = list(DEMO if script is None else script)
        self.seen: list[Observation] = []

    def next_actions(self, obs: Observation) -> list[Action]:
        self.seen.append(obs)
        if not self.script:
            return [Action("done", text="script finished")]
        actions, errors = parse_lines(self.script.pop(0))
        if errors:
            raise ValueError("; ".join(errors))
        return actions
