"""what-if 탐색 분기 상태 모델 테스트."""
import unittest

import chess

from core.exploration import ExploreState


class ExploreStateTests(unittest.TestCase):
    def test_start_and_push_moves(self):
        st = ExploreState()
        self.assertEqual(st.start_fen, chess.STARTING_FEN)
        self.assertEqual(st.ply, 0)
        st.push_uci('e2e4')
        st.push_san('e5')
        self.assertEqual(st.moves, ['e2e4', 'e7e5'])
        self.assertEqual(st.ply, 2)
        b = st.board()
        self.assertEqual(b.piece_at(chess.E4).symbol(), 'P')

    def test_undo_redo_and_restore_original(self):
        st = ExploreState()
        st.push_uci('e2e4')
        st.push_uci('e7e5')
        st.push_uci('g1f3')
        self.assertEqual(st.undo(), 'g1f3')
        self.assertEqual(st.undo(), 'e7e5')
        self.assertTrue(st.can_redo())
        self.assertEqual(st.redo(), 'e7e5')
        self.assertEqual(st.moves, ['e2e4', 'e7e5'])
        # 새 수를 두면 redo 스택은 사라진다.
        st.push_uci('g1f3')
        self.assertFalse(st.can_redo())
        # 원래 구면 복귀
        st.reset()
        self.assertEqual(st.ply, 0)
        self.assertFalse(st.can_undo())
        self.assertEqual(st.fen(), chess.STARTING_FEN)

    def test_illegal_move_rejected(self):
        st = ExploreState()
        with self.assertRaises(ValueError):
            st.push_uci('e2e5')
        self.assertEqual(st.ply, 0)

    def test_from_record_replays_moves(self):
        st = ExploreState.from_record(chess.STARTING_FEN, ['e2e4', 'e7e5', 'g1f3'])
        self.assertEqual(st.ply, 3)
        rec = st.to_record()
        self.assertEqual(rec['start_fen'], chess.STARTING_FEN)
        self.assertEqual(rec['moves'], ['e2e4', 'e7e5', 'g1f3'])

    def test_custom_start_fen(self):
        fen = 'r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3'
        st = ExploreState(start_fen=fen)
        self.assertEqual(st.ply, 0)
        st.push_san('Bb5')
        self.assertEqual(st.ply, 1)
        st.reset()  # start_fen 유지
        self.assertEqual(st.start_fen, fen)
        self.assertEqual(st.ply, 0)


if __name__ == '__main__':
    unittest.main()
