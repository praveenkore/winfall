"""Ways around the safety layer that were found in review. Each stays closed."""

import sys
import threading
import types

import pytest
from conftest import FakeNode

import winfall.runtime as runtime
from winfall.act.base import ActContext, ActionRefused
from winfall.act.drive import DriveBackend
from winfall.actions import Action
from winfall.agent import Agent, Seen
from winfall.capture.mapping import Mapping
from winfall.cli import main
from winfall.config import Config
from winfall.models.anthropic_cu import to_action
from winfall.models.base import Observation
from winfall.models.fake import FakeModel
from winfall.models.lines import OpenAIModel
from winfall.safety.confirm import DenyAll, _FreshConsole
from winfall.safety.gate import SafetyGate
from winfall.safety.hooks import KeyRouter
from winfall.safety.killswitch import KillSwitch
from winfall.tray.app import IDLE, SerialWorker, TrayController
from winfall.capture.occlusion import WindowInfo, intersect, subtract
from winfall.types import Display, Element
from winfall.uia.tree import build_snapshot, collect_password_rects, describe_node

gate = SafetyGate()
SECRET = (10, 10, 90, 30)


def el(role, name, rect=(0, 0, 100, 30), password=False):
    return Element(1, role, name, None, True, rect, is_password=password)


SEND, NOTES = el("Button", "Send"), el("Edit", "Notes")
BUTTON = build_snapshot([FakeNode("Button", "Send", (0, 0, 100, 30)), FakeNode("Edit", "Message", (0, 50, 100, 80))])


# ---- screenshots never show a password field ---------------------------------
class Capturer:
    masks: list = []

    def __init__(self, *_):
        pass

    def grab(self, _display, mask=()):
        Capturer.masks.append(list(mask))


@pytest.fixture
def desktop(monkeypatch):
    """The observer with the capture and UI Automation calls replaced."""
    import winfall.capture.displays as displays
    import winfall.capture.screen as screen
    import winfall.uia.pywinauto_backend as backend

    Capturer.masks = []
    monkeypatch.setattr(screen, "ScreenCapturer", Capturer)
    monkeypatch.setattr(backend, "foreground_snapshot", lambda limit: build_snapshot([], limit))
    monkeypatch.setattr(displays, "active_display", lambda: Display(1, 0, 0, 1920, 1080))
    monkeypatch.setattr(backend, "screen_password_rects", lambda area: [SECRET])
    return backend


def test_a_password_field_missing_from_the_table_is_still_masked(desktop):
    seen = runtime.DesktopObserver(Config())()
    assert Capturer.masks == [[SECRET]]
    assert gate.check(Action("click", x=20, y=20), seen.snapshot).decision == "deny"


@pytest.mark.parametrize("call", ["foreground_snapshot", "screen_password_rects"])
def test_no_screenshot_when_masking_fails_and_the_next_turn_recovers(desktop, monkeypatch, call):
    def boom(*_):
        raise OSError("COM")

    observer = runtime.DesktopObserver(Config())
    with monkeypatch.context() as m:
        m.setattr(desktop, call, boom)
        assert observer().frame is None and Capturer.masks == []
    observer()
    assert Capturer.masks == [[SECRET]]


def test_a_missing_package_stops_the_run_instead_of_running_unmasked(desktop, monkeypatch):
    def missing(*_):
        raise ImportError("no pywinauto", name="pywinauto")

    monkeypatch.setattr(desktop, "foreground_snapshot", missing)
    with pytest.raises(RuntimeError, match="pywinauto is missing"):
        runtime.DesktopObserver(Config())()
    assert Capturer.masks == []


def test_a_window_that_cannot_be_searched_is_masked_whole():
    def find(hwnd):
        if hwnd == 2:
            raise OSError("COM")
        return [SECRET]

    windows = [WindowInfo(1, (0, 0, 100, 100), False), WindowInfo(2, (5, 5, 60, 60), False)]
    assert collect_password_rects(windows, find) == [SECRET, (5, 5, 60, 60)]


