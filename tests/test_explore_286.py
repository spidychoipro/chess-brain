"""#286 탐색·학습 무결성: UX-01 방향 고정, UX-02 정답 유출 차단,
UX-03 탐색 페이지 최근 국면·위계, UX-17 비교 기준·수순·FEN 접기."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
from contextlib import closing
import unittest
from pathlib import Path
from unittest.mock import patch

import chess
from PySide6.QtWidgets import QApplication

from core import db
from core.exploration import ExploreState
from ui.tabs.mistakes import MistakesTab
from ui.tabs.pages import ExplorePage
from ui.widgets import ExploreDialog, ReviewPanel, compare_summary_line, format_compare_lines

APP = QApplication.instance() or QApplication([])

# 1.e4 e5 2.Nf3 뒤 흑 차례 국면:
BLACK_TURN = "rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"


def wait_worker(page):
    for _ in range(50):
        worker = getattr(page, "_refresh_worker", None)
        if worker is not None:
            worker.wait(5000)
        APP.processEvents()
        if getattr(page, "_refresh_worker", None) is None:
            return
    raise AssertionError("refresh worker did not finish")


class Explore286Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root", return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            for attr in ("_worker", "_refresh_worker", "_compare_worker"):
                worker = getattr(widget, attr, None)
                if worker is not None:
                    worker.wait(10000)
            widget.close()
            widget.deleteLater()
        APP.processEvents()
        self.patcher.stop()
        self.temp.cleanup()

    def track(self, widget):
        self.widgets.append(widget)
        return widget

    def mistake(self, my_san="a3", best_san="e4", ply=1, game="g1"):
        return db.add_mistake(fen=chess.STARTING_FEN, context_sans="", my_san=my_san,
                              best_san=best_san, eval_before=1, eval_after=-1, loss=2,
                              source_game_id=game, source="bot", ply=ply)

    # -- UX-01 방향 고정 ----------------------------------------------------
    def test_board_orientation_fixed_across_moves_and_flip_button(self):
        dlg = self.track(ExploreDialog(chess.STARTING_FEN))
        self.assertFalse(dlg.board.flipped)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("good"))
        dlg._on_move("e4")
        self.assertFalse(dlg.board.flipped)  # 흑 차례가 돼도 뒤집히지 않는다
        dlg._on_move("e5")
        self.assertFalse(dlg.board.flipped)
        dlg._undo()
        self.assertFalse(dlg.board.flipped)
        dlg.btn_flip.click()
        self.assertTrue(dlg.board.flipped)
        dlg._on_move("c5")
        self.assertTrue(dlg.board.flipped)  # 전환한 방향도 고정된다
        dlg.btn_flip.click()
        self.assertFalse(dlg.board.flipped)

    def test_black_to_move_start_is_flipped_and_stays(self):
        dlg = self.track(ExploreDialog(BLACK_TURN))
        self.assertTrue(dlg.board.flipped)
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("unsure"))
        dlg._on_move("Nc6")
        self.assertTrue(dlg.board.flipped)

    # -- UX-17 수순·FEN 접기·비교 해석 --------------------------------------
    def test_move_sequence_text_numbering(self):
        state = ExploreState(start_fen=chess.STARTING_FEN)
        self.assertEqual(state.move_sequence_text(), "")
        state.push_san("e4"); state.push_san("e5"); state.push_san("Nf3")
        self.assertEqual(state.move_sequence_text(), "1. e4 e5 2. Nf3")
        black = ExploreState(start_fen=BLACK_TURN)
        black.push_san("Nc6"); black.push_san("Bb5")
        self.assertEqual(black.move_sequence_text(), "2... Nc6 3. Bb5")

    def test_status_shows_sequence_and_fen_is_collapsed(self):
        dlg = self.track(ExploreDialog(chess.STARTING_FEN))
        self.assertIn("아직 둔 수 없음", dlg.lbl_status.text())
        self.assertNotIn("FEN", dlg.lbl_status.text())
        self.assertTrue(dlg.lbl_fen.isHidden())
        dlg.prediction.setCurrentIndex(dlg.prediction.findData("good"))
        dlg._on_move("e4"); dlg._on_move("e5")
        self.assertIn("수순: 1. e4 e5", dlg.lbl_status.text())
        self.assertIn("백 차례", dlg.lbl_status.text())
        dlg.btn_fen.click()
        self.assertFalse(dlg.lbl_fen.isHidden())
        self.assertIn(dlg.state.fen(), dlg.lbl_fen.text())
        dlg.btn_fen.click()
        self.assertTrue(dlg.lbl_fen.isHidden())

    def test_compare_lines_have_basis_summary_and_units(self):
        result = {
            "best": {"san": "e4", "uci": "e2e4", "eval": 0.32, "reply_san": "e5",
                     "material_delta": 0, "threats": 0, "opponent_threats": 0,
                     "king_safety": {"zone_attacked": 1, "pawn_shield": 3},
                     "king_zone_attacked_delta": 0, "gives_check": False},
            "original": {"san": "a3", "uci": "a2a3", "eval": -0.88, "reply_san": "d5",
                         "material_delta": -1, "threats": 0, "opponent_threats": 1,
                         "king_safety": {"zone_attacked": 2, "pawn_shield": 3},
                         "king_zone_attacked_delta": 1, "gives_check": False},
            "alternatives": [],
        }
        lines = format_compare_lines(result)
        self.assertIn("비교 기준", lines[0])
        self.assertIn("시작 국면", lines[0])
        self.assertIn("가장 좋은 수", lines[1])
        self.assertIn("1.20폰 좋아요", lines[1])
        self.assertTrue(any("평가 +0.32폰" in line for line in lines))
        self.assertTrue(any("기물을 1점 잃어요" in line for line in lines))
        # 대안이 최선수와 가까우면 그렇게 말한다.
        close = {"best": result["best"],
                 "alternatives": [dict(result["original"], san="d4", uci="d2d4", eval=0.20)]}
        self.assertIn("거의 비슷해요", compare_summary_line(close))
        self.assertEqual(format_compare_lines({}), [])
        self.assertEqual(format_compare_lines(None), [])

    # -- UX-02 정답 유출 차단 ------------------------------------------------
    def test_review_explore_locked_until_feedback(self):
        mid = self.mistake()
        panel = self.track(ReviewPanel([db.get_mistake(mid)], "mistake"))
        self.assertFalse(panel.btn_explore.isEnabled())
        with patch("ui.widgets.ExploreDialog") as dialog:
            panel._open_explore()  # 직접 호출해도 막힌다
            dialog.assert_not_called()
        self.assertIn("피드백 뒤", panel.lbl_reason.text())
        # 틀린 수를 둬도(피드백 전) 여전히 잠겨 있다.
        panel._on_move("a3")
        self.assertFalse(panel.btn_explore.isEnabled())
        # 정답 확인 뒤에는 열린다. 원인 찍기 전에는 비교가 공개되지 않는다.
        panel.btn_reveal.click()
        self.assertFalse(panel.btn_explore.isEnabled())
        panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        self.assertTrue(panel.btn_explore.isEnabled())
        with patch("ui.widgets.ExploreDialog") as dialog:
            panel.btn_explore.click()
            dialog.assert_called_once()

    def test_review_explore_allowed_in_exposed_practice(self):
        mid = self.mistake()
        panel = self.track(ReviewPanel([db.get_mistake(mid)], "mistake"))
        panel.btn_reveal.click()
        panel.cause.setCurrentIndex(panel.cause.findData("missed"))
        panel.btn_retry.click()  # 답 가리고 연습: 이미 본 국면이라 허용
        self.assertTrue(panel.btn_explore.isEnabled())

    def test_mistakes_explore_before_reveal_records_preview(self):
        mid = self.mistake()
        tab = self.track(MistakesTab())
        tab.refresh()
        tab.table.selectRow(0)
        self.assertTrue(tab.btn_explore.isEnabled())
        self.assertNotIn(mid, tab._previewed)
        with patch("ui.tabs.mistakes.ExploreDialog"):
            tab.btn_explore.click()
        self.assertIn(mid, tab._previewed)

    # -- UX-03 탐색 페이지 ---------------------------------------------------
    def test_explore_page_recent_positions_and_hierarchy(self):
        db.upsert_game("g1", "bot", pgn_text="", headers={})
        first = self.mistake()
        second = self.mistake(my_san="h3", best_san="d4", ply=3, game="g2")
        page = self.track(ExplorePage())
        wait_worker(page)
        self.assertEqual(page.list_recent.count(), 2)
        # 최근(나중에 찾은) 국면이 먼저, 추천 수는 숨김.
        self.assertIn("내 수 h3", page.list_recent.item(0).text())
        for i in range(page.list_recent.count()):
            self.assertNotIn("e4", page.list_recent.item(i).text())
            self.assertNotIn("d4", page.list_recent.item(i).text())
        # 위계: 주 행동만 primary, 시작 국면·내 대국은 ghost.
        self.assertEqual(page.btn_explore_recent.property("variant"), "primary")
        self.assertEqual(page.btn_prepare.property("variant"), "ghost")
        self.assertEqual(page.btn_start.property("variant"), "ghost")
        self.assertTrue(page.btn_explore_recent.isEnabled())
        # 선택 국면 탐색: 올바른 링크 + 미리보기 기록.
        with patch("ui.tabs.pages.ExploreDialog") as dialog:
            page.btn_explore_recent.click()
            self.assertEqual(dialog.call_args.kwargs["mistake_id"], second)
            self.assertEqual(dialog.call_args.kwargs["original_san"], "h3")
            dialog.return_value.exec.assert_called_once()
        self.assertIn(second, page._previewed)
        self.assertNotIn(first, page._previewed)

    def test_explore_page_empty_states_primary_cta(self):
        page = self.track(ExplorePage())
        wait_worker(page)
        # 대국 없음: 가져오기가 primary, 시작 국면은 ghost, 목록 숨김.
        self.assertEqual(page.btn_prepare.text(), "대국 파일 가져오기")
        self.assertEqual(page.btn_prepare.property("variant"), "primary")
        self.assertEqual(page.btn_start.property("variant"), "ghost")
        self.assertTrue(page.list_recent.isHidden())
        self.assertIn("시작 국면", page.lbl_empty.text())
        # 대국은 있지만 실수 없음: 내 대국 선택이 primary.
        db.upsert_game("g", "human", pgn_text="", headers={})
        page.refresh()
        self.assertEqual(page.btn_prepare.text(), "내 대국에서 국면 선택하기")
        self.assertEqual(page.btn_prepare.property("variant"), "primary")
        self.assertEqual(page.btn_start.property("variant"), "ghost")
        self.assertTrue(page.list_recent.isHidden())

    def test_recent_mistake_positions_order_and_excluded(self):
        first = self.mistake()
        second = self.mistake(my_san="h3", best_san="d4", ply=3, game="g2")
        rows = db.recent_mistake_positions(limit=5)
        self.assertEqual([r["id"] for r in rows], [second, first])
        with closing(db.connect()) as conn:
            conn.execute("UPDATE mistakes SET excluded=1 WHERE id=?", (second,))
            conn.commit()
        rows = db.recent_mistake_positions(limit=5)
        self.assertEqual([r["id"] for r in rows], [first])


if __name__ == "__main__":
    unittest.main()
