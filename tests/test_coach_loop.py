"""코치 루프: 진단 한 문장 → 오늘 훈련 하나 → 실전 재검증.

개발자 본인이 앱을 안 쓰는 문제(2026-12-31)의 회귀 테스트다.
홈 첫 화면은 진단·오늘 훈련·재검증만 보이고, 통계와 준비 버튼은
"더 보기" 뒤에 있어야 한다.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess
from PySide6.QtWidgets import QApplication

from core import coach_loop, db
from ui.tabs.home import HomeTab

APP = QApplication.instance() or QApplication([])


class DiagnoseTests(unittest.TestCase):
    def test_top_theme_is_diagnosis_with_numbers(self):
        rows = [
            {"theme": "hanging", "label": "기물 걸림", "total": 34},
            {"theme": "fork", "label": "포크·더블어택", "total": 10},
        ]
        d = coach_loop.diagnose(rows, games_total=100)
        self.assertTrue(d["enough"])
        self.assertEqual(d["theme"], "hanging")
        self.assertIn("기물 걸림", d["sentence"])
        self.assertIn("44개 중 34개", d["sentence"])

    def test_too_few_mistakes_is_honest_unknown(self):
        d = coach_loop.diagnose(
            [{"theme": "hanging", "label": "기물 걸림", "total": 2}],
            games_total=10)
        self.assertFalse(d["enough"])
        self.assertIsNone(d["theme"])
        self.assertIn("부족", d["sentence"])

    def test_no_games_says_so(self):
        d = coach_loop.diagnose([], games_total=0)
        self.assertIn("아직 가져온 대국이 없어서", d["sentence"])


class ReverificationTests(unittest.TestCase):
    def _metrics(self, recent_measured, prior_measured,
                 recent_rate=0.1, prior_rate=0.3):
        return {"patterns": [{
            "pattern": "hanging_piece",
            "recent": {"measured": recent_measured, "error_rate": recent_rate},
            "prior": {"measured": prior_measured, "error_rate": prior_rate},
        }]}

    def test_improvement_direction_with_enough_sample(self):
        r = coach_loop.reverification(self._metrics(20, 20), "hanging")
        self.assertTrue(r["known"])
        self.assertEqual(r["direction"], "줄어드는 중")
        self.assertIn("30% → 최근 10%", r["line"])

    def test_small_sample_is_unknown(self):
        r = coach_loop.reverification(self._metrics(3, 20), "hanging")
        self.assertFalse(r["known"])
        self.assertIn("부족", r["line"])

    def test_unmapped_theme_is_unknown(self):
        r = coach_loop.reverification(self._metrics(20, 20), "endgame")
        self.assertFalse(r["known"])


class HomeCoachLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root",
                             return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        APP.processEvents()
        self.patcher.stop()
        self.temp.cleanup()

    def home(self):
        widget = HomeTab()
        widget.refresh()
        self.widgets.append(widget)
        return widget

    def test_home_shows_diagnosis_training_and_hides_rest(self):
        for i in range(6):
            db.add_mistake(
                fen=chess.STARTING_FEN, context_sans="", my_san="a3",
                best_san="e4", eval_before=1, eval_after=-1, loss=2,
                source_game_id=f"g{i}", source="human", ply=1,
                theme="hanging")
        home = self.home()
        # 진단 한 문장 + 오늘 훈련 하나가 첫 화면에 있다.
        self.assertIn("가장 많이 반복되는 약점", home.lbl_now.text())
        self.assertIn("위협 확인 훈련", home.lbl_now.text())
        self.assertEqual(home.btn_review.text(), "오늘 훈련 시작")
        # 재검증 줄이 있고, 데이터 부족이면 모른다고 말한다.
        self.assertIn("실전 재검증", home.lbl_time.text())
        # 통계 카드와 준비 버튼은 "더 보기" 뒤에 숨는다.
        self.assertTrue(home.card_due_m.isHidden())
        self.assertTrue(home.status_card.isHidden())
        home.btn_more.click()
        self.assertFalse(home.card_due_m.isHidden())
        self.assertFalse(home.status_card.isHidden())


if __name__ == "__main__":
    unittest.main()
