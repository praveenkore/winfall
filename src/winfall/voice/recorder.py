"""Push-to-talk microphone capture: start on key down, stop on key up, get a
16 kHz mono WAV. sounddevice is imported when recording starts."""

from __future__ import annotations

import io
import threading
import wave

SAMPLE_RATE = 16_000  # what whisper wants
MAX_SECONDS = 60


def wav_bytes(pcm16: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Raw 16-bit mono PCM -> a WAV file in memory (pure)."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm16)
    return out.getvalue()


class Recorder:
    def __init__(self) -> None:
        self._chunks: list[bytes] = []
        self._stream = None
        self._lock = threading.Lock()

    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is not None:
                return
            self._chunks = []
            limit = MAX_SECONDS * SAMPLE_RATE * 2

            def on_audio(data, _frames, _time, _status) -> None:
                if sum(map(len, self._chunks)) < limit:
                    self._chunks.append(bytes(data))

            self._stream = sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", callback=on_audio)
            self._stream.start()

    def stop(self) -> bytes:
        """Stop and return the recording as WAV bytes (empty if never started)."""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is None:
            return b""
        stream.stop()
        stream.close()
        return wav_bytes(b"".join(self._chunks))
