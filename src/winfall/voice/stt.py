"""Speech to text: local whisper.cpp, or a cloud speech API.

whisper.cpp is used as a prebuilt `whisper-cli.exe` plus a ggml model file
that the user puts in the project's vendor/ folder: nothing is installed
system-wide and no audio leaves the computer. The OpenAI option uploads the
recording to the transcription endpoint.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from ..config import Config

MIN_WAV_BYTES = 44 + 3200  # header + 0.1 s: shorter is a key tap, not speech


class SttError(RuntimeError):
    pass


class Transcriber(Protocol):
    def transcribe(self, wav: bytes) -> str: ...


def whisper_command(cli: str, model: str, wav_path: str, language: str = "auto") -> list[str]:
    """The whisper.cpp command line: text only, no timestamps, no progress."""
    return [cli, "-m", model, "-f", wav_path, "-l", language, "-nt", "-np"]


class WhisperCpp:
    def __init__(
        self,
        cli: str,
        model: str,
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    ):
        self.cli, self.model, self._run = cli, model, run

    def transcribe(self, wav: bytes) -> str:
        if len(wav) < MIN_WAV_BYTES:
            return ""
        for path, what in ((self.cli, "whisper-cli"), (self.model, "whisper model")):
            if not Path(path).is_file():
                raise SttError(f"{what} not found at {path} (see README, Voice)")
        with tempfile.TemporaryDirectory(prefix="winfall-") as tmp:
            wav_path = str(Path(tmp) / "speech.wav")
            Path(wav_path).write_bytes(wav)
            # Absolute paths: CreateProcess does not resolve a relative path
            # written with forward slashes, such as the default
            # vendor/whisper/whisper-cli.exe (seen live: WinError 2).
            done = self._run(
                whisper_command(str(Path(self.cli).resolve()), str(Path(self.model).resolve()), wav_path),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        if done.returncode != 0:
            raise SttError(f"whisper-cli exited with {done.returncode}")
        return clean(done.stdout)


def clean(text: str) -> str:
    """One line of speech; whisper's non-speech tags ([BLANK_AUDIO], (music)) dropped."""
    import re

    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)
    return " ".join(text.split())


class OpenAISpeech:
    """POST /audio/transcriptions (multipart). The recording is uploaded."""

    def __init__(self, api_key: str | None, base_url: str, model: str, post: Callable[..., str] | None = None):
        self._key, self.base_url, self.model = api_key, base_url.rstrip("/"), model
        self._post = post or self._http

    @staticmethod
    def _http(url: str, headers: dict, data: dict, files: dict) -> str:
        import httpx

        response = httpx.post(url, headers=headers, data=data, files=files, timeout=60)
        if response.status_code >= 400:
            raise SttError(f"HTTP {response.status_code} from the speech API")
        return response.json().get("text", "")

    def transcribe(self, wav: bytes) -> str:
        if len(wav) < MIN_WAV_BYTES:
            return ""
        if not self._key:
            raise SttError("no OpenAI API key (set OPENAI_API_KEY)")
        return clean(
            self._post(
                f"{self.base_url}/audio/transcriptions",
                {"authorization": f"Bearer {self._key}"},
                {"model": self.model},
                {"file": ("speech.wav", wav, "audio/wav")},
            )
        )


def make_transcriber(config: Config) -> Transcriber:
    if config.stt == "whisper-cpp":
        return WhisperCpp(config.whisper_cli, config.whisper_model)
    if config.stt == "openai":
        return OpenAISpeech(config.api_key("openai"), config.openai_base_url, config.openai_stt_model)
    raise ValueError(f"stt must be 'whisper-cpp' or 'openai', not {config.stt!r}")
