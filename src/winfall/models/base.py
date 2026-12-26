"""The model contract: an observation in, a batch of actions out.

One interface covers both styles of model:
- tool-calling computer use (Anthropic): actions carry the tool call's id and
  the next observation answers each call;
- text models (OpenAI, Gemini, Ollama): they write the line grammar from
  winfall.actions, parsed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..actions import Action
from ..types import ActionResult, Frame


class ModelError(RuntimeError):
    """An API or protocol failure. Never put a key in the message."""


@dataclass
class Observation:
    task: str
    mode: str
    frame: Frame | None = None
    elements: str = ""  # the element table as prompt text
    # What happened to the previous batch, in order. Shorter than the batch
    # when a failure stopped it: the rest were not run.
    results: list[tuple[Action, ActionResult]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # e.g. lines that did not parse


class Model(Protocol):
    name: str

    def next_actions(self, obs: Observation) -> list[Action]:
        """The next batch. End the task with an Action of kind "done"."""
        ...
