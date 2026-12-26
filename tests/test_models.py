"""Model adapters with a fake client / fake HTTP. Nothing reaches a network."""

from types import SimpleNamespace as NS

import pytest

from winfall.actions import Action
from winfall.config import Config
from winfall.models import make_model
from winfall.models.anthropic_cu import NOT_EXECUTED, TOOLS, AnthropicComputerUse, to_action
from winfall.models.base import ModelError, Observation
from winfall.models.lines import GeminiModel, OllamaModel, OpenAIModel
from winfall.types import ActionResult, Display, Frame

FRAME = Frame(b"\xff\xd8jpeg", 1280, 720, Display(1, 0, 0, 2560, 1440))


def obs(**kw):
    return Observation(task="open notepad", mode="dry-run", frame=FRAME, elements='#1 Button "OK" [invoke]', **kw)


# ---- Claude computer use -----------------------------------------------------
def use(id, name, input, toolset="computer"):
    return NS(type="tool_use", id=id, name=name, input=input, toolset_name=toolset)


class FakeClient:
    """Stands in for anthropic.Anthropic(): returns queued responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        create = lambda **kw: (self.requests.append(kw), self.responses.pop(0))[1]  # noqa: E731
        self.messages = NS(create=create)
        self.beta = NS(messages=NS(create=create))


def test_toolset_request_shape():
    client = FakeClient(NS(stop_reason="end_turn", content=[NS(type="text", text="Nothing to do.")]))
    model = AnthropicComputerUse("claude-opus-5-6", client=client)
    assert model.next_actions(obs()) == [Action("done", text="Nothing to do.")]
    (req,) = client.requests
    assert req["model"] == "claude-opus-5-6" and req["tools"] is TOOLS
    assert TOOLS[0]["type"] == "computer_toolset_20260801" and "name" not in TOOLS[0]
    assert req["thinking"] == {"type": "adaptive"} and req["output_config"] == {"effort": "medium"}
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    first = req["messages"][0]["content"]
    assert first[0]["type"] == "image" and first[0]["source"]["media_type"] == "image/jpeg"
    assert "open notepad" in first[1]["text"]


def test_fallbacks_can_be_turned_off():
    client = FakeClient(NS(stop_reason="end_turn", content=[]))
    AnthropicComputerUse("claude-opus-5-6", fallbacks=False, client=client).next_actions(obs())
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


def test_member_calls_become_actions_and_every_call_is_answered():
    batch = NS(stop_reason="tool_use", content=[
        NS(type="thinking", thinking="", signature="sig"),
        use("t1", "left_click", {"coordinate": [640, 60]}),
        use("t2", "type", {"text": "cats"}),
        use("t3", "ui_element", {"action": "invoke", "id": 1}, toolset=None),
        use("t4", "screenshot", {}),
    ])  # fmt: skip
    client = FakeClient(batch, NS(stop_reason="end_turn", content=[NS(type="text", text="Done.")]))
    model = AnthropicComputerUse("claude-opus-5-6", client=client)
    actions = model.next_actions(obs())
    assert actions == [
        Action("click", x=640, y=60, call_id="t1"),
        Action("type", text="cats", call_id="t2"),
        Action("invoke", element=1, call_id="t3"),
        Action("screenshot", call_id="t4"),
    ]
    # The click worked, the typing was refused, so the rest never ran.
    results = [(actions[0], ActionResult(True, "OK")), (actions[1], ActionResult(False, "refused by the safety gate"))]
    assert model.next_actions(obs(results=results)) == [Action("done", text="Done.")]

    second = client.requests[1]["messages"]
    assert second[1] == {"role": "assistant", "content": batch.content}  # thinking goes back unchanged
    r1, r2, r3, r4 = second[2]["content"]
    assert [r["tool_use_id"] for r in (r1, r2, r3, r4)] == ["t1", "t2", "t3", "t4"]
    assert r1["toolset_name"] == r2["toolset_name"] == r4["toolset_name"] == "computer"
    assert "toolset_name" not in r3  # a custom tool, not a toolset member
    assert "is_error" not in r1
    assert r2["is_error"] and "safety gate" in r2["content"]
    assert r3 == {"type": "tool_result", "tool_use_id": "t3", "is_error": True, "content": NOT_EXECUTED}
    assert r4["content"] == NOT_EXECUTED


def test_a_successful_batch_ends_with_the_screenshot_and_the_table():
    batch = NS(stop_reason="tool_use", content=[use("t1", "key", {"text": "ctrl+s"}), use("t2", "screenshot", {})])
    client = FakeClient(batch, NS(stop_reason="end_turn", content=[]))
    model = AnthropicComputerUse("claude-opus-5-6", client=client)
    actions = model.next_actions(obs())
    model.next_actions(obs(results=[(a, ActionResult(True, "OK")) for a in actions]))
    _, shot = client.requests[1]["messages"][2]["content"]
    assert [b["type"] for b in shot["content"]] == ["image", "text"]
    assert shot["content"][1]["text"].startswith("Element table")


def test_a_malformed_call_is_answered_as_an_error_not_run():
    batch = NS(stop_reason="tool_use", content=[use("t1", "zoom", {"region": [0, 0, 9, 9]}), use("t2", "type", {"text": "x"})])
    client = FakeClient(batch, NS(stop_reason="end_turn", content=[]))
    model = AnthropicComputerUse("claude-opus-5-6", client=client)
    assert model.next_actions(obs()) == []
    model.next_actions(obs())
    r1, r2 = client.requests[1]["messages"][2]["content"]
    assert r1["is_error"] and "not implemented" in r1["content"]
    assert r2["content"] == NOT_EXECUTED


def test_refusal_ends_the_task():
    client = FakeClient(NS(stop_reason="refusal", content=[]))
    (action,) = AnthropicComputerUse("claude-opus-5-6", client=client).next_actions(obs())
    assert action.kind == "done" and "declined" in action.text


def test_member_translation():
    assert to_action("double_click", "computer", {"coordinate": [5, 6]}, "a") == Action("click", x=5, y=6, count=2, call_id="a")
    assert to_action("left_click", "computer", {"coordinate": [5, 6], "text": "ctrl+shift"}, "a").modifiers == ("ctrl", "shift")
    assert to_action("left_click", "computer", {}, "a") == Action("click", call_id="a")  # at the cursor
    assert to_action("scroll", "computer", {"scroll_direction": "down", "scroll_amount": 3, "coordinate": [1, 2]}, "a") \
        == Action("scroll", x=1, y=2, dy=3, call_id="a")
    assert to_action("key", "computer", {"text": "Tab", "repeat": 4}, "a") == Action("key", keys=("tab",), count=4, call_id="a")
    assert to_action("key", "computer", {"text": "alt+Tab"}, "a").keys == ("alt", "tab")
    assert to_action("wait", "computer", {"duration": 300}, "a").ms == 10_000
    assert to_action("left_click_drag", "computer", {"start_coordinate": [1, 2], "coordinate": [3, 4]}, "a") \
        == Action("drag", x=1, y=2, x2=3, y2=4, call_id="a")
    with pytest.raises(ValueError):
        to_action("left_click", None, {"coordinate": [1, 1]}, "a")  # a member name without the toolset marker
    with pytest.raises(ValueError):
        to_action("ui_element", None, {"action": "set_value", "id": 1}, "a")


# ---- line-grammar models -----------------------------------------------------
def recorder(reply):
    calls = []

    def post(url, headers, payload):
        calls.append((url, headers, payload))
        return reply

    return post, calls


def test_openai_payload_and_parse():
    post, calls = recorder({"choices": [{"message": {"content": 'click 10 20\ndone "ok"'}}]})
    model = OpenAIModel("some-vision-model", "sk-test", "https://api.openai.com/v1", post)
    assert [a.kind for a in model.next_actions(obs())] == ["click", "done"]
    url, headers, payload = calls[0]
    assert url == "https://api.openai.com/v1/chat/completions" and headers["authorization"] == "Bearer sk-test"
    assert payload["messages"][0]["role"] == "system" and "invoke #N" in payload["messages"][0]["content"]
    text, image = payload["messages"][-1]["content"]
    assert "open notepad" in text["text"] and '#1 Button "OK"' in text["text"]
    assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_history_is_text_only():
    post, calls = recorder({"choices": [{"message": {"content": "click 1 2"}}]})
    model = OpenAIModel("m", "k", "http://x/v1", post)
    model.next_actions(obs())
    model.next_actions(obs())
    earlier = calls[1][2]["messages"][1:-1]
    assert [m["role"] for m in earlier] == ["user", "assistant"]
    assert all(isinstance(m["content"], str) for m in earlier)  # no old screenshots resent


def test_gemini_key_goes_in_a_header_never_the_url():
    post, calls = recorder({"candidates": [{"content": {"parts": [{"text": "press ctrl+l"}]}}]})
    model = GeminiModel("some-gemini-model", "g-key", "https://generativelanguage.googleapis.com/v1beta", post)
    assert model.next_actions(obs())[0].keys == ("ctrl", "l")
    url, headers, payload = calls[0]
    assert "g-key" not in url and headers == {"x-goog-api-key": "g-key"}
    assert payload["contents"][-1]["parts"][1]["inline_data"]["mime_type"] == "image/jpeg"


def test_ollama_is_local_and_needs_no_key():
    post, calls = recorder({"message": {"content": "invoke #1"}})
    model = OllamaModel("llava", "http://127.0.0.1:11434", post)
    assert model.next_actions(obs()) == [Action("invoke", element=1)]
    url, headers, payload = calls[0]
    assert url == "http://127.0.0.1:11434/api/chat" and headers == {} and payload["stream"] is False
    assert payload["messages"][-1]["images"] == [FRAME.b64()]


def test_prose_instead_of_commands_ends_the_task():
    post, _ = recorder({"choices": [{"message": {"content": "Sure! I will click the button."}}]})
    (action,) = OpenAIModel("m", "k", "http://x/v1", post).next_actions(obs())
    assert action.kind == "done" and "no usable command" in action.text


def test_missing_key_and_bad_shapes_raise_without_leaking():
    with pytest.raises(ModelError):
        OpenAIModel("m", None, "http://x/v1", recorder({})[0]).next_actions(obs())
    with pytest.raises(ModelError) as e:
        OpenAIModel("m", "sk-secret", "http://x/v1", recorder({"error": "nope"})[0]).next_actions(obs())
    assert "sk-secret" not in str(e.value)


def test_registry():
    config = Config()
    assert make_model("fake:demo", config).name == "fake:demo"
    assert make_model("anthropic:claude-opus-5-6", config).name == "anthropic:claude-opus-5-6"
    assert make_model("ollama:llava", config).name == "ollama:llava"
    assert make_model("openai:gpt-x", config).name == "openai:gpt-x"
    assert make_model("gemini:g", config).name == "gemini:g"
    for bad in ("claude", "grok:1", "openai:"):
        with pytest.raises(ValueError):
            make_model(bad, config)
