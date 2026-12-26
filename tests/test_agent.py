"""The whole loop with a scripted model and fake desktop."""

from winfall.act.background import BackgroundBackend
from winfall.act.base import DryRunBackend
from winfall.act.drive import DriveBackend
from winfall.agent import Agent, Seen
from winfall.models.fake import FakeModel
from winfall.runtime import DEMO_FIELD
from winfall.safety.killswitch import KillSwitch


class Confirm:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.answer


def test_default_demo_runs_dry_and_finishes():
    backend = DryRunBackend()
    result = Agent(FakeModel(), backend, observe=Seen, focus_probe=lambda: (DEMO_FIELD, True)).run("show me a dry run")
    assert result.status == "done" and result.summary == "demo finished"
    assert backend.log == ["would left click (400, 300)", "would type 18 characters", "would press ctrl+s",
                           "would scroll (400, 300) by (0, 3)"]  # fmt: skip


def test_dry_run_reports_what_it_would_confirm_without_blocking(login_window):
    snapshot, nodes, ids = login_window
    said, confirm = [], Confirm(False)
    agent = Agent(FakeModel([f"invoke #{ids['delete']}"]), DryRunBackend(), observe=lambda: Seen(None, snapshot),
                  confirmer=confirm, say=said.append)  # fmt: skip
    assert agent.run("delete my account").status == "done"
    assert confirm.asked == [] and "would ask to confirm" in said[0]
    assert nodes["delete"].calls == []


def test_background_mode_end_to_end(login_window):
    snapshot, nodes, ids = login_window
    script = [f'set #{ids["user"]} "walid"\ntoggle #{ids["remember"]}', f"invoke #{ids['ok']}", 'done "signed in"']
    confirm = Confirm(True)
    agent = Agent(FakeModel(script), BackgroundBackend(), observe=lambda: Seen(None, snapshot), confirmer=confirm)
    result = agent.run("sign in as walid")
    assert result.status == "done"
    assert nodes["user"].calls == [("set_value", "walid")] and nodes["remember"].calls == ["toggle"]
    assert nodes["ok"].calls == ["invoke"]
    assert len(confirm.asked) == 1 and "Sign in" in confirm.asked[0]  # "sign" is a risky word


def test_an_unconfirmed_action_does_not_run_and_ends_the_batch(login_window):
    snapshot, nodes, ids = login_window
    model = FakeModel([f"invoke #{ids['delete']}\ntoggle #{ids['remember']}"])
    agent = Agent(model, BackgroundBackend(), observe=lambda: Seen(None, snapshot), confirmer=Confirm(False))
    agent.run("delete it")
    assert nodes["delete"].calls == [] and nodes["remember"].calls == []
    (action, result), = model.seen[1].results  # the model is told, and only about what ran
    assert not result.ok and "did not confirm" in result.message


def test_password_field_is_refused_and_the_model_is_told(login_window):
    snapshot, nodes, ids = login_window
    model = FakeModel([f'set #{ids["secret"]} "hunter2"'])
    Agent(model, BackgroundBackend(), observe=lambda: Seen(None, snapshot), confirmer=Confirm(True)).run("log in")
    assert nodes["secret"].calls == []
    assert "password field" in model.seen[1].results[0][1].message


def test_typing_is_refused_when_a_password_field_has_focus(login_window):
    snapshot, _nodes, ids = login_window
    sent = []
    agent = Agent(FakeModel(['type "hunter2"']), DriveBackend(send=sent.extend), observe=lambda: Seen(None, snapshot),
                  focus_probe=lambda: (snapshot.by_id(ids["secret"]), True))  # fmt: skip
    agent.run("log in")
    assert sent == []


def test_kill_switch_stops_before_the_next_action(login_window):
    snapshot, nodes, ids = login_window
    kill = KillSwitch()

    class StopAfterFirst(BackgroundBackend):
        def perform(self, action, ctx):
            out = super().perform(action, ctx)
            kill.on_escape(1.0)
            kill.on_escape(1.3)
            return out

    model = FakeModel([f"toggle #{ids['remember']}\ninvoke #{ids['ok']}"])
    result = Agent(model, StopAfterFirst(), observe=lambda: Seen(None, snapshot), kill=kill,
                   confirmer=Confirm(True)).run("x")  # fmt: skip
    assert result.status == "stopped" and result.summary == "Esc pressed twice"
    assert nodes["remember"].calls == ["toggle"] and nodes["ok"].calls == []


def test_a_thrown_switch_means_nothing_runs_at_all():
    kill = KillSwitch()
    kill.trigger("stopped from the tray menu")
    model = FakeModel()
    assert Agent(model, DryRunBackend(), observe=Seen, kill=kill).run("x").status == "stopped"
    assert model.seen == []


def test_held_input_is_released_when_the_run_ends():
    sent = []
    Agent(FakeModel(["click 5 5"]), DriveBackend(send=sent.extend), observe=Seen).run("x")

    class Holds(DriveBackend):
        released = False

        def release_all(self):
            Holds.released = True

    Agent(FakeModel([]), Holds(send=sent.extend), observe=Seen).run("x")
    assert Holds.released


def test_max_steps_bounds_a_model_that_never_finishes():
    class Forever:
        name = "forever"

        def next_actions(self, obs):
            from winfall.actions import Action

            return [Action("wait", ms=1)]

    result = Agent(Forever(), DryRunBackend(), observe=Seen, max_steps=4).run("x")
    assert result.status == "max_steps" and result.steps == 4


def test_a_model_error_ends_the_run_cleanly():
    class Broken:
        name = "broken"

        def next_actions(self, obs):
            raise RuntimeError("HTTP 500")

    result = Agent(Broken(), DryRunBackend(), observe=Seen).run("x")
    assert result.status == "error" and "HTTP 500" in result.summary
