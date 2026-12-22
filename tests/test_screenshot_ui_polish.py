"""스크린샷 평가 5가지 회귀 테스트 (2026-12-22)."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEME = (ROOT / "ui" / "theme.py").read_text(encoding="utf-8")
HOME = (ROOT / "ui" / "tabs" / "home.py").read_text(encoding="utf-8")
MAIN = (ROOT / "ui" / "main.py").read_text(encoding="utf-8")
WINDOW_STYLE = (ROOT / "ui" / "window_style.py").read_text(encoding="utf-8")


class ScreenshotPolishTests(unittest.TestCase):
    def test_sidebar_no_blue_focus_ring(self):
        self.assertIn("QListWidget#Nav:focus {{ border: none;", THEME)

    def test_window_outer_border_soft_not_blue(self):
        # 창 전체 외곽 테두리(DWM 34)는 밝은 BORDER가 아니라
        # BORDER_SOFT COLORREF여야 한다 (2026-12-22 정정).
        self.assertIn("set_attr(34, 0x003D312B)", WINDOW_STYLE)
        self.assertNotIn("0x008C766B", WINDOW_STYLE)

    def test_soft_borders_for_cards(self):
        self.assertIn("BORDER_SOFT", THEME)
        self.assertIn("QFrame#Card {{\n    background: {SURFACE};\n"
                      "    border: 1px solid {BORDER_SOFT};", THEME)

    def test_stat_card_vertical(self):
        self.assertIn("lay = QVBoxLayout(card)", HOME)
        self.assertIn('role="h1"', HOME)

    def test_primary_button_not_full_width(self):
        self.assertIn("self.btn_review.setMaximumWidth(340)", HOME)

    def test_header_utility_in_overflow_and_elide(self):
        self.assertIn("self.btn_update.setVisible(False)", MAIN)
        self.assertIn("shown_source[:47]", MAIN)


if __name__ == "__main__":
    unittest.main()
