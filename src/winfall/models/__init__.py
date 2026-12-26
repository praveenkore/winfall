"""Pluggable models, picked by a "vendor:model" spec.

    fake:demo                      scripted, no network (the default)
    anthropic:claude-opus-5-6      Claude computer use (official SDK)
    openai:<model>                 OpenAI or any OpenAI-compatible server
    gemini:<model>                 Google Gemini
    ollama:<model>                 a local vision model
"""

from __future__ import annotations

from ..config import Config
from .base import Model, ModelError, Observation

__all__ = ["Model", "ModelError", "Observation", "make_model", "VENDORS"]

VENDORS = ("fake", "anthropic", "openai", "gemini", "ollama")


def make_model(spec: str, config: Config) -> Model:
    vendor, _, model = spec.partition(":")
    if vendor not in VENDORS or not model:
        raise ValueError(f"model must be vendor:model with vendor in {VENDORS}, not {spec!r}")
    if vendor == "fake":
        from .fake import FakeModel

        return FakeModel(name=spec)
    if vendor == "anthropic":
        from .anthropic_cu import AnthropicComputerUse

        return AnthropicComputerUse(model, effort=config.anthropic_effort, fallbacks=config.anthropic_fallbacks)
    from .lines import GeminiModel, OllamaModel, OpenAIModel

    if vendor == "openai":
        return OpenAIModel(model, config.api_key("openai"), config.openai_base_url)
    if vendor == "gemini":
        return GeminiModel(model, config.api_key("gemini"), config.gemini_base_url)
    return OllamaModel(model, config.ollama_base_url)
