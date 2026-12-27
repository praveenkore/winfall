import io
import os
import subprocess
import wave

import pytest

from winfall.config import Config, load_config
from winfall.safety.killswitch import KillSwitch
from winfall.tray.app import IDLE, LISTENING, TrayController
from winfall.voice.recorder import wav_bytes
from winfall.voice.stt import OpenAISpeech, SttError, WhisperCpp, clean, whisper_command

SPEECH = wav_bytes(b"\x01\x00" * 16_000)  # one second


# ---- voice -------------------------------------------------------------------
def test_wav_is_16k_mono_16bit():
    with wave.open(io.BytesIO(SPEECH)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 16_000, 16_000)


def test_whisper_cpp_runs_the_local_binary(tmp_path):
    cli, model = tmp_path / "whisper-cli.exe", tmp_path / "ggml-base.en.bin"
    cli.write_bytes(b"")
    model.write_bytes(b"")
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, stdout=" [BLANK_AUDIO]\n open notepad\n", stderr="")

    assert WhisperCpp(str(cli), str(model), run).transcribe(SPEECH) == "open notepad"
    assert seen["cmd"][:3] == [str(cli), "-m", str(model)] and "-nt" in seen["cmd"]
    assert seen["kw"].get("shell") is not True


def test_whisper_cpp_says_what_is_missing(tmp_path):
    with pytest.raises(SttError, match="whisper-cli not found"):
        WhisperCpp(str(tmp_path / "nope.exe"), str(tmp_path / "nope.bin")).transcribe(SPEECH)


def test_a_key_tap_is_not_sent_for_transcription():
    def run(*a, **kw):
        raise AssertionError("must not run")

    assert WhisperCpp("x", "y", run).transcribe(wav_bytes(b"\x00\x00" * 100)) == ""


def test_whisper_command_and_cleaning():
    assert whisper_command("w.exe", "m.bin", "a.wav") == ["w.exe", "-m", "m.bin", "-f", "a.wav", "-l", "auto", "-nt", "-np"]
    assert clean("  (music)  Hello\n world [BLANK_AUDIO] ") == "Hello world"


def test_cloud_speech_uploads_the_wav():
    calls = []

    def post(url, headers, data, files):
        calls.append((url, headers, data, files))
        return "close the window"

    stt = OpenAISpeech("sk-test", "https://api.openai.com/v1", "whisper-1", post)
    assert stt.transcribe(SPEECH) == "close the window"
    url, headers, data, files = calls[0]
    assert url.endswith("/audio/transcriptions") and data == {"model": "whisper-1"}
    assert files["file"][1] == SPEECH
    with pytest.raises(SttError):
        OpenAISpeech(None, "https://api.openai.com/v1", "whisper-1", post).transcribe(SPEECH)


# ---- tray controller ---------------------------------------------------------
class FakeRecorder:
    def __init__(self):
        self.started = 0

    def start(self):
        self.started += 1

    def stop(self):
        return SPEECH


class FakeStt:
    def __init__(self, text):
        self.text = text

    def transcribe(self, wav):
        return self.text


def controller(text="open notepad", consent=False, **kw):
    tasks, notes, states = [], [], []
    c = TrayController(
        Config(), KillSwitch(), recorder=FakeRecorder(), transcriber=FakeStt(text),
        run_task=lambda t: (tasks.append(t), "done: ok")[1], notify=notes.append, on_state=states.append,
        consent=lambda mode: consent, spawn=lambda fn: fn(), **kw,
    )  # fmt: skip
    return c, tasks, notes, states


def test_hold_to_talk_runs_the_spoken_task():
    c, tasks, notes, states = controller()
    c.talk_start()
    assert c.state == LISTENING and c.recorder.started == 1
    c.talk_end()
    assert tasks == ["open notepad"] and notes == ["Task: open notepad", "done: ok"]
    assert states == ["listening", "working", "idle"]