def test_windows_hidden_behind_an_opaque_window_are_not_searched():
    searched = []

    def find(hwnd):
        searched.append(hwnd)
        return [(100, 100, 300, 140)]

    windows = [
        WindowInfo(1, (0, 0, 200, 1000), True),  # covers the left half of window 3's field
        WindowInfo(2, (250, 90, 320, 150), False),  # see-through, over the field: covers nothing
        WindowInfo(3, (0, 0, 1000, 1000), True),
        WindowInfo(4, (10, 10, 900, 900), True),  # wholly behind window 3
        WindowInfo(5, (2000, 0, 2500, 500), True),  # on another display
    ]
    rects = collect_password_rects(windows, find, area=(0, 0, 1920, 1080))
    assert searched == [1, 2, 3]
    assert (200, 100, 300, 140) in rects and (100, 100, 200, 140) in rects  # window 3's is cut, window 1's whole


def test_rectangle_subtraction_covers_exactly_what_is_left():
    pieces = subtract([(0, 0, 10, 10)], (3, 3, 6, 6))
    area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in pieces)
    assert area == 100 - 9
    assert all(intersect(a, b) is None for i, a in enumerate(pieces) for b in pieces[i + 1:])
    assert subtract([(0, 0, 10, 10)], (0, 0, 10, 10)) == []


@pytest.mark.parametrize("ex, style, alpha, opaque", [
    (0, 0x00CF0000, None, True),  # an ordinary app window
    (0x200000, 0x00CF0000, None, True),  # drawn with DirectComposition (browsers, Claude)
    (0x80000, 0x00CF0000, 255, True),  # layered at full opacity
    (0x80000, 0x00CF0000, None, False),  # layered with per-pixel alpha
    (0x80000, 0x00CF0000, 0, False),
    (0x20, 0x00CF0000, None, False),  # click-through
    (0x80, 0x00CF0000, None, False),  # tool window
    (0x08000000, 0x00CF0000, None, False),  # no-activate overlay
    (0, 0x80000000, None, False),  # a popup with no frame
])  # fmt: skip
def test_only_ordinary_framed_windows_count_as_opaque(ex, style, alpha, opaque):
    from winfall.capture.displays import is_opaque

    assert is_opaque(ex, style, alpha) is opaque


def test_the_password_search_reads_uia_results(monkeypatch):
    """The COM calls, against stand-ins: found, none found, off screen."""
    import winfall.capture.displays as displays
    import winfall.uia.pywinauto_backend as backend

    def element(left, top, right, bottom):
        rect = types.SimpleNamespace(left=left, top=top, right=right, bottom=bottom)
        return types.SimpleNamespace(CurrentBoundingRectangle=rect)

    items = [element(*SECRET), element(0, 0, 0, 0)]
    results = {1: types.SimpleNamespace(Length=2, GetElement=items.__getitem__), 2: None}
    iuia = types.SimpleNamespace(
        CreatePropertyCondition=lambda prop, value: (prop, value),
        ElementFromHandle=lambda hwnd: types.SimpleNamespace(FindAll=lambda scope, cond: results[hwnd]),
    )
    monkeypatch.setattr(backend, "_uia", lambda: types.SimpleNamespace(iuia=iuia))
    monkeypatch.setattr(displays, "visible_windows", lambda: [WindowInfo(1, (0, 0, 99, 99), False),
                                                              WindowInfo(2, (0, 0, 99, 99), False)])
    assert backend.screen_password_rects() == [SECRET]


# ---- every way of pressing a risky button asks first ---------------------------
def at_send(x, y):
    return [SEND]


@pytest.mark.parametrize("action, extra", [
    (Action("focus", element=1), {}),  # a click in drive mode
    (Action("set_value", element=1, text="x"), {}),
    (to_action("left_click", "computer", {}, "c"), {"cursor": (5, 5)}),
    (to_action("left_mouse_down", "computer", {}, "c"), {"cursor": (5, 5)}),
    (to_action("left_mouse_up", "computer", {}, "c"), {"cursor": (5, 5)}),
    (Action("drag", x=500, y=500, x2=5, y2=5), {}),
    (Action("key", keys=("space",)), {"focused": SEND, "focus_known": True}),
    (Action("hold_key", keys=("return",), ms=50), {"focused": SEND, "focus_known": True}),
    (Action("hold_key", keys=("space",), ms=50), {"focused": SEND, "focus_known": True}),
    (Action("key", keys=("shift", "return")), {"focused": SEND, "focus_known": True}),
    (Action("set_value", element=2, text="a\nb"), {}),  # the line break presses Return
    (Action("click", x=700, y=700), {"probe": at_send}),  # another window, not in the table
])  # fmt: skip
def test_risky_presses_are_confirmed(action, extra):
    assert gate.check(action, BUTTON, **extra).decision == "confirm"


