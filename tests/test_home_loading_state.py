"""홈 로딩 상태 회귀 테스트 (2026-12-22 실기기 스크린샷).

통계 카드가 전부 '-'로 남고, 대국이 있는데도 처음 시작하기가
떠 있었다. 원인은 숫자 라벨 역할이 h2에서 h1로 바뀐 뒤에도
_set_number가 h2를 찾고 있었던 것, 그리고 조회 전에도
카드/체크리스트가 보였던 것이다.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = (ROOT / "ui" / "tabs" / "home.py").read_text(encoding="utf-8")
MAIN = (ROOT / "ui" / "main.py").read_text(encoding="utf-8")


class HomeLoadingStateTests(unittest.TestCase):
    def test_stat_number_updated_by_reference_not_role(self):
        self.assertIn("card.number_label = number", HOME)
        self.assertIn("card.number_label.setText(value)", HOME)
        self.assertNotIn('child.property("role") == "h2"', HOME)

    def test_stats_and_setup_hidden_until_first_refresh(self):
        self.assertIn("self.setup_card.hide()", HOME)
        self.assertIn("card.hide()", HOME)
        self.assertIn("card.show()", HOME)

    def test_prewarm_delayed_past_startup(self):
        self.assertIn("QTimer.singleShot(3000, self._prewarm_next)", MAIN)


if __name__ == "__main__":
    unittest.main()
