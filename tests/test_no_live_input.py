"""The suite cannot reach the real desktop, and the code keeps real input in
one place."""

import re
from pathlib import Path

import pytest

from winfall.act.drive import DriveBackend
from winfall.runtime import make_backend
from winfall.safety.hooks import KeyboardHook, KeyRouter
from winfall.safety.killswitch import KillSwitch
from winfall.win32 import LiveInputDisabled, live_disabled

SRC = Path(__file__).resolve().parents[1] / "src" / "winfall"


def test_the_guard_is_on_for_the_whole_suite():
    assert live_disabled()


def test_real_sendinput_backend_cannot_be_built():
    with pytest.raises(LiveInputDisabled):
        DriveBackend()


def test_keyboard_hook_cannot_be_installed():
    with pytest.raises(LiveInputDisabled):
        KeyboardHook(KeyRouter(KillSwitch())).start()


def test_pywinauto_actions_are_guarded():
    from winfall.uia.pywinauto_backend import PywinautoNode

    node = PywinautoNode(info=None)
    for act in (node.invoke, node.toggle, node.select, node.expand, node.set_focus, lambda: node.set_value("x")):
        with pytest.raises(LiveInputDisabled):
            act()


def test_live_modes_need_consent():
    kill = KillSwitch()
    for mode in ("background", "drive"):
        with pytest.raises(PermissionError):
            make_backend(mode, kill, consent_live=False)
    with pytest.raises(LiveInputDisabled):
        make_backend("drive", kill, consent_live=True)
    assert make_backend("dry-run", kill, consent_live=False).name == "dry-run"


def test_sendinput_and_hooks_live_in_one_file_each():
    """A new call site for real input has to be added on purpose."""
    allowed = {"SendInput": {"act/drive.py"}, "SetWindowsHookExW": {"safety/hooks.py"}}
    for symbol, files in allowed.items():
        users = {
            p.relative_to(SRC).as_posix()
            for p in SRC.rglob("*.py")
            if re.search(rf"\.{symbol}\b", p.read_text(encoding="utf-8"))
        }
        assert users <= files, f"{symbol} used outside {files}: {users - files}"
