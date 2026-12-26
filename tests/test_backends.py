"""Background (UI Automation patterns) and drive (SendInput plan) with fakes.
The drive tests give DriveBackend a recording `send`, so no event leaves the
process."""

import pytest

from winfall.act.base import ActContext, ActionRefused, DryRunBackend, NeedsDrive
from winfall.act.background import BackgroundBackend
from winfall.act.drive import BUTTON_DOWN, BUTTON_UP, MOUSEEVENTF_WHEEL, TYPE_GAP_S, DriveBackend, plan
from winfall.actions import Action, parse_line
from winfall.capture.mapping import Mapping
from winfall.keys import VK


# ---- dry run -----------------------------------------------------------------
def test_dry_run_records_and_touches_nothing(login_window):
    snapshot, nodes, ids = login_window
    backend = DryRunBackend()
    out = backend.perform(Action("invoke", element=ids["ok"]), ActContext(None, snapshot))
    assert out.startswith("dry run: would invoke")
    assert all(n.calls == [] for n in nodes.values())


def test_dry_run_log_never_holds_typed_text():
    backend = DryRunBackend()
    backend.perform(Action("type", text="my secret note"), ActContext())
    assert backend.log == ["would type 14 characters"]


# ---- background --------------------------------------------------------------
def test_invoke_and_set_value_use_patterns(login_window):
    snapshot, nodes, ids = login_window
    ctx, backend = ActContext(None, snapshot), BackgroundBackend()
    backend.perform(Action("invoke", element=ids["ok"]), ctx)
    backend.perform(Action("set_value", element=ids["user"], text="walid"), ctx)
    backend.perform(Action("toggle", element=ids["remember"]), ctx)
    backend.perform(Action("focus", element=ids["search"]), ctx)
    assert nodes["ok"].calls == ["invoke"]
    assert nodes["user"].calls == [("set_value", "walid")]
    assert nodes["remember"].calls == ["toggle"]
    assert nodes["search"].calls == ["focus"]


def test_a_click_is_resolved_to_the_element_under_it(login_window):
    snapshot, nodes, _ids = login_window
    half = Mapping(400, 300, 0, 0, 800, 600)
    BackgroundBackend().perform(Action("click", x=75, y=107), ActContext(half, snapshot))  # -> (151, 215)
    assert nodes["ok"].calls == ["invoke"]


def test_background_refuses_password_fields_even_if_the_table_is_stale(login_window):
    snapshot, nodes, ids = login_window
    backend, ctx = BackgroundBackend(), ActContext(None, snapshot)
    with pytest.raises(ActionRefused):
        backend.perform(Action("set_value", element=ids["secret"], text="x"), ctx)
    nodes["user"]._password = True  # became a password field after the table was read
    with pytest.raises(ActionRefused):
        backend.perform(Action("set_value", element=ids["user"], text="x"), ctx)
    assert nodes["secret"].calls == [] and nodes["user"].calls == []


@pytest.mark.parametrize("line", ['type "hello"', "press ctrl+s", "move 5 5", "drag 1 1 9 9", "scroll 5 5 0 3",
                                  "click 5 5 right", "click 790 590"])  # fmt: skip
def test_background_never_falls_back_to_real_input(login_window, line):
    snapshot, nodes, _ids = login_window
    with pytest.raises(NeedsDrive):
        BackgroundBackend().perform(parse_line(line), ActContext(None, snapshot))
    assert all(n.calls == [] for n in nodes.values())


def test_background_says_so_when_an_element_has_no_pattern(login_window):
    snapshot, _nodes, ids = login_window
    with pytest.raises(NeedsDrive):
        BackgroundBackend().perform(Action("invoke", element=ids["plain"]), ActContext(None, snapshot))


# ---- drive: the event plan -----------------------------------------------------
def test_click_moves_then_presses_and_releases():
    m = Mapping(960, 540, 0, 0, 1920, 1080)
    events = plan(Action("click", x=100, y=50), ActContext(m))
    assert events == [("move", 201, 101), ("button", BUTTON_DOWN["left"]), ("button", BUTTON_UP["left"])]


def test_modifier_click_holds_and_releases_the_modifier():
    events = plan(Action("click", x=1, y=1, modifiers=("shift",)), ActContext())
    assert events[0] == ("vk", VK["shift"], False) and events[-1] == ("vk", VK["shift"], True)


def test_combo_presses_in_order_and_releases_in_reverse():
    assert plan(parse_line("press ctrl+shift+t"), ActContext()) == [
        ("vk", VK["ctrl"], False), ("vk", VK["shift"], False), ("vk", VK["t"], False),
        ("vk", VK["t"], True), ("vk", VK["shift"], True), ("vk", VK["ctrl"], True),
    ]  # fmt: skip


