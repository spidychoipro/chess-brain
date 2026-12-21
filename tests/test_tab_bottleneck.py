"""탭 첫 진입 병목: 미리 생성, 비동기 카운트, 아이콘 최소 갱신."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TabBottleneckTests(unittest.TestCase):
    def test_pages_prewarmed_one_by_one_after_home(self):
        src = read("ui/main.py")
        self.assertIn("_prewarm_queue", src)
        self.assertIn('["explore", "mistakes", "stats", "settings"]', src)
        self.assertIn("def _prewarm_next", src)
        # 한 번에 하나씩 간격을 두고 만든다.
        self.assertIn("QTimer.singleShot(400, self._prewarm_next)", src)

    def test_nav_icons_only_prev_and_current(self):
        src = read("ui/main.py")
        nav = src.split("def _on_nav")[1].split("def _update_sub")[0]
        self.assertNotIn("for i, (_, key) in enumerate(PAGES)", nav)
        self.assertIn("_nav_index", nav)

    def test_update_sub_is_async(self):
        src = read("ui/main.py")
        sub = src.split("def _update_sub")[1].split("def _apply_sub")[0]
        self.assertIn("PipelineWorker", sub)
        self.assertIn("_sub_pending", src)

    def test_explore_and_training_refresh_async(self):
        pages = read("ui/tabs/pages.py")
        explore = pages.split("class ExplorePage")[1]
        self.assertIn("def refresh_async", explore)
        init = explore.split("def refresh_async")[0]
        self.assertNotIn("self.refresh()", init)
        self.assertNotIn("db.game_counts", explore.split("def _prepare")[1])

        training = read("ui/tabs/training.py")
        self.assertIn("def refresh_async", training)
        self.assertIn("self.training.refresh_async()", pages)
        init = training.split("def _src")[0]
        self.assertNotIn("self.refresh()", init)


if __name__ == "__main__":
    unittest.main()
