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

import sys
from pathlib import Path

if sys.platform != "darwin":
    sys.exit("This is the macOS version. Use the platform-specific runner for your OS.")

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import pyautogui

import agent_core


def vscroll(notches: int):
    pyautogui.scroll(notches)


def hscroll(notches: int):
    pyautogui.hscroll(-notches)


MACOS = agent_core.OSProfile(tag="macos", name="macOS",
                             vscroll=vscroll, hscroll=hscroll, win_key="command")

if __name__ == "__main__":
    agent_core.main(MACOS, __doc__)
