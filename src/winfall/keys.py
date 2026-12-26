"""Key names: one canonical spelling, the aliases models use, and Windows
virtual-key codes. Pure data and parsing; nothing here presses a key.

The VK table follows Freefall (MIT), src/freefall/act/windows.py.
"""

from __future__ import annotations

MODIFIERS = ("ctrl", "shift", "alt", "win")

VK: dict[str, int] = {}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK[_ch] = ord(_ch.upper())
for _ch in "0123456789":
    VK[_ch] = ord(_ch)
for _n in range(1, 25):
    VK[f"f{_n}"] = 0x6F + _n
VK.update(
    {
        "=": 0xBB, "-": 0xBD, "[": 0xDB, "]": 0xDD, "'": 0xDE, ";": 0xBA,
        "\\": 0xDC, ",": 0xBC, "/": 0xBF, ".": 0xBE, "`": 0xC0,
        "return": 0x0D, "tab": 0x09, "space": 0x20, "backspace": 0x08,
        "escape": 0x1B, "delete": 0x2E, "insert": 0x2D,
        "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
        "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D,
        "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
        "ctrl": 0xA2, "shift": 0xA0, "alt": 0xA4, "win": 0x5B,
    }
)  # fmt: skip

# Keys that need KEYEVENTF_EXTENDEDKEY.
EXTENDED_VKS = frozenset({0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x5B, 0x5D})

ALIASES = {
    "enter": "return", "kp_enter": "return", "esc": "escape",
    "del": "delete", "forwarddelete": "delete", "ins": "insert",
    "bksp": "backspace", "back_space": "backspace",
    "control": "ctrl", "ctl": "ctrl", "control_l": "ctrl", "control_r": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "shift_l": "shift", "shift_r": "shift", "alt_l": "alt", "alt_r": "alt", "option": "alt",
    "cmd": "win", "super": "win", "super_l": "win", "super_r": "win", "meta": "win", "windows": "win",
    "page_up": "pageup", "pgup": "pageup", "prior": "pageup",
    "page_down": "pagedown", "pgdn": "pagedown", "next": "pagedown",
    "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "caps_lock": "capslock", "print": "printscreen", "prtsc": "printscreen",
    "plus": "=", "minus": "-", "equal": "=", "period": ".", "comma": ",", "slash": "/",
    "backslash": "\\", "semicolon": ";", "apostrophe": "'", "grave": "`",
    "bracketleft": "[", "bracketright": "]", "spacebar": "space",
}  # fmt: skip


def canonical(name: str) -> str:
    key = name.strip().lower()
    key = ALIASES.get(key, key)
    if key not in VK:
        raise ValueError(f"unknown key {name!r}")
    return key


def parse_combo(text: str) -> tuple[str, ...]:
    """'Ctrl+Shift+T' -> ('ctrl', 'shift', 't'). Modifiers first, in a fixed
    order, so two spellings of one combo compare equal."""
    text = text.strip()
    if not text:
        raise ValueError("empty key combo")
    if text == "+":
        return ("shift", "=")  # the + key itself
    parts = text.replace("++", "+plus").split("+")
    keys = [canonical(p) for p in parts]
    mods = [m for m in MODIFIERS if m in keys]
    rest = [k for k in keys if k not in MODIFIERS]
    if len(rest) > 1:
        raise ValueError(f"more than one non-modifier key in {text!r}")
    return tuple(mods + rest)
