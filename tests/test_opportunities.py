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
