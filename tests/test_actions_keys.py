import pytest

from winfall.actions import Action, ParseError, parse_line, parse_lines
from winfall.keys import parse_combo


def test_pointer_commands():
    assert parse_line("click 10 20") == Action("click", x=10, y=20)
    assert parse_line("click 10 20 right") == Action("click", x=10, y=20, button="right")
    assert parse_line("double 5 6") == Action("click", x=5, y=6, count=2)
    assert parse_line("drag 1 2 3 4") == Action("drag", x=1, y=2, x2=3, y2=4)
    assert parse_line("scroll 100 200 0 3") == Action("scroll", x=100, y=200, dx=0, dy=3)


def test_text_commands_and_escapes():
    assert parse_line('type "hi \\"there\\"\\nnext"').text == 'hi "there"\nnext'
    assert parse_line(r'type "C:\\Temp\\new.txt"').text == r"C:\Temp\new.txt"
    assert parse_line('set #7 "Jev"') == Action("set_value", element=7, text="Jev")
    assert parse_line('done "all good"') == Action("done", text="all good")


def test_element_commands():
    assert parse_line("invoke #12") == Action("invoke", element=12)
    assert parse_line("toggle #3") == Action("toggle", element=3)
    with pytest.raises(ParseError):
        parse_line("invoke 12")


def test_wait_is_capped():
    assert parse_line("wait 999999").ms == 10_000


@pytest.mark.parametrize("bad", ["launch missiles", "click ten 20", "click 1 2 sideways", 'type hello', "press ctrl+a+b", "press hyper+x"])  # fmt: skip
def test_bad_lines_are_refused(bad):
    with pytest.raises(ParseError):
        parse_line(bad)


def test_parse_lines_stops_at_the_first_line_it_cannot_read():
    actions, errors = parse_lines('```\nclick 1 2\nI will now click.\n\npress Return\n```')
    assert [a.kind for a in actions] == ["click"]
    assert len(errors) == 1


def test_nothing_after_a_malformed_command_runs():
    actions, errors = parse_lines('focus #x\ntype "secret"\npress return')
    assert actions == [] and len(errors) == 1


def test_prose_before_the_first_command_is_skipped():
    actions, errors = parse_lines("Sure, here you go:\nclick 1 2\npress return")
    assert [a.kind for a in actions] == ["click", "key"] and len(errors) == 1


def test_the_plus_key():
    assert parse_combo("+") == ("shift", "=")


def test_combos_are_canonical():
    assert parse_combo("Ctrl+Shift+T") == ("ctrl", "shift", "t")
    assert parse_combo("shift+control+t") == ("ctrl", "shift", "t")
    assert parse_combo("alt+Tab") == ("alt", "tab")
    assert parse_combo("super") == ("win",)
    assert parse_combo("Page_Down") == ("pagedown",)
    assert parse_combo("ctrl++") == ("ctrl", "=")
    assert parse_combo("Return") == ("return",)


def test_unknown_action_kind_is_refused():
    with pytest.raises(ValueError):
        Action("explode")
