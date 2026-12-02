"""Native FL Studio readiness must come from a fresh startup log."""

from pathlib import Path
import runpy
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
StartupLogs = runpy.run_path(str(ROOT / "config/fl-studio-startup.py"))["StartupLogs"]


class StartupLogTests(unittest.TestCase):
    def test_startup_log_requires_a_new_completion(self):
        with tempfile.TemporaryDirectory() as temp:
            logs = Path(temp)
            old = logs / "Startup previous.log"
            old.write_text("[old] End of startup log\n")
            pending = StartupLogs(logs)
            self.assertFalse(pending.complete())

            with old.open("a") as log:
                log.write("[old] More diagnostics\n")
            self.assertFalse(pending.complete())

            current = logs / "Startup current.log"
            current.write_text("[current] Loading project\n")
            self.assertFalse(pending.complete())

            with current.open("a") as log:
                log.write("[current] End of startup log\n")
            self.assertTrue(pending.complete())
