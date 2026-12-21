"""Exploration entry and training persistence use disposable learner data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import chess
from PySide6.QtWidgets import QApplication

from core import db
from core.exploration import save_exploration_as_problem
from ui.tabs.mistakes import MistakesTab
from ui.tabs.training import TrainingTab
from ui.widgets import ExploreDialog, ReviewPanel

APP = QApplication.instance() or QApplication([])


class ExploreEntryTests(unittest.TestCase):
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

    def mistake(self):
        return db.add_mistake(fen=chess.STARTING_FEN, context_sans="", my_san="a3",
            best_san="e4", eval_before=1, eval_after=-1, loss=2,
            source_game_id="g1", source="bot", ply=1)

    def test_preview_entry_is_disabled_without_selection_and_cleared_after_filter(self):
        mid = self.mistake()
        tab = MistakesTab()
        self.widgets.append(tab)
        tab.refresh()  # 탭 생성만으로는 목록을 불러오지 않는다
        self.assertFalse(tab.btn_explore.isEnabled())
        tab.table.selectRow(0)
        self.assertTrue(tab.btn_explore.isEnabled())
        with patch("ui.tabs.mistakes.ExploreDialog") as dialog:
            tab.btn_explore.click()
            self.assertEqual(dialog.call_args.args, (chess.STARTING_FEN,))
            self.assertEqual(dialog.call_args.kwargs["mistake_id"], mid)
            self.assertEqual(dialog.call_args.kwargs["game_id"], "g1")
            self.assertEqual(dialog.call_args.kwargs["source"], "bot")
            dialog.return_value.exec.assert_called_once()
        tab.cb_source.setCurrentIndex(tab.cb_source.findData("human"))
        if tab._refresh_worker is not None:
            tab._refresh_worker.wait(5000)
        APP.processEvents()
        self.assertFalse(tab.btn_explore.isEnabled())

    def test_review_entry_keeps_source_and_mistake_link(self):
        mid = self.mistake()
        panel = ReviewPanel([db.get_mistake(mid)], "mistake")
        self.widgets.append(panel)
        # 피드백 전에는 탐색이 잠겨 있다 (#286 UX-02). 정답을 확인한 뒤 연다.
        self.assertFalse(panel.btn_explore.isEnabled())
        panel.btn_reveal.click()
        panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        self.assertTrue(panel.btn_explore.isEnabled())
        with patch("ui.widgets.ExploreDialog") as dialog:
            panel.btn_explore.click()
            self.assertEqual(dialog.call_args.kwargs["mistake_id"], mid)
            self.assertEqual(dialog.call_args.kwargs["source"], "bot")

    def test_branch_save_links_record_and_is_available_for_training(self):
        mid = self.mistake()
        dlg = ExploreDialog(chess.STARTING_FEN, game_id="g1", source="bot", ply=1, mistake_id=mid)
        self.widgets.append(dlg)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("good"))
        dlg._on_move("e4")
        dlg.input_target.setText("e5")
        with patch("ui.widgets.QMessageBox.information"):
            dlg.btn_save_problem.click()
        rows = db.problems_due(exploration_only=True)
        self.assertEqual(len(rows), 1)
        item = rows[0]
        self.assertEqual((item["fen"], item["target_san"], item["ply"]), (dlg.state.fen(), "e5", 2))
        self.assertEqual((item["source"], item["source_game_id"], item["mistake_id"]), ("bot", "g1", mid))
        record = db.get_exploration(item["exploration_id"])
        self.assertEqual((record["start_fen"], record["moves"], record["prediction"]),
                         (chess.STARTING_FEN, ["e2e4"], "good"))
        tab = TrainingTab()
        self.widgets.append(tab)
        tab.cb_source.setCurrentIndex(tab.cb_source.findData("bot"))
        tab.cb_mode.setCurrentIndex(tab.cb_mode.findData("exploration"))
        with patch("ui.tabs.training.ReviewDialog") as review:
            tab.btn_start.click()
            self.assertEqual(review.call_args.args[0][0]["id"], item["id"])
            self.assertEqual(review.call_args.args[1], "problem")
        panel = ReviewPanel([item], "problem")
        self.widgets.append(panel)
        self.assertIn("탐색", panel.lbl_prompt.text())
        self.assertIn("검증된 수는 아닙니다", panel._reason_text(item))

    def test_invalid_and_null_targets_never_create_problem_or_record(self):
        for target in ("e5", "--", "bad"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                save_exploration_as_problem(fen=chess.STARTING_FEN, target_san=target)
        self.assertEqual(db.problem_counts()["total"], 0)
        self.assertEqual(db.list_explorations(), [])

    def test_schema_upgrade_preserves_existing_training_history(self):
        pid = db.add_problem(fen=chess.STARTING_FEN, context_sans="", target_san="e4",
                             source_game_id="g1", source="human", ply=1, origin="line")
        with closing(db.connect()) as conn:
            conn.execute("UPDATE problems SET correct=7, wrong=2 WHERE id=?", (pid,))
            conn.execute("ALTER TABLE problems DROP COLUMN exploration_id")
            conn.commit()
        db.init_db(force=True)
        db.init_db()
        row = db.get_problem(pid)
        self.assertEqual((row["correct"], row["wrong"], row["exploration_id"]), (7, 2, None))


if __name__ == "__main__":
    unittest.main()