def test_a_click_on_something_unknown_is_confirmed():
    assert gate.check(Action("click", x=5, y=5)).decision == "confirm"  # UI Automation unavailable
    assert gate.check(Action("click"), BUTTON).decision == "confirm"  # cursor position unavailable


def test_ordinary_presses_still_pass():
    page = el("Document", "Your order - Browser")
    assert gate.check(Action("click", x=700, y=700), BUTTON, probe=lambda x, y: [page]).allowed
    assert gate.check(Action("click", x=5, y=60), BUTTON).allowed
    assert gate.check(Action("focus", element=2), BUTTON).allowed
    assert gate.check(Action("set_value", element=2, text="hi"), BUTTON).allowed
    assert gate.check(Action("key", keys=("space",)), focused=NOTES, focus_known=True).allowed


def test_a_live_password_field_under_the_click_is_refused():
    secret = el("Edit", "PIN", password=True)
    assert gate.check(Action("click", x=700, y=700), BUTTON, probe=lambda x, y: [secret]).decision == "deny"


def test_mapping_is_applied_before_the_probe():
    points = []
    half = Mapping(960, 540, 0, 0, 1920, 1080)
    gate.check(Action("click", x=100, y=82), BUTTON, half, probe=lambda x, y: points.append((x, y)) or [NOTES])
    assert points == [(201, 165)]


# ---- typing needs a field known not to be a password --------------------------
@pytest.mark.parametrize("action", [
    Action("type", text="hunter2"), Action("key", keys=("a",)), Action("key", keys=("shift", "a")),
    Action("key", keys=("ctrl", "v")), Action("hold_key", keys=("1",), ms=10),
])  # fmt: skip
def test_typing_with_unknown_focus_is_refused(action):
    assert gate.check(action).decision == "deny"
    assert gate.check(action, focused=NOTES, focus_known=True).allowed


def test_the_focused_element_is_reported_whatever_its_role():
    assert describe_node(FakeNode("Pane", "Canvas", (0, 0, 0, 0))).role == "Pane"
    assert describe_node(FakeNode("Custom", "PIN", password=True)).is_password


# ---- stop means stop -----------------------------------------------------------
@pytest.mark.parametrize("how", ["esc", "menu"])
def test_stopping_during_transcription_cancels_the_task(how):
    kill, ran, notes = KillSwitch(), [], []

    class Stt:
        def transcribe(self, _wav):
            if how == "esc":
                kill.on_escape(1.0)
                kill.on_escape(1.2)
            else:
                tray.stop()
            return "delete everything"

    recorder = types.SimpleNamespace(start=lambda: None, stop=lambda: b"")
    tray = TrayController(Config(), kill, recorder=recorder, transcriber=Stt(), run_task=ran.append,
                          notify=notes.append, spawn=lambda fn: fn())  # fmt: skip
    tray.talk_start()
    tray.talk_end()
    assert ran == [] and notes == ["Stopped."] and tray.state == IDLE


def test_the_hook_does_not_wait_for_the_microphone():
    release, events, done = threading.Event(), [], threading.Event()
    worker = SerialWorker()

    def slow_start():
        release.wait(5)
        events.append("start")

    def end():
        events.append("end")
        done.set()

    router = KeyRouter(KillSwitch(), "f9", worker.later(slow_start), worker.later(end))
    router.handle(0x78, True, False, 1.0)
    router.handle(0x78, False, False, 1.1)
    assert events == []  # both returned while the microphone was still opening
    release.set()
    assert done.wait(5) and events == ["start", "end"]


def test_a_long_hold_is_cut_short_and_the_key_let_go():
    sent = []
    backend = DriveBackend(send=sent.extend, should_stop=lambda: len(sent) >= 4)
    with pytest.raises(ActionRefused):
        backend.perform(Action("hold_key", keys=("a",), ms=10_000), ActContext())
    assert sum(e[1] for e in sent if e[0] == "sleep") < 0.5
    assert sent[-1] == ("vk", 65, True)


