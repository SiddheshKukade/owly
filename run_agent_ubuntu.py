"""
Privacy-settings agent for Ubuntu (run inside the Ubuntu test VM).

Needs an X11 session: on the login screen, click the gear icon and choose
"Ubuntu on Xorg". pyautogui cannot take screenshots or click under Wayland.

  python3 run_agent_ubuntu.py --selftest
  python3 run_agent_ubuntu.py --persona personas/privacy_max.txt
  python3 run_agent_ubuntu.py --persona personas/balanced.txt --condition interactive
  python3 run_agent_ubuntu.py --persona personas/privacy_max.txt --condition advice

Emergency stop: move the mouse into any screen corner, or press Ctrl+C.
"""

import os
import sys

if not sys.platform.startswith("linux"):
    sys.exit("This is the Ubuntu version. On Windows use run_agent_windows.py.")
if os.environ.get("XDG_SESSION_TYPE") == "wayland":
    sys.exit('This session uses Wayland. Log out, choose "Ubuntu on Xorg" on the login screen, and retry.')
if not os.environ.get("DISPLAY"):
    sys.exit("No DISPLAY found. Run this from a terminal inside the Ubuntu desktop session.")

import pyautogui

import agent_core


def vscroll(notches: int):
    pyautogui.scroll(notches)       # X11: one click per wheel notch


def hscroll(notches: int):
    pyautogui.hscroll(-notches)     # pyautogui on X11: positive = right; ours: positive = left


UBUNTU = agent_core.OSProfile(tag="ubuntu", name="Ubuntu",
                              vscroll=vscroll, hscroll=hscroll, win_key="win")

if __name__ == "__main__":
    agent_core.main(UBUNTU, __doc__)
