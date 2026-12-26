"""Text models that write the line grammar: OpenAI-compatible chat
completions, Gemini generateContent and Ollama /api/chat.

Each adapter only builds one HTTP request and reads the reply text; the
prompt, the short text history and the parsing are shared. `post` is
injectable so tests never reach the network.
"""

from __future__ import annotations

from collections.abc import Callable

from ..actions import Action, parse_lines
from ..prompt import line_system, observation_text
from ..types import Frame
from .base import ModelError, Observation

Post = Callable[[str, dict, dict], dict]  # (url, headers, json) -> json

HISTORY_TURNS = 6


def http_post(url: str, headers: dict, payload: dict) -> dict:
    import httpx

    try:
        response = httpx.post(url, headers=headers, json=payload, timeout=120)
    except httpx.HTTPError as e:
        raise ModelError(f"request failed: {type(e).__name__}") from None
    if response.status_code >= 400:
        # The body can echo the request; report only the status.
        raise ModelError(f"HTTP {response.status_code} from {httpx.URL(url).host}")
    return response.json()


class LineModel:
    """Base: one screenshot per turn, earlier turns kept as text only."""

    vendor = "base"

    def __init__(self, model: str, post: Post | None = None):
        self.model = model
        self.name = f"{self.vendor}:{model}"
        self._post = post or http_post
        self._history: list[tuple[str, str]] = []  # (what we said, what it wrote)
        self._notes: list[str] = []  # for the next turn: which line was not understood

    def complete(self, system: str, turns: list[tuple[str, str]], text: str, frame: Frame | None) -> str:
        raise NotImplementedError

    def next_actions(self, obs: Observation) -> list[Action]:
        obs.notes += self._notes
        text = observation_text(obs)
        reply = self.complete(line_system(obs.mode), self._history[-HISTORY_TURNS:], text, obs.frame)
        self._history.append((text, reply))
        actions, errors = parse_lines(reply)
        self._notes = [f"not understood: {errors[-1]}. Only the commands listed above ran."] if errors else []
        if not actions:
            detail = errors[0] if errors else "empty reply"
            return [Action("done", text=f"the model wrote no usable command ({detail})")]
        return actions


class OpenAIModel(LineModel):
    """Chat Completions. Any OpenAI-compatible server works via base_url."""

    vendor = "openai"

    def __init__(self, model: str, api_key: str | None, base_url: str, post: Post | None = None):
        super().__init__(model, post)
        self._key = api_key
        self.base_url = base_url.rstrip("/")

    def payload(self, system: str, turns: list[tuple[str, str]], text: str, frame: Frame | None) -> dict:
        messages: list[dict] = [{"role": "system", "content": system}]
        for said, wrote in turns:
            messages += [{"role": "user", "content": said}, {"role": "assistant", "content": wrote}]
        content: list[dict] = [{"type": "text", "text": text}]
        if frame:
            content.append({"type": "image_url", "image_url": {"url": frame.data_url()}})
        messages.append({"role": "user", "content": content})
        return {"model": self.model, "messages": messages}

    def complete(self, system, turns, text, frame) -> str:
        if not self._key:
            raise ModelError("no OpenAI API key (set OPENAI_API_KEY)")
        data = self._post(
            f"{self.base_url}/chat/completions",
            {"authorization": f"Bearer {self._key}"},
            self.payload(system, turns, text, frame),
        )
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ModelError("unexpected reply shape from the OpenAI API") from None


class GeminiModel(LineModel):
    vendor = "gemini"

    def __init__(self, model: str, api_key: str | None, base_url: str, post: Post | None = None):
        super().__init__(model, post)
        self._key = api_key
        self.base_url = base_url.rstrip("/")

    def payload(self, system: str, turns: list[tuple[str, str]], text: str, frame: Frame | None) -> dict:
        contents: list[dict] = []
        for said, wrote in turns:
            contents += [{"role": "user", "parts": [{"text": said}]}, {"role": "model", "parts": [{"text": wrote}]}]
        parts: list[dict] = [{"text": text}]
        if frame:
            parts.append({"inline_data": {"mime_type": frame.mime, "data": frame.b64()}})
        contents.append({"role": "user", "parts": parts})
        return {"system_instruction": {"parts": [{"text": system}]}, "contents": contents}

    def complete(self, system, turns, text, frame) -> str:
        if not self._key:
            raise ModelError("no Gemini API key (set GEMINI_API_KEY)")
        data = self._post(
            f"{self.base_url}/models/{self.model}:generateContent",
            {"x-goog-api-key": self._key},  # header, so the key never sits in a URL
            self.payload(system, turns, text, frame),
        )
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError):
            raise ModelError("unexpected reply shape from the Gemini API") from None


class OllamaModel(LineModel):
    """A local vision model (for example llava or qwen2.5vl). Nothing leaves
    the computer."""

    vendor = "ollama"

    def __init__(self, model: str, base_url: str, post: Post | None = None):
        super().__init__(model, post)
        self.base_url = base_url.rstrip("/")

    def payload(self, system: str, turns: list[tuple[str, str]], text: str, frame: Frame | None) -> dict:
        messages: list[dict] = [{"role": "system", "content": system}]
        for said, wrote in turns:
            messages += [{"role": "user", "content": said}, {"role": "assistant", "content": wrote}]
        last: dict = {"role": "user", "content": text}
        if frame:
            last["images"] = [frame.b64()]
        messages.append(last)
        return {"model": self.model, "messages": messages, "stream": False}

    def complete(self, system, turns, text, frame) -> str:
        data = self._post(f"{self.base_url}/api/chat", {}, self.payload(system, turns, text, frame))
        try:
            return data["message"]["content"] or ""
        except (KeyError, TypeError):
            raise ModelError("unexpected reply shape from Ollama") from None
