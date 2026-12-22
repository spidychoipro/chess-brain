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
        self.assertIn("set_attr(34, 0x00283A2E)", WINDOW_STYLE)
        self.assertNotIn("0x008C766B", WINDOW_STYLE)

    def test_soft_borders_for_cards(self):
        # UI 평가: 카드 테두리 해체, 면은 명도만으로 구분한다.
        self.assertIn("QFrame#Card {{\n    background: {SURFACE};\n"
                      "    border: none;", THEME)
        self.assertIn('border-left: 3px solid {ACCENT}', THEME)

    def test_stat_card_vertical(self):
        self.assertIn("lay = QVBoxLayout(card)", HOME)
        self.assertIn('role="stat"', HOME)
        self.assertIn("tabular-nums", THEME)

    def test_primary_button_not_full_width(self):
        self.assertIn("self.btn_review.setMaximumWidth(340)", HOME)

    def test_header_utility_in_overflow_and_elide(self):
        self.assertIn("self.btn_update.setVisible(False)", MAIN)
        self.assertIn("shown_source[:47]", MAIN)



class UiEvalIdentityTests(unittest.TestCase):
    """UI 평가 보고서(2026-12-22): 색 정체성·slop 제거 회귀."""

    def test_palette_from_board_not_blue(self):
        self.assertIn('ACCENT = "#a9c46b"', THEME)
        self.assertNotIn("#5b8cff", THEME)
        self.assertNotIn("#0f1115", THEME)

    def test_explore_board_preview_and_no_dot_meta(self):
        pages = (ROOT / "ui" / "tabs" / "pages.py").read_text(encoding="utf-8")
        self.assertIn("board_preview", pages)
        self.assertIn("btn_explore_recent.setMaximumWidth(340)", pages)
        self.assertNotIn("· 내 수", pages)


if __name__ == "__main__":
    unittest.main()
