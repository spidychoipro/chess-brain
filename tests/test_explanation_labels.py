import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

import chess
from PySide6.QtWidgets import QApplication
from core import curriculum
from ui.widgets import ReviewPanel

APP = QApplication.instance() or QApplication([])


class ExplanationLabelTests(unittest.TestCase):
    def test_engine_recommendation_is_separate_from_interpretation(self):
        item = dict(fen=chess.STARTING_FEN, best_san="e4", my_san="a3", ply=1)
        for theme in curriculum.THEMES:
            with self.subTest(theme=theme):
                text = curriculum.explain(item, theme)
                self.assertIn("[엔진]", text)
                self.assertIn("[해석]", text)
                self.assertNotIn("정답입니다", text)
                self.assertNotIn("꾸준히 밀립니다", text)

    def test_missing_evidence_has_no_invented_cause_or_engine_score(self):
        text = curriculum.explain(dict(fen=chess.STARTING_FEN), "opening")
        self.assertEqual(text, "[해석] 구체적인 이유를 확인할 분석 근거가 부족합니다.")

    def test_verified_capture_is_labelled_as_board_fact(self):
        item = dict(fen="5r1k/8/8/8/8/5N2/PPPP1PPP/RNBQKB1R w - - 0 1",
                    reply_line=["a2a3", "f8f3"], best_san="Ng5")
        text = curriculum.explain(item, "hanging")
        self.assertIn("[규칙] 저장된 합법 응수 수순에서 상대가 나이트", text)
        item["reply_line"] = ["a2a5", "f8f3"]
        self.assertNotIn("[규칙]", curriculum.explain(item, "hanging"))

    def test_legacy_unqualified_explanation_is_replaced_when_reviewed(self):
        item = dict(id=1, fen=chess.STARTING_FEN, best_san="e4", my_san="a3", source="human",
                    theme="opening", explanation="무조건 패배하는 수입니다.", loss=2)
        panel = ReviewPanel([item], "mistake", practice=True)
        text = panel._reason_text(item)
        # 피드백은 짧게: 실전 수만 말하고 엔진/해석 라벨 덤프는 하지 않는다.
        self.assertIn("실전에서는 a3를 뒀어요.", text)
        self.assertNotIn("[엔진]", text)
        self.assertNotIn("[해석]", text)
        self.assertLessEqual(len(text.splitlines()), 3)
        self.assertNotIn("무조건", text)
        self.assertEqual(item["explanation"], "무조건 패배하는 수입니다.")
        panel.close()
        panel.deleteLater()
        APP.processEvents()


if __name__ == "__main__":
    unittest.main()
