"""설정/내 대국 탭 프리징: 생성자 동기 무거운 작업 금지, 비동기 채우기."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class SettingsFreezeTests(unittest.TestCase):
    def test_settings_init_does_not_run_heavy_sync_work(self):
        src = read("ui/tabs/settings.py")
        load = src.split("def _load_into_widgets")[1].split("def _collect")[0]
        # 브라우저 감지·확보 현황·Stockfish 탐색은 생성자에서 동기 실행 금지.
        self.assertNotIn("detected_browsers", load)
        self.assertNotIn("_refresh_completeness()", load)
        self.assertNotIn("_detect_stockfish(quick=True)", load)
        self.assertIn("_seed_browser_picker", load)

    def test_settings_refresh_is_async_with_loading_text(self):
        src = read("ui/tabs/settings.py")
        self.assertIn("def refresh_async", src)
        self.assertIn("_compute_refresh", src)
        self.assertIn("확보 현황을 확인하는 중…", src)
        compute = src.split("def _compute_refresh")[1].split("def _on_refresh_ended")[0]
        self.assertIn("detected_browsers", compute)
        self.assertIn("completeness_snapshot", compute)
        self.assertIn("find_stockfish(fast=True)", compute)
        # 낡은 결과로 사용자 입력을 덮지 않는다.
        self.assertIn("browser_path", src.split("def _apply_refresh")[1])

    def test_mistakes_init_and_filters_are_async(self):
        src = read("ui/tabs/mistakes.py")
        init = src.split("def _on_row")[0]
        self.assertNotIn("self.refresh()", init)
        self.assertIn("실수 목록을 불러오는 중…", init)
        self.assertIn("def refresh_async", src)
        self.assertIn("cb_source.currentIndexChanged.connect(self.refresh_async)", src)
        compute = src.split("def _compute_refresh")[1].split("def refresh_async")[0]
        self.assertIn("list_mistakes", compute)
        self.assertIn("mistake_counts", compute)

    def test_refresh_workers_do_not_block_close(self):
        src = read("ui/main.py")
        self.assertIn('getattr(page, "_refresh_worker", None)', src)


if __name__ == "__main__":
    unittest.main()
