"""Claude computer use through the official Anthropic SDK.

Uses the `computer_toolset_20260801` client toolset (no beta header, no
display size: coordinates are in the pixel space of the screenshots we
return) plus one custom tool, `ui_element`, for acting on the UI Automation
table by id. The loop is manual because every action passes the safety gate
and may wait for the user's confirmation before it runs.

Each `tool_use` block becomes exactly one Action carrying the block's id;
the next observation answers every block, in order, in one user message.
"""

from __future__ import annotations

from typing import Any

from ..actions import MAX_WAIT_MS, Action
from ..keys import parse_combo
from ..prompt import computer_use_system
from .base import ModelError, Observation

NOT_EXECUTED = "Not executed: an earlier computer action in this turn failed."
FALLBACK_BETA = "server-side-fallback-2026-07-01"

UI_ELEMENT_TOOL = {
    "name": "ui_element",
    "description": (
        "Act on one element of the accessibility element table by its id, without moving the pointer. "
        "invoke presses a button, link, menu item or list item; set_value replaces the text of a field "
        "(needs `text`); toggle flips a checkbox; focus gives it keyboard focus. Prefer this over clicking "
        "coordinates whenever the table lists the target. Password fields cannot be used."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["invoke", "set_value", "toggle", "focus"]},
            "id": {"type": "integer", "description": "The element's #id in the latest table."},
            "text": {"type": "string", "description": "The new text, for set_value."},
        },
        "required": ["action", "id"],
    },
}

# zoom is withheld: this scaffold does not produce zoom images.
TOOLS = [{"type": "computer_toolset_20260801", "configs": {"zoom": {"enabled": False}}}, UI_ELEMENT_TOOL]

_CLICKS = {
    "left_click": ("left", 1),
    "right_click": ("right", 1),
    "middle_click": ("middle", 1),
    "double_click": ("left", 2),
    "triple_click": ("left", 3),
}
_SCROLL = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def _xy(value: Any) -> tuple[float | None, float | None]:
    if value is None:
        return None, None
    x, y = value
    return float(x), float(y)


def to_action(name: str, toolset: str | None, data: dict, call_id: str) -> Action:
    """One tool_use block -> one Action. Raises ValueError on anything this
    scaffold does not implement or on malformed input."""
    if toolset is None and name == "ui_element":
        kind = data["action"]
        if kind not in ("invoke", "set_value", "toggle", "focus"):
            raise ValueError(f"unknown ui_element action {kind!r}")
        if kind == "set_value" and not isinstance(data.get("text"), str):
            raise ValueError("set_value needs text")
        return Action(kind, element=int(data["id"]), text=data.get("text"), call_id=call_id)
    if toolset != "computer":
        raise ValueError(f"unknown tool {name!r}")
    mods: tuple[str, ...] = ()
    if (name in _CLICKS or name in ("scroll", "left_click_drag")) and data.get("text"):
        mods = parse_combo(data["text"])  # modifier keys held during the click or scroll
    if name in _CLICKS:
        button, count = _CLICKS[name]
        x, y = _xy(data.get("coordinate"))
        return Action("click", x=x, y=y, button=button, count=count, modifiers=mods, call_id=call_id)
    if name == "left_click_drag":
        x, y = _xy(data["start_coordinate"])
        x2, y2 = _xy(data["coordinate"])
        return Action("drag", x=x, y=y, x2=x2, y2=y2, modifiers=mods, call_id=call_id)
    if name == "mouse_move":
        x, y = _xy(data["coordinate"])
        return Action("move", x=x, y=y, call_id=call_id)
    if name in ("left_mouse_down", "left_mouse_up"):
        return Action("mouse_down" if name.endswith("down") else "mouse_up", call_id=call_id)
    if name == "scroll":
        ux, uy = _SCROLL[data["scroll_direction"]]
        amount = int(data.get("scroll_amount", 3))
        x, y = _xy(data.get("coordinate"))
        return Action("scroll", x=x, y=y, dx=ux * amount, dy=uy * amount, modifiers=mods, call_id=call_id)
    if name == "type":
        return Action("type", text=str(data["text"]), call_id=call_id)
    if name == "key":
        repeat = min(max(int(data.get("repeat", 1)), 1), 100)
        return Action("key", keys=parse_combo(data["text"]), count=repeat, call_id=call_id)
    if name == "hold_key":
        return Action("hold_key", keys=parse_combo(data["text"]), ms=int(float(data["duration"]) * 1000), call_id=call_id)
    if name == "wait":
        return Action("wait", ms=min(int(float(data["duration"]) * 1000), MAX_WAIT_MS), call_id=call_id)
    if name in ("screenshot", "cursor_position"):
        return Action(name, call_id=call_id)
    raise ValueError(f"computer action {name!r} is not implemented")


