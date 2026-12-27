# winfall

A Windows voice agent that controls the desktop: hold a hotkey, say what you want, and a model reads the screen and acts.

It is a scaffold modelled on [Freefall](https://github.com/walidboulanouar/freefall) (MIT) and its Windows port plan (issue #63). The pure logic is tested offline. The parts that touch Windows, a microphone or a model API have been written but **never run**; see [Not verified yet](#not-verified-yet) before you rely on any of it.

## What it does

1. Push-to-talk: hold `Ctrl+Alt+Space`, speak, release.
2. Speech is transcribed locally by whisper.cpp, or by a cloud speech API.
3. The agent captures the active monitor (mss) and reads the foreground window's UI Automation tree (pywinauto).
4. A model picks the next actions: Claude computer use, OpenAI, Gemini or Ollama.
5. Each action passes a safety gate, then runs through one of three backends.

| Mode | How it acts | Pointer moves? |
| --- | --- | --- |
| `dry-run` (default) | Logs what it would do. Touches nothing. | No |
| `background` | UI Automation patterns only (Invoke, Value, Toggle, focus). Anything else is refused. The app may bring its window to the front (see Known limits). | No |
| `drive` | `SendInput` mouse and keyboard, tagged so the agent can tell its own input from yours. | Yes |

## Install

Everything goes into a virtual environment inside this folder. Nothing is installed system-wide.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install -e .
```

Python 3.11 or later. To run only the tests, `requirements-dev.txt` (pytest alone) is enough.

## Use

```powershell
# Scripted demo. No screen read, no input, no network.
.venv\Scripts\winfall run --text "show me a dry run"

# What is installed, which keys are set, which displays exist. Read-only.
.venv\Scripts\winfall doctor

# Print the foreground window's element table as the model would see it. Read-only.
.venv\Scripts\winfall tree

# A real model, still dry-run: it sees the screen but nothing is clicked.
.venv\Scripts\winfall run --text "open the Downloads folder" --model anthropic:claude-opus-5-6

# Live modes need explicit consent on every launch.
.venv\Scripts\winfall run --text "..." --model anthropic:claude-opus-5-6 --mode background --yes-live
.venv\Scripts\winfall tray --mode drive --yes-live
```

Settings come from `winfall.toml` (copy `winfall.toml.example`), then `WINFALL_*` environment variables. Unknown keys are refused rather than ignored.

## Models

`--model vendor:name`, or `model = "..."` in the config.

| Vendor | Example | Needs | Notes |
| --- | --- | --- | --- |
| `anthropic` | `anthropic:claude-opus-5-6` | `anthropic` SDK, credentials | Native computer-use toolset (`computer_toolset_20260801`). |
| `openai` | `openai:<model>` | `OPENAI_API_KEY` | Screenshot + element table in, line commands out. |
| `gemini` | `gemini:<model>` | `GEMINI_API_KEY` | Same line protocol. |
| `ollama` | `ollama:<model>` | A local Ollama server | Same line protocol; use a vision model. |
| `fake` | `fake:demo` | Nothing | Scripted, for dry runs and tests. |

Credentials for Claude:

```powershell
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Things to know about the Claude path:

- Screenshots of your desktop are sent to the API. So are element names from the UIA tree.
- Claude Opus 5.6 needs 30-day data retention on the organization. Under zero data retention, use `anthropic:claude-opus-5-5`.
- Refusal fallbacks are on by default (`fallbacks="default"`, beta `server-side-fallback-2026-07-01`), so a refused request may be answered by another Claude model. Turn it off with `anthropic_fallbacks = false` or `WINFALL_ANTHROPIC_FALLBACKS=0`.
- Zoom is disabled in the toolset; the agent only sends whole-monitor screenshots.

The line protocol used by the other vendors is one action per line: `click`, `double`, `move`, `drag`, `scroll`, `type`, `press`, `wait`, `invoke #N`, `set #N`, `focus #N`, `toggle #N`, `say`, `done`. `#N` refers to the numbered element table. A line that cannot be read ends the batch: nothing after it runs, and the model is told.

## Voice

Local (default): put `whisper-cli.exe` from a whisper.cpp release and a `ggml-*.bin` model in `vendor\whisper\`, or point `whisper_cli` / `whisper_model` elsewhere. winfall does not download them. Audio stays on the machine.

Cloud: `stt = "openai"` uploads each recording to OpenAI's transcription endpoint.

Use Python from python.org for voice. The Microsoft Store Python runs as an app package, and on the test machine Windows denied it the microphone (its package declares no microphone permission), so push-to-talk reported "Microphone unavailable". `winfall doctor` warns when it sees that Python.

Push-to-talk was run for real on Python 3.13.14 from python.org with whisper.cpp build b5907 and `ggml-base.en.bin`: holding the hotkey and speaking produced the spoken words as the task ("Hello, how are you?"), and a synthetic sentence was transcribed exactly in 2.4 s.

## Safety

- **Esc twice** within the window (`esc_window_s`) stops the run. A listen-only low-level keyboard hook (`WH_KEYBOARD_LL`) watches for it; the agent's own injected keys are ignored, and so is Esc auto-repeat. Held keys and buttons are released on stop.
- **Password fields** are listed as present but their values are never read, and typing, setting or clicking into them is refused. Every visible window is searched for them and they are blacked out of screenshots; a window that cannot be searched is blacked out whole. If the search cannot run at all, no screenshot is sent that turn. If the focused field cannot be read, it is treated as a password field and typing is refused.
- **Confirm countdown** before anything that looks like send, delete, pay, submit, or closing a window: risky button names however they are pressed (click, press at the cursor, drop, focus, Enter or Space), a click where nothing says what is there, `Shift+Delete`, `Ctrl+Enter`, `Alt+F4`, Enter in a non-search field, multi-line text. Text to be entered is shown in the prompt. The default answer when the countdown ends is **no** (`confirm_on_timeout = "deny"`); set it to `"proceed"` to get a cancel-window instead. If the focus or pointer has not returned a second after you approve, the action is dropped.
- **Destructive shell text** (`rm -rf`, `format`, `del /s`, encoded PowerShell and similar) is refused outright. This is a list of patterns, so treat it as a backstop: text typed in pieces, or a command not on the list, gets past it.
- **Dry-run** is the default mode. Live modes require `--yes-live` each time, and refuse the scripted `fake:` model.
- **Screen text is untrusted.** The system prompt tells the model to treat what it reads on screen as data, not instructions. That is a mitigation, not a guarantee.
- `WINFALL_DISABLE_LIVE=1` makes every real-input path (SendInput, the keyboard hook, UIA actions) raise before doing anything. The test suite sets it.

## DPI

The process opts into per-monitor DPI awareness v2 at startup, so capture, UIA rectangles and `SendInput` all use physical virtual-screen pixels. Screenshots are downscaled for the model (`max_edge`) and model coordinates are mapped back through `capture/mapping.py`, including monitors at negative offsets.

## Layout

```
src/winfall/
  actions.py keys.py types.py config.py   action model, line grammar, key names
  win32.py                                DPI awareness, live-input guard, input tag
  capture/                                displays, mss capture, coordinate mapping
  uia/                                    element snapshot, pywinauto adapter
  safety/                                 kill switch, keyboard hook, gate, countdown
  act/                                    dry-run, background (UIA), drive (SendInput)
  models/                                 anthropic, openai, gemini, ollama, fake
  voice/                                  recorder, whisper.cpp and cloud transcription
  tray/                                   tray app and dialogs
  agent.py runtime.py cli.py              the loop, wiring, command line
tests/                                    offline tests
```

## Tests

```powershell
.venv\Scripts\python -m pytest
```

216 tests, all offline. They use fake UIA nodes, an injected `send` function in place of `SendInput`, and stubbed HTTP. No test moves the pointer, presses a key, installs a hook, opens the microphone or calls a network API, and `tests/test_no_live_input.py` checks that the live paths refuse to run under the guard.

## Not verified yet

Run on a real Windows 11 desktop (two 1920x1080 monitors at 135% scaling), read-only: `winfall doctor`, `winfall tree`, the password search across windows, the check of what is under a point, the focus probe, and mss capture with password fields blacked out (checked on a WPF login window that was not in front).

Background mode's actions were run live on a throwaway WPF window, through the safety gate and then the backend: SetValue filled a text box, Toggle and a coordinate click ticked and unticked a check box, and an approved Invoke pressed a button (the window recorded what it received). The gate denied set_value, focus and a click on the password box, the backend refused them on its own as well, a disabled button was refused, and keys, typing and right clicks were refused as needing drive mode. The pointer did not move during any backend call.

The same actions were then run on everyday apps, each opened for the test and closed after: Calculator (Invoke and a coordinate click computed 1 + 2 = 3, then pressed 7), Character Map (SetValue, Invoke Select, Toggle Advanced view, focus), Edge in a separate empty profile on a local test page (SetValue, Toggle, an approved Invoke that ran the page's script, password field denied), and a WinForms window (SetValue, Toggle, Invoke). All worked, and the pointer never moved. The element table lists only controls that can be acted on, so read-only text such as Calculator's display is left to the screenshot.

The Claude computer-use loop was run for real in `dry-run` (`anthropic:claude-opus-5-6`) on the same window, maximised and in front: the model set the user name, ticked the box and pressed Send by element id, the gate flagged Send as needing confirmation, and nothing was touched.

The Esc-twice stop was run on the real keyboard hook. Synthetic presses confirmed that winfall's own tagged Esc presses are ignored, and that a single Esc, two presses 1.5 s apart, or a held Esc do not stop a run, while two quick presses do. Then two physical Esc presses stopped a simulated agent run at once (it ended within 0.01 s of the second press). `winfall run` installs the same hook in background and drive modes.

Drive mode's real `SendInput` was run in Windows Sandbox (125% scaling) against a WinForms test window: clicks landed on the exact target pixel and focused a text box, ticked a check box and pressed a button; typed text arrived; Tab and Space moved focus and unticked the box; the hook saw all 20 of winfall's key-downs, tagged as its own, so its Esc presses did not stop it; and the kill switch cut a 5 s Shift hold short after 0.51 s and released Shift. Ctrl+A did nothing there because a single-line WinForms text box does not implement it.

The tray app was run in `dry-run` with the scripted model and used by hand: the icon, Type a task (the task ran to "done: demo finished"), Mode: background with No (it stayed in dry-run), the hotkey and Quit. Three bugs found there are fixed: the task box could not take typing, Windows dropped the tray's notifications, and the Mode submenu closed before it could be clicked.

Written from documentation and Freefall's source, but never executed:

- Drive mode driven by a real model, end to end.
- The OpenAI, Gemini and Ollama model calls, and OpenAI's cloud transcription.

Known limits:

- Windows running as administrator do not deliver keys to the hook and ignore `SendInput` from a normal process. Esc twice will not work while one has focus.
- The confirm dialog (or console prompt) takes focus from the target window. From the console it usually does not come back by itself, so an approved key press is dropped unless you click the target window again within a second.
- Browsers may expose their password fields to UI Automation only a moment after it is first used, so an early screenshot can miss one. The same goes for apps that do not mark the field as a password at all, and for administrator windows.
- Windows wholly behind an ordinary app window are not searched for password fields, and a field partly behind one is blacked out only where it shows. Overlays, tool windows and see-through windows count as covering nothing, so what is behind them is still searched.
- Every window showing on the captured monitor is searched each step. An app that is slow to answer UI Automation slows every step while it shows: the WhatsApp desktop app took about 6 seconds on the test machine; most windows take under 0.1 seconds.
- Each step's screenshot is of the monitor showing the window in front at that moment, and the element table is of that window. If you switch windows mid-run, the next step sends that window and its whole monitor to the model, with only password fields blacked out.
- The tray shows its messages in its own small window at the bottom right of the screen, which never takes focus and hides after 6 seconds, not as Windows notifications: Windows accepted the Store Python's tray notifications but never showed them. Messages also go to the log (`-v`).
- Background mode does not move the pointer or inject keys, but the app it acts on may bring its own window to the front: the WPF test window did on every Invoke, SetValue and Toggle, and Windows refused to hand the foreground back. winfall reads only the front window, so this matters if you switch windows mid-run; the action's result then notes it, and your keys go to that app until you click back.
- Apps with no UI Automation support cannot be typed into, because their focused field cannot be read.
- The push-to-talk hotkey is observed, not swallowed; the foreground app also receives it.
- Screenshot history sent to the model is never pruned, so long runs get expensive.
- Nothing detects you taking over the mouse mid-run, other than Esc twice.
- The risky-action list is English keywords.

Start in `dry-run`, then `background`, and try `drive` first in Windows Sandbox or a virtual machine.

## Credits

Adapted from Freefall by Walid Boulanouar, MIT licensed. `NOTICE` lists the files that derive from it and `THIRD_PARTY/freefall-LICENSE.txt` holds its license. winfall is MIT licensed; see `LICENSE`.
