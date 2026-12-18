"""#219: 창이 먼저 뜨고 홈 집계는 백그라운드로 채워져야 한다."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class StartupHangTests(unittest.TestCase):
    def test_home_init_does_not_refresh_synchronously(self):
        src = (ROOT / "ui/tabs/home.py").read_text(encoding="utf-8")
        init = src.split("def _compute_refresh")[0]
        self.assertNotIn("self.refresh()", init)
        self.assertIn("def refresh_async", src)
        self.assertIn("_compute_refresh", src)

    def test_main_window_defers_home_build(self):
        src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        self.assertIn("_build_home_deferred", src)
        self.assertIn("QTimer.singleShot(0, self._build_home_deferred)", src)
        self.assertIn("refresh_async", src)

    def test_startup_crash_log_exists(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("chess_brain_crash.txt", src)
        self.assertIn("_crash_log", src)


if __name__ == "__main__":
    unittest.main()
