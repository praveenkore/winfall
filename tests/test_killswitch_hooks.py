from winfall.keys import VK
from winfall.safety.hooks import WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, KeyRouter, key_event
from winfall.safety.killswitch import KillSwitch
from winfall.win32 import OUR_TAG

ESC = 0x1B


def tap(router, vk, t, ours=False):
    router.handle(vk, True, ours, t)
    router.handle(vk, False, ours, t + 0.01)


def test_esc_twice_within_the_window_stops():
    kill = KillSwitch(window_s=1.0)
    router = KeyRouter(kill)
    tap(router, ESC, 10.0)
    assert not kill.stopped
    tap(router, ESC, 10.6)
    assert kill.stopped and kill.reason == "Esc pressed twice"


def test_esc_twice_too_slowly_does_not_stop():
    kill = KillSwitch(window_s=1.0)
    router = KeyRouter(kill)
    tap(router, ESC, 10.0)
    tap(router, ESC, 11.5)
    assert not kill.stopped
    tap(router, ESC, 12.0)  # but this one pairs with the second
    assert kill.stopped


def test_a_held_esc_auto_repeating_counts_once():
    kill = KillSwitch()
    router = KeyRouter(kill)
    for i in range(5):
        router.handle(ESC, True, False, 10.0 + i * 0.03)  # key-down repeats, no key-up
    assert not kill.stopped


def test_the_agents_own_esc_never_stops_it():
    kill = KillSwitch()
    router = KeyRouter(kill)
    tap(router, ESC, 1.0, ours=True)
    tap(router, ESC, 1.2, ours=True)
    assert not kill.stopped


def test_reset_arms_the_switch_again():
    kill = KillSwitch()
    kill.trigger("test")
    kill.reset()
    assert not kill.stopped and kill.reason is None


def test_push_to_talk_starts_on_the_full_combo_and_ends_on_release():
    events = []
    router = KeyRouter(KillSwitch(), "ctrl+alt+space", lambda: events.append("start"), lambda: events.append("end"))
    router.handle(0xA2, True, False, 1.0)  # left ctrl
    router.handle(0xA5, True, False, 1.1)  # right alt
    assert events == []
    router.handle(VK["space"], True, False, 1.2)
    router.handle(VK["space"], True, False, 1.3)  # auto-repeat
    assert events == ["start"]
    router.handle(0xA5, False, False, 2.0)  # letting go of any key of the combo ends it
    assert events == ["start", "end"]
    router.handle(VK["space"], False, False, 2.1)
    assert events == ["start", "end"]


def test_injected_keys_cannot_press_the_hotkey():
    events = []
    router = KeyRouter(KillSwitch(), "f9", lambda: events.append("start"))
    router.handle(VK["f9"], True, True, 1.0)
    assert events == []


def test_key_event_reads_the_hook_message():
    assert key_event(WM_KEYDOWN, ESC, 0) == (ESC, True, False)
    assert key_event(WM_SYSKEYDOWN, 0x12, 0) == (0x12, True, False)
    assert key_event(WM_KEYUP, ESC, OUR_TAG) == (ESC, False, True)
    assert key_event(0x0200, 0, 0) is None  # a mouse message
