"""Click-through native overlay showing text while the macOS agent types."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pyautogui


WORKER_PATH = Path(__file__).resolve()
ACTION_HOLD_SECONDS = 2.6
ACTIVITY_CHARACTER_SECONDS = 0.03
ACTIVITY_LINE_HOLD_SECONDS = 2.6
FADE_SECONDS = 0.28
TYPED_TEXT_HOLD_SECONDS = 2.6


class MacTypingOverlay:
    def __init__(self):
        self.process: subprocess.Popen[str] | None = None
        self.lock = threading.Lock()
        self.disabled = False
        self.pending_until = 0.0

    def _start(self):
        if self.process is not None:
            if self.process.poll() is None:
                return
            self.process.wait()
            self.process = None
        self.process = subprocess.Popen(
            [sys.executable, "-u", str(WORKER_PATH), "--worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None, text=True, encoding="utf-8", bufsize=1,
        )
        if self.process.stdout is None or self.process.stdout.readline().strip() != "ready":
            process = self.process
            self.process = None
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            raise RuntimeError("The macOS typing overlay could not start.")

    def _send(self, payload: dict):
        with self.lock:
            self._start()
            process = self.process
            if process is None or process.stdin is None or process.stdout is None:
                raise RuntimeError("The macOS typing overlay is unavailable.")
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()
            result = process.stdout.readline().strip()
            if result != "ok":
                raise RuntimeError(f"The macOS typing overlay failed: {result or 'worker exited'}.")

    def show(self, text: str):
        if self.disabled:
            return
        x, y = pyautogui.position()
        try:
            self._send({"action": "cursor", "text": text, "x": x, "y": y})
            self.pending_until = max(
                self.pending_until,
                time.monotonic() + ACTION_HOLD_SECONDS + FADE_SECONDS,
            )
        except (OSError, RuntimeError) as error:
            self._disable(error)

    def activity(self, text: str):
        if self.disabled:
            return
        lines = [line.strip()[:64] for line in text.splitlines() if line.strip()]
        if not lines:
            return
        x, y = pyautogui.position()
        try:
            visible_lines = lines[:4]
            self._send({"action": "activity", "lines": visible_lines, "x": x, "y": y})
            total_display = sum(
                min(len(line), 64) * ACTIVITY_CHARACTER_SECONDS
                + ACTIVITY_LINE_HOLD_SECONDS + FADE_SECONDS
                for line in visible_lines
            )
            self.pending_until = time.monotonic() + total_display
        except (OSError, RuntimeError) as error:
            self._disable(error)

    def write(self, text: str):
        if not text:
            return
        if self.disabled:
            pyautogui.write(text, interval=0.02)
            return
        typed = ""
        for index, character in enumerate(text):
            typed += character
            x, y = pyautogui.position()
            try:
                self._send({
                    "action": "update", "text": typed[-64:], "x": x, "y": y, "tail": True,
                })
            except (OSError, RuntimeError) as error:
                self._disable(error)
                pyautogui.write(text[index:], interval=0.02)
                return
            pyautogui.write(character, interval=0.02)
        self.pending_until = time.monotonic() + TYPED_TEXT_HOLD_SECONDS + FADE_SECONDS
        self._hide(TYPED_TEXT_HOLD_SECONDS)

    def _disable(self, error: Exception):
        self.close()
        self.disabled = True
        print(
            f"Warning: cursor overlay unavailable; continuing without preview: {error}",
            file=sys.stderr,
        )

    def _hide(self, delay: float = TYPED_TEXT_HOLD_SECONDS):
        if not self.disabled and self.process is not None and self.process.poll() is None:
            try:
                self._send({"action": "hide", "delay": delay})
            except (OSError, RuntimeError) as error:
                self._disable(error)

    def close(self):
        delay = self.pending_until - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        with self.lock:
            process = self.process
            self.process = None
            if process is None or process.poll() is not None:
                return
            if process.stdin is not None:
                try:
                    process.stdin.write('{"action":"stop"}\n')
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def _run_worker():
    if sys.platform != "darwin":
        raise SystemExit("The native typing overlay is only available on macOS.")

    import AppKit
    import objc

    class OverlayController(AppKit.NSObject):
        def init(self):
            self = objc.super(OverlayController, self).init()
            if self is None:
                return None

            self.panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                AppKit.NSMakeRect(0, 0, 120, 40),
                AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
                AppKit.NSBackingStoreBuffered,
                False,
            )
            self.panel.setOpaque_(False)
            self.panel.setBackgroundColor_(AppKit.NSColor.clearColor())
            self.panel.setIgnoresMouseEvents_(True)
            self.panel.setHidesOnDeactivate_(False)
            self.panel.setLevel_(AppKit.NSStatusWindowLevel)
            self.panel.setCollectionBehavior_(
                AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                | AppKit.NSWindowCollectionBehaviorStationary
                | AppKit.NSWindowCollectionBehaviorIgnoresCycle
            )

            self.backdrop = AppKit.NSView.alloc().initWithFrame_(
                AppKit.NSMakeRect(0, 0, 120, 40)
            )
            self.backdrop.setWantsLayer_(True)
            self.backdrop.layer().setBackgroundColor_(
                AppKit.NSColor.colorWithCalibratedWhite_alpha_(0.08, 0.93).CGColor()
            )
            self.backdrop.layer().setCornerRadius_(11)

            self.label = AppKit.NSTextField.alloc().initWithFrame_(
                AppKit.NSMakeRect(12, 9, 96, 22)
            )
            self.label.setEditable_(False)
            self.label.setSelectable_(False)
            self.label.setBezeled_(False)
            self.label.setDrawsBackground_(False)
            self.label.setTextColor_(AppKit.NSColor.whiteColor())
            self.label.setFont_(AppKit.NSFont.systemFontOfSize_(14))
            self.label.setLineBreakMode_(AppKit.NSLineBreakByTruncatingHead)
            self.backdrop.addSubview_(self.label)
            self.panel.setContentView_(self.backdrop)
            self.fade_timer = None
            self.activity_timer = None
            self.activity_lines = []
            self.activity_position = (0, 0)
            self.activity_text = ""
            self.activity_current_line = ""
            self.activity_offset = 0
            self.activity_active = False
            self.visible = False
            return self

        def updateWithPayload_(self, payload):
            self.label.setStringValue_(payload["text"])
            self.label.setLineBreakMode_(
                AppKit.NSLineBreakByTruncatingHead if payload.get("tail")
                else AppKit.NSLineBreakByTruncatingTail
            )
            self.label.sizeToFit()
            screen = AppKit.NSScreen.mainScreen()
            bounds = screen.visibleFrame()
            available_width = max(bounds.size.width - 24, 1)
            label_width = min(max(self.label.frame().size.width, 36), 396, available_width)
            width, height = label_width + 24, 40
            self.backdrop.setFrame_(AppKit.NSMakeRect(0, 0, width, height))
            self.label.setFrame_(AppKit.NSMakeRect(12, 9, label_width, 22))

            x, y = float(payload["x"]), float(payload["y"])
            left = min(max(x + 16, bounds.origin.x), bounds.origin.x + bounds.size.width - width)
            bottom = bounds.origin.y + bounds.size.height - y - height - 18
            if bottom < bounds.origin.y:
                bottom = min(y + 18, bounds.origin.y + bounds.size.height - height)
            frame = AppKit.NSMakeRect(left, bottom, width, height)

            if self.fade_timer is not None:
                self.fade_timer.invalidate()
                self.fade_timer = None
            if not self.visible:
                self.panel.setAlphaValue_(0)
                self.panel.orderFrontRegardless()
                self.visible = True
            AppKit.NSAnimationContext.beginGrouping()
            AppKit.NSAnimationContext.currentContext().setDuration_(0.2)
            self.panel.animator().setFrame_display_(frame, True)
            self.panel.animator().setAlphaValue_(1)
            AppKit.NSAnimationContext.endGrouping()
            hold = float(payload.get("hold", ACTION_HOLD_SECONDS if not payload.get("tail") else 0.8))
            self.fade_timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                hold, self, "fadeOut:", None, False
            )

        def showStatus_(self, payload):
            self._clearActivityQueue()
            self.updateWithPayload_(payload)

        def showCursorStatus_(self, payload):
            if self.activity_active:
                self.activity_position = (float(payload["x"]), float(payload["y"]))
                x, y = self.activity_position
                self.updateWithPayload_({
                    "text": self.activity_text, "x": x, "y": y,
                    "hold": ACTIVITY_LINE_HOLD_SECONDS,
                })
                return
            self.updateWithPayload_(payload)

        def showActivity_(self, payload):
            self._clearActivityQueue()
            self.activity_lines = list(payload["lines"])
            self.activity_position = (float(payload["x"]), float(payload["y"]))
            self.activity_active = bool(self.activity_lines)
            self.showNextActivityLine_(None)

        def showNextActivityLine_(self, _timer):
            self.activity_timer = None
            if not self.activity_lines:
                self.activity_active = False
                return
            self.activity_current_line = self.activity_lines.pop(0)[:64]
            self.activity_text = ""
            self.activity_offset = 0
            self.showNextActivityCharacter_(None)

        def showNextActivityCharacter_(self, _timer):
            self.activity_timer = None
            if self.activity_offset < len(self.activity_current_line):
                self.activity_text += self.activity_current_line[self.activity_offset]
                self.activity_offset += 1
                x, y = self.activity_position
                self.updateWithPayload_({
                    "text": self.activity_text, "x": x, "y": y,
                    "tail": True, "hold": ACTIVITY_LINE_HOLD_SECONDS,
                })
                self.activity_timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    ACTIVITY_CHARACTER_SECONDS, self, "showNextActivityCharacter:", None, False
                )
                return

            self.activity_timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                ACTIVITY_LINE_HOLD_SECONDS + FADE_SECONDS,
                self, "showNextActivityLine:", None, False
            )

        def _clearActivityQueue(self):
            if self.activity_timer is not None:
                self.activity_timer.invalidate()
                self.activity_timer = None
            self.activity_lines = []
            self.activity_active = False

        def hideOverlay_(self, _payload):
            self._clearActivityQueue()
            if self.fade_timer is not None:
                self.fade_timer.invalidate()
            self.fade_timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                float(_payload.get("delay", TYPED_TEXT_HOLD_SECONDS)),
                self, "fadeOut:", None, False
            )

        def fadeOut_(self, _timer):
            self.fade_timer = None
            AppKit.NSAnimationContext.beginGrouping()
            AppKit.NSAnimationContext.currentContext().setDuration_(FADE_SECONDS)
            self.panel.animator().setAlphaValue_(0)
            AppKit.NSAnimationContext.endGrouping()
            self.visible = False

        def stopWorker_(self, _payload):
            AppKit.NSApplication.sharedApplication().terminate_(None)

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    controller = OverlayController.alloc().init()
    print("ready", flush=True)

    def read_commands():
        for line in sys.stdin:
            try:
                payload = json.loads(line)
                action = payload.get("action")
                if action == "update":
                    selector = "showStatus:"
                elif action == "cursor":
                    selector = "showCursorStatus:"
                elif action == "activity":
                    selector = "showActivity:"
                elif action == "hide":
                    selector = "hideOverlay:"
                elif action == "stop":
                    selector = "stopWorker:"
                else:
                    raise ValueError("unknown overlay command")
                controller.performSelectorOnMainThread_withObject_waitUntilDone_(
                    selector, payload, True
                )
                print("ok", flush=True)
                if action == "stop":
                    break
            except Exception as error:
                print(f"error: {error}", flush=True)
        else:
            controller.performSelectorOnMainThread_withObject_waitUntilDone_(
                "stopWorker:", {}, True
            )

    threading.Thread(target=read_commands, daemon=True).start()
    app.run()


if __name__ == "__main__" and "--worker" in sys.argv:
    _run_worker()
