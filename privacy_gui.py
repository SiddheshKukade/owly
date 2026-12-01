"""Local browser-based launcher for the privacy-settings agent."""

import html
import hmac
import json
import secrets
import subprocess
import sys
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

    def _append_output(self, text: str):
        with self.lock:
            self.output = (self.output + text)[-MAX_OUTPUT_CHARS:]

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


def make_page(token: str, personas: list[Path], os_name: str) -> bytes:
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
      Runs send screenshots to Anthropic. Active modes can change settings. During the 5-second countdown, minimize this browser window.
    </div>
    <div class="actions">
      <button class="primary" id="start">Start agent</button>
      <button id="selftest">Screen self-test (no API)</button>
      <button class="danger" id="stop" disabled>Stop</button>
      <span class="spacer"></span>
      <button id="open-runs">Open runs folder</button>
    </div>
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
const output = document.querySelector("#output");
const statusText = document.querySelector("#status");
const dot = document.querySelector("#dot");
const answerForm = document.querySelector("#answer-form");
const answerInput = document.querySelector("#answer");
const conditionSelect = document.querySelector("#condition");
const modeHint = document.querySelector("#mode-hint");
let lastOutput = "";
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

async function poll() {
  try {
    const data = await request("/api/status");
    const busy = ["running", "waiting", "stopping"].includes(data.state);
    document.querySelector("#start").disabled = busy || !document.querySelector("#persona").value;
    document.querySelector("#selftest").disabled = busy;
    document.querySelector("#stop").disabled = !busy;
    document.querySelector("#persona").disabled = busy;
    conditionSelect.disabled = busy;
    answerForm.classList.toggle("visible", data.state === "waiting");
    statusText.textContent = {
      ready: `Ready - ${data.os_name}`,
      running: "Agent running",
      waiting: "Waiting for your answer",
      stopping: "Stopping",
      finished: "Finished successfully",
      failed: `Finished with exit code ${data.exit_code}`,
    }[data.state] || data.state;
    dot.className = `dot ${data.state}`;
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
        self.page = make_page(token, controller.personas, controller.os_name)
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
