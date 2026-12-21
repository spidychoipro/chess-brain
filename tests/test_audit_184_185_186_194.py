"""감사 이슈 #184/#185/#186/#194 수용 기준 테스트."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import chess
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import db
from core.explore_compare import compare_moves, king_safety
from core.rules_explain import explain_illegal_move, explain_relative_pin
from ui.board import ChessBoard
from ui.widgets import ExploreDialog, ReviewDialog, ReviewPanel, format_compare_lines

APP = QApplication.instance() or QApplication([])


class FakeEngine:
    def best_move(self, board):
        move = next(iter(board.legal_moves))
        return {"best": move, "best_san": board.san(move), "pawns_white": 0.1,
                "info": {"pv": [move], "score": None}}

    def candidates(self, board):
        move = chess.Move.from_uci("e2e4") if chess.Move.from_uci("e2e4") in board.legal_moves \
            else next(iter(board.legal_moves))
        return [{"best_san": board.san(move), "pawns_white": 0.2,
                 "info": {"pv": [move], "score": None}}]


class RulesExplain186Tests(unittest.TestCase):
    def reason(self, fen, uci):
        return explain_illegal_move(chess.Board(fen), chess.Move.from_uci(uci))

    def test_movement_geometry_explained(self):
        cases = [
            (chess.STARTING_FEN, "b1b3", "L자"),                    # 나이트
            (chess.STARTING_FEN, "c1b3", "대각선"),                  # 비숍
            ("4k3/8/8/8/8/8/8/R3K3 w - - 0 1", "a1b2", "가로·세로"),  # 룩
            ("4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "d1e3", "가로·세로·대각선"),  # 퀸
            ("4k3/8/8/8/8/8/8/4K3 w - - 0 1", "e1e3", "한 칸씩"),    # 킹 거리
            ("4k3/8/8/8/4P3/8/8/4K3 w - - 0 1", "e4e3", "뒤로"),     # 폰 후진
            ("4k3/8/8/8/4P3/8/8/4K3 w - - 0 1", "e4d4", "옆으로"),   # 폰 옆
            ("4k3/8/8/8/4P3/8/8/4K3 w - - 0 1", "e4d5", "잡을 기물이 없습니다"),
            ("4k3/8/8/8/8/4P3/8/4K3 w - - 0 1", "e3e5", "두 칸 전진은 첫 수에만"),
            ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7a8", "승격해야"),
        ]
        for fen, uci, fragment in cases:
            with self.subTest(uci=uci):
                self.assertIn(fragment, self.reason(fen, uci))

    def test_relative_pin_to_queen_and_rook(self):
        board = chess.Board("k3r3/8/8/8/8/8/4N3/K3Q3 w - - 0 1")
        text = explain_relative_pin(board, chess.Move.from_uci("e2c3"))
        self.assertIn("상대 핀", text)
        self.assertIn("백 퀸 e1", text)
        self.assertIn("흑 룩 e8", text)
        self.assertIn("규칙상 둘 수는 있지만", text)
        # 합법 수이므로 불법수 설명은 비어 있다.
        self.assertEqual(explain_illegal_move(board, chess.Move.from_uci("e2c3")), "")
        # 핀 라인에 머무르거나 핀 건 기물을 잡으면 경고 없음.
        rook_board = chess.Board("k3r3/8/8/8/8/8/4R3/K3Q3 w - - 0 1")
        self.assertIsNone(explain_relative_pin(rook_board, chess.Move.from_uci("e2e3")))
        self.assertIsNone(explain_relative_pin(rook_board, chess.Move.from_uci("e2e8")))

    def test_castling_rights_wording_does_not_assert_history(self):
        captured = self.reason("4k3/8/8/8/8/8/8/4K3 w - - 0 1", "e1g1")
        self.assertIn("룩이 없고", captured)
        self.assertIn("단정할 수 없습니다", captured)
        moved = self.reason("4k3/8/8/8/8/8/8/4K2R w - - 0 1", "e1g1")
        self.assertIn("움직였을 수 있으며", moved)


class ExploreCompare185Tests(unittest.TestCase):
    def test_king_safety_and_format_lines(self):
        board = chess.Board("4k3/8/8/8/8/8/5PPP/6K1 w - - 0 1")
        safety = king_safety(board, chess.WHITE)
        self.assertEqual(safety["king_square"], "g1")
        self.assertEqual(safety["pawn_shield"], 3)
        result = compare_moves(FakeEngine(), chess.STARTING_FEN,
                               original_uci="a2a3", alternative_ucis=["d2d4", "d2d4", "g1f3"])
        self.assertEqual([a["uci"] for a in result["alternatives"]], ["d2d4", "g1f3"])
        for item in [result["original"], result["best"], *result["alternatives"]]:
            self.assertIn("king_safety", item)
            self.assertIn("material_delta", item)
            self.assertIn("threats", item)
        text = chr(10).join(format_compare_lines(result))
        for fragment in ("원래 수", "최선수", "대안 수", "기물 손익", "위협", "킹 주변 공격 칸", "폰 방패"):
            self.assertIn(fragment, text)

    def test_compare_cancellation(self):
        with self.assertRaises(InterruptedError):
            compare_moves(FakeEngine(), chess.STARTING_FEN, is_cancelled=lambda: True)


class WidgetAuditTests(unittest.TestCase):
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

    def mistake(self, **kwargs):
        values = dict(fen=chess.STARTING_FEN, context_sans="", my_san="a3", best_san="e4",
                      eval_before=1, eval_after=-1, loss=2, source_game_id="g1",
                      source="human", ply=1)
        values.update(kwargs)
        return db.add_mistake(**values)

    def panel(self, mid=None, **kwargs):
        panel = ReviewPanel([db.get_mistake(mid or self.mistake())], "mistake", **kwargs)
        self.widgets.append(panel)
        return panel

    def wait_worker(self, dlg):
        deadline = time.time() + 5
        while dlg._compare_worker is not None and dlg._compare_worker.isRunning():
            APP.processEvents()
            if time.time() > deadline:
                self.fail("compare worker did not finish")
            time.sleep(0.01)
        APP.processEvents()

    # #184 -----------------------------------------------------------------
    def test_hint_confidence_candidates_time_recorded(self):
        mid = self.mistake()
        panel = self.panel(mid)
        panel._on_move("Nf3")  # 오답 후보
        panel.btn_hint.click()
        panel.btn_hint.click()
        self.assertEqual(panel._hint_level, 2)
        self.assertIn("e2의 폰", panel.lbl_hint.text())  # #236 후보 좁히기
        panel.confidence.setCurrentIndex(panel.confidence.findData(0.5))
        panel._last_uci = "e2e4"
        panel._on_move("e4")
        panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        rows = db.list_training_attempts("mistake", mid)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["grade"], "hint")
        self.assertEqual(row["hint_used"], 1)
        self.assertEqual(row["hint_level"], 2)
        self.assertEqual(row["candidates"], ["Nf3", "e4"])
        self.assertEqual(row["candidate_count"], 2)
        self.assertEqual(row["candidate_san"], "e4")
        self.assertEqual(row["confidence"], 0.5)
        self.assertIsNotNone(row["time_ms"])
        self.assertGreaterEqual(row["time_ms"], 0)
        self.assertEqual(db.get_mistake(mid)["correct"], 1)
        # #194 마지막 수 표시
        self.assertEqual(panel.board._last_move, (chess.E2, chess.E4))
        self.assertIn("마지막 수는 e2에서 e4", panel.board.accessibleDescription())

    def test_give_up_records_failed_without_revealing(self):
        mid = self.mistake()
        panel = self.panel(mid)
        panel._on_move("d4")
        panel.btn_give_up.click()
        panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        rows = db.list_training_attempts("mistake", mid)
        self.assertEqual(rows[0]["grade"], "failed")
        self.assertEqual(rows[0]["candidates"], ["d4"])
        self.assertEqual(db.get_mistake(mid)["wrong"], 1)
        self.assertIn("실패로 기록", panel.lbl_reason.text())
        self.assertEqual(panel.board.board.fen(), chess.STARTING_FEN)

    def test_save_failure_retried_visible_and_sr_unchanged(self):
        mid = self.mistake()
        panel = self.panel(mid)
        with patch("ui.widgets.db.save_training_attempt", side_effect=RuntimeError("disk")) as save:
            panel._on_move("e4")
            panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        self.assertEqual(save.call_count, 2)
        self.assertIn("저장에 실패", panel.lbl_reason.text())
        self.assertEqual(db.get_mistake(mid)["correct"], 0)

    def test_save_retry_then_success_updates_sr(self):
        mid = self.mistake()
        panel = self.panel(mid)
        real = db.save_training_attempt
        calls = []

        def flaky(**kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("busy")
            return real(**kwargs)

        with patch("ui.widgets.db.save_training_attempt", side_effect=flaky):
            panel._on_move("e4")
            panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(db.get_mistake(mid)["correct"], 1)
        self.assertEqual(len(db.list_training_attempts("mistake", mid)), 1)

    def test_schema_migration_adds_new_columns(self):
        with closing(db.connect()) as conn:
            conn.execute("ALTER TABLE training_attempts DROP COLUMN hint_level")
            conn.execute("ALTER TABLE training_attempts DROP COLUMN candidates_json")
            conn.execute("ALTER TABLE explorations DROP COLUMN question")
            conn.commit()
        db.init_db(force=True)
        aid = db.save_training_attempt(item_type="problem", item_id=1, hint_level=3,
                                       candidates=["e4"], confidence=0.9, time_ms=12, grade="hint")
        row = db.list_training_attempts("problem", 1)[0]
        self.assertEqual((row["id"], row["hint_level"], row["candidates"]), (aid, 3, ["e4"]))

    # #185 / #186 / #194 탐색 ------------------------------------------------
    def test_prediction_gate_question_decision_and_last_move(self):
        db.upsert_game("g1", "human", pgn_text="", headers={"Result": "1-0", "Date": "2026.01.01"})
        db.replace_decisions("g1", [dict(ply=1, side="white", move_san="a3",
                                         fen_before=chess.STARTING_FEN, source="human")])
        decision_id = db.get_decision("g1", 1)["id"]
        dlg = ExploreDialog(chess.STARTING_FEN, game_id="g1", ply=1, original_san="a3")
        self.widgets.append(dlg)
        dlg._on_move("e4")  # 예측 없이 탐색 불가
        self.assertEqual(dlg.state.ply, 0)
        self.assertIn("예측", dlg.lbl_info.text())
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("unsure"))  # 의식적 선택
        dlg._on_move("e4")
        self.assertEqual(dlg.state.ply, 1)
        self.assertEqual(dlg.board._last_move, (chess.E2, chess.E4))
        dlg.input_question.setText("e4를 두면 안전한가?")
        with patch("ui.widgets.QMessageBox.information"):
            dlg.btn_save_record.click()
        rows = db.list_explorations(game_id="g1")
        self.assertEqual(rows[0]["prediction"], "unsure")
        self.assertEqual(rows[0]["question"], "e4를 두면 안전한가?")
        self.assertEqual(rows[0]["decision_id"], decision_id)

    def test_stale_compare_invalidated_and_redo(self):
        dlg = ExploreDialog(chess.STARTING_FEN, original_san="a3",
                            engine_factory=lambda: FakeEngine())
        self.widgets.append(dlg)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("good"))
        dlg._on_move("e4")
        dlg._undo()
        dlg._on_move("d4")
        self.assertEqual(dlg._tried_first_moves, ["e2e4", "d2d4"])
        dlg.compare_result = {"best": {"san": "e4"}}
        dlg._undo()
        self.assertIsNone(dlg.compare_result)
        self.assertIn("버렸습니다", dlg.lbl_compare.text())
        self.assertTrue(dlg.btn_redo.isEnabled())
        dlg._redo()
        self.assertEqual(dlg.state.moves, ["d2d4"])
        self.assertEqual(dlg.board._last_move, (chess.D2, chess.D4))

    def test_async_compare_shows_all_alternatives(self):
        dlg = ExploreDialog(chess.STARTING_FEN, original_san="a3",
                            engine_factory=lambda: FakeEngine())
        self.widgets.append(dlg)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("bad"))
        dlg._on_move("e4")
        dlg._undo()
        dlg._on_move("d4")
        dlg.btn_compare.click()
        self.wait_worker(dlg)
        self.assertIsNotNone(dlg.compare_result)
        self.assertEqual([a["uci"] for a in dlg.compare_result["alternatives"]],
                         ["e2e4", "d2d4"])
        text = dlg.lbl_compare.text()
        for fragment in ("원래 수 a3", "최선수 e4", "대안 수 d4", "기물 손익", "킹 주변"):
            self.assertIn(fragment, text)

    def test_compare_cancel_discards_result(self):
        class SlowEngine(FakeEngine):
            def best_move(self, board):
                time.sleep(0.05)
                return super().best_move(board)

        dlg = ExploreDialog(chess.STARTING_FEN, original_san="a3",
                            engine_factory=lambda: SlowEngine())
        self.widgets.append(dlg)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("good"))
        dlg._on_move("e4")
        dlg.btn_compare.click()
        dlg.btn_cancel_compare.click()
        self.assertIn("취소", dlg.lbl_compare.text())
        self.wait_worker(dlg)
        self.assertIsNone(dlg.compare_result)

    def test_explore_illegal_and_own_piece_and_relative_pin(self):
        dlg = ExploreDialog(chess.STARTING_FEN)
        self.widgets.append(dlg)
        dlg.board._try_move(chess.E2, chess.E5)
        self.assertIn("최대 두 칸", dlg.lbl_illegal.text())
        dlg.board._activate_square(chess.B1)
        dlg.board._activate_square(chess.D2)  # 나이트 모양 + 자기 폰
        self.assertIn("자기 기물", dlg.lbl_illegal.text())
        self.assertEqual(dlg.board._selected, chess.B1)

        pin = ExploreDialog("k3r3/8/8/8/8/8/4N3/K3Q3 w - - 0 1")
        self.widgets.append(pin)
        pin.prediction.setCurrentIndex(pin.prediction.findData("good"))
        pin.board._try_move(chess.E2, chess.C3)
        self.assertIn("상대 핀", pin.lbl_illegal.text())
        self.assertEqual(pin.state.moves, ["e2c3"])

    def test_review_relative_pin_warning_in_feedback(self):
        mid = self.mistake(fen="k3r3/8/8/8/8/8/4N3/K3Q3 w - - 0 1",
                           my_san="Kd1", best_san="Nc3")
        panel = self.panel(mid)
        panel.board._try_move(chess.E2, chess.C3)
        self.assertIn("상대 핀", panel.lbl_reason.text())
        self.assertEqual(panel.board._last_move, (chess.E2, chess.C3))

    # #194 -----------------------------------------------------------------
    def test_hanging_squares_include_pawn_exclude_defended(self):
        board = ChessBoard()
        self.widgets.append(board)
        board.set_position("4r3/8/8/8/4P3/8/8/3QK3 w - - 0 1")
        self.assertIn(chess.E4, board.hanging_squares())  # 방어 없는 폰
        board.set_position("4r3/8/8/8/R3P3/8/8/3QK3 w - - 0 1")
        self.assertNotIn(chess.E4, board.hanging_squares())  # 룩이 방어
        board.set_position("4r3/8/8/8/4Q3/5P2/8/4K3 w - - 0 1")
        self.assertNotIn(chess.E4, board.hanging_squares())  # 폰이 퀸 방어

    def test_keyboard_cursor_updates_accessible_text(self):
        board = ChessBoard()
        self.widgets.append(board)
        board.resize(480, 480)
        board.set_position(chess.STARTING_FEN)
        board.show()
        board.setFocus()
        QTest.keyClick(board, Qt.Key_Right)
        self.assertIn("현재 칸은 f1", board.accessibleDescription())
        self.assertIn("f1", board.accessibleName())
        QTest.keyClick(board, Qt.Key_Up)
        self.assertIn("현재 칸은 f2", board.accessibleDescription())
        self.assertIn("백 폰", board.accessibleDescription())

    def test_dialogs_fit_small_window(self):
        dlg = ExploreDialog(chess.STARTING_FEN)
        self.widgets.append(dlg)
        self.assertLessEqual(dlg.minimumWidth(), 560)
        self.assertLessEqual(dlg.minimumHeight(), 420)
        dlg.resize(560, 420)
        dlg.show()
        APP.processEvents()
        self.assertEqual((dlg.width(), dlg.height()), (560, 420))
        review = ReviewDialog([db.get_mistake(self.mistake())], "mistake")
        self.widgets.append(review)
        self.assertLessEqual(review.minimumWidth(), 560)
        review.resize(560, 420)
        review.show()
        APP.processEvents()
        self.assertEqual((review.width(), review.height()), (560, 420))


if __name__ == "__main__":
    unittest.main()