def test_silence_runs_nothing():
    c, tasks, _notes, _states = controller(text="")
    c.talk_start()
    c.talk_end()
    assert tasks == [] and c.state == IDLE


def test_the_hotkey_is_ignored_while_a_task_runs():
    c, tasks, _notes, _states = controller()
    c.state = "working"
    c.talk_start()
    c.talk_end()
    c.submit_text("another")
    assert tasks == [] and c.recorder.started == 0


def test_a_new_task_rearms_the_kill_switch():
    c, tasks, _notes, _states = controller()
    c.stop()
    assert c.kill.stopped
    c.submit_text("type a note")
    assert tasks == ["type a note"] and not c.kill.stopped


def test_leaving_dry_run_needs_consent():
    c, *_ = controller(consent=False)
    assert c.set_mode("drive") is False and c.config.mode == "dry-run" and not c.live_consent
    c, *_ = controller(consent=True)
    assert c.set_mode("drive") is True and c.config.mode == "drive" and c.live_consent
    assert c.set_mode("dry-run") is True and not c.live_consent
    assert c.set_mode("warp") is False


# ---- config ------------------------------------------------------------------
def test_defaults_are_the_safe_ones():
    config = Config()
    assert config.mode == "dry-run" and config.model == "fake:demo" and config.confirm_on_timeout == "deny"


def test_file_then_environment(tmp_path):
    file = tmp_path / "winfall.toml"
    file.write_text('mode = "background"\nconfirm_seconds = 3\n', encoding="utf-8")
    config = load_config(file, env={"WINFALL_CONFIRM_SECONDS": "7", "WINFALL_ANTHROPIC_FALLBACKS": "0"})
    assert config.mode == "background" and config.confirm_seconds == 7 and config.anthropic_fallbacks is False


def test_bad_settings_are_refused(tmp_path):
    with pytest.raises(ValueError):
        Config(mode="yolo")
    file = tmp_path / "winfall.toml"
    file.write_text('api_key = "sk-oops"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown settings"):
        load_config(file, env={})


# ---- the tray's own notifications ----------------------------------------------
def test_toast_sits_in_the_bottom_right_of_the_work_area():
    from winfall.tray.toast import place

    assert place((0, 0, 1920, 1032), (380, 90)) == (1920 - 380 - 16, 1032 - 90 - 16)
    # A second monitor to the left, and a window too big for the area, stay inside it.
    assert place((-1280, 0, 0, 1024), (380, 90)) == (-380 - 16, 1024 - 90 - 16)
    assert place((0, 0, 300, 80), (380, 90)) == (0, 0)


def test_doctor_recognises_the_microsoft_store_python():
    from winfall.cli import is_store_python

    store = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\python.exe"
    assert is_store_python(store)
    assert is_store_python(store.replace("\\", "/"))
    assert not is_store_python(r"C:\Users\x\AppData\Local\Programs\Python\Python313\python.exe")
    assert not is_store_python(r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe")  # the alias stub


def test_whisper_is_started_by_absolute_path(tmp_path, monkeypatch):
    # CreateProcess cannot start "vendor/whisper/whisper-cli.exe" (the default),
    # so a relative path from the config is resolved before launching.
    (tmp_path / "vendor" / "whisper").mkdir(parents=True)
    (tmp_path / "vendor" / "whisper" / "whisper-cli.exe").write_bytes(b"")
    (tmp_path / "vendor" / "whisper" / "ggml-base.en.bin").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    seen = []

    def run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="hello\n", stderr="")

    WhisperCpp("vendor/whisper/whisper-cli.exe", "vendor/whisper/ggml-base.en.bin", run).transcribe(SPEECH)
    cli, model = seen[0][0], seen[0][2]
    assert os.path.isabs(cli) and os.path.isabs(model)
    assert cli.endswith(os.path.join("vendor", "whisper", "whisper-cli.exe"))
