"""#221: build selftest must not open the user's real DB/config."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import utils

ROOT = Path(__file__).resolve().parent.parent


class SelftestIsolationTests(unittest.TestCase):
    def test_home_env_override_redirects_data_and_config(self):
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"CHESS_BRAIN_HOME": home}):
                self.assertEqual(utils.project_root(), Path(home))
                self.assertEqual(utils.data_dir(), Path(home) / "data")
                self.assertEqual(utils.config_dir(), Path(home) / "config")

    def test_selftest_sets_temp_home_before_core_imports(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        wrapper = src.split("def _run_selftest")[0].split("def _selftest")[1]
        self.assertIn("CHESS_BRAIN_HOME", wrapper)
        self.assertIn("mkdtemp", wrapper)
        self.assertIn("rmtree", wrapper)
        # core/ui imports live in _run_selftest, after the env is set.
        self.assertNotIn("from core import", wrapper)
        self.assertNotIn("from ui", wrapper)

    def test_build_selftest_has_timeout_and_restore_guard(self):
        src = (ROOT / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("WaitForExit(60000)", src)
        self.assertIn("$selftestProc", src)
        # Restore failure must surface, not be swallowed.
        restore = src.split("$restore = {")[1].split("\n}\n")[0]
        self.assertNotIn("SilentlyContinue", restore)
        self.assertIn("return $false", restore)
        self.assertIn("복원 실패", src)


if __name__ == "__main__":
    unittest.main()
