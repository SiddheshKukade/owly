"""
Registry snapshots for the privacy-settings experiments (Windows only).

  python snapshot_windows.py snapshot before.json     # save privacy-related registry values
  python snapshot_windows.py diff before.json after.json
  python snapshot_windows.py restore before.json after.json

Uses:
  - Find where a Settings toggle is stored: snapshot, flip the toggle, snapshot, diff.
  - See what an agent run changed: snapshot before and after the run, diff.
  - Undo a run on a machine without VM snapshots: restore (HKLM values need an
    administrator terminal; failures are listed).
"""

import json
import sys
import winreg

ROOTS = [
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion"),
    ("HKCU", r"Software\Microsoft\InputPersonalization"),
    ("HKCU", r"Software\Microsoft\Personalization"),
    ("HKCU", r"Software\Microsoft\Speech_OneCore\Settings"),
    ("HKCU", r"Software\Microsoft\Siuf"),
    ("HKCU", r"Software\Microsoft\Input"),
    ("HKCU", r"Control Panel\International\User Profile"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\DataCollection"),
    ("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\DataCollection"),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Diagnostics"),
    ("HKLM", r"SYSTEM\CurrentControlSet\Services\lfsvc\Service\Configuration"),
]
HIVES = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}

# Subtrees that change on their own (recent files, usage counters, caches): not settings.
NOISY_KEY_PARTS = [
    r"\Explorer\RecentDocs", r"\Explorer\UserAssist", r"\Explorer\FeatureUsage",
    r"\Explorer\ComDlg32", r"\Explorer\SessionInfo", r"\Explorer\TypedPaths",
    r"\Explorer\RunMRU", r"\Explorer\StartPage", r"\Explorer\Taskband", r"\Explorer\Streams",
    r"\Explorer\BamThrottling", r"\Explorer\MenuOrder", r"\Explorer\CIDOpen", r"\Explorer\CIDSave",
    r"\CloudStore", r"\Notifications\Data", r"\Search\JumplistData", r"\Search\RecentApps",
    r"\Store\Cache", r"\Shell Extensions\Cached", r"\Group Policy",r"\Internet Settings\5.0\Cache",
    r"\WindowsUpdate", r"\PushNotifications", r"\BackgroundAccessApplications\Sync",
    r"\IrisService", r"\RulesEngine", r"\UnifiedConsent", r"\Diagnostics\DiagTrack",
    r"\SystemSettings\ConfirmatorPosition",
]
NOISY_VALUE_PREFIXES = ("LastUsedTime", "LastSetTime")


def encode(data):
    if isinstance(data, bytes):
        return {"hex": data.hex()}
    return data


def decode(data):
    if isinstance(data, dict) and "hex" in data:
        return bytes.fromhex(data["hex"])
    return data


def walk(hive_name, path, out):
    try:
        key = winreg.OpenKey(HIVES[hive_name], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except OSError:
        return
    with key:
        values = {}
        i = 0
        while True:
            try:
                name, data, typ = winreg.EnumValue(key, i)
            except OSError:
                break
            values[name] = [typ, encode(data)]
            i += 1
        out[f"{hive_name}\\{path}"] = values
        i = 0
        subkeys = []
        while True:
            try:
                subkeys.append(winreg.EnumKey(key, i))
            except OSError:
                break
            i += 1
    for sub in subkeys:
        walk(hive_name, f"{path}\\{sub}", out)


def snapshot(path):
    out = {}
    for hive, root in ROOTS:
        walk(hive, root, out)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f)
    print(f"saved {sum(len(v) for v in out.values())} values in {len(out)} keys to {path}")


def is_noisy(key, value):
    return any(p.lower() in key.lower() for p in NOISY_KEY_PARTS) or value.startswith(NOISY_VALUE_PREFIXES)


def diff(before, after):
    """List of (key, value_name, before [type, data] or None, after [type, data] or None)."""
    changes = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key, {}), after.get(key, {})
        for name in sorted(set(b) | set(a)):
            if b.get(name) != a.get(name) and not is_noisy(key, name):
                changes.append((key, name, b.get(name), a.get(name)))
    return changes


def show(v):
    if v is None:
        return "(absent)"
    typ, data = v
    if isinstance(data, dict):
        h = data["hex"]
        return f"binary {h[:40]}{'...' if len(h) > 40 else ''}"
    return repr(data)


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def restore(before, after):
    failed = []
    for key, name, old, new in diff(before, after):
        hive_name, path = key.split("\\", 1)
        try:
            if old is None:
                with winreg.OpenKey(HIVES[hive_name], path, 0,
                                    winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                    winreg.DeleteValue(k, name)
            else:
                with winreg.CreateKeyEx(HIVES[hive_name], path, 0,
                                        winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                    winreg.SetValueEx(k, name, 0, old[0], decode(old[1]))
            print(f"restored {key} [{name}] -> {show(old)}")
        except OSError as e:
            failed.append((key, name, old, e))
            print(f"FAILED   {key} [{name}]: {e}")
    if failed:
        print(f"\n{len(failed)} value(s) could not be restored; rerun from an administrator terminal.")
    return failed


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("snapshot", "diff", "restore"):
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "snapshot":
        snapshot(sys.argv[2])
        return
    before, after = load(sys.argv[2]), load(sys.argv[3])
    if cmd == "diff":
        changes = diff(before, after)
        for key, name, old, new in changes:
            print(f"{key}\n    [{name}]  {show(old)}  ->  {show(new)}")
        print(f"\n{len(changes)} changed value(s)")
    else:
        restore(before, after)


if __name__ == "__main__":
    main()
