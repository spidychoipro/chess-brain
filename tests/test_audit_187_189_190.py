"""감사 잔여 #187(성장·시간압박 표시) #189(분석 신뢰성) #190(기회 탐지기)."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import chess
import chess.engine

from core import coach, db, engine, opportunities, pipeline

PGN = '[White "Me"]\n[Black "Other"]\n[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 *'


class DbCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patcher = patch('core.utils.project_root', return_value=self.root)
        self.patcher.start()
        db.init_db()
        self.cfg = {'chesscom': {'username': 'Me', 'fallback_color': 'white'},
                    'stockfish': {'path': 'fake'}}

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()


class GrowthDisplayTests(unittest.TestCase):
    def test_card_line_shows_counts_rates_delta_and_sample(self):
        now = 1800000000
        span = 4 * 7 * 86400
        records = ([{'pattern': 'fork', 'loss': 3, 'created_at': now - 1}] * 12
                   + [{'pattern': 'fork', 'loss': 0, 'created_at': now - span - 1}] * 12)
        card = coach.growth_trends(coach.pattern_period_metrics(records, now=now))['cards'][0]
        line = coach.growth_card_line(card)
        self.assertIn('최근 기회 12회/측정 12회', line)
        self.assertIn('직전 기회 12회/측정 12회', line)
        self.assertIn('오류율 변화 +100%p', line)
        self.assertIn('패턴 후보(강한 결론 아님)', line)
        self.assertFalse(card['strong_sample'])

    def test_insufficient_sample_does_not_assert_next_action(self):
        now = 1800000000
        records = [{'pattern': 'fork', 'loss': 3, 'created_at': now - 1}] * 3
        trends = coach.growth_trends(coach.pattern_period_metrics(records, now=now))
        self.assertEqual(trends['cards'][0]['direction'], '판단 보류')
        self.assertEqual(trends['cards'][0]['next_action'], '')
        self.assertIn('단정하지 않습니다', trends['next_action'])

    def test_time_pressure_line_buckets_and_no_clock(self):
        records = ([{'pattern': 'fork', 'loss': 3, 'clock_seconds': 10}] * 4
                   + [{'pattern': 'fork', 'loss': 0, 'clock_seconds': 120}] * 6
                   + [{'pattern': 'fork', 'loss': 0}] * 2)
        line = coach.time_pressure_line(coach.time_pressure_metrics(records))
        self.assertIn('압박 기회 4회/측정 4회 4/4회 (100%)', line)
        self.assertIn('정상 기회 6회/측정 6회', line)
        self.assertIn('clock 없음 기회 2회', line)
        no_clock = coach.time_pressure_line(
            coach.time_pressure_metrics([{'pattern': 'fork', 'loss': 1}]))
        self.assertIn('clock 데이터가 없어', no_clock)
        self.assertIn('비활성', no_clock)

    def test_stats_tab_wires_time_pressure_and_card_line(self):
        text = (Path(__file__).resolve().parents[1] / 'ui/tabs/stats.py').read_text(encoding='utf-8')
        self.assertIn('coach.time_pressure_line(source=src)', text)
        self.assertIn('coach.growth_card_line(c)', text)


class AnalysisReliabilityTests(DbCase):
    def test_games_needing_analysis_canonical_and_no_reselect(self):
        db.upsert_game('g-nofile', 'human', file_id=None, pgn_text=PGN)
        db.upsert_game('g-done', 'human', file_id='local:/gone.pgn', pgn_text=PGN)
        db.mark_game_analyzed('g-done')
        # analyzed=1인데 status가 stale(none)인 옛 게임도 반복 선택 금지
        db.upsert_game('g-stale', 'human', pgn_text=PGN)
        conn = db.connect()
        conn.execute("UPDATE games SET analyzed=1, analysis_status='none' WHERE game_id='g-stale'")
        conn.commit(); conn.close()
        db.upsert_game('g-failed', 'human', pgn_text=PGN)
        db.set_game_analysis_status('g-failed', 'failed', error='x')
        ids = {g['game_id']: g for g in db.games_needing_analysis('human')}
        self.assertIn('g-nofile', ids)
        # #213: 큐는 본문을 싣지 않고 has_pgn만 표시, 본문은 필요할 때 읽는다
        self.assertTrue(ids['g-nofile']['has_pgn'])
        self.assertEqual(db.get_game_pgn('g-nofile'), PGN)
        self.assertIn('g-failed', ids)
        self.assertNotIn('g-done', ids)
        self.assertNotIn('g-stale', ids)

    def test_analyze_uses_canonical_pgn_without_file_and_records_provenance(self):
        # file_id 없는 게임으로 가져오기 -> 파일이 없어도 canonical PGN으로 분석
        pipeline.ingest_pgn_text(PGN, 'human', self.cfg, file_id=None)
        pending = db.games_needing_analysis('human')
        self.assertEqual(len(pending), 1)

        def evaluate(*args, **kwargs):
            kwargs['on_candidates']([{'san': 'e4', 'pawns_white': 0.3, 'mate': None},
                                     {'san': 'd4', 'pawns_white': 0.2, 'mate': None}])
            kwargs['on_evaluation'](0.15)
            return None

        with patch('core.pipeline.engine_mod.engine_available', return_value=True), \
                patch('core.pipeline.engine_mod.Stockfish') as sf, \
                patch('core.pipeline.engine_mod.find_mistake', side_effect=evaluate):
            sf.return_value.__enter__.return_value = SimpleNamespace(
                threads=1, path='fake', engine_name='fakefish', engine_version='1')
            result = pipeline.analyze_mistakes(self.cfg, source='human')
        self.assertEqual(result['games'], 1)
        self.assertEqual(db.games_needing_analysis('human'), [])
        conn = db.connect()
        rows = [dict(r) for r in conn.execute('SELECT * FROM engine_evaluations')]
        game = dict(conn.execute('SELECT * FROM games').fetchone())
        losses = [r[0] for r in conn.execute('SELECT engine_loss FROM decisions')]
        conn.close()
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row['loss'], 0.15)
            self.assertEqual(row['multipv'], 3)
            self.assertTrue(row['options_hash'])
            self.assertEqual(json.loads(row['candidates_json'])[0]['san'], 'e4')
            self.assertIsNotNone(row['eval_before'])
            self.assertIsNotNone(row['eval_after'])
        self.assertTrue(all(v == 0.15 for v in losses if v is not None))
        self.assertEqual(game['last_analysis_multipv'], 3)
        self.assertTrue(game['last_analysis_options_hash'])
        self.assertEqual(game['analysis_status'], 'done')

    def test_engine_evaluation_upsert_does_not_accumulate(self):
        db.replace_decisions('g1', [{'ply': 1, 'side': 'white', 'move_san': 'e4',
                                     'fen_before': chess.STARTING_FEN, 'source': 'human'}])
        did = db.get_decision('g1', 1)['id']
        for loss in (0.5, 0.2):
            db.save_engine_evaluation('g1', did, fen=chess.STARTING_FEN, loss=loss,
                                      multipv=3, options_hash='h',
                                      candidates=[{'san': 'e4'}])
        conn = db.connect()
        rows = [dict(r) for r in conn.execute('SELECT * FROM engine_evaluations')]
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['loss'], 0.2)

    def test_find_mistake_records_loss_when_lost_and_mate_accepted(self):
        class LostFake:
            def candidates(self, board):
                return [{'info': {'score': chess.engine.PovScore(chess.engine.Cp(-600), chess.WHITE)},
                         'best_san': 'e4', 'pawns_white': -6.0}]
            def best_move(self, board):
                return {'info': {'score': chess.engine.PovScore(chess.engine.Cp(-900), chess.WHITE)},
                        'best_san': 'e5', 'pawns_white': -9.0}
        values, cands = [], []
        self.assertIsNone(engine.find_mistake(
            '', chess.STARTING_FEN, 'g1f3', engine=LostFake(), skip_lost=True,
            on_evaluation=values.append, on_candidates=cands.append))
        self.assertEqual(values, [3.0])  # 패배 국면이어도 손실 측정, 카드만 없음
        self.assertEqual(cands[0][0]['san'], 'e4')

        class MateFake:
            def candidates(self, board):
                return [{'info': {'score': chess.engine.PovScore(chess.engine.Mate(2), chess.WHITE)},
                         'best_san': 'e4', 'pawns_white': 100.0}]
        values = []
        self.assertIsNone(engine.find_mistake(
            '', chess.STARTING_FEN, 'e2e4', engine=MateFake(),
            on_evaluation=values.append))
        self.assertEqual(values, [0.0])  # 메이트 수용도 손실 0으로 측정


class OpportunityAccuracyTests(DbCase):
    def test_pin_opportunity_labelled(self):
        fen = '4k3/4n3/8/8/8/8/8/4RK2 w - - 0 1'
        result = opportunities.detect(fen, 'e1e7')
        self.assertTrue(result['pin'])
        self.assertEqual(result['pin_squares'], ['e7'])
        self.assertTrue(result['took_pin'])
        keys = [l['label_key'] for l in opportunities.opportunity_labels(fen, 'f1g1')]
        self.assertIn('pin', keys)

    def test_king_threat_only_when_new_after_move(self):
        pre = opportunities.opportunity_labels(
            '4k3/8/8/8/8/8/8/4K2r w - - 0 1', 'e1e2')
        self.assertNotIn('back_rank', [l['label_key'] for l in pre])
        new = opportunities.opportunity_labels(
            'k3r3/8/8/8/8/8/4P3/4K3 w - - 0 1', 'e2e4')
        self.assertIn('back_rank', [l['label_key'] for l in new])

    def test_hanging_requires_legal_capture_and_legal_recapture(self):
        # 핀된 공격자(나이트 e2)는 룩 d4를 합법으로 잡을 수 없다
        board = chess.Board('4r1k1/8/8/8/3r4/8/4N3/4K3 w - - 0 1')
        self.assertNotIn(chess.D4, opportunities.hanging_piece_opportunities(board, chess.WHITE))
        # 체크를 해소하지 못하는 캡처(Nxd5)는 기회가 아니다
        board = chess.Board('4r1k1/8/8/3q4/8/2N5/8/4K3 w - - 0 1')
        self.assertTrue(board.is_check())
        self.assertNotIn(chess.D5, opportunities.hanging_piece_opportunities(board, chess.WHITE))
        # 핀된 방어자(나이트 e4)는 룩 d2를 재캡처할 수 없어 걸린 기물이다
        board = chess.Board('4k3/8/8/8/4n3/8/3r4/3RR1K1 w - - 0 1')
        self.assertIn(chess.D2, opportunities.hanging_piece_opportunities(board, chess.WHITE))

    def test_excluded_mistake_problems_excluded_from_training(self):
        mid = db.add_mistake(fen=chess.STARTING_FEN, context_sans='', my_san='a3',
                             best_san='e4', eval_before=-6, eval_after=-9, loss=3,
                             source_game_id='g1', source='human', ply=1, theme='hanging')
        self.assertTrue(mid)
        # excluded(패배 국면) 실수 파생 문제는 만들지 않는다
        pid = db.add_problem(fen=chess.STARTING_FEN, context_sans='', target_san='e4',
                             source_game_id='g1', source='human', ply=1,
                             origin='mistake', mistake_id=mid)
        self.assertEqual(pid, 0)
        # 이미 있던 문제도 실수가 excluded가 되면 훈련에서 빠진다
        mid2 = db.add_mistake(fen=chess.STARTING_FEN, context_sans='', my_san='b3',
                              best_san='d4', eval_before=1, eval_after=-2, loss=3,
                              source_game_id='g2', source='human', ply=3, theme='hanging')
        pid2 = db.add_problem(fen=chess.STARTING_FEN, context_sans='', target_san='d4',
                              source_game_id='g2', source='human', ply=3,
                              origin='mistake', mistake_id=mid2)
        self.assertTrue(pid2)
        self.assertIn(pid2, [p['id'] for p in db.problems_due()])
        conn = db.connect()
        conn.execute('UPDATE mistakes SET excluded=1 WHERE id=?', (mid2,))
        conn.commit(); conn.close()
        self.assertNotIn(pid2, [p['id'] for p in db.problems_due()])
        self.assertEqual(db.problem_counts()['total'], 0)


if __name__ == '__main__':
    unittest.main()
