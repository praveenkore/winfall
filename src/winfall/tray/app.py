"""The tray app: an icon in the notification area, a hold-to-talk global
hotkey, and one task at a time on a worker thread.

    hold the hotkey -> record -> release -> transcribe -> run the task
    Esc twice       -> stop everything

`TrayController` is the logic (tested with fakes). `run_tray` adds pystray,
the keyboard hook and the Tk dialogs; they are imported only there.
Not yet run on a real desktop: see README, "Not verified yet".
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable

from ..config import MODES, Config
from ..safety.killswitch import KillSwitch

log = logging.getLogger("winfall")

IDLE, LISTENING, THINKING = "idle", "listening", "working"


class SerialWorker:
    """Runs jobs one at a time, in order, on its own thread. The keyboard hook
    uses it: opening the microphone inside the hook could get it removed."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        threading.Thread(target=self._run, name="winfall-hotkey", daemon=True).start()

    def later(self, job: Callable[[], None]) -> Callable[[], None]:
        return lambda: self._jobs.put(job)

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:
                log.exception("push-to-talk failed")


class TrayController:
    def __init__(
        self,
        config: Config,
        kill: KillSwitch,
        *,
        recorder,
        transcriber,
        run_task: Callable[[str], str],
        notify: Callable[[str], None] = lambda text: None,
        on_state: Callable[[str], None] = lambda state: None,
        consent: Callable[[str], bool] = lambda mode: False,
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ):
        self.config = config
        self.kill = kill
        self.recorder = recorder
        self.transcriber = transcriber
        self.run_task = run_task
        self.notify = notify
        self.on_state = on_state
        self.consent = consent
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.state = IDLE
        self.live_consent = False
        self._lock = threading.Lock()

    def _set(self, state: str) -> None:
        self.state = state
        self.on_state(state)

    # -- push to talk ----------------------------------------------------------
    def talk_start(self) -> None:
        with self._lock:
            if self.state != IDLE:
                return
            self.kill.reset()  # a new request; from here on a stop counts
            self._set(LISTENING)
        try:
            self.recorder.start()
        except Exception as e:
            self._set(IDLE)
            self.notify(f"Microphone unavailable: {type(e).__name__}")

    def talk_end(self) -> None:
        with self._lock:
            if self.state != LISTENING:
                return
            self._set(THINKING)
        self._spawn(self._heard)

    def _heard(self) -> None:
        try:
            text = self.transcriber.transcribe(self.recorder.stop())
        except Exception as e:
            self.notify(f"Speech to text failed: {e}")
            self._set(IDLE)
            return
        if self.kill.stopped:
            self.notify("Stopped.")
            self._set(IDLE)
            return
        if not text:
            self._set(IDLE)
            return
        self._work(text)

    # -- tasks -----------------------------------------------------------------
    def submit_text(self, text: str) -> None:
        """A typed task from the menu."""
        with self._lock:
            if self.state != IDLE or not text.strip():
                return
            self.kill.reset()
            self._set(THINKING)
        self._spawn(lambda: self._work(text.strip()))

    def _work(self, task: str) -> None:
        self.notify(f"Task: {task}")
        try:
            self.notify(self.run_task(task))
        except Exception as e:
            self.notify(f"Failed: {type(e).__name__}: {e}")
        finally:
            self._set(IDLE)

    def stop(self) -> None:
        self.kill.trigger("stopped from the tray menu")

    def set_mode(self, mode: str) -> bool:
        """Switch mode. Leaving dry-run asks for consent first, every time."""
        if mode not in MODES or self.state != IDLE:
            return False
        if mode != "dry-run" and not self.consent(mode):
            return False
        self.live_consent = mode != "dry-run"
        self.config.mode = mode
        return True


def _icon_image(state: str):
    from PIL import Image, ImageDraw

    color = {IDLE: (90, 90, 90), LISTENING: (200, 40, 40), THINKING: (40, 110, 200)}[state]
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((6, 6, 58, 58), fill=color)
    draw.polygon([(32, 16), (46, 40), (18, 40)], fill=(255, 255, 255))  # a falling arrowhead
    return image


def run_tray(config: Config, live_consent: bool = False) -> int:
    """Blocks until Quit. Needs pystray, Pillow and (for voice) sounddevice."""
    import pystray

    from ..runtime import build_agent
    from ..safety.hooks import KeyboardHook, KeyRouter
    from ..voice.recorder import Recorder
    from ..voice.stt import make_transcriber
    from ..win32 import ensure_dpi_aware
    from .dialogs import TkConfirmer, ask_text, ask_yes_no
    from .toast import Toast

    ensure_dpi_aware()
    kill = KillSwitch(config.esc_window_s)
    confirmer = TkConfirmer(config.confirm_seconds, config.confirm_on_timeout, kill)
    icon = pystray.Icon("winfall", _icon_image(IDLE), f"winfall ({config.mode})")
    toast = Toast()  # not icon.notify: Windows drops pystray's balloons from some Python builds

    def run_task(task: str) -> str:
        agent = build_agent(config, kill, confirmer, consent_live=controller.live_consent, say=toast.show)
        result = agent.run(task)
        return f"{result.status}: {result.summary}" if result.summary else result.status

    def on_state(state: str) -> None:
        icon.icon = _icon_image(state)
        icon.title = f"winfall ({config.mode}, {state})"

    controller = TrayController(
        config,
        kill,
        recorder=Recorder(),
        transcriber=make_transcriber(config),
        run_task=run_task,
        notify=lambda text: toast.show(text[:300]),
        on_state=on_state,
        consent=lambda mode: ask_yes_no(
            f"Switch to {mode} mode?\n\nwinfall will then act on this computer for real. "
            "Press Esc twice at any time to stop."
        ),
    )

    controller.live_consent = live_consent and config.mode != "dry-run"
    hotkey = SerialWorker()

    def aside(job: Callable[[], None]) -> Callable[..., None]:
        """A menu handler that runs `job` on its own thread: the dialogs it may
        open must not run inside pystray's menu callback, where they cannot
        get the keyboard and would freeze the icon."""
        return lambda *_args: threading.Thread(target=job, name="winfall-dialog", daemon=True).start()

    def type_a_task() -> None:
        controller.submit_text(ask_text("What should I do?") or "")

    # The modes sit in the main menu: a submenu closed before it could be
    # clicked on the test machine.
    def mode_item(mode: str):
        return pystray.MenuItem(
            f"Mode: {mode}",
            aside(lambda: (controller.set_mode(mode), on_state(controller.state))),
            checked=lambda _item: config.mode == mode,
            radio=True,
        )

    icon.menu = pystray.Menu(
        pystray.MenuItem(f"Hold {config.hotkey} to talk", None, enabled=False),
        pystray.MenuItem("Type a task...", aside(type_a_task)),
        pystray.Menu.SEPARATOR,
        *(mode_item(m) for m in MODES),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Stop (or Esc twice)", lambda _i, _m: controller.stop()),
        pystray.MenuItem("Quit", lambda _i, _m: icon.stop()),
    )
    hook = KeyboardHook(KeyRouter(kill, config.hotkey, hotkey.later(controller.talk_start),
                                  hotkey.later(controller.talk_end)))  # fmt: skip
    hook.start()
    try:
        icon.run()
    finally:
        controller.stop()
        hook.stop()
        toast.close()
    return 0
