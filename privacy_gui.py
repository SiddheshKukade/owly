"""Local browser-based launcher for the privacy-settings agent."""

import html
import hmac
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


PROJECT_DIR = Path(__file__).resolve().parent
PERSONAS_DIR = PROJECT_DIR / "personas"
RUNS_DIR = PROJECT_DIR / "runs"
RUNNERS = {
    "darwin": ("macOS", "run_agent_macos.py"),
    "win32": ("Windows 11", "run_agent_windows.py"),
    "linux": ("Ubuntu", "run_agent_ubuntu.py"),
}
CONDITIONS = {"autonomous", "interactive", "advice"}
INTERACTIVE_PROMPT = "Answer Claude (press Enter to end the run): "
MAX_OUTPUT_CHARS = 24000


def runner_for_platform(platform: str = sys.platform) -> tuple[str, str]:
    try:
        return RUNNERS[platform]
    except KeyError:
        raise RuntimeError(f"This launcher does not support platform {platform!r}.") from None


class AgentController:
    def __init__(self):
        self.os_name, self.runner_name = runner_for_platform()
        self.runner_path = PROJECT_DIR / self.runner_name
        self.personas = sorted(PERSONAS_DIR.glob("*.txt"))
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.state = "ready"
        self.output = ""
        self.exit_code: int | None = None
        self.app_queue: list[dict] = []
        self.queue_phase = "idle"
        self.queue_selected_index: int | None = None
        self.queue_running_index: int | None = None
        self.pending_queue_control: dict | None = None
        self.queue_control_dir: Path | None = None
        self.queue_control_file: Path | None = None
        self.queue_run_outcome: str | None = None
        self.queue_error: str | None = None

    def _append_output(self, text: str):
        with self.lock:
            self.output = (self.output + text)[-MAX_OUTPUT_CHARS:]

    def _next_pending_index(self, start: int) -> int | None:
        if not self.app_queue:
            return None
        for offset in range(1, len(self.app_queue) + 1):
            index = (start + offset) % len(self.app_queue)
            if self.app_queue[index]["status"] == "pending":
                return index
        return None

    def _cleanup_queue_control(self):
        if self.queue_control_dir is not None:
            import shutil
            shutil.rmtree(self.queue_control_dir)
            self.queue_control_dir = None
            self.queue_control_file = None

    def _finish_queue_run(self, code: int):
        index = self.queue_running_index
        control = self.pending_queue_control
        if index is None:
            return
        finished = code == 0 and self.queue_run_outcome == "finished"
        if control is None:
            self.app_queue[index]["status"] = "completed" if finished else "failed"
            self.queue_selected_index = self._next_pending_index(index)
        elif finished:
            self.app_queue[index]["status"] = "completed"
            self.queue_selected_index = (
                control["index"] if control["action"] == "jump"
                else self._next_pending_index(index)
            )
        elif control["action"] == "skip":
            self.app_queue[index]["status"] = "skipped"
            self.queue_selected_index = self._next_pending_index(index)
        else:
            self.app_queue[index]["status"] = "pending"
            self.queue_selected_index = control["index"]
        self.queue_running_index = None
        self.pending_queue_control = None
        self._cleanup_queue_control()
        if all(app["status"] in {"completed", "skipped"} for app in self.app_queue):
            self.queue_phase = "complete"

    def _read_output(self, process: subprocess.Popen[str]):
        if process.stdout is None:
            return
        pending = ""
        prompt_tail = ""
        while True:
            char = process.stdout.read(1)
            if not char:
                break
            pending += char
            prompt_tail = (prompt_tail + char)[-len(INTERACTIVE_PROMPT):]
            if prompt_tail == INTERACTIVE_PROMPT:
                self._append_output(pending)
                pending = ""
                with self.lock:
                    if self.process is process:
                        self.state = "waiting"
                prompt_tail = ""
            elif char == "\n":
                if pending.startswith("Run "):
                    with self.lock:
                        parts = pending.strip().split()
                        if len(parts) > 1:
                            self.queue_run_outcome = parts[1]
                self._append_output(pending)
                pending = ""
                prompt_tail = ""
        if pending:
            self._append_output(pending)

        code = process.wait()
        with self.lock:
            if self.process is process:
                self.process = None
                self.exit_code = code
                self.state = "finished" if code == 0 else "failed"
                self._finish_queue_run(code)

    def start(self, persona_name: str | None = None, condition: str | None = None,
              self_test: bool = False):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                raise ValueError("An agent process is already running.")
            if not self.runner_path.is_file():
                raise FileNotFoundError(f"Runner not found: {self.runner_path}")

            self.output = ""
            self.exit_code = None
            if self_test:
                command = [sys.executable, "-u", str(self.runner_path), "--selftest"]
            else:
                persona = next(
                    (path for path in self.personas if path.name == persona_name), None
                )
                if persona is None:
                    raise ValueError("Choose one of the available privacy profiles.")
                if condition not in CONDITIONS:
                    raise ValueError("Choose a valid run mode.")
                command = [
                    sys.executable, "-u", str(self.runner_path),
                    "--persona", str(persona),
                    "--condition", condition,
                ]

            process = subprocess.Popen(
                command, cwd=PROJECT_DIR, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
            self.process = process
            self.state = "running"
            threading.Thread(target=self._read_output, args=(process,), daemon=True).start()

    def prepare_queue(self):
        if self.os_name != "macOS":
            raise ValueError("The installed-app queue is available only on macOS.")
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                raise ValueError("Wait for the current agent run to finish first.")
            if self.queue_phase == "preparing":
                raise ValueError("The app queue is already being prepared.")
            self.queue_phase = "preparing"
            self.queue_error = None
            self.app_queue = []
            self.queue_selected_index = None
            self.output = ""
            self.state = "preparing"
        threading.Thread(target=self._prepare_queue_worker, daemon=True).start()

    def _set_queue_error(self, error: Exception):
        with self.lock:
            self.queue_phase = "failed"
            self.queue_error = str(error)
            self.state = "failed"

    def _prepare_queue_worker(self):
        try:
            from dotenv import load_dotenv
            import anthropic
            from macos_app_queue import discover_macos_apps, propose_privacy_queue

            load_dotenv(PROJECT_DIR / ".env")
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ValueError("Set ANTHROPIC_API_KEY in .env or the environment before planning.")
            inventory = discover_macos_apps()
            client = anthropic.Anthropic()
            queue = propose_privacy_queue(client, inventory, "claude-opus-5-5")
        except (ImportError, OSError, ValueError) as error:
            self._set_queue_error(error)
            return
        except anthropic.APIError as error:
            self._set_queue_error(error)
            return

        with self.lock:
            self.app_queue = [{**app, "status": "pending"} for app in queue]
            self.queue_selected_index = 0 if self.app_queue else None
            self.queue_phase = "ready"
            self.state = "ready"
            self.output = f"Prepared a queue of {len(queue)} privacy-relevant apps.\n"

    def _write_queue_control(self, control: dict):
        if self.queue_control_file is None:
            raise ValueError("No app queue run is active.")
        temporary = self.queue_control_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(control), encoding="utf-8")
        temporary.replace(self.queue_control_file)
        self.pending_queue_control = control

    def select_queue_item(self, index: int):
        with self.lock:
            if self.queue_phase not in {"ready", "complete"} or self.queue_running_index is not None:
                raise ValueError("Wait for the current app run to stop before selecting an app.")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.app_queue):
                raise ValueError("Choose an app from the prepared queue.")
            self.queue_selected_index = index

    def jump_to_queue_item(self, index: int):
        with self.lock:
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.app_queue):
                raise ValueError("Choose an app from the prepared queue.")
            if self.queue_running_index is not None:
                if self.pending_queue_control is not None:
                    raise ValueError("An app queue control is already waiting to be applied.")
                self._write_queue_control({"action": "jump", "index": index})
                self.queue_selected_index = index
                return
            self.queue_selected_index = index

    def skip_queue_item(self):
        with self.lock:
            index = self.queue_running_index
            if index is not None:
                if self.pending_queue_control is not None:
                    raise ValueError("An app queue control is already waiting to be applied.")
                self._write_queue_control({"action": "skip"})
                return
            index = self.queue_selected_index
            if index is None or not self.app_queue:
                raise ValueError("There is no selected app to skip.")
            self.app_queue[index]["status"] = "skipped"
            self.queue_selected_index = self._next_pending_index(index)
            if self.queue_selected_index is None:
                self.queue_phase = "complete"

    def start_queue_item(self, persona_name: str | None, condition: str | None):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                raise ValueError("An agent process is already running.")
            if self.queue_phase not in {"ready", "complete"} or self.queue_selected_index is None:
                raise ValueError("Prepare a queue and select an app first.")
            persona = next((path for path in self.personas if path.name == persona_name), None)
            if persona is None:
                raise ValueError("Choose one of the available privacy profiles.")
            if condition not in CONDITIONS:
                raise ValueError("Choose a valid run mode.")
            index = self.queue_selected_index
            app = self.app_queue[index]
            self.queue_control_dir = Path(tempfile.mkdtemp(prefix="privacy-agent-queue-"))
            self.queue_control_file = self.queue_control_dir / "control.json"
            command = [
                sys.executable, "-u", str(self.runner_path),
                "--persona", str(persona),
                "--condition", condition,
                "--countdown", "2",
                "--target-app-name", app["name"],
                "--target-app-path", app["path"],
                "--target-app-category", app["category"],
                "--control-file", str(self.queue_control_file),
            ]
            try:
                process = subprocess.Popen(
                    command, cwd=PROJECT_DIR, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                )
            except OSError:
                self._cleanup_queue_control()
                raise
            self.app_queue[index]["status"] = "running"
            self.queue_running_index = index
            self.pending_queue_control = None
            self.queue_run_outcome = None
            self.process = process
            self.state = "running"
            self.exit_code = None
            self.output = ""
            threading.Thread(target=self._read_output, args=(process,), daemon=True).start()

    def stop(self):
        with self.lock:
            process = self.process
            if process is not None and process.poll() is None:
                self.state = "stopping"
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

    def answer(self, text: str):
        with self.lock:
            process = self.process
            if self.state != "waiting" or process is None or process.stdin is None:
                raise ValueError("The agent is not waiting for an answer.")
            try:
                process.stdin.write(text + "\n")
                process.stdin.flush()
            except BrokenPipeError:
                raise ValueError("The agent stopped before the answer could be sent.") from None
            self.state = "running"

    def status(self) -> dict:
        with self.lock:
            return {
                "state": self.state,
                "output": self.output,
                "exit_code": self.exit_code,
                "os_name": self.os_name,
                "queue_phase": self.queue_phase,
                "queue_error": self.queue_error,
                "queue_selected_index": self.queue_selected_index,
                "queue_running_index": self.queue_running_index,
                "queue_control_pending": self.pending_queue_control is not None,
                "queue": [
                    {key: app[key] for key in ("name", "bundle_id", "category", "reason", "status")}
                    for app in self.app_queue
                ],
            }

    def open_runs(self):
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            command = ["explorer", str(RUNS_DIR)]
        elif sys.platform == "darwin":
            command = ["open", str(RUNS_DIR)]
        else:
            command = ["xdg-open", str(RUNS_DIR)]
        subprocess.Popen(command)


