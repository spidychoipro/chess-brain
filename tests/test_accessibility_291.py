"""#291 접근성·헤더·토스트·창·보드·대비 회귀 테스트.

이 환경에는 PySide6가 없을 수 있어 Qt를 import하지 않는다.
대비는 테마 토큰을 직접 읽어 WCAG 상대 휘도로 계산하고,
나머지는 소스 구조(AST·문자열)로 완료 기준을 고정한다.
실기기(Windows 150% 배율 등) 확인은 PR 본문의 확인 항목이다.
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEME = (ROOT / "ui" / "theme.py").read_text(encoding="utf-8")
MAIN = (ROOT / "ui" / "main.py").read_text(encoding="utf-8")
BOARD = (ROOT / "ui" / "board.py").read_text(encoding="utf-8")


def tokens():
    return dict(re.findall(r'^([A-Z_0-9]+) = "(#[0-9a-fA-F]{6})"$',
                           THEME, re.M))


def luminance(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
           for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def function_names(source):
    tree = ast.parse(source)
    return {node.name for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)}


class ContrastTests(unittest.TestCase):
    """UX-19: 비텍스트 3:1, 텍스트 4.5:1."""

    def setUp(self):
        self.t = tokens()

    def test_border_at_least_3_to_1_on_adjacent_surfaces(self):
        for bg in ("BG", "SURFACE", "SURFACE_2"):
            self.assertGreaterEqual(
                contrast(self.t["BORDER"], self.t[bg]), 3.0,
                f"BORDER on {bg}")

    def test_strong_border_at_least_3_to_1_even_on_surface_3(self):
        for bg in ("BG", "SURFACE", "SURFACE_2", "SURFACE_3"):
            self.assertGreaterEqual(
                contrast(self.t["BORDER_STRONG"], self.t[bg]), 3.0,
                f"BORDER_STRONG on {bg}")

    def test_focus_ring_and_progress_and_error_border_contrast(self):
        for bg in ("BG", "SURFACE", "SURFACE_2", "SURFACE_3"):
            self.assertGreaterEqual(
                contrast(self.t["FOCUS"], self.t[bg]), 3.0,
                f"focus FOCUS on {bg}")
        # 진행바 채움(ACCENT)과 오류 토스트 테두리(DANGER)
        self.assertGreaterEqual(
            contrast(self.t["ACCENT"], self.t["SURFACE_2"]), 3.0)
        self.assertGreaterEqual(
            contrast(self.t["DANGER"], self.t["SURFACE_3"]), 3.0)

    def test_text_tokens_at_least_4_5_to_1(self):
        for fg in ("TEXT", "MUTED"):
            for bg in ("BG", "SURFACE", "SURFACE_2"):
                self.assertGreaterEqual(
                    contrast(self.t[fg], self.t[bg]), 4.5, f"{fg} on {bg}")

    def test_no_scattered_hex_in_stylesheet(self):
        sheet = THEME.split('STYLESHEET = f"""', 1)[1].split('"""', 1)[0]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{6}", sheet),
                          "스타일시트에 토큰 아닌 hex가 남아 있다")


class ThemeStructureTests(unittest.TestCase):
    """UX-07 포커스 표시, UX-19 DPR 아이콘·폰트 폴백."""

    def test_visible_focus_rules(self):
        for selector in ("QPushButton:focus", "QLineEdit:focus",
                         "QListWidget#Nav:focus", "QTableWidget:focus",
                         "QTabBar::tab:focus", "QCheckBox::indicator:focus"):
            self.assertIn(selector, THEME)
        self.assertIn("border: 2px solid {FOCUS}", THEME)
        # 밝은 파랑/흰색 포커스 링은 기괴해 보여 제거 (2026-12-22)
        focus_lines = [line for line in THEME.splitlines()
                       if ":focus" in line and "border: 2px" in line]
        for line in focus_lines:
            self.assertNotIn("ACCENT_HI", line)
            self.assertNotIn("{WHITE}", line)

    def test_icon_rendered_per_size_and_dpr(self):
        self.assertIn("_ICON_SIZES", THEME)
        self.assertIn("devicePixelRatio", THEME)
        self.assertIn("setDevicePixelRatio", THEME)
        self.assertIn("addPixmap", THEME)
        self.assertNotIn("QPixmap(24, 24)", THEME)

    def test_font_fallbacks_without_variable_fonts(self):
        self.assertIn("FONT_UI_FALLBACKS", THEME)
        self.assertIn("setFamilies(FONT_UI_FALLBACKS)", THEME)
        self.assertIn("FONT_MONO_FALLBACKS", THEME)
        self.assertIn("FONT_SYMBOL_FALLBACKS", THEME)
        fallbacks = "\n".join(
            line for line in THEME.splitlines() if "_FALLBACKS =" in line)
        for name in ("Cascadia Mono", "D2Coding", "Noto Sans KR"):
            self.assertNotIn(name, fallbacks)


class MainStructureTests(unittest.TestCase):
    """UX-07 단축키·accessibleName, UX-08 상세/재시도,
    UX-15 토스트 큐, UX-16 좁은 창."""

    def test_accessible_names(self):
        for name in ('setAccessibleName("주요 화면")',
                     'setAccessibleName("동기화 상태")',
                     'setAccessibleName("동기화 진행")',
                     'setAccessibleName("새로고침")',
                     'setAccessibleName("업데이트 확인")',
                     'setAccessibleName("헤더 더보기 메뉴")',
                     "AccessibleTextRole"):
            self.assertIn(name, MAIN)

    def test_shortcuts(self):
        self.assertIn("_install_shortcuts", function_names(MAIN))
        self.assertIn('f"Ctrl+{index + 1}"', MAIN)
        self.assertIn('"Ctrl+R"', MAIN)
        self.assertIn('"Ctrl+,"', MAIN)

    def test_header_detail_and_retry_not_tooltip_only(self):
        self.assertIn("_show_sync_detail", function_names(MAIN))
        self.assertIn("btn_sync_detail", MAIN)
        self.assertIn('retry="header"', MAIN)
        self.assertIn('retry="auto"', MAIN)
        self.assertIn("다시 시도", MAIN)

    def test_toast_queue_auto_height_error_persistent(self):
        self.assertIn("_toast_queue", MAIN)
        self.assertIn("_show_next_toast", function_names(MAIN))
        self.assertIn("_dismiss_toast", function_names(MAIN))
        # 고정 높이 44px 토스트가 사라졌고 높이는 문구로 계산한다.
        self.assertNotIn("width, 44", MAIN)
        self.assertIn("boundingRect", MAIN)
        # 오류는 duration 없이 닫을 때까지 남는다.
        self.assertIn('entry["kind"] != "error"', MAIN)
        self.assertIn("action_label", MAIN)

    def test_narrow_window_folds_header_into_menu(self):
        self.assertIn("setMinimumSize(720, 560)", MAIN)
        self.assertNotIn("setMinimumSize(920", MAIN)
        self.assertIn("width < 860", MAIN)
        self.assertIn("btn_overflow", MAIN)
        self.assertIn("_sync_header_actions", function_names(MAIN))


class BoardStructureTests(unittest.TestCase):
    """UX-18 드래그·Esc·룩 캐슬링·범례·폰트 폴백."""

    def test_esc_drag_and_rook_castling(self):
        names = function_names(BOARD)
        for name in ("_cancel_selection", "mouseMoveEvent",
                     "mouseReleaseEvent", "_castling_move_for_rook_click",
                     "_castling_rooks_for", "_legal_targets_for"):
            self.assertIn(name, names)
        self.assertIn("Qt.Key_Escape", BOARD)

    def test_legend_and_badge_and_font_fallback(self):
        self.assertIn("LEGEND_HEIGHT", BOARD)
        self.assertIn("_draw_legend", function_names(BOARD))
        self.assertIn("_draw_badge", function_names(BOARD))
        self.assertIn("방어 안 된 기물", BOARD)
        self.assertIn("PIECE_FONT_FAMILIES", BOARD)
        self.assertIn("setFamilies", BOARD)
        # 위협 배지가 좌표(왼쪽 위)와 겹치는 옛 위치로 돌아가지 않는다.
        self.assertNotIn('Qt.AlignLeft|Qt.AlignTop,"×"', BOARD)

    def test_board_accessible_description_mentions_esc_and_legend(self):
        self.assertIn("Esc로 선택을 취소", BOARD)
        self.assertIn("룩을 눌러 캐슬링", BOARD)


if __name__ == "__main__":
    unittest.main()
