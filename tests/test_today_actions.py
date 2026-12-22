import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import chess
from PySide6.QtWidgets import QApplication, QPushButton
from core import db
from ui.main import MainWindow
from ui.tabs.home import HomeTab

APP = QApplication.instance() or QApplication([])


class TodayActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root", return_value=Path(self.temp.name))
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
        widget.refresh()  # 시작 시에는 백그라운드로 채운다 (#219)
        self.widgets.append(widget)
        return widget

    def test_only_session_is_primary_and_preparation_is_secondary(self):
        home = self.home()
        primary = [b for b in home.findChildren(QPushButton) if b.property("variant") == "primary"]
        self.assertEqual(primary, [home.btn_review])
        # 세션이 없으면 비활성 버튼 대신 대안 CTA를 제안한다 (#289 UX-09).
        self.assertEqual(home.btn_review.text(), "대국 가져오기")
        self.assertIs(home.btn_review.parentWidget(), home.session_card)
        self.assertIs(home.btn_import.parentWidget(), home.status_card)
        self.assertTrue(home.btn_review.isEnabled())
        # 대국이 없어도 체크리스트는 분석 완료까지 유지된다.
        self.assertFalse(home.setup_card.isHidden())
        self.assertTrue(home.lbl_reason.text())
        chosen = []
        home.openImport.connect(lambda: chosen.append(True))
        home.btn_setup_pgn.click()
        self.assertEqual(chosen, [True])

    def test_due_mistake_starts_review_with_reason_and_estimate(self):
        db.add_mistake(fen=chess.STARTING_FEN, context_sans="", my_san="a3", best_san="e4",
            eval_before=1, eval_after=-1, loss=2, source_game_id="g", source="human", ply=1)
        home = self.home()
        review = []
        home.openReview.connect(lambda: review.append(True))
        home.btn_review.click()
        self.assertEqual(review, [True])
        self.assertIn("1문제", home.lbl_now.text())
        self.assertIn("분", home.lbl_time.text())

    def test_line_problem_starts_recall_without_engine(self):
        db.add_problem(fen=chess.STARTING_FEN, context_sans="", target_san="e4",
            source_game_id="g", source="human", ply=1, origin="line")
        window = MainWindow()
        window._selftest = True
        self.widgets.append(window)
        training = window._page("training")
        with patch.object(training, "_start") as start:
            window._page("home").home.btn_review.click()
            start.assert_called_once()
        self.assertEqual(training.cb_mode.currentData(), "recall")
        self.assertEqual(training.cb_source.currentData(), "both")


if __name__ == "__main__":
    unittest.main()
