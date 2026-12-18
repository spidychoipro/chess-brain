import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

import chess
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.board import ChessBoard
from ui.widgets import ReviewPanel

APP = QApplication.instance() or QApplication([])


class IllegalBoardClickTests(unittest.TestCase):
    def setUp(self):
        self.board = ChessBoard()
        self.board.resize(480, 480)
        self.board.show()
        self.reasons = []
        self.played = []
        self.board.illegalMove.connect(self.reasons.append)
        self.board.moveMade.connect(self.played.append)
        self.tooltip = patch("ui.board.QToolTip.showText")
        self.tip = self.tooltip.start()

    def tearDown(self):
        self.tooltip.stop()
        self.board.close()
        self.board.deleteLater()
        APP.processEvents()

    def click(self, square):
        QTest.mouseClick(self.board, Qt.LeftButton,
                        pos=self.board._sq_rect(square).center().toPoint())

    def test_illegal_castling_displays_reason_and_does_not_emit_answer(self):
        self.board.set_position("k4r2/8/8/8/8/8/8/4K2R w K - 0 1")
        before = self.board.board.fen()
        self.click(chess.E1)
        self.click(chess.G1)
        self.assertEqual(self.played, [])
        self.assertEqual(self.board.board.fen(), before)
        self.assertIn("통과 칸 f1", self.reasons[-1])
        self.assertTrue(self.reasons[-1].startswith("[규칙]"))
        self.tip.assert_called_once()
        self.assertEqual(self.board._selected, chess.E1)
        self.click(chess.D1)
        self.assertEqual(self.played, ["Kd1"])
        self.assertEqual(self.reasons[-1], "")

    def test_blocked_castling_onto_friendly_piece_still_explains(self):
        self.click(chess.E1)
        self.click(chess.G1)
        self.assertIn("경로", self.reasons[-1])
        self.assertEqual(self.played, [])

    def test_piece_reselection_and_deselection_do_not_submit_moves(self):
        self.click(chess.E2)
        self.click(chess.D2)
        self.assertEqual(self.board._selected, chess.D2)
        self.click(chess.D2)
        self.assertIsNone(self.board._selected)
        self.assertEqual(self.reasons, [])
        self.assertEqual(self.played, [])

    def test_legal_move_emits_san_and_uci_once(self):
        ucis = []
        self.board.movePlayedUci.connect(ucis.append)
        self.click(chess.E2)
        self.click(chess.E4)
        self.assertEqual(self.played, ["e4"])
        self.assertEqual(ucis, ["e2e4"])
        self.assertEqual(self.reasons, [""])

    def test_read_only_and_notation_pick_modes_do_not_explain_illegal_moves(self):
        self.board.set_interactive(False)
        self.click(chess.E2)
        self.click(chess.E5)
        self.board.set_interactive(True)
        self.board.set_pick_mode(True)
        self.click(chess.E2)
        self.click(chess.E5)
        self.assertEqual(self.played, [])
        self.assertEqual(self.reasons, [])

    def test_review_shows_rule_reason_without_changing_score_or_sr(self):
        item = dict(id=1, fen="k4r2/8/8/8/8/8/8/4K2R w K - 0 1", source="human",
                    my_san="Ke2", best_san="Kd1")
        panel = ReviewPanel([item], "mistake")
        with patch("ui.widgets.db.update_mistake_sr") as update:
            panel.board._try_move(chess.E1, chess.G1)
            self.assertIn("통과 칸 f1", panel.lbl_reason.text())
            self.assertEqual(panel.attempted, set())
            self.assertEqual(panel.correct_first_try, 0)
            update.assert_not_called()
        panel.close()
        panel.deleteLater()
        APP.processEvents()


if __name__ == "__main__":
    unittest.main()
