"""복습 완료 화면: 여백·가운데 정렬 회귀 (글자 잘림/텅 빈 가운데 방지)."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def method_source(rel, class_name, method_name):
    src = (ROOT / rel).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method_name:
                    return ast.get_source_segment(src, item)
    raise AssertionError(f"{class_name}.{method_name} not found in {rel}")


class ReviewCompleteUiTest(unittest.TestCase):
    def test_completion_page_has_margins_and_centering(self):
        src = method_source("ui/widgets.py", "ReviewDialog", "_on_finished")
        # 여백 0 레이아웃에 바로 붙이면 글자가 왼쪽에서 잘린다.
        self.assertIn("setContentsMargins(40, 32, 40, 32)", src)
        self.assertIn("Qt.AlignCenter", src)
        self.assertIn("setMaximumWidth(560)", src)
        # 제목은 한 줄, 통계는 따로 한 줄.
        self.assertIn("문제 완료했어요", src)
        self.assertIn("첫 시도 성공", src)
        self.assertNotIn("문제 완료\\n첫 시도", src)


if __name__ == "__main__":
    unittest.main()
