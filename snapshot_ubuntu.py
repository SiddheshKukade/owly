"""
Settings snapshots for the privacy-settings experiments (Ubuntu only).

  python3 snapshot_ubuntu.py snapshot before.json     # save GNOME settings + privacy config files
  python3 snapshot_ubuntu.py diff before.json after.json
  python3 snapshot_ubuntu.py restore before.json after.json

Uses:
  - Find where a Settings toggle is stored: snapshot, flip the toggle, snapshot, diff.
  - See what an agent run changed: snapshot before and after the run, diff.
  - Undo a run on a machine without VM snapshots: restore. GNOME settings are
    restored directly; changed system files are written to a folder next to the
    snapshot and printed as `sudo cp` commands to run yourself.
"""

import difflib
import json
import subprocess
import sys
from pathlib import Path

# System-wide privacy settings that live outside gsettings. Unreadable files are skipped.
CONFIG_FILES = [
    "/etc/default/apport",                                    # crash reports (apport)
    "/etc/whoopsie",                                          # error reports to Canonical
    "/etc/popularity-contest.conf",                           # package usage statistics
    "/var/lib/NetworkManager/NetworkManager-intern.conf",     # connectivity checking toggle
    "/etc/NetworkManager/NetworkManager.conf",
    "/etc/NetworkManager/conf.d/20-connectivity-ubuntu.conf",
]

# GNOME keys that change on their own (window sizes, recent lists, layouts): not settings.
NOISY_PREFIXES = [
    "org.gnome.Settings ", "org.gnome.ControlCenter ", "org.gnome.control-center ",
    "org.gtk.Settings.FileChooser ", "org.gtk.gtk4.Settings.FileChooser ",
    "org.gnome.nautilus.window-state ", "org.gnome.shell app-picker-layout",
    "org.gnome.shell command-history", "org.gnome.desktop.input-sources mru-sources",
    "org.gnome.evolution-data-server ", "org.gnome.gedit.state",
    "org.gnome.TextEditor last-save-directory", "org.gnome.Terminal.Legacy.Settings ",
    "org.gnome.desktop.notifications application-children",
]


def read_gsettings() -> dict:
    out = subprocess.run(["gsettings", "list-recursively"], capture_output=True, text=True, check=True).stdout
    values = {}
    for line in out.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3:
            schema, key, value = parts
            values[f"{schema} {key}"] = value
    return values


def read_files() -> dict:
    files = {}
    for path in CONFIG_FILES:
        try:
            files[path] = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    return files


def snapshot(path):
    data = {"gsettings": read_gsettings(), "files": read_files()}
    Path(path).write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"saved {len(data['gsettings'])} GNOME settings and {len(data['files'])} config files to {path}")


def is_noisy(name: str) -> bool:
    return any(name.startswith(p) for p in NOISY_PREFIXES)


def gsettings_changes(before, after):
    """List of (schema-and-key, before value or None, after value or None)."""
    b, a = before["gsettings"], after["gsettings"]
    return [(k, b.get(k), a.get(k)) for k in sorted(set(b) | set(a))
            if b.get(k) != a.get(k) and not is_noisy(k)]


def file_changes(before, after):
    b, a = before["files"], after["files"]
    return [(p, b.get(p), a.get(p)) for p in sorted(set(b) | set(a)) if b.get(p) != a.get(p)]


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def show_diff(before, after):
    changes = gsettings_changes(before, after)
    for name, old, new in changes:
        print(f"{name}\n    {old if old is not None else '(absent)'}  ->  {new if new is not None else '(absent)'}")
    files = file_changes(before, after)
    for path, old, new in files:
        print(f"\nFILE {path}")
        for line in difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(),
                                         "before", "after", lineterm="", n=0):
            print("    " + line)
    print(f"\n{len(changes)} changed GNOME setting(s), {len(files)} changed file(s)")


def restore(before, after, before_path):
    for name, old, new in gsettings_changes(before, after):
        schema, key = name.split(" ", 1)
        if old is None:
            print(f"skipped  {name}: did not exist before")
            continue
        r = subprocess.run(["gsettings", "set", schema, key, old], capture_output=True, text=True)
        if r.returncode == 0:
            print(f"restored {name} -> {old}")
        else:
            print(f"FAILED   {name}: {r.stderr.strip()}")

    files = file_changes(before, after)
    if files:
        backup_dir = Path(before_path).with_suffix(".restore")
        backup_dir.mkdir(exist_ok=True)
        print("\nSystem files changed; restore them yourself with:")
        for path, old, new in files:
            if old is None:
                print(f"    sudo rm {path}")
                continue
            copy = backup_dir / path.strip("/").replace("/", "__")
            copy.write_text(old, encoding="utf-8")
            print(f"    sudo cp {copy} {path}")


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("snapshot", "diff", "restore"):
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "snapshot":
        snapshot(sys.argv[2])
        return
    before, after = load(sys.argv[2]), load(sys.argv[3])
    if cmd == "diff":
        show_diff(before, after)
    else:
        restore(before, after, sys.argv[2])


if __name__ == "__main__":
    main()
