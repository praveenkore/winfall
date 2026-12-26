"""Shared fakes, and the guard that keeps the suite off the real desktop.

WINFALL_DISABLE_LIVE=1 is set before any winfall module is imported: with it,
require_live() raises, so SendInput, the keyboard hook and UI Automation
actions cannot be reached even by a test that tries (test_no_live_input.py
proves it).
"""

import os

os.environ["WINFALL_DISABLE_LIVE"] = "1"

import pytest  # noqa: E402

from winfall.types import Display  # noqa: E402
from winfall.uia.tree import build_snapshot  # noqa: E402


class FakeNode:
    """A UI Automation element that records what was done to it."""

    def __init__(self, role, name="", rect=(0, 0, 10, 10), *, value=None, patterns=(), password=False,
                 enabled=True, visible=True, children=()):  # fmt: skip
        self.role, self.name, self.rect = role, name, rect
        self.enabled, self.visible = enabled, visible
        self._value, self._patterns, self._password = value, tuple(patterns), password
        self._children = list(children)
        self.calls: list = []
        self.value_reads = 0

    def is_password(self):
        return self._password

    def value(self):
        self.value_reads += 1
        return self._value

    def patterns(self):
        return self._patterns

    def children(self):
        return self._children

    def invoke(self):
        self.calls.append("invoke")

    def set_value(self, text):
        self.calls.append(("set_value", text))

    def toggle(self):
        self.calls.append("toggle")

    def select(self):
        self.calls.append("select")

    def expand(self):
        self.calls.append("expand")

    def set_focus(self):
        self.calls.append("focus")


@pytest.fixture
def login_window():
    """A window with a name field, a password field and three buttons."""
    nodes = {
        "user": FakeNode("Edit", "User name", (100, 100, 400, 130), value="pravin", patterns=("value",)),
        "secret": FakeNode("Edit", "Password", (100, 150, 400, 180), value="hunter2", patterns=("value",),
                           password=True, children=[FakeNode("Button", "Reveal", (370, 150, 400, 180))]),  # fmt: skip
        "ok": FakeNode("Button", "Sign in", (100, 200, 200, 230), patterns=("invoke",)),
        "delete": FakeNode("Button", "Delete account", (220, 200, 400, 230), patterns=("invoke",)),
        "remember": FakeNode("CheckBox", "Remember me", (100, 240, 300, 260), patterns=("toggle",)),
        "search": FakeNode("Edit", "Search", (100, 20, 400, 50), patterns=("value",)),
        "plain": FakeNode("ListItem", "Row", (100, 300, 400, 330)),
    }
    root = FakeNode("Window", "Login", (0, 0, 800, 600), children=list(nodes.values()))
    snapshot = build_snapshot([root])
    ids = {key: next(i for i, n in snapshot.nodes.items() if n is node) for key, node in nodes.items()
           if any(n is node for n in snapshot.nodes.values())}  # fmt: skip
    return snapshot, nodes, ids


@pytest.fixture
def display():
    return Display(id=1, x=0, y=0, width=1920, height=1080)
