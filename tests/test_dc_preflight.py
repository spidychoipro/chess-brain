"""DC 공개 전 회귀: 탐색 창 크래시, 기보 훈련 답 노출."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def class_source(rel, name):
    src = (ROOT / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return ast.get_source_segment(src, node)
    raise AssertionError(f"{name} not found in {rel}")


class ExploreCrashTest(unittest.TestCase):
    def test_explore_dialog_has_no_review_widget_refs(self):
        src = class_source("ui/widgets.py", "ExploreDialog")
        for bad in ("self.threat", "self.cause", "self.confidence",
                    "self.btn_hint", "self.btn_next", "self.btn_explore",
                    "self.btn_give_up"):
            self.assertNotIn(bad, src)


class NotationLeakTest(unittest.TestCase):
    def test_stage1_legend_hidden_until_answer(self):
        src = class_source("ui/notation.py", "Stage1Pieces")
        self.assertIn("self._legend.hide()", src)
        self.assertIn("self._legend.show()", src)
        self.assertIn("self.board.clear_moves()", src)

    def test_stage2_coords_hidden_until_answer(self):
        src = class_source("ui/notation.py", "Stage2Squares")
        self.assertIn("set_show_coords(False)", src)
        self.assertIn("set_show_coords(True)", src)

    def test_board_can_hide_coords_and_moves(self):
        src = (ROOT / "ui/board.py").read_text(encoding="utf-8")
        self.assertIn("def set_show_coords", src)
        self.assertIn("def clear_moves", src)
        self.assertIn("if self._show_coords:", src)


if __name__ == "__main__":
    unittest.main()
