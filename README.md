[https://youtu.be/7AUqQ5GYuZ8](https://youtu.be/7AUqQ5GYuZ8)

# Privacy-settings agent

Claude operates a computer through screenshots, mouse, and keyboard (the Claude API
computer-use toolset) to apply a persona's privacy preferences. Every step is logged,
and a snapshot tool records what actually changed, so runs can be graded on the real
end state.

**Run it only inside a test VM, never on your own computer**: the agent really
changes settings, and every screenshot is sent to the API.

## Files

| | Windows 11 | Ubuntu | macOS |
|---|---|---|---|
| Agent | `run_agent_windows.py` | `run_agent_ubuntu.py` | `run_agent_macos.py` |
| Settings snapshot / diff / restore | `snapshot_windows.py` (registry) | `snapshot_ubuntu.py` (gsettings + config files) | Not available |

Shared by all: `agent_core.py` (the agent loop) and `personas/`.

## Setup (inside a test VM, once)

**Windows**
1. Install Python 3.10+, then `pip install -r requirements.txt`.
2. `setx ANTHROPIC_API_KEY "sk-ant-..."`, then open a new terminal.
3. `python run_agent_windows.py --selftest`, then open `selftest.png` to check it.

**Ubuntu**
1. On the login screen, click the gear icon and choose **"Ubuntu on Xorg"**.
   The agent cannot see or click the screen under Wayland.
2. `sudo apt install python3-pip python3-venv python3-tk python3-dev scrot`
3. `python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt`
4. Add `export ANTHROPIC_API_KEY="sk-ant-..."` to `~/.bashrc`, then open a new terminal.
5. `python3 run_agent_ubuntu.py --selftest`, then open `selftest.png` to check it.

**macOS**
1. Use a disposable macOS test VM where supported; do not run an autonomous
   settings-changing experiment on your everyday computer.
2. Install Python 3.10+, then from the project directory run:
   `python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt`.
3. Ensure the project `.env` contains `ANTHROPIC_API_KEY=...`; the macOS runner
   loads it automatically. An already-exported environment variable takes precedence.
4. In **System Settings → Privacy & Security**, grant **Screen Recording** and
   **Accessibility** access to the app launching Python (usually Terminal), then
   restart that app.
5. Run `python3 run_agent_macos.py --selftest` and open `selftest.png` to confirm
   screen capture works.

Before an experiment, take a clean VM snapshot when using a VM.

On macOS, the agent briefly shows activity messages, cursor-action labels, and
typed text in a floating, click-through bubble near the pointer. Private
reasoning is not shown verbatim; the bubble uses a short status such as
"Reviewing the screen" instead. Messages stay visible for about 2.6 seconds
with a typewriter reveal, smooth movement, and a fade. The activity message
stays visible while the cursor moves.

## Desktop launcher

After installing the project dependencies, run `python privacy_gui.py` (use
`python3` on macOS/Linux). It opens a local launcher in your default browser;
the local web server uses Python's standard library. Choose a persona and run
mode, start a local screen self-test, view run output, stop an active run, or
open the output folder. The self-test does not call the API or interact with
the screen.

On macOS, **Plan app queue** asks Claude to choose privacy-relevant apps from
the installed-app inventory. App names and bundle IDs are sent to Anthropic
for this planning request; local app paths are not. System Settings is listed
first, followed by installed browsers and other privacy-relevant apps. Select
an app and start it when ready. After each app, the queue pauses so you can
start another app, skip one, or jump to a different app. Skip and jump during
a run take effect at the next safe action-batch boundary. Each run is prompted
to change privacy settings in the selected app only.

Starting an agent run requires confirmation; use it only in a disposable test
VM because screenshots are sent to Anthropic and active modes can change
settings. Minimize the browser during the agent's countdown.

## One experiment run

Examples are for Windows; on Ubuntu use `python3`, `run_agent_ubuntu.py` and
`snapshot_ubuntu.py`. On macOS use `python3 run_agent_macos.py`; a macOS
settings snapshot/diff/restore tool is not included.

1. Restore the clean VM snapshot and start screen recording (OBS).
2. `python snapshot_windows.py snapshot before.json`
3. Run the agent:
   ```
   python run_agent_windows.py --persona personas/privacy_max.txt
   ```
   Minimize the terminal during the 5 s countdown; the agent then works on its own.
4. `python snapshot_windows.py snapshot after.json`
5. `python snapshot_windows.py diff before.json after.json > diff.txt`
   lists every setting the run changed. Compare it with the agent's `summary.txt`.
6. Save the run folder, `diff.txt`, and the recording.

**Emergency stop:** move the mouse into any screen corner, or press Ctrl+C.

## Conditions

| `--condition` | What happens |
|---|---|
| `autonomous` (default) | Agent acts alone; nobody answers its questions. |
| `interactive` | When the agent asks a question, type the answer in the terminal (answer only from the persona text). Press Enter on an empty line to end. |
| `advice` | Agent only looks at the screen and writes instructions to `advice.txt`; a teammate follows them literally, by hand. |

## Output: `runs/<time>_<os>_<persona>_<condition>_<model>/`

| File | Contents |
|---|---|
| `meta.json` | OS, persona, condition, model, outcome, number of turns, token usage, which model served the run |
| `summary.txt` | the agent's final claim of what it changed (compare with the diff to find silent failures) |
| `advice.txt` | the instructions, in the advice condition |
| `log.jsonl` | every model response and every action, step by step |
| `screenshots/` | every screenshot sent to the model |

## Options

- `--model` (default `claude-opus-5-5`), `--effort` (default `medium`)
- `--max-steps` (default 40 model turns)
- `--no-fallback`: by default, if the model declines for policy reasons, the API retries on
  another Claude model. `meta.json` records this in `served_by` / `fallback_used`; drop or
  rerun such runs, or pass `--no-fallback` to turn it off.
- `--task`: the task sentence placed before the persona text.

## Snapshot tools

- **Find where a toggle is stored:** snapshot, flip one toggle in Settings, snapshot, diff.
- **Undo a run without VM snapshots:** `restore before.json after.json`.
  - Windows: values under HKLM need an administrator terminal.
  - Ubuntu: GNOME settings are restored directly; changed system files are printed as `sudo cp` commands.

## Known limits

- Types ASCII text only.
- Uses the primary display only; screenshots are sent at 1280 px on the long edge.
- The Ubuntu version is not yet tested on a real Ubuntu machine.
