"""Rules explanations must agree with python-chess's legality decisions."""
import unittest

import chess

from core.rules_explain import explain_illegal_move, UNKNOWN_REASON


class CastlingExplanationTests(unittest.TestCase):
    def reason(self, fen, uci):
        board = chess.Board(fen)
        before = board.fen()
        move = chess.Move.from_uci(uci)
        self.assertNotIn(move, board.legal_moves)
        result = explain_illegal_move(board, move)
        self.assertEqual(board.fen(), before)
        return result

    def test_no_rights_even_when_king_and_rook_are_back(self):
        text = self.reason("4k3/8/8/8/8/8/8/4K2R w - - 0 1", "e1g1")
        self.assertIn("권리가 없습니다", text)
        self.assertIn("킹사이드", text)

    def test_blocked_by_own_piece(self):
        text = self.reason(chess.STARTING_FEN, "e1g1")
        self.assertIn("백 비숍 f1", text)
        self.assertIn("백 나이트 g1", text)

    def test_queenside_requires_b_file_empty(self):
        text = self.reason("4k3/8/8/8/8/8/8/RN2K3 w Q - 0 1", "e1c1")
        self.assertIn("나이트 b1", text)

    def test_in_check_includes_attacking_piece_and_square(self):
        text = self.reason("k3r3/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1")
        self.assertIn("체크 중", text)
        self.assertIn("흑 룩 e8", text)
        self.assertIn("e1", text)

    def test_transit_square_attacked(self):
        text = self.reason("k4r2/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1")
        self.assertIn("통과 칸 f1", text)
        self.assertIn("흑 룩 f8", text)

    def test_destination_attacked(self):
        text = self.reason("k5r1/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1")
        self.assertIn("도착 칸 g1", text)
        self.assertIn("흑 룩 g8", text)

    def test_black_queenside_transit_attacked(self):
        text = self.reason("r3k3/8/8/8/8/8/8/3R3K b q - 0 1", "e8c8")
        self.assertIn("통과 칸 d8", text)
        self.assertIn("백 룩 d1", text)

    def test_rook_path_attack_does_not_forbid_queenside_castling(self):
        board = chess.Board("4k3/8/8/8/8/8/1r6/R3K3 w Q - 0 1")
        move = chess.Move.from_uci("e1c1")
        self.assertIn(move, board.legal_moves)
        self.assertEqual(explain_illegal_move(board, move), "")

    def test_legal_castling_both_colors_and_sides(self):
        for turn in ("w", "b"):
            board = chess.Board(f"r3k2r/8/8/8/8/8/8/R3K2R {turn} KQkq - 0 1")
            for uci in (("e1g1", "e1c1") if turn == "w" else ("e8g8", "e8c8")):
                self.assertEqual(explain_illegal_move(board, chess.Move.from_uci(uci)), "")

    def test_other_illegal_move_uses_fallback(self):
        self.assertEqual(explain_illegal_move(chess.Board(), chess.Move.from_uci("e2e5")), UNKNOWN_REASON)


if __name__ == "__main__":
    unittest.main()
