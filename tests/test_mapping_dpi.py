"""Coordinates across scaled and multi-monitor layouts. Pure math: the
process is per-monitor DPI aware, so everything is physical pixels."""

from winfall.act.drive import normalize_absolute
from winfall.capture.displays import display_for_point
from winfall.capture.mapping import Mapping, fit_size
from winfall.types import Display, Frame


def test_fit_size_never_upscales_and_keeps_aspect():
    assert fit_size(1280, 720, 1568) == (1280, 720)
    assert fit_size(3840, 2160, 1568) == (1568, 882)
    w, h = fit_size(5120, 1440, 1568)
    assert w == 1568 and abs(w / h - 5120 / 1440) < 0.01


def test_screenshot_pixels_map_to_screen_pixels_on_a_4k_display():
    d = Display(1, 0, 0, 3840, 2160, scale_pct=150)
    m = Mapping.for_frame(Frame(b"", 1568, 882, d))
    assert m.to_screen(0, 0) == (1, 1)
    assert m.to_screen(784, 441) == (1921, 1081)  # the centre lands on the centre
    assert m.to_screen(99999, 99999) == (3838, 2158)  # clamped inside the display


def test_a_monitor_left_of_the_primary_has_negative_coordinates():
    left = Display(2, -2560, -200, 2560, 1440, primary=False)
    m = Mapping.for_frame(Frame(b"", 1280, 720, left))
    sx, sy = m.to_screen(640, 360)
    assert (sx, sy) == (-1279, 521)
    assert m.to_shot(sx, sy) == (640, 360)  # and back
    assert m.to_shot(10, 10) is None  # a point on the primary is not on this frame


def test_rect_to_shot_clips_to_the_display():
    m = Mapping(960, 540, 0, 0, 1920, 1080)
    assert m.rect_to_shot((100, 100, 300, 200)) == (50, 50, 150, 100)
    assert m.rect_to_shot((1900, 1000, 2500, 1500)) == (950, 500, 960, 540)
    assert m.rect_to_shot((2000, 0, 2100, 50)) is None


def test_sendinput_absolute_covers_the_whole_virtual_desktop():
    # Two monitors: 2560x1440 at (-2560, 0) and 1920x1080 at (0, 0).
    desk = (-2560, 0, 4480, 1440)
    assert normalize_absolute(-2560, 0, *desk) == (0, 0)
    assert normalize_absolute(1919, 1439, *desk) == (65535, 65535)
    x, _ = normalize_absolute(0, 0, *desk)
    assert abs(x - 65535 * 2560 / 4479) <= 1
    assert normalize_absolute(99999, -5, *desk) == (65535, 0)  # clamped


def test_display_for_point_picks_the_right_monitor():
    primary = Display(1, 0, 0, 1920, 1080)
    left = Display(2, -2560, 0, 2560, 1440, primary=False)
    assert display_for_point([primary, left], -100, 700) is left
    assert display_for_point([primary, left], 100, 100) is primary
    assert display_for_point([primary, left], 9999, 9999) is primary  # off-screen: the primary
