import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = (ROOT / "ui" / "tabs" / "mistakes.py").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")


class AnswerHideTest(unittest.TestCase):
    def test_best_and_reply_masked_by_default(self):
        self.assertIn('r["best_san"] if revealed else "•••"', SRC)
        self.assertIn('(r.get("reply_san") or "-") if revealed else "•••"', SRC)
        self.assertIn("추천 수와 응수는 숨김", SRC)

    def test_reveal_button_and_previewed_record(self):
        self.assertIn('QPushButton("정답 보기")', SRC)
        self.assertIn("self._previewed.add(row[\"id\"])", SRC)
        self.assertIn("def _toggle_reveal", SRC)

    def test_preview_hint_only_when_revealed(self):
        on_row = SRC.split("def _on_row", 1)[1]
        reveal_block = on_row.split("if revealed:", 1)[1]
        self.assertIn("show_hint", reveal_block.split("else:", 1)[0])
        self.assertIn("추천 수는 숨김", SRC)

    def test_readme_feedback_routes(self):
        self.assertIn("github.com/spidychoipro/chess-brain/discussions", README)
        self.assertIn("github.com/spidychoipro/chess-brain/issues", README)


if __name__ == "__main__":
    unittest.main()
