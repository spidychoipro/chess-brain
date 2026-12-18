"""explorations 테이블/저장/조회 회귀 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess

from core import db


class ExplorationDbTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.patcher = patch('core.utils.project_root', return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_save_and_get_free_exploration_without_links(self):
        eid = db.save_exploration(
            start_fen=chess.STARTING_FEN,
            moves=['e2e4', 'e7e5', 'g1f3'],
            prediction='킹사이드 전개가 편하다',
            result_summary='중앙을 열었다',
            created_at=100,
        )
        row = db.get_exploration(eid)
        self.assertIsNotNone(row)
        self.assertIsNone(row['game_id'])
        self.assertIsNone(row['decision_id'])
        self.assertEqual(row['moves'], ['e2e4', 'e7e5', 'g1f3'])
        self.assertEqual(row['prediction'], '킹사이드 전개가 편하다')
        self.assertEqual(row['result_summary'], '중앙을 열었다')

    def test_list_filters_by_game_and_decision(self):
        db.upsert_game('g1', 'human', file_id='local:/tmp/a.pgn')
        db.replace_decisions('g1', [{
            'ply': 1, 'side': 'w', 'move_san': 'e4',
            'fen_before': chess.STARTING_FEN, 'source': 'human',
        }])
        did = db.get_decision('g1', 1)['id']

        e1 = db.save_exploration(game_id='g1', decision_id=did, start_fen=chess.STARTING_FEN,
                                 moves=['e2e4'], created_at=10)
        e2 = db.save_exploration(game_id='g1', start_fen=chess.STARTING_FEN,
                                 moves=['d2d4'], created_at=20)
        e3 = db.save_exploration(game_id='g2', start_fen=chess.STARTING_FEN,
                                 moves=['c2c4'], created_at=30)

        by_game = db.list_explorations(game_id='g1')
        self.assertEqual([r['id'] for r in by_game], [e2, e1])
        by_decision = db.list_explorations(decision_id=did)
        self.assertEqual([r['id'] for r in by_decision], [e1])
        all_rows = db.list_explorations()
        self.assertEqual([r['id'] for r in all_rows], [e3, e2, e1])

    def test_nullable_links_allowed_even_without_existing_rows(self):
        # FK 강제 없음: 자유 탐색/고아 링크도 저장 가능해야 한다.
        eid = db.save_exploration(game_id='missing-game', decision_id=999999,
                                  start_fen=chess.STARTING_FEN, moves=[], created_at=1)
        row = db.get_exploration(eid)
        self.assertEqual(row['game_id'], 'missing-game')
        self.assertEqual(row['decision_id'], 999999)


if __name__ == '__main__':
    unittest.main()
