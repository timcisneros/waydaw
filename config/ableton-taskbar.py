"""Associate the guarded Live editor with its installed KDE launcher."""
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time


DESKTOP_FILE = "_KDE_NET_WM_DESKTOP_FILE"
LIVE_TITLE = "Ableton Live 12 Suite"
LAUNCHERS = {
    "ableton": "wine/Programs/Ableton Live 12 Suite.desktop",
    "waydaw": "com.timcis.WayDAW.desktop",
}


def installed_launcher(applications, receipt, launcher=None):
    if launcher is not None and launcher not in LAUNCHERS:
        return None
    names = (LAUNCHERS[launcher],) if launcher is not None else LAUNCHERS.values()
    try:
        record = json.loads(receipt.read_text())
        if record.get("version") != 1 or record.get("applications") != str(applications):
            return None
        installed = record["installed"]
        pending = record.get("pending_install", {})
        for name in names:
            path = applications / name
            if ((name in installed or name in pending) and path.is_file() and not path.is_symlink()
                    and path.read_text() in (installed.get(name), pending.get(name))):
                return path
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        pass
    return None


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=1)


def candidate_windows(output):
    for line in output.splitlines():
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        window, _, pid, window_class, _, title = fields
        if (re.fullmatch(r"0x[0-9a-fA-F]+", window) and pid.isdecimal()
                and window_class == "steam_proton.steam_proton" and title.endswith(LIVE_TITLE)):
            yield window, int(pid)


def assign_window(candidates, desktop, discover, group):
    app = discover()
    if int(app["owner"][0]) != group:
        return False
    windows = [window for window, pid in candidates if pid == app["pid"]]
    if len(windows) != 1:
        return False
    window = windows[0]
    props = command("xprop", "-id", window, "_NET_WM_PID", "_NET_WM_WINDOW_TYPE", DESKTOP_FILE).splitlines()
    if (f'_NET_WM_PID(CARDINAL) = {app["pid"]}' not in props
            or "_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL" not in props):
        return False
    if discover() != app:
        return False
    # Honor an application-provided identity or one assigned by the user.
    if any(line.startswith(f"{DESKTOP_FILE}(") for line in props):
        return True
    command("xprop", "-id", window, "-f", DESKTOP_FILE, "8u", "-set", DESKTOP_FILE, str(desktop))
    print(f"ableton_taskbar_desktop_file={desktop}", flush=True)
    return True


def main(parent):
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local/state")
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or state) / "waydaw"
    desktop = installed_launcher(data / "applications", state / "waydaw/desktop-install.json",
                                 os.environ.get("WAYDAW_DESKTOP_LAUNCHER"))
    if desktop is None:
        return
    root = Path(__file__).resolve().parents[1]
    guard = runpy.run_path(str(root / "config/midi-routing.py"))["guarded_application"]

    def discover():
        return guard(root, runtime)

    deadline = time.monotonic() + 90
    while os.getppid() == parent and time.monotonic() < deadline:
        try:
            windows = list(candidate_windows(command("wmctrl", "-lpx")))
            if windows and assign_window(windows, desktop, discover, os.getpgrp()):
                return
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass  # Live or its window may still be starting, or may have closed.
        time.sleep(0.5)


if __name__ == "__main__":
    main(int(sys.argv[1]))
