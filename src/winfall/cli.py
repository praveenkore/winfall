"""Command line.

    winfall run --text "..."     one task (dry-run with the scripted model by default)
    winfall tray                 the tray app with the push-to-talk hotkey
    winfall doctor               what is installed and configured; touches nothing
    winfall tree                 print the foreground window's element table (read-only)
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import sys

from .config import MODES, Config, load_config


def _apply(config: Config, args: argparse.Namespace) -> Config:
    for name in ("mode", "model"):
        if getattr(args, name, None):
            setattr(config, name, getattr(args, name))
    config.__post_init__()
    return config


def cmd_run(args: argparse.Namespace) -> int:
    from .runtime import build_agent
    from .safety.confirm import console_confirmer
    from .safety.killswitch import KillSwitch

    config = _apply(load_config(args.config), args)
    if not args.text.strip():
        print("--text is empty", file=sys.stderr)
        return 2
    kill = KillSwitch(config.esc_window_s)
    hook = None
    if config.mode != "dry-run":
        if not args.yes_live:
            print(f"{config.mode} mode acts on this computer. Add --yes-live to allow it.", file=sys.stderr)
            return 2
        from .safety.hooks import KeyboardHook, KeyRouter

        # No live run without a working kill switch.
        hook = KeyboardHook(KeyRouter(kill))
        hook.start()
        print("Esc twice stops everything (it may not arrive while an administrator window has focus).")
    confirmer = console_confirmer(config.confirm_seconds, config.confirm_on_timeout, kill)
    try:
        agent = build_agent(config, kill, confirmer, consent_live=args.yes_live, say=lambda t: print(f"  {t}"))
        print(f"mode={config.mode} model={config.model}")
        result = agent.run(args.text)
    finally:
        if hook:
            hook.stop()
    for line in result.log:
        print(f"  {line}")
    print(f"{result.status}: {result.summary}" if result.summary else result.status)
    return 0 if result.status in ("done", "stopped") else 1


def cmd_tray(args: argparse.Namespace) -> int:
    from .tray.app import run_tray

    config = _apply(load_config(args.config), args)
    if config.mode != "dry-run" and not args.yes_live:
        print(f"{config.mode} mode acts on this computer. Add --yes-live to allow it.", file=sys.stderr)
        return 2
    return run_tray(config, live_consent=args.yes_live)


STORE_PYTHON_WARNING = (
    "  warning: this is the Microsoft Store Python. Windows runs it as an app package, which on the\n"
    "           test machine had no microphone permission (push-to-talk cannot record). For voice,\n"
    "           install Python from python.org and recreate the venv."
)


def is_store_python(executable: str) -> bool:
    """True for the Microsoft Store build of Python (or a venv made from it)."""
    path = executable.replace("/", "\\").lower()
    return "\\windowsapps\\" in path and "pythonsoftwarefoundation.python" in path


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    print(f"python {sys.version.split()[0]} on {sys.platform}")
    if is_store_python(getattr(sys, "_base_executable", sys.executable)):
        print(STORE_PYTHON_WARNING)
    for module, why in (
        ("mss", "screen capture"),
        ("PIL", "screenshots, tray icon"),
        ("pywinauto", "UI Automation tree and background mode"),
        ("pystray", "tray app"),
        ("sounddevice", "microphone"),
        ("httpx", "OpenAI, Gemini, Ollama, cloud speech"),
        ("anthropic", "Claude computer use"),
    ):
        found = importlib.util.find_spec(module) is not None
        print(f"  {'ok     ' if found else 'missing'} {module:12} {why}")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        print(f"  {'set    ' if os.environ.get(name) else 'not set'} {name}")
    for path, what in ((config.whisper_cli, "whisper-cli"), (config.whisper_model, "whisper model")):
        print(f"  {'ok     ' if os.path.isfile(path) else 'missing'} {what}: {path}")
    if sys.platform == "win32":
        from .capture.displays import list_displays

        for d in list_displays():
            tag = " (primary)" if d.primary else ""
            print(f"  display {d.id}: {d.width}x{d.height} at ({d.x}, {d.y}), scaling {d.scale_pct}%{tag}")
    print(f"mode={config.mode} model={config.model} hotkey={config.hotkey} stt={config.stt}")
    return 0


def cmd_tree(args: argparse.Namespace) -> int:
    from .uia.pywinauto_backend import foreground_snapshot

    print(foreground_snapshot(load_config(args.config).max_elements).to_prompt())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="winfall", description="Windows desktop-control voice agent (scaffold)")
    parser.add_argument("--config", help="path to winfall.toml")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run one task")
    run.add_argument("--text", required=True, help="the task")
    run.add_argument("--mode", choices=MODES)
    run.add_argument("--model", help="vendor:model, e.g. anthropic:claude-opus-5-6")
    run.add_argument("--yes-live", action="store_true", help="allow background/drive mode to act for real")
    run.set_defaults(func=cmd_run)

    tray = sub.add_parser("tray", help="tray app with push-to-talk")
    tray.add_argument("--model")
    tray.add_argument("--mode", choices=MODES)
    tray.add_argument("--yes-live", action="store_true", help="allow background/drive mode to act for real")
    tray.set_defaults(func=cmd_tray)

    sub.add_parser("doctor", help="check the setup; touches nothing").set_defaults(func=cmd_doctor)
    sub.add_parser("tree", help="print the foreground window's element table").set_defaults(func=cmd_tree)

    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # window titles can hold emoji the console code page lacks
            stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    try:
        return args.func(args)
    except (ValueError, PermissionError, OSError) as e:
        print(f"winfall: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