def _translate(error: Exception) -> Exception:
    """The SDK's typed errors as a ModelError with a message safe to show
    (status only, never request content). Anything else passes through."""
    try:
        import anthropic
    except ImportError:
        return error
    if isinstance(error, anthropic.AuthenticationError):
        return ModelError("Anthropic rejected the credentials (run `ant auth login` or set ANTHROPIC_API_KEY)")
    if isinstance(error, anthropic.RateLimitError):
        return ModelError("Anthropic rate limit reached; try again shortly")
    if isinstance(error, anthropic.APIStatusError):
        return ModelError(f"Anthropic API error {error.status_code}")
    if isinstance(error, anthropic.APIConnectionError):
        return ModelError("could not reach the Anthropic API")
    return error


class AnthropicComputerUse:
    def __init__(self, model: str, *, effort: str = "medium", fallbacks: bool = True, client: Any = None):
        self.model = model
        self.name = f"anthropic:{model}"
        self.effort = effort
        self.fallbacks = fallbacks
        self._client = client
        self._messages: list[dict] = []
        self._pending: list[tuple[str, str | None]] = []  # (tool_use id, toolset_name) in order
        self._invalid: dict[str, str] = {}

    # -- request -------------------------------------------------------------
    def _create(self, system: str):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()  # `ant auth login` or ANTHROPIC_API_KEY
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=16000,
            system=system,
            tools=TOOLS,
            messages=self._messages,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
        )
        try:
            if self.fallbacks:
                # On a safety decline the API re-runs the turn on a fallback model.
                return self._client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
            return self._client.messages.create(**kwargs)
        except Exception as e:
            raise _translate(e) from None

    # -- observation -> user message ----------------------------------------
    @staticmethod
    def _image(obs: Observation) -> dict:
        return {"type": "image", "source": {"type": "base64", "media_type": obs.frame.mime, "data": obs.frame.b64()}}

    @staticmethod
    def _table(obs: Observation) -> dict:
        return {"type": "text", "text": "Element table (foreground window):\n" + (obs.elements or "(none)")}

    def _first_message(self, obs: Observation) -> list[dict]:
        content = [{"type": "text", "text": f"Task: {obs.task}"}, self._table(obs)]
        if obs.frame:
            content.insert(0, self._image(obs))
        return content

    def tool_results(self, obs: Observation) -> list[dict]:
        """One tool_result per pending tool_use block, in order."""
        by_id = {a.call_id: (a, r) for a, r in obs.results if a.call_id}
        out: list[dict] = []
        failed = False
        for call_id, toolset in self._pending:
            result: dict[str, Any] = {"type": "tool_result", "tool_use_id": call_id}
            if toolset:
                result["toolset_name"] = toolset
            if call_id in by_id and not failed:
                action, res = by_id[call_id]
                if not res.ok:
                    result.update(is_error=True, content=f"Error: {res.message}")
                    failed = True
                elif action.kind == "screenshot" and obs.frame is None:
                    result.update(is_error=True, content="Error: no screenshot available")
                    failed = True
                elif action.kind == "screenshot":
                    result["content"] = [self._image(obs)]
                else:
                    result["content"] = [{"type": "text", "text": res.message or "OK"}]
            elif call_id in self._invalid and not failed:
                result.update(is_error=True, content=f"Error: {self._invalid[call_id]}")
                failed = True
            else:
                result.update(is_error=True, content=NOT_EXECUTED)
                failed = True
            out.append(result)
        # Give Claude the current state with the batch: the element table, and
        # a screenshot when the batch did not end with one.
        last = out[-1]
        if isinstance(last.get("content"), list):
            if obs.frame and not any(b["type"] == "image" for b in last["content"]):
                last["content"].append(self._image(obs))
            last["content"].append(self._table(obs))
        return out

    # -- the turn -----------------------------------------------------------
    def next_actions(self, obs: Observation) -> list[Action]:
        if self._pending:
            self._messages.append({"role": "user", "content": self.tool_results(obs)})
        elif not self._messages:
            self._messages.append({"role": "user", "content": self._first_message(obs)})
        else:
            raise ModelError("the conversation already ended")
        response = self._create(computer_use_system(obs.mode))
        # Thinking and tool_use blocks go back unchanged on the next request.
        self._messages.append({"role": "assistant", "content": response.content})
        self._pending, self._invalid = [], {}

        text = " ".join(b.text for b in response.content if b.type == "text").strip()
        if response.stop_reason == "refusal":
            return [Action("done", text="The model declined this request.")]
        calls = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason != "tool_use" or not calls:
            note = " (the reply was cut off at max_tokens)" if response.stop_reason == "max_tokens" else ""
            return [Action("done", text=(text or "finished") + note)]

        actions: list[Action] = []
        broken = False
        for block in calls:
            toolset = getattr(block, "toolset_name", None)
            self._pending.append((block.id, toolset))
            if broken:
                continue  # answered with NOT_EXECUTED
            try:
                actions.append(to_action(block.name, toolset, dict(block.input), block.id))
            except (ValueError, KeyError, TypeError) as e:
                self._invalid[block.id] = str(e) or type(e).__name__
                broken = True
        if text:
            actions.insert(0, Action("say", text=text))
        return actions
