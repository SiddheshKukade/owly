"""
Privacy-settings agent for Windows 11 (run inside the Windows test VM).

  python run_agent_windows.py --selftest
  python run_agent_windows.py --persona personas/privacy_max.txt
  python run_agent_windows.py --persona personas/balanced.txt --condition interactive
  python run_agent_windows.py --persona personas/privacy_max.txt --condition advice

Emergency stop: move the mouse into any screen corner, or press Ctrl+C.
"""

import ctypes
import sys

if sys.platform != "win32":
    sys.exit("This is the Windows version. On Ubuntu use run_agent_ubuntu.py.")

# Must run before any screenshot so screenshots and clicks share one
# (physical) pixel space even with display scaling at 125% / 150%.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import pyautogui

import agent_core

WHEEL_DELTA = 120   # pyautogui on Windows sends raw wheel deltas; one notch is 120


def vscroll(notches: int):
    pyautogui.scroll(notches * WHEEL_DELTA)


def hscroll(notches: int):
    # Shift + wheel scrolls sideways in Windows apps
    pyautogui.keyDown("shift")
    try:
        pyautogui.scroll(notches * WHEEL_DELTA)
    finally:
        pyautogui.keyUp("shift")


WINDOWS = agent_core.OSProfile(tag="windows", name="Windows 11",
                               vscroll=vscroll, hscroll=hscroll, win_key="win")

if __name__ == "__main__":
    agent_core.main(WINDOWS, __doc__)
