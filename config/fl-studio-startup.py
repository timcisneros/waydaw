#!/usr/bin/env python3
"""Report FL Studio startup window readiness to KWin."""

from collections import Counter
import ctypes as c
import json
import os
from pathlib import Path
import sys
import time


ROLES = {"main", "welcome"}
KWIN = "org.kde.KWin"
SCRIPTING = "org.kde.kwin.Scripting"
SERVICE = "org.waydaw.FLStartup"
STARTUP_DONE = b"End of startup log"


class StartupLogs:
    """Recognize completion in the current FL Studio launch's log."""

    def __init__(self, directory):
        self.directory = directory
        self.previous = {}
        for path in directory.glob("Startup *.log"):
            try:
                stat = path.stat()
                self.previous[path] = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            except FileNotFoundError:
                continue

    def complete(self):
        for path in self.directory.glob("Startup *.log"):
            try:
                with path.open("rb") as stream:
                    stat = os.fstat(stream.fileno())
                    previous = self.previous.get(path)
                    if previous == (stat.st_ino, stat.st_size, stat.st_mtime_ns):
                        continue
                    offset = max(0, stat.st_size - 16384)
                    if previous and previous[0] == stat.st_ino and stat.st_size >= previous[1]:
                        offset = max(offset, previous[1])
                    stream.seek(offset)
                    if any(line.rstrip().endswith(STARTUP_DONE) for line in stream.read(16384).splitlines()):
                        return True
            except FileNotFoundError:
                continue
        return False


class WindowAttributes(c.Structure):
    _fields_ = [
        ("x", c.c_int), ("y", c.c_int), ("width", c.c_int), ("height", c.c_int),
        ("border_width", c.c_int), ("depth", c.c_int), ("visual", c.c_void_p),
        ("root", c.c_ulong), ("class_", c.c_int), ("bit_gravity", c.c_int),
        ("win_gravity", c.c_int), ("backing_store", c.c_int), ("backing_planes", c.c_ulong),
        ("backing_pixel", c.c_ulong), ("save_under", c.c_int), ("colormap", c.c_ulong),
        ("map_installed", c.c_int), ("map_state", c.c_int), ("all_event_masks", c.c_long),
        ("your_event_mask", c.c_long), ("do_not_propagate_mask", c.c_long),
        ("override_redirect", c.c_int), ("screen", c.c_void_p),
    ]


