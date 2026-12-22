"""#290 UX-12·14·20: 실수 식별 정보, 피드백 색상·포커스, 빈 큐·내부 값.

PySide6·python-chess 없이 돌릴 수 있게 DB 조회는 실제로 실행하고,
UI 구조는 소스로 단언한다(실기기 확인은 PR 본문에 명시).
"""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import chess  # noqa: F401
except ModuleNotFoundError:
    # 이 환경에는 python-chess가 없다. DB 조회 자체는 chess가 필요 없으므로
    # init_db가 거치는 curriculum import만 통과할 최소 스텁을 둔다.
    _stub = types.ModuleType("chess")
    for _i, _name in enumerate(
            ("PAWN", "KNIGHT", "BISHOP", "ROOK", "QUEEN", "KING"), 1):
        setattr(_stub, _name, _i)
    _stub.WHITE, _stub.BLACK = True, False
    sys.modules["chess"] = _stub

from core import db

ROOT = Path(__file__).resolve().parent.parent
WHITE_TURN = "8/8/8/8/8/8/8/4K2k w - - 0 12"
BLACK_TURN = "8/8/8/8/8/8/8/4K2k b - - 0 12"


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class MistakeIdentity290Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.env = patch("core.utils.project_root",
                         return_value=Path(self.tmp.name))
        self.env.start()
        db.init_db(force=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _mistake(self, fen, game_id, ply=23):
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO mistakes (fen, my_san, best_san, loss, "
                "source_game_id, source, ply) VALUES (?, 'e4', 'd4', 2.0, "
                "?, 'human', ?)", (fen, game_id, ply))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def _game(self, game_id="g1"):
        db.upsert_game(game_id, "human", pgn_text="", headers={
            "White": "MeAsWhite", "Black": "OpponentBot",
            "Date": "2026.12.20", "Result": "0-1"})

    def test_opponent_derived_from_games_by_turn(self):
        self._game()
        white_id = self._mistake(WHITE_TURN, "g1")
        black_id = self._mistake(BLACK_TURN, "g1", ply=24)
        rows = {r["id"]: r for r in db.list_mistakes()}
        # 내 차례의 반대쪽이 상대다. 내 이름을 상대로 표시하지 않는다.
        self.assertEqual(rows[white_id]["opponent_name"], "OpponentBot")
        self.assertEqual(rows[black_id]["opponent_name"], "MeAsWhite")
        self.assertEqual(rows[white_id]["played_at"], "2026.12.20")

    def test_provenance_opponent_name_wins(self):
        self._game()
        db.record_game_classification(
            "g1", "bot", "test", opponent_name="SpecialEventBot2024")
        mid = self._mistake(WHITE_TURN, "g1")
        row = db.list_mistakes()[0]
        self.assertEqual(row["id"], mid)
        self.assertEqual(row["opponent_name"], "SpecialEventBot2024")
        self.assertEqual(row["played_at"], "2026.12.20")

    def test_missing_game_gives_empty_identity(self):
        self._mistake(WHITE_TURN, "no-such-game")
        row = db.list_mistakes()[0]
        self.assertEqual(row["opponent_name"], "")
        self.assertEqual(row["played_at"], "")

    def test_mistakes_due_carries_identity(self):
        self._game()
        self._mistake(WHITE_TURN, "g1")
        rows = db.mistakes_due()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["opponent_name"], "OpponentBot")
        self.assertEqual(rows[0]["played_at"], "2026.12.20")


class MistakesUiSource290Test(unittest.TestCase):
    def test_toolbar_menus_and_review_hierarchy(self):
        src = read("ui/tabs/mistakes.py")
        self.assertIn('QPushButton("분석 ▾")', src)
        self.assertIn('QPushButton("정리 ▾")', src)
        self.assertIn("self.btn_analyze_menu.setMenu(self.menu_analyze)", src)
        self.assertIn("self.btn_cleanup_menu.setMenu(self.menu_cleanup)", src)
        self.assertIn('self.btn_review.setProperty("variant", "primary")', src)
        self.assertIn("self.btn_review.setMinimumSize(150, 46)", src)

    def test_no_page_scroll_and_identity_columns(self):
        src = read("ui/tabs/mistakes.py")
        # 페이지 스크롤이 사라져 표가 유일한 세로 스크롤이다.
        self.assertNotIn("QScrollArea", src)
        for header in ('"상대"', '"날짜"', '"수순"'):
            self.assertIn(header, src)
        self.assertIn("_opponent_label(r)", src)
        self.assertIn("_fmt_played_at(r.get(\"played_at\"))", src)
        self.assertIn("_fmt_move_no(r)", src)
        # 정답 숨김은 그대로다.
        self.assertIn('r["best_san"] if revealed else "•••"', src)


class ReviewFeedbackSource290Test(unittest.TestCase):
    def test_feedback_states_and_focus(self):
        src = read("ui/widgets.py")
        # 포기·정답 공개는 성공색이 아니라 accent, 오답은 danger.
        self.assertIn('state="accent"', src)
        self.assertIn('theme.set_state(self.lbl_feedback, "danger")', src)
        self.assertIn("def _show_feedback(self, title, reason, state=\"success\")",
                      src)
        self.assertIn("theme.set_state(self.lbl_feedback, state)", src)
        # 피드백 뒤 포커스가 다음 문제 버튼으로 간다.
        feedback = src.split("def _show_feedback", 1)[1].split("def _reason_text", 1)[0]
        self.assertIn("self.btn_next.setFocus()", feedback)

    def test_empty_queue_explained(self):
        src = read("ui/widgets.py")
        self.assertIn("지금 복습할 문제가 없어요", src)
        self.assertIn("복습 시간이 된 실수가 없거나", src)
        self.assertIn("def _show_empty(self):", src)

    def test_no_internal_values_in_user_text(self):
        src = read("ui/widgets.py")
        self.assertNotIn("id={", src)
        self.assertNotIn("problem id", src)
        self.assertNotIn("예측={", src)
        self.assertNotIn("출처={", src)
        self.assertIn("국면 코드(FEN) 보기", src)

    def test_threat_first_flow_kept(self):
        # #236 위협 먼저 흐름은 그대로다.
        src = read("ui/widgets.py")
        self.assertIn("threat_gate = self._is_learning_item(item)", src)
        self.assertIn("1단계 상대 위협을 고르고", src)
        self.assertIn("3단계: 실전에서 왜 틀렸는지", src)


if __name__ == "__main__":
    unittest.main()