def test_typing_is_paced_one_character_at_a_time():
    events = plan(Action("type", text="ab\n"), ActContext())
    assert events == [
        ("char", ord("a"), False), ("char", ord("a"), True), ("sleep", TYPE_GAP_S),
        ("char", ord("b"), False), ("char", ord("b"), True), ("sleep", TYPE_GAP_S),
        ("vk", VK["return"], False), ("vk", VK["return"], True),
    ]  # fmt: skip


def test_an_emoji_goes_as_one_surrogate_pair():
    events = plan(Action("type", text="\U0001F600"), ActContext())
    assert [e[1] for e in events] == [0xD83D, 0xD83D, 0xDE00, 0xDE00]


def test_scroll_down_is_a_negative_wheel_delta():
    assert ("wheel", MOUSEEVENTF_WHEEL, -360) in plan(parse_line("scroll 5 5 0 3"), ActContext())


def test_overlong_text_is_refused():
    with pytest.raises(ActionRefused):
        plan(Action("type", text="x" * 1001), ActContext())


def test_drive_element_actions_click_the_centre_and_skip_password_fields(login_window):
    snapshot, _nodes, ids = login_window
    ctx = ActContext(None, snapshot)
    assert plan(Action("invoke", element=ids["ok"]), ctx)[0] == ("move", 150, 215)
    with pytest.raises(ActionRefused):
        plan(Action("invoke", element=ids["secret"]), ctx)


# ---- drive: the backend with a recording sender ------------------------------
def test_backend_sends_the_plan_through_the_injected_sender():
    sent = []
    DriveBackend(send=sent.extend).perform(parse_line("press ctrl+s"), ActContext())
    assert sent == plan(parse_line("press ctrl+s"), ActContext())


def test_held_keys_and_buttons_are_released_on_stop():
    sent = []
    backend = DriveBackend(send=sent.extend)
    backend.perform(Action("mouse_down", x=5, y=5), ActContext())
    sent.clear()
    backend.release_all()
    assert sent == [("button", BUTTON_UP["left"])]
    backend.release_all()
    assert sent == [("button", BUTTON_UP["left"])]  # nothing held any more


def test_the_kill_switch_stops_typing_mid_word_and_lets_go():
    sent = []
    backend = DriveBackend(send=sent.extend, should_stop=lambda: len(sent) >= 3)
    with pytest.raises(ActionRefused):
        backend.perform(parse_line("press ctrl+shift+t"), ActContext())
    # ctrl, shift and t went down; all three come back up, nothing else is sent.
    assert sent[:3] == [("vk", VK["ctrl"], False), ("vk", VK["shift"], False), ("vk", VK["t"], False)]
    assert sorted(sent[3:]) == sorted([("vk", VK["t"], True), ("vk", VK["shift"], True), ("vk", VK["ctrl"], True)])


def test_a_failing_send_releases_what_is_down():
    sent = []

    def send(events):
        if events[0] == ("vk", VK["s"], False):
            raise OSError(5, "blocked")
        sent.extend(events)

    backend = DriveBackend(send=send)
    with pytest.raises(OSError):
        backend.perform(parse_line("press ctrl+s"), ActContext())
    assert ("vk", VK["ctrl"], True) in sent


# ---- background: the target app taking the foreground -------------------------
# Seen live: a WPF window brings itself to the front on Invoke, SetValue and
# Toggle, and Windows will not let winfall hand the foreground back.
def test_background_says_when_an_action_brought_its_window_to_the_front(login_window):
    snapshot, nodes, ids = login_window
    handles = iter([100, 200])  # before, after
    backend = BackgroundBackend(foreground=lambda: next(handles))
    out = backend.perform(Action("invoke", element=ids["ok"]), ActContext(None, snapshot))
    assert out.endswith("brought its window to the front, so your keys now go to it)")
    assert nodes["ok"].calls == ["invoke"]


@pytest.mark.parametrize("handles", [[100, 100], [0, 200], [100, 0]])
def test_background_adds_no_note_when_the_foreground_is_unchanged_or_unknown(login_window, handles):
    snapshot, _, ids = login_window
    it = iter(handles)
    out = BackgroundBackend(foreground=lambda: next(it)).perform(
        Action("invoke", element=ids["ok"]), ActContext(None, snapshot))
    assert "front" not in out


def test_live_background_backend_watches_the_foreground(monkeypatch):
    import winfall.capture.displays as displays
    from winfall.runtime import make_backend
    from winfall.safety.killswitch import KillSwitch

    monkeypatch.setattr(displays, "foreground_window", lambda: 42)
    backend = make_backend("background", KillSwitch(), consent_live=True)
    assert backend._foreground() == 42
