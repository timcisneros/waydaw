"""Taskbar metadata is scoped to the owned Ableton editor window."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
TASKBAR = runpy.run_path(str(ROOT / "config/ableton-taskbar.py"))
DESKTOP_FILE = TASKBAR["DESKTOP_FILE"]


class TaskbarTests(unittest.TestCase):
    def test_installed_launcher_prefers_the_preserved_ableton_shortcut(self):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory) / "applications"
            ableton = applications / "wine/Programs/Ableton Live 12 Suite.desktop"
            waydaw = applications / "com.timcis.WayDAW.desktop"
            receipt = Path(directory) / "desktop-install.json"
            ableton.parent.mkdir(parents=True)
            contents = {ableton.relative_to(applications).as_posix(): "Ableton", waydaw.name: "WayDAW"}
            receipt.write_text(json.dumps({"version": 1, "applications": str(applications), "installed": contents}))
            ableton.write_text("Ableton")
            waydaw.write_text("WayDAW")
            select = TASKBAR["installed_launcher"]
            self.assertEqual(select(applications, receipt), ableton)
            self.assertEqual(select(applications, receipt, "ableton"), ableton)
            self.assertEqual(select(applications, receipt, "waydaw"), waydaw)
            self.assertIsNone(select(applications, receipt, "fl-studio"))
            ableton.write_text("Modified independently")
            self.assertEqual(select(applications, receipt), waydaw)
            self.assertIsNone(select(applications, receipt, "ableton"))
            waydaw.unlink()
            self.assertIsNone(select(applications, receipt))

    def test_client_list_filters_for_ableton_under_proton(self):
        output = """0x00000001 0 500 steam_proton.steam_proton fixture Untitled - Ableton Live 12 Suite
0x00000002 0 501 steam_proton.steam_proton fixture Ableton Index
0x00000003 0 500 fl64.exe.fl64.exe fixture Untitled - Ableton Live 12 Suite
"""
        self.assertEqual(list(TASKBAR["candidate_windows"](output)), [("0x00000001", 500)])

    def test_assign_only_the_verified_owned_normal_window(self):
        assign = TASKBAR["assign_window"]
        desktop = Path("/fixture/Ableton Live 12 Suite.desktop")
        properties = ("_NET_WM_PID(CARDINAL) = 500\n"
                      "_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL\n")
        app = {"pid": 500, "birth": 9, "owner": ["400", "8", "process-group-v1"]}
        candidates = [("0x00000001", 501), ("0x00000002", 500)]
        discover = Mock(return_value=app)
        with patch.dict(assign.__globals__, command=Mock(side_effect=[properties, ""])):
            with patch("builtins.print"):
                self.assertTrue(assign(candidates, desktop, discover, 400))
            self.assertEqual(assign.__globals__["command"].call_args.args,
                             ("xprop", "-id", "0x00000002", "-f", DESKTOP_FILE, "8u", "-set", DESKTOP_FILE, str(desktop)))

        for group, current, reported, window_type in (
            (401, app, 500, "NORMAL"),
            (400, {**app, "birth": 10}, 500, "NORMAL"),
            (400, app, 501, "NORMAL"),
            (400, app, 500, "DIALOG"),
        ):
            with self.subTest(group=group, current=current, reported=reported, window_type=window_type):
                properties = (f"_NET_WM_PID(CARDINAL) = {reported}\n"
                              f"_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_{window_type}\n")
                observe = Mock(side_effect=[app, current])
                with patch.dict(assign.__globals__, command=Mock(return_value=properties)):
                    self.assertFalse(assign(candidates, desktop, observe, group))
                    self.assertFalse(any("-set" in call.args for call in assign.__globals__["command"].call_args_list))
