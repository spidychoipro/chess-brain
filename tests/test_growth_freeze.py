"""성장 탭 프리징: 생성자 동기 집계 금지, 공유 집계 1회, 비동기 채우기."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class GrowthFreezeTests(unittest.TestCase):
    def test_stats_and_curriculum_init_do_not_refresh_synchronously(self):
        for rel in ("ui/tabs/stats.py", "ui/tabs/curriculum.py"):
            src = read(rel)
            init = src.split("def _refresh_requested")[0]
            self.assertNotIn("self.refresh()", init, rel)
            self.assertIn("def refresh_async", src, rel)
            self.assertIn("set_loading", src, rel)

    def test_growth_page_shares_one_aggregation_per_source(self):
        src = read("ui/tabs/pages.py")
        growth = src.split("class GrowthPage")[1].split("class ExplorePage")[0]
        self.assertIn("def refresh_async", growth)
        self.assertIn("cache", growth)
        # 기회 집계 호출은 캐시 함수 안 한 곳뿐이어야 한다.
        self.assertEqual(growth.count("opportunity_weakness_stats"), 1)
        self.assertNotIn("self.stats.refresh()", growth)
        self.assertNotIn("self.curriculum.refresh()", growth)
        init = growth.split("def _compute")[0]
        self.assertNotIn("self.refresh()", init)

    def test_dedupe_button_on_basic_settings_tab(self):
        src = read("ui/tabs/settings.py")
        basic = src.split("basic_form = QFormLayout()")[1]
        self.assertIn("self.btn_dedupe", basic)
        fetch = src.split("fetch_actions = QHBoxLayout()")[1].split("cch.addLayout(fetch_actions)")[0]
        self.assertNotIn("btn_dedupe", fetch)


if __name__ == "__main__":
    unittest.main()
