"""시작/종료 속도: 창 표시 전 무거운 초기화 금지, 동기화가 종료를 막지 않음.

사용자 보고: 아이콘 클릭부터 창 표시까지가 느리고, 열고 바로 X를 눌러도
자동 동기화 때문에 닫히는 데 딜레이가 있었다.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class StartupSpeedTests(unittest.TestCase):
    def test_main_does_not_init_db_before_window_shown(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        main_fn = src.split("def _main()")[1]
        self.assertNotIn("db.init_db()", main_fn)
        self.assertIn('log("shown")', main_fn)

    def test_window_init_defers_db_and_sync_check(self):
        src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        init = src.split("def _ensure_db")[0]
        self.assertNotIn("db.init_db()", init)
        self.assertNotIn("should_full_fetch()", init)
        self.assertIn("QTimer.singleShot(0, self._deferred_startup)", init)
        # 자동 동기화 자체는 유지된다 (끄기 금지).
        self.assertIn("def _start_auto_sync", src)
        self.assertIn("should_full_fetch()", src)
        self.assertIn("10 * 60 * 1000", src)

    def test_db_init_still_happens_before_pages(self):
        src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        self.assertIn("def _ensure_db", src)
        page_fn = src.split("def _page(")[1].split("def _build_home_deferred")[0]
        self.assertIn("self._ensure_db()", page_fn)

    def test_close_separates_resumable_sync_from_user_work(self):
        src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        self.assertIn("def _running_workers", src)
        close = src.split("def closeEvent")[1]
        # 재개 가능한 동기화만 돌면 창부터 숨기고 짧은 유예 뒤 종료한다.
        self.assertIn("self.hide()", close)
        self.assertIn("_finish_close_when_idle", src)
        # 사용자가 직접 시작한 작업 대기는 5초가 아니라 2.5초다.
        self.assertIn("now + 2.5", close)
        self.assertNotIn("now + 5.0", close)

    def test_timing_labels_cover_startup_sync_and_close(self):
        main_src = (ROOT / "main.py").read_text(encoding="utf-8")
        ui_src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        for label in ('"shown"',):
            self.assertIn(label, main_src)
        for label in ('"db-ready"', '"sync-start"', '"close-requested"',
                      '"close-accepted"'):
            self.assertIn(label, ui_src)
        self.assertTrue((ROOT / "core/timing.py").exists())


if __name__ == "__main__":
    unittest.main()