class XWindows:
    def __init__(self):
        x11 = c.CDLL("libX11.so.6")
        ptr, ulong = c.c_void_p, c.c_ulong

        def bind(name, result, *args):
            fn = getattr(x11, name)
            fn.restype, fn.argtypes = result, args
            return fn

        self.display = bind("XOpenDisplay", ptr, c.c_char_p)(None)
        if not self.display:
            raise RuntimeError("XWayland display unavailable")
        self.root = bind("XDefaultRootWindow", ulong, ptr)(self.display)
        self.free = bind("XFree", c.c_int, ptr)
        self.close = bind("XCloseDisplay", c.c_int, ptr)
        self.query_tree = bind("XQueryTree", c.c_int, ptr, ulong, c.POINTER(ulong),
                               c.POINTER(ulong), c.POINTER(c.POINTER(ulong)), c.POINTER(c.c_uint))
        self.attributes = bind("XGetWindowAttributes", c.c_int, ptr, ulong, c.POINTER(WindowAttributes))
        self.property = bind("XGetWindowProperty", c.c_int, ptr, ulong, ulong, c.c_long,
                             c.c_long, c.c_int, ulong, c.POINTER(ulong), c.POINTER(c.c_int),
                             c.POINTER(ulong), c.POINTER(ulong), c.POINTER(ptr))
        self.image = bind("XGetImage", ptr, ptr, ulong, c.c_int, c.c_int, c.c_uint,
                          c.c_uint, ulong, c.c_int)
        self.pixel = bind("XGetPixel", ulong, ptr, c.c_int, c.c_int)
        self.destroy_image = bind("XDestroyImage", c.c_int, ptr)
        # A candidate can disappear between the root query and a sample.
        error_type = c.CFUNCTYPE(c.c_int, ptr, ptr)
        self.error_handler = error_type(lambda display, event: 0)
        bind("XSetErrorHandler", ptr, error_type)(self.error_handler)
        atom = bind("XInternAtom", ulong, ptr, c.c_char_p, c.c_int)
        self.atoms = {name: atom(self.display, name.encode("ascii"), 0) for name in (
            "_NET_WM_PID", "WM_CLASS", "_NET_WM_NAME", "WM_NAME",
        )}

    def value(self, window, key):
        kind, fmt, count, remaining, data = c.c_ulong(), c.c_int(), c.c_ulong(), c.c_ulong(), c.c_void_p()
        status = self.property(self.display, window, self.atoms[key], 0, 128, 0, 0, c.byref(kind),
                               c.byref(fmt), c.byref(count), c.byref(remaining), c.byref(data))
        if not data:
            return None
        try:
            if status != 0:
                return None
            if fmt.value == 32 and count.value == 1:
                return c.cast(data, c.POINTER(c.c_ulong))[0]
            if fmt.value == 8:
                return c.string_at(data, count.value).decode("utf-8", "replace").rstrip("\0")
            return None
        finally:
            self.free(data)

    def children(self):
        root, parent, count = c.c_ulong(), c.c_ulong(), c.c_uint()
        ids = c.POINTER(c.c_ulong)()
        if not self.query_tree(self.display, self.root, c.byref(root), c.byref(parent),
                               c.byref(ids), c.byref(count)) or not ids:
            return []
        try:
            return ids[:count.value]
        finally:
            self.free(ids)

    def candidate(self, pid, role):
        splash = False
        candidates = []
        for window in self.children():
            if self.value(window, "_NET_WM_PID") != pid or self.value(window, "WM_CLASS") != "fl64.exe\0fl64.exe":
                continue
            a = WindowAttributes()
            if not self.attributes(self.display, window, c.byref(a)) or a.map_state != 2:
                continue
            if min(a.width, a.height) < 32:
                continue
            title = self.value(window, "_NET_WM_NAME") or self.value(window, "WM_NAME") or ""
            if a.override_redirect:
                splash |= a.depth == 32 and not title
            elif (role == "main" and title in ("FL Studio", "FL Studio 2026") or
                  role == "welcome" and (title == "Welcome to FL Studio" or title.startswith("Welcome to FL Studio - "))):
                candidates.append((window, a))
        if len(candidates) != 1 or role == "main" and splash:
            return None
        return candidates[0]

    def painted(self, window, a):
        width, height = min(a.width, 600), min(a.height, 490)
        image = self.image(self.display, window, (a.width-width)//2, (a.height-height)//2,
                           width, height, 0xffffff, 2)
        if not image:
            return False
        try:
            pixels = Counter(self.pixel(image, x*width//25, y*height//25)
                             for y in range(1, 25) for x in range(1, 25))
            # Exclude the uniform black and white initialization frames, and the
            # first partially painted state that still has a uniform background.
            return len(pixels) >= 8 and max(pixels.values()) < 390
        finally:
            self.destroy_image(image)


def observe(pid, release, directory, native, log_directory):
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib

    roles = {"main"} if native else ROLES
    windows = None if native else XWindows()
    logs = StartupLogs(log_directory)
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    owner = bus.get_name_owner(KWIN)
    loop = GLib.MainLoop()
    requested, presented = set(), set()

    class Startup(dbus.service.Object):
        @dbus.service.method(SERVICE, in_signature="s", out_signature="b",
                             sender_keyword="sender", async_callbacks=("reply", "error"))
        def WaitForPaint(self, role, sender, reply, error):
            if sender != owner or role not in roles or role in requested:
                reply(False)
                return
            requested.add(role)
            deadline = time.monotonic() + (6 if native else 4)
            last, consecutive = None, 0
            startup_complete = role != "main"

            def sample():
                nonlocal last, consecutive, startup_complete
                if time.monotonic() >= deadline:
                    reply(False)
                    return GLib.SOURCE_REMOVE
                if not startup_complete:
                    startup_complete = logs.complete()
                if native:
                    if startup_complete:
                        print("FL Studio startup paint confirmed: native editor", flush=True)
                        reply(True)
                        return GLib.SOURCE_REMOVE
                    return GLib.SOURCE_CONTINUE
                candidate = windows.candidate(pid, role)
                if candidate and windows.painted(*candidate):
                    window = candidate[0]
                    consecutive = consecutive + 1 if last == window else 1
                    last = window
                    if consecutive >= 2 and startup_complete:
                        print(f"FL Studio startup paint confirmed: {role} (X11 {window:#x})", flush=True)
                        reply(True)
                        return GLib.SOURCE_REMOVE
                else:
                    last, consecutive = None, 0
                return GLib.SOURCE_CONTINUE

            GLib.timeout_add(30 if native else 45, sample)

        @dbus.service.method(SERVICE, in_signature="s", out_signature="", sender_keyword="sender")
        def Presented(self, role, sender):
            if sender == owner and role in requested:
                presented.add(role)
                if presented == roles:
                    loop.quit()

    service = Startup(bus, "/Startup")
    name = "waydaw-fl-startup-" + directory.name
    script = directory / "startup.js"
    template = Path(__file__).resolve().parent / "kwin/waydaw-fl-startup.js"
    script.write_text(f"const targetPid = {pid};\n"
                      f"const targetBus = {json.dumps(str(bus.get_unique_name()))};\n"
                      f"const nativeStartup = {json.dumps(native)};\n"
                      f"const scriptName = {json.dumps(name)};\n" + template.read_text())
    scripting = dbus.Interface(bus.get_object(owner, "/Scripting", introspect=False), SCRIPTING)
    # Pin the process before releasing the launcher. A pidfd observes exit even if
    # Wine never opens a window or the process ID is subsequently reused.
    pid_fd = os.pidfd_open(pid)
    script_id = -1
    try:
        if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1] != str(os.getppid()):
            raise RuntimeError("startup observer expects the launcher's own Wine child")
        script_id = scripting.loadScript(str(script), name, signature="ss", timeout=3)
        if script_id < 0:
            raise RuntimeError("KWin declined the startup script")
        runner = bus.get_object(owner, f"/Scripting/Script{script_id}", introspect=False)
        runner.run(dbus_interface="org.kde.kwin.Script", signature="", timeout=3)
        release()
        GLib.io_add_watch(pid_fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN, lambda *_: loop.quit())
        GLib.timeout_add_seconds(54, loop.quit)
        loop.run()
    finally:
        if script_id >= 0:
            scripting.unloadScript(name, signature="s", timeout=3)
        service.remove_from_connection()
        os.close(pid_fd)
        if windows is not None:
            windows.close(windows.display)


if __name__ == "__main__":
    pid, gate, directory, native, logs = sys.argv[1:]
    with os.fdopen(int(gate), "wb") as pipe:
        def release():
            if not pipe.closed:
                pipe.write(b"ready\n")
                pipe.close()

        try:
            observe(int(pid), release, Path(directory), native == "1", Path(logs))
        except Exception as exc:
            print(f"FL Studio startup paint observer unavailable: {exc}", file=sys.stderr)
        finally:
            release()
