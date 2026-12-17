"""Decision-level opportunity detectors: pure board math, no engine."""
import unittest

import chess

from core import opportunities


class OpportunityTests(unittest.TestCase):
    def test_hanging_piece_present_when_enemy_piece_is_undefended(self):
        board = chess.Board('4k3/8/8/8/8/8/3r4/3RK3 w - - 0 1')
        sqs = opportunities.hanging_piece_opportunities(board, chess.WHITE)
        self.assertIn(chess.D2, sqs)

    def test_hanging_piece_absent_when_enemy_piece_is_defended(self):
        board = chess.Board('4k3/8/8/8/8/8/3rr3/3RK3 w - - 0 1')
        sqs = opportunities.hanging_piece_opportunities(board, chess.WHITE)
        self.assertNotIn(chess.D2, sqs)

    def test_fork_present_knight_forks_king_and_rook(self):
        board = chess.Board('3k3r/8/8/4N3/8/8/8/4K3 w - - 0 1')
        sqs = opportunities.fork_opportunities(board, chess.WHITE)
        self.assertIn(chess.F7, sqs)

    def test_fork_absent_with_no_second_target(self):
        board = chess.Board('3k4/8/8/4N3/8/8/8/4K3 w - - 0 1')
        sqs = opportunities.fork_opportunities(board, chess.WHITE)
        self.assertEqual(sqs, [])

    def test_detect_marks_when_played_move_took_the_opportunity(self):
        hanging = opportunities.detect('4k3/8/8/8/8/8/3r4/3RK3 w - - 0 1', 'd1d2')
        self.assertTrue(hanging['hanging'])
        self.assertTrue(hanging['took_hanging'])

        fork = opportunities.detect('3k3r/8/8/4N3/8/8/8/4K3 w - - 0 1', 'e5f7')
        self.assertTrue(fork['fork'])
        self.assertTrue(fork['took_fork'])

    def test_preexisting_back_rank_is_not_blamed_on_move(self):
        # 흰 왕이 이미 백 랭크에 열려 있고(폰 방어 없음), 검 룩/퀸도 이미 있다.
        # 아무 수나 두면 위협이 계속 있어도 '새로 생긴 것'으로 세면 안 된다.
        fen = '4k3/8/8/8/8/8/8/4K2r w - - 0 1'
        result = opportunities.new_king_threats(fen, 'e1e2')
        self.assertIn('back_rank', result['before'])
        self.assertFalse(result['back_rank_new'])

    def test_new_back_rank_from_pawn_push_is_detected(self):
        # e2 폰이 왕 앞을 막고 있다가 e4로 나가며 백 랭크가 새로 열린다.
        fen = 'k3r3/8/8/8/8/8/4P3/4K3 w - - 0 1'
        result = opportunities.new_king_threats(fen, 'e2e4')
        self.assertTrue(result['back_rank_new'])

    def test_mate_threat_already_present_is_not_blamed(self):
        # 흰이 이미 Rg8# 한 수 메이트를 갖고 있고, 무해한 폰 수를 둬도 그대로다.
        fen = '6k1/5ppp/8/8/8/8/7P/R5K1 w - - 0 1'
        result = opportunities.new_king_threats(fen, 'h2h3')
        self.assertIn('mate_in_one', result['before'])
        self.assertFalse(result['mate_in_one_new'])

    def test_in_check_before_is_reported(self):
        fen = '4k3/8/8/8/8/8/8/4K2r w - - 0 1'
        board = chess.Board(fen)
        threats = opportunities.king_threats(board, chess.WHITE)
        self.assertIn('in_check', threats)

    def test_labels_for_decision_table(self):
        labels = opportunities.opportunity_labels(
            '3k3r/8/8/4N3/8/8/8/4K3 w - - 0 1', 'e5f7'
        )
        keys = {(l['label_type'], l['label_key']) for l in labels}
        self.assertIn(('opportunity', 'fork'), keys)
        fork_label = next(l for l in labels if l['label_key'] == 'fork')
        self.assertEqual(fork_label['confidence'], 1.0)
        self.assertEqual(fork_label['source'], 'board')


if __name__ == '__main__':
    unittest.main()