class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_page(token: str, personas: list[Path], os_name: str, is_macos: bool = False) -> bytes:
    options = "".join(
        f'<option value="{html.escape(path.name, quote=True)}">'
        f'{html.escape(path.stem.replace("_", " ").title())}</option>'
        for path in personas
    )
    page = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Privacy Agent</title>
  <style>
    :root { color-scheme: light; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #172033; background: #f3f5f9; }
    * { box-sizing: border-box; }
    body { margin: 0; padding: 32px 18px; }
    main { max-width: 780px; margin: auto; }
    .hero { border-radius: 18px; padding: 26px 30px; color: white; background: linear-gradient(125deg, #18233a, #293d68); box-shadow: 0 12px 30px #1720331c; }
    .eyebrow { color: #aab8d5; font-size: 12px; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; }
    h1 { margin: 8px 0 5px; font-size: 29px; letter-spacing: -.03em; }
    .hero p { margin: 0; color: #d3dcee; }
    .card { margin-top: 16px; padding: 22px; background: white; border: 1px solid #e7eaf0; border-radius: 15px; box-shadow: 0 5px 18px #1720330b; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
    label { display: block; margin: 0 0 7px; color: #303b50; font-size: 13px; font-weight: 650; }
    select, input { width: 100%; min-height: 43px; padding: 10px 12px; border: 1px solid #d8deea; border-radius: 9px; background: #fff; color: #172033; font: inherit; }
    select:focus, input:focus { outline: 3px solid #4f46e526; border-color: #4f46e5; }
    .hint { margin: 8px 0 0; color: #69758b; font-size: 12px; }
    .warning { margin-top: 16px; padding: 13px 15px; border: 1px solid #f3d9a5; border-radius: 11px; background: #fff8e9; color: #76521d; font-size: 13px; line-height: 1.5; }
    .warning strong { display: block; margin-bottom: 3px; color: #8a4b08; }
    .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; margin-top: 16px; }
    button { min-height: 40px; padding: 9px 14px; border: 1px solid #d8deea; border-radius: 9px; background: white; color: #29364d; font: inherit; font-size: 13px; font-weight: 650; cursor: pointer; }
    button:hover:not(:disabled) { background: #f4f6fb; }
    button:disabled { opacity: .48; cursor: not-allowed; }
    button.primary { border-color: #4f46e5; background: #4f46e5; color: white; }
    button.primary:hover:not(:disabled) { background: #4338ca; }
    button.danger { color: #a33838; }
    .spacer { flex: 1; }
    .activity-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
    h2 { margin: 0; font-size: 16px; }
    .status { color: #68758c; font-size: 12px; }
    .dot { display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 50%; background: #8792a5; }
    .dot.running, .dot.waiting { background: #d59029; }
    .dot.finished { background: #26936b; }
    .dot.failed { background: #cf4c4c; }
    pre { height: 215px; overflow: auto; margin: 0; padding: 14px; border-radius: 10px; background: #101827; color: #d9e2f2; font: 12px/1.55 ui-monospace, SFMono-Regular, Menlo, monospace; white-space: pre-wrap; overflow-wrap: anywhere; }
    .answer { display: none; gap: 8px; margin-top: 11px; }
    .answer.visible { display: flex; }
    .answer input { flex: 1; }
    .queue[hidden] { display: none; }
    .queue-list { display: grid; gap: 8px; margin-top: 13px; }
    .queue-item { display: flex; align-items: center; gap: 12px; padding: 11px 12px; border: 1px solid #e7eaf0; border-radius: 10px; }
    .queue-item.selected { border-color: #6b63e8; background: #f7f6ff; }
    .queue-item.running { border-color: #d59029; background: #fffaf0; }
    .queue-copy { min-width: 0; flex: 1; }
    .queue-name { font-size: 13px; font-weight: 650; }
    .queue-detail { margin-top: 3px; color: #69758b; font-size: 11px; line-height: 1.4; }
    .queue-status { color: #68758c; font-size: 11px; white-space: nowrap; }
    .queue-item button { min-height: 34px; padding: 7px 10px; }
    .foot { display: flex; justify-content: space-between; gap: 12px; margin-top: 12px; color: #758198; font-size: 11px; }
    @media (max-width: 560px) { body { padding: 16px 10px; } .hero { padding: 22px; } .grid { grid-template-columns: 1fr; } .card { padding: 17px; } .foot { flex-direction: column; } }
  </style>
</head>
<body>
<main>
  <header class="hero">
    <div class="eyebrow">Local launcher</div>
    <h1>Privacy Agent</h1>
    <p>Configure __OS_NAME__ privacy settings with Claude.</p>
  </header>
  <section class="card">
    <div class="grid">
      <div>
        <label for="persona">Privacy profile</label>
        <select id="persona">__PERSONA_OPTIONS__</select>
      </div>
      <div>
        <label for="condition">Run mode</label>
        <select id="condition">
          <option value="advice">Advice only</option>
          <option value="autonomous">Autonomous</option>
          <option value="interactive">Interactive</option>
        </select>
      </div>
    </div>
    <p class="hint" id="mode-hint">Claude returns instructions; it will not click or type.</p>
    <div class="warning">
      <strong>Use a disposable test VM only</strong>
      Runs send screenshots to Anthropic. Active modes can change settings. During the countdown, minimize this browser window.
    </div>
    <div class="actions">
      <button class="primary" id="start">__START_LABEL__</button>
      <button id="selftest">Screen self-test (no API)</button>
      <button class="danger" id="stop" disabled>Stop</button>
      <span class="spacer"></span>
      <button id="open-runs">Open runs folder</button>
    </div>
  </section>
  <section class="card queue" id="queue-card" hidden>
    <div class="activity-head">
      <h2>App queue</h2>
      <span class="status" id="queue-status">Not prepared</span>
    </div>
    <p class="hint">Queue planning sends installed app names and bundle IDs to Anthropic, not app paths. Each app run sends screenshots; active modes are instructed to change privacy settings in the selected app only.</p>
    <div class="actions">
      <button class="primary" id="start-selected" disabled>Start selected app</button>
      <button id="skip-selected" disabled>Skip selected app</button>
    </div>
    <div class="queue-list" id="queue-list"></div>
  </section>
  <section class="card">
    <div class="activity-head">
      <h2>Activity</h2>
      <span class="status"><i class="dot" id="dot"></i><span id="status">Ready</span></span>
    </div>
    <pre id="output" aria-live="polite">Choose a profile and run mode, or try the local screen self-test.</pre>
    <form class="answer" id="answer-form">
      <input id="answer" autocomplete="off" placeholder="Type an answer (blank ends the run)">
      <button class="primary" type="submit">Send answer</button>
    </form>
    <div class="foot">
      <span>Emergency stop: move the mouse to any screen corner.</span>
      <button id="close" class="danger">Close launcher</button>
    </div>
  </section>
</main>
<script>
const TOKEN = __TOKEN__;
const IS_MACOS = __IS_MACOS__;
const output = document.querySelector("#output");
const statusText = document.querySelector("#status");
const dot = document.querySelector("#dot");
const answerForm = document.querySelector("#answer-form");
const answerInput = document.querySelector("#answer");
const conditionSelect = document.querySelector("#condition");
const modeHint = document.querySelector("#mode-hint");
let lastOutput = "";
let lastQueueRender = "";
let pollTimer;

async function request(path, body) {
  const options = { headers: { "X-Agent-Token": TOKEN } };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function showError(error) {
  statusText.textContent = error.message;
  dot.className = "dot failed";
}

function updateModeHint() {
  const hints = {
    advice: "Claude returns instructions; it will not click or type.",
    autonomous: "Claude will operate the computer without asking questions.",
    interactive: "Claude may ask a question; answer it in the activity panel.",
  };
  modeHint.textContent = hints[conditionSelect.value];
}
conditionSelect.addEventListener("change", updateModeHint);

async function renderQueue(data, busy) {
  const card = document.querySelector("#queue-card");
  if (!IS_MACOS) return;
  card.hidden = data.queue_phase === "idle";
  const queueStatus = document.querySelector("#queue-status");
  const runningApp = data.queue[data.queue_running_index];
  queueStatus.textContent = data.queue_error
    ? `Queue failed: ${data.queue_error}`
    : runningApp
      ? (data.queue_control_pending
        ? "Applying your switch at the next safe boundary"
        : `Running ${runningApp.name}`)
      : ({
        preparing: "Planning privacy-relevant apps…",
        ready: "Choose an app to start",
        complete: "Queue complete",
        failed: "Queue planning failed",
      }[data.queue_phase] || "Not prepared");
  const selected = data.queue_selected_index;
  const canControl = data.queue_phase === "ready" || data.queue_phase === "complete";
  document.querySelector("#start-selected").disabled =
    busy || selected === null || !data.queue.length;
  document.querySelector("#skip-selected").disabled =
    (selected === null && data.queue_running_index === null) ||
    (!canControl && data.queue_running_index === null) ||
    data.queue_control_pending;
  const renderKey = JSON.stringify([
    data.queue, selected, data.queue_running_index, busy, data.queue_control_pending,
  ]);
  if (renderKey === lastQueueRender) return;
  lastQueueRender = renderKey;
  const list = document.querySelector("#queue-list");
  list.replaceChildren();
  const labels = {
    system_settings: "System Settings",
    browser: "Browser",
    built_in: "Built-in app",
    other: "Other app",
  };
  data.queue.forEach((app, index) => {
    const row = document.createElement("div");
    row.className = "queue-item";
    if (index === selected) row.classList.add("selected");
    if (index === data.queue_running_index) row.classList.add("running");
    const copy = document.createElement("div");
    copy.className = "queue-copy";
    const name = document.createElement("div");
    name.className = "queue-name";
    name.textContent = app.name;
    const detail = document.createElement("div");
    detail.className = "queue-detail";
    detail.textContent = `${labels[app.category] || app.category} · ${app.reason}`;
    copy.append(name, detail);
    const status = document.createElement("span");
    status.className = "queue-status";
    status.textContent = app.status;
    const button = document.createElement("button");
    button.textContent = busy ? "Jump here" : (index === selected ? "Selected" : "Select");
    button.disabled = data.queue_control_pending || (!busy && index === selected);
    button.addEventListener("click", async () => {
      try {
        await request(busy ? "/api/queue/jump" : "/api/queue/select", { index });
      } catch (error) { showError(error); }
    });
    row.append(copy, status, button);
    list.append(row);
  });
}

async function poll() {
  try {
    const data = await request("/api/status");
    const busy = ["running", "waiting", "stopping", "preparing"].includes(data.state);
    document.querySelector("#start").disabled =
      busy || (!IS_MACOS && !document.querySelector("#persona").value);
    document.querySelector("#selftest").disabled = busy;
    document.querySelector("#stop").disabled = !busy;
    document.querySelector("#persona").disabled = busy;
    conditionSelect.disabled = busy;
    answerForm.classList.toggle("visible", data.state === "waiting");
    statusText.textContent = {
      ready: `Ready - ${data.os_name}`,
      preparing: "Planning app queue",
      running: "Agent running",
      waiting: "Waiting for your answer",
      stopping: "Stopping",
      finished: "Finished successfully",
      failed: `Finished with exit code ${data.exit_code}`,
    }[data.state] || data.state;
    dot.className = `dot ${data.state}`;
    await renderQueue(data, busy);
    if (data.output !== lastOutput) {
      const follow = output.scrollTop + output.clientHeight >= output.scrollHeight - 24;
      output.textContent = data.output || "No output yet.";
      if (follow) output.scrollTop = output.scrollHeight;
      lastOutput = data.output;
    }
  } catch (error) {
    showError(error);
  }
  pollTimer = window.setTimeout(poll, 600);
}

document.querySelector("#start").addEventListener("click", async () => {
  const mode = conditionSelect.value;
  if (IS_MACOS) {
    const details = "Queue planning sends installed app names and bundle IDs to Anthropic. Later app runs send screenshots; active modes can change privacy settings in the selected app.";
    if (!window.confirm(`${details}\n\nContinue only inside a disposable test VM?`)) return;
    try { await request("/api/queue/prepare", {}); }
    catch (error) { showError(error); }
    return;
  }
  const details = mode === "advice"
    ? "This sends screenshots to Anthropic and returns instructions without controlling the computer."
    : "This sends screenshots to Anthropic and can control the mouse and keyboard to change settings.";
  if (!window.confirm(`${details}\n\nContinue only inside a disposable test VM?`)) return;
  try {
    await request("/api/start", {
      persona: document.querySelector("#persona").value,
      condition: mode,
    });
  } catch (error) { showError(error); }
});

document.querySelector("#start-selected").addEventListener("click", async () => {
  if (!window.confirm("Start the selected app? The agent is instructed to change privacy settings only in that app. Continue only inside a disposable test VM.")) return;
  try {
    await request("/api/queue/start", {
      persona: document.querySelector("#persona").value,
      condition: conditionSelect.value,
    });
  } catch (error) { showError(error); }
});

document.querySelector("#skip-selected").addEventListener("click", async () => {
  try { await request("/api/queue/skip", {}); }
  catch (error) { showError(error); }
});

document.querySelector("#selftest").addEventListener("click", async () => {
  try { await request("/api/selftest", {}); }
  catch (error) { showError(error); }
});

document.querySelector("#stop").addEventListener("click", async () => {
  try { await request("/api/stop", {}); }
  catch (error) { showError(error); }
});

document.querySelector("#open-runs").addEventListener("click", async () => {
  try { await request("/api/open-runs", {}); }
  catch (error) { showError(error); }
});

answerForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = answerInput.value;
  if (!text.trim() && !window.confirm("Send an empty answer and end the run?")) return;
  try {
    await request("/api/answer", { text });
    answerInput.value = "";
    answerForm.classList.remove("visible");
  } catch (error) { showError(error); }
});

document.querySelector("#close").addEventListener("click", async () => {
  if (!window.confirm("Close the launcher? Any running agent will be stopped.")) return;
  try { await request("/api/close", {}); }
  catch (error) { showError(error); }
  window.clearTimeout(pollTimer);
  statusText.textContent = "Launcher closed. You can close this browser tab.";
});

poll();
</script>
</body>
</html>"""
    page = (
        page.replace("__OS_NAME__", html.escape(os_name))
        .replace("__PERSONA_OPTIONS__", options)
        .replace("__TOKEN__", json.dumps(token))
        .replace("__IS_MACOS__", json.dumps(is_macos))
        .replace("__START_LABEL__", "Plan app queue" if is_macos else "Start agent")
    )
    return page.encode("utf-8")


class RequestHandler(BaseHTTPRequestHandler):
    server: "AgentHTTPServer"

    def _valid_host(self) -> bool:
        return hmac.compare_digest(
            self.headers.get("Host", ""),
            f"127.0.0.1:{self.server.server_port}",
        )

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return hmac.compare_digest(
            self.headers.get("X-Agent-Token", ""), self.server.token
        )

    def do_GET(self):
        if not self._valid_host():
            self._send_json(403, {"error": "Invalid host"})
            return
        route = urlparse(self.path).path
        if route == "/":
            body = self.server.page
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
                "form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)
            return
        if route == "/api/status":
            if not self._authorized():
                self._send_json(403, {"error": "Unauthorized"})
                return
            self._send_json(200, self.server.controller.status())
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if not self._valid_host():
            self._send_json(403, {"error": "Invalid host"})
            return
        if not self._authorized():
            self._send_json(403, {"error": "Unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request length"})
            return
        if length < 0 or length > 16384:
            self._send_json(413, {"error": "Request too large"})
            return
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid JSON"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"error": "Expected a JSON object"})
            return

        route = urlparse(self.path).path
        try:
            if route == "/api/start":
                self.server.controller.start(data.get("persona"), data.get("condition"))
            elif route == "/api/queue/prepare":
                self.server.controller.prepare_queue()
            elif route == "/api/queue/select":
                self.server.controller.select_queue_item(data.get("index"))
            elif route == "/api/queue/start":
                self.server.controller.start_queue_item(data.get("persona"), data.get("condition"))
            elif route == "/api/queue/skip":
                self.server.controller.skip_queue_item()
            elif route == "/api/queue/jump":
                self.server.controller.jump_to_queue_item(data.get("index"))
            elif route == "/api/selftest":
                self.server.controller.start(self_test=True)
            elif route == "/api/stop":
                self.server.controller.stop()
            elif route == "/api/answer":
                text = data.get("text")
                if not isinstance(text, str):
                    raise ValueError("Answer must be text.")
                self.server.controller.answer(text)
            elif route == "/api/open-runs":
                self.server.controller.open_runs()
            elif route == "/api/close":
                self.server.controller.stop()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self._send_json(404, {"error": "Not found"})
                return
        except ValueError as error:
            self._send_json(409, {"error": str(error)})
            return
        except OSError as error:
            self._send_json(500, {"error": str(error)})
            return
        self._send_json(200, {"ok": True})

    def log_message(self, _format: str, *_args):
        return


class AgentHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, controller, token):
        self.controller = controller
        self.token = token
        self.page = make_page(
            token, controller.personas, controller.os_name, is_macos=sys.platform == "darwin"
        )
        super().__init__(address, handler)


def main():
    try:
        controller = AgentController()
    except RuntimeError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
    if not controller.runner_path.is_file():
        print(f"Runner not found: {controller.runner_path}", file=sys.stderr)
        raise SystemExit(1)
    if not controller.personas:
        print(f"No privacy profiles found in {PERSONAS_DIR}", file=sys.stderr)
        raise SystemExit(1)

    token = secrets.token_urlsafe(32)
    server = AgentHTTPServer(("127.0.0.1", 0), RequestHandler, controller, token)
    address = f"http://127.0.0.1:{server.server_port}/"
    print(f"Privacy Agent launcher: {address}")
    print("Press Ctrl+C here to close the launcher.")
    webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nClosing launcher.")
    finally:
        controller.stop()
        server.server_close()


if __name__ == "__main__":
    main()
