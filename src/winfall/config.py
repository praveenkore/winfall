"""Settings: defaults, then winfall.toml, then WINFALL_* environment variables.

API keys are read from the usual vendor variables and never stored here.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

MODES = ("dry-run", "background", "drive")


@dataclass
class Config:
    mode: str = "dry-run"
    model: str = "fake:demo"  # vendor:model, see winfall.models.make_model
    max_steps: int = 30
    # Capture
    max_edge: int = 1568  # long edge of the screenshot the model sees
    jpeg_quality: int = 75
    max_elements: int = 150
    # Safety
    confirm_seconds: int = 10
    confirm_on_timeout: str = "deny"  # or "proceed": act when the countdown ends
    esc_window_s: float = 1.0
    # Voice
    hotkey: str = "ctrl+alt+space"  # hold to talk
    stt: str = "whisper-cpp"  # or "openai"
    whisper_cli: str = "vendor/whisper/whisper-cli.exe"
    whisper_model: str = "vendor/whisper/ggml-base.en.bin"
    openai_stt_model: str = "whisper-1"
    # Endpoints
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    ollama_base_url: str = "http://127.0.0.1:11434"
    anthropic_effort: str = "medium"
    anthropic_fallbacks: bool = True

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {self.mode!r}")
        if self.confirm_on_timeout not in ("deny", "proceed"):
            raise ValueError("confirm_on_timeout must be 'deny' or 'proceed'")

    @staticmethod
    def api_key(vendor: str) -> str | None:
        names = {"openai": ("OPENAI_API_KEY",), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
        return next((os.environ[n] for n in names.get(vendor, ()) if os.environ.get(n)), None)


def _coerce(value: object, kind: type) -> object:
    if kind is bool and isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return kind(value)  # type: ignore[call-arg]


def load_config(path: str | Path | None = None, env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env  # type: ignore[assignment]
    values: dict[str, object] = {}
    file = Path(path) if path else Path("winfall.toml")
    if file.is_file():
        values.update(tomllib.loads(file.read_text(encoding="utf-8")))
    kinds = {f.name: type(f.default) for f in fields(Config)}
    unknown = set(values) - set(kinds)
    if unknown:
        raise ValueError(f"unknown settings in {file}: {sorted(unknown)}")
    for name in kinds:
        raw = env.get(f"WINFALL_{name.upper()}")
        if raw is not None:
            values[name] = raw
    return Config(**{k: _coerce(v, kinds[k]) for k, v in values.items()})
