from conftest import FakeNode

from winfall.uia.tree import build_snapshot


def test_table_lists_actionable_elements_in_order(login_window):
    snapshot, _nodes, ids = login_window
    assert [e.name for e in snapshot.elements] == [
        "User name", "Password", "Sign in", "Delete account", "Remember me", "Search", "Row",
    ]  # fmt: skip
    assert snapshot.by_id(ids["user"]).value == "pravin"
    assert snapshot.by_id(ids["ok"]).patterns == ("invoke",)


def test_password_value_is_never_read_and_nothing_under_it_is_walked(login_window):
    snapshot, nodes, ids = login_window
    secret = snapshot.by_id(ids["secret"])
    assert secret.is_password and secret.value is None and secret.patterns == ()
    assert nodes["secret"].value_reads == 0  # not read and discarded: never read
    assert "Reveal" not in [e.name for e in snapshot.elements]
    assert "hunter2" not in snapshot.to_prompt()
    assert "password field" in snapshot.to_prompt()


def test_password_rects_are_reported_for_masking(login_window):
    snapshot, _nodes, _ids = login_window
    assert snapshot.password_rects() == [(100, 150, 400, 180)]


def test_at_point_returns_the_smallest_element():
    inner = FakeNode("Button", "Inner", (10, 10, 20, 20))
    outer = FakeNode("ListItem", "Outer", (0, 0, 100, 100), children=[inner])
    snapshot = build_snapshot([outer])
    assert snapshot.at_point(15, 15).name == "Inner"
    assert snapshot.at_point(50, 50).name == "Outer"
    assert snapshot.at_point(500, 500) is None


def test_invisible_and_empty_elements_are_skipped():
    root = FakeNode("Window", children=[
        FakeNode("Button", "Hidden", visible=False),
        FakeNode("Button", "Zero", (5, 5, 5, 5)),
        FakeNode("Button", "Shown"),
    ])  # fmt: skip
    assert [e.name for e in build_snapshot([root]).elements] == ["Shown"]


def test_the_table_is_capped():
    root = FakeNode("Window", children=[FakeNode("Button", f"b{i}") for i in range(20)])
    snapshot = build_snapshot([root], limit=5)
    assert len(snapshot.elements) == 5 and snapshot.truncated
    assert "more elements not listed" in snapshot.to_prompt()
