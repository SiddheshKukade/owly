"""
Privacy-settings agent for macOS.

Grant Terminal (or the app launching Python) Screen Recording and Accessibility
permissions in System Settings before running.

  python3 run_agent_macos.py --selftest
  python3 run_agent_macos.py --persona personas/privacy_max.txt
  python3 run_agent_macos.py --persona personas/balanced.txt --condition interactive
  python3 run_agent_macos.py --persona personas/privacy_max.txt --condition advice

Emergency stop: move the mouse into any screen corner, or press Ctrl+C.
"""

import atexit
import sys
from pathlib import Path

if sys.platform != "darwin":
    sys.exit("This is the macOS version. Use the platform-specific runner for your OS.")

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import pyautogui

import agent_core
from macos_typing_overlay import MacTypingOverlay


def vscroll(notches: int):
    pyautogui.scroll(notches)


def hscroll(notches: int):
    pyautogui.hscroll(-notches)


typing_overlay = MacTypingOverlay()
atexit.register(typing_overlay.close)

MACOS = agent_core.OSProfile(tag="macos", name="macOS",
                             vscroll=vscroll, hscroll=hscroll, win_key="command",
                             type_text=typing_overlay.write,
                             cursor_status=typing_overlay.show,
                             activity_status=typing_overlay.activity)

if __name__ == "__main__":
    agent_core.main(MACOS, __doc__)