def test_a_hold_lasts_as_long_as_asked():
    sent = []
    DriveBackend(send=sent.extend).perform(Action("hold_key", keys=("a",), ms=1000), ActContext())
    assert sum(e[1] for e in sent if e[0] == "sleep") == pytest.approx(1.0)


# ---- the agent loop --------------------------------------------------------------
class Yes:
    def __init__(self, then=lambda: None):
        self.prompts, self.then = [], then

    def ask(self, prompt):
        self.prompts.append(prompt)
        self.then()
        return True


def drive(script, **kw):
    sent = []
    model = FakeModel([script])
    Agent(model, DriveBackend(send=sent.extend), observe=lambda: Seen(None, BUTTON), **kw).run("x")
    return sent, model.seen[1].results[0][1]


def test_an_approved_key_is_dropped_if_the_focus_did_not_come_back():
    focus = [NOTES]
    confirm = Yes(then=lambda: focus.__setitem__(0, el("Document", "Terminal")))
    sent, result = drive(r'type "a\nb"', focus_probe=lambda: (focus[0], True), confirmer=confirm)
    assert sent == [] and "moved" in result.message
    assert r"a\nb" in confirm.prompts[0]  # the user saw the text itself


def test_an_approved_key_goes_through_when_the_focus_is_back():
    sent, result = drive("press return", focus_probe=lambda: (NOTES, True), confirmer=Yes())
    assert result.ok and sent


def test_coordinates_without_a_screenshot_are_refused():
    sent, result = drive("click 5 60", confirmer=Yes())
    assert sent == [] and "no screenshot" in result.message


def test_a_click_at_the_cursor_is_checked_through_the_probe():
    seen = Seen(None, build_snapshot([]))
    model = types.SimpleNamespace(name="m", next_actions=lambda obs: [Action("click")])
    sent, asked = [], []
    confirm = types.SimpleNamespace(ask=lambda prompt: asked.append(prompt) or False)
    Agent(model, DriveBackend(send=sent.extend), observe=lambda: seen, cursor_probe=lambda: (5, 5),
          point_probe=at_send, confirmer=confirm, max_steps=1).run("x")  # fmt: skip
    assert sent == [] and 'Button "Send"' in asked[0]


def test_the_control_is_named_rather_than_its_label():
    label = el("Text", "Send")
    verdict = gate.check(Action("click", x=700, y=700), BUTTON, probe=lambda x, y: [label, SEND])
    assert verdict.reason == 'the target is Button "Send"'


def test_the_demo_model_never_acts_for_real():
    for mode in ("background", "drive"):
        with pytest.raises(ValueError, match="only runs in dry-run"):
            runtime.build_agent(Config(mode=mode), KillSwitch(), DenyAll(), consent_live=True)


def test_the_demo_still_runs_from_the_command_line(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "--text", "demo"]) == 0
    assert "would type 18 characters" in capsys.readouterr().out


# ---- line models, console, tray flags ------------------------------------------
def test_a_line_model_is_told_which_line_was_not_understood():
    payloads = []

    def post(_url, _headers, payload):
        payloads.append(payload)
        return {"choices": [{"message": {"content": 'click 1 2\nfocus #x\ntype "secret"'}}]}

    model = OpenAIModel("m", "k", "http://x/v1", post)
    assert [a.kind for a in model.next_actions(Observation("t", "drive"))] == ["click"]
    model.next_actions(Observation("t", "drive"))
    assert "not understood" in payloads[1]["messages"][-1]["content"][0]["text"]


def test_a_key_pressed_before_the_question_does_not_answer_it():
    answers = iter([True, True, None, None, False])
    assert _FreshConsole(5, lambda: next(answers), sleep=lambda s: None).ask("send?") is False


def test_tray_flags(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = []
    fake = types.ModuleType("winfall.tray.app")
    fake.run_tray = lambda config, live_consent: calls.append((config.mode, live_consent)) or 0
    monkeypatch.setitem(sys.modules, "winfall.tray.app", fake)
    assert main(["tray", "--mode", "drive"]) == 2 and calls == []
    assert main(["tray", "--mode", "drive", "--yes-live"]) == 0 and calls == [("drive", True)]
