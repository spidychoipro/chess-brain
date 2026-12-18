"""커리큘럼: 테마 분류·해설·백필·추천 회귀 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess

from core import curriculum, db


class CurriculumTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.patcher = patch('core.utils.project_root', return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def item(self, fen, **kwargs):
        base = dict(
            fen=fen, ply=10, my_san='a3', best_san='e4', reply_san='e5',
            loss=2.0, eval_before=1.0, eval_after=-1.0,
            best_line=[], reply_line=['a2a3', 'e7e5'],
            mate_before=None, mate_after=None,
        )
        base.update(kwargs)
        return base

    def test_missed_mate_and_allowed_mate_are_separate(self):
        self.assertEqual(
            curriculum.classify(self.item(chess.STARTING_FEN, best_san='Qh7#')),
            'missed_mate',
        )
        self.assertEqual(
            curriculum.classify(self.item(chess.STARTING_FEN, reply_san='Ra1#')),
            'allowed_mate',
        )

    def test_hanging_already_exposed_is_not_blamed(self):
        fen = '5r1k/8/8/8/8/5N2/PPPP1PPP/RNBQKB1R w - - 0 1'
        item = self.item(fen, reply_line=['a2a3', 'f8f3'], reply_san='Rxf3')
        self.assertNotEqual(curriculum.classify(item), 'hanging')
        self.assertIn('나이트', curriculum.explain(item, 'hanging'))

    def test_hanging_newly_exposed(self):
        # f4 비숍이 f 파일을 막고 있다가 e5로 빠지면서 f3 나이트가 노출된다.
        fen = '5r2/7k/8/8/5B2/5N2/PPPP1PPP/RNBQKB1R w - - 0 1'
        item = self.item(fen, reply_line=['f4e5', 'f8f3'], reply_san='Rxf3')
        self.assertEqual(curriculum.classify(item), 'hanging')

    def test_back_rank_already_exposed_is_not_blamed(self):
        fen = '4r1k1/pppp1ppp/8/8/8/8/PPPP4/5RK1 w - - 0 1'
        item = self.item(fen, reply_line=['a2a3', 'e8e1'])
        self.assertNotEqual(curriculum.classify(item), 'back_rank')

    def test_back_rank_newly_opened(self):
        fen = '4r1k1/pppp1ppp/8/8/8/8/PPPP3P/5RK1 w - - 0 1'
        item = self.item(fen, reply_line=['h2h4', 'e8e1'])
        self.assertEqual(curriculum.classify(item), 'back_rank')

    def test_pin_only_when_newly_created(self):
        fen = 'r6k/8/8/8/8/8/P3B3/4K3 w - - 0 1'
        item = self.item(fen, reply_line=['a2a3', 'a8e8'])
        self.assertEqual(curriculum.classify(item), 'pin')

        already = self.item(
            '4r2k/8/8/8/8/8/P3B3/4K3 w - - 0 1',
            reply_line=['a2a3', 'e8e7'],
        )
        self.assertNotEqual(curriculum.classify(already), 'pin')

    def test_missed_capture(self):
        fen = '4k3/8/8/3q4/8/4P3/8/3RK3 w - - 0 1'
        item = self.item(fen, best_line=['d1d5'], best_san='Rxd5')
        self.assertEqual(curriculum.classify(item), 'missed_capture')

    def test_endgame_fallback(self):
        self.assertEqual(
            curriculum.classify(self.item('8/8/8/4k3/8/4K3/8/8 w - - 0 1')),
            'endgame',
        )

    def test_lost_position_detection(self):
        self.assertTrue(curriculum.is_lost_position(self.item(chess.STARTING_FEN, eval_before=-8)))
        self.assertFalse(curriculum.is_lost_position(self.item(chess.STARTING_FEN, eval_before=2)))

    def test_explanation_mentions_best_move(self):
        text = curriculum.explain(self.item(chess.STARTING_FEN, best_san='Nf3'), 'tactic')
        self.assertIn('Nf3', text)

    def test_backfill_tags_existing_mistakes(self):
        mid = db.add_mistake(
            fen=chess.STARTING_FEN, context_sans='', my_san='a3', best_san='e4',
            eval_before=1, eval_after=-1, loss=2, source_game_id='g',
            source='human', ply=1, best_line=['e2e4'], reply_line=['a2a3', 'e7e5'],
        )
        row = db.get_mistake(mid)
        self.assertTrue(row['theme'])
        self.assertTrue(row['explanation'])
        self.assertTrue(row['created_at'] > 0)
        stats = curriculum.theme_stats()
        self.assertEqual(sum(s['total'] for s in stats), 1)

    def test_lost_position_is_excluded_from_curriculum_but_kept_in_db(self):
        mid = db.add_mistake(
            fen=chess.STARTING_FEN, context_sans='', my_san='a3', best_san='e4',
            eval_before=-9, eval_after=-11, loss=2, source_game_id='g',
            source='human', ply=1,
        )
        self.assertEqual(db.get_mistake(mid)['excluded'], 1)
        self.assertEqual(curriculum.theme_stats(), [])

    def test_recurring_theme_flag(self):
        for i in range(3):
            db.add_mistake(
                fen=f'4r2k/8/8/8/8/8/{i+1}P6/4K3 w - - 0 1',
                context_sans='', my_san='a3', best_san='e4',
                eval_before=1, eval_after=-1, loss=2, source_game_id=f'g{i}',
                source='human', ply=1, theme='pin',
            )
        pin = next(s for s in curriculum.theme_stats() if s['theme'] == 'pin')
        self.assertEqual(pin['recent'], 3)
        self.assertTrue(pin['recurring'])

    def test_recommend_picks_from_weakest_theme(self):
        for i in range(4):
            db.add_mistake(
                fen=f'8/8/8/8/8/8/{i}P6/4K2k w - - 0 1',
                context_sans='', my_san='a3', best_san='e4',
                eval_before=1, eval_after=-1, loss=2, source_game_id=f'g{i}',
                source='human', ply=1, theme='back_rank',
            )
        picks = curriculum.recommend(limit=3, source='human')
        self.assertTrue(picks)
        self.assertTrue(all(p['theme'] == 'back_rank' for p in picks))

    def test_excluded_mistakes_hidden_from_user_facing_queries(self):
        mid_ok = db.add_mistake(
            fen=chess.STARTING_FEN,
            context_sans='',
            my_san='a3',
            best_san='e4',
            eval_before=1,
            eval_after=-1,
            loss=2,
            source_game_id='ok',
            source='human',
            ply=1,
        )
        mid_ex = db.add_mistake(
            fen='8/8/8/8/8/8/7P/4K2k w - - 0 1',
            context_sans='',
            my_san='h4',
            best_san='Ke2',
            eval_before=-10,
            eval_after=-12,
            loss=2,
            source_game_id='ex',
            source='human',
            ply=2,
        )
        self.assertEqual(db.get_mistake(mid_ex)['excluded'], 1)
        self.assertIn(mid_ok, [r['id'] for r in db.mistakes_due()])
        self.assertNotIn(mid_ex, [r['id'] for r in db.mistakes_due()])
        self.assertIn(mid_ok, [r['id'] for r in db.list_mistakes()])
        self.assertNotIn(mid_ex, [r['id'] for r in db.list_mistakes()])
        counts = db.mistake_counts()
        self.assertEqual(counts['total'], 1)
        hardest = db.hardest_mistakes(limit=10)
        self.assertNotIn(mid_ex, [r['id'] for r in hardest])
        acc = db.source_accuracy('human')
        self.assertEqual(acc['correct'], 0)
        self.assertEqual(acc['wrong'], 0)

    def test_game_analysis_status_transitions(self):
        db.upsert_game('g1', 'human', file_id='local:/tmp/a.pgn')
        st = db.get_game_analysis_status('g1')
        self.assertEqual(st.get('analysis_status'), 'none')
        db.set_game_analysis_status('g1', 'running', started_at=1)
        st = db.get_game_analysis_status('g1')
        self.assertEqual(st['analysis_status'], 'running')
        db.set_game_analysis_status('g1', 'done', finished_at=2)
        st = db.get_game_analysis_status('g1')
        self.assertEqual(st['analysis_status'], 'done')
        db.set_game_analysis_status('g1', 'failed', error='boom')
        st = db.get_game_analysis_status('g1')
        self.assertEqual(st['analysis_status'], 'failed')
        self.assertEqual(st['analysis_error'], 'boom')

    def test_multiple_labels_per_decision_and_duplicates_blocked(self):
        db.replace_decisions('g1', [{
            'ply': 1, 'side': 'w', 'move_san': 'e4',
            'fen_before': chess.STARTING_FEN, 'source': 'human',
        }])
        conn = db.connect()
        try:
            did = conn.execute('SELECT id FROM decisions WHERE game_id=?', ('g1',)).fetchone()['id']
        finally:
            conn.close()

        self.assertTrue(db.add_decision_label(did, 'motif', 'fork', 0.9, 'engine'))
        self.assertTrue(db.add_decision_label(did, 'context', 'opening', 0.8, 'engine'))
        self.assertFalse(db.add_decision_label(did, 'motif', 'fork', 0.9, 'engine'))
        labels = db.list_decision_labels(did)
        self.assertEqual(len(labels), 2)
        self.assertEqual({l['label_type'] for l in labels}, {'motif', 'context'})

        db.replace_decision_labels(did, [
            {'label_type': 'motif', 'label_key': 'pin', 'confidence': 0.7, 'source': 'engine'},
            {'label_type': 'motif', 'label_key': 'pin', 'confidence': 0.7, 'source': 'engine'},
        ])
        self.assertEqual([l['label_key'] for l in db.list_decision_labels(did)], ['pin'])

    def test_sample_bands(self):
        self.assertEqual(curriculum.sample_band(9), '관찰 중')
        self.assertEqual(curriculum.sample_band(10), '패턴 후보')
        self.assertEqual(curriculum.sample_band(29), '패턴 후보')
        self.assertEqual(curriculum.sample_band(30), '안정')

    def test_weakness_error_rate_from_40_opportunities(self):
        now = 2_000_000_000
        records = [
            {
                'pattern': 'fork',
                'loss': 3.0 if i < 12 else 0.5,
                'created_at': now - i * 100,
            }
            for i in range(40)
        ]
        result = curriculum.weakness_vs_opportunity(records, now=now)
        fork = result['patterns'][0]
        self.assertEqual(fork['pattern'], 'fork')
        self.assertEqual(fork['opportunities'], 40)
        self.assertEqual(fork['big_losses'], 12)
        self.assertEqual(fork['error_rate'], 0.3)
        self.assertEqual(fork['sample'], '안정')
        self.assertEqual(fork['recent'], 40)
        self.assertEqual(fork['prior'], 0)

    def test_weakness_returns_strong_patterns_too(self):
        now = 2_000_000_000
        records = ([
            {'pattern': 'fork', 'loss': 3.0, 'created_at': now - i * 100}
            for i in range(30)
        ] + [
            {'pattern': 'capture', 'loss': 0.0, 'created_at': now - i * 100}
            for i in range(30)
        ])
        result = curriculum.weakness_vs_opportunity(records, now=now)
        self.assertEqual(result['weak'][0]['pattern'], 'fork')
        self.assertEqual(result['strong'][0]['pattern'], 'capture')
        self.assertEqual(result['strong'][0]['error_rate'], 0.0)

    def test_opportunity_weakness_stats_joins_decisions_and_losses(self):
        decisions = [{
            'ply': i, 'side': 'w', 'move_san': 'e4',
            'fen_before': chess.STARTING_FEN, 'source': 'human',
        } for i in range(40)]
        db.replace_decisions('g1', decisions)
        for i in range(40):
            did = db.get_decision('g1', i)['id']
            db.add_decision_label(did, 'opportunity', 'fork', 1.0, 'board')
            db.add_mistake(
                fen=chess.STARTING_FEN, context_sans='', my_san='e4', best_san='e5',
                eval_before=1.0, eval_after=-1.0,
                loss=3.0 if i < 12 else 0.5,
                source_game_id='g1', source='human', ply=i,
            )

        result = curriculum.opportunity_weakness_stats()
        fork = result['patterns'][0]
        self.assertEqual(fork['opportunities'], 40)
        self.assertEqual(fork['big_losses'], 12)
        self.assertEqual(fork['error_rate'], 0.3)
        self.assertEqual(fork['sample'], '안정')

    def test_opportunity_ui_wording_uses_opportunity_basis(self):
        now = 2_000_000_000
        records = [
            {'pattern': 'fork', 'loss': 3.0 if i < 12 else 0.5, 'created_at': now - i * 100}
            for i in range(40)
        ]
        result = curriculum.weakness_vs_opportunity(records, now=now)
        caption = curriculum.opportunity_summary_line(result)
        self.assertIn('기회 40회 중 큰 손실 12회(30%)', caption)
        self.assertIn('평균 손실', caption)
        row = curriculum.opportunity_rows(result)[0]
        self.assertEqual(row, ['포크 기회', '40', '30%', '1.2', '안정'])

    def test_opportunity_ui_wording_withholds_verdict_on_small_sample(self):
        records = [
            {'pattern': 'fork', 'loss': 3.0, 'created_at': 2_000_000_000}
            for _ in range(5)
        ]
        result = curriculum.weakness_vs_opportunity(records, now=2_000_000_000)
        caption = curriculum.opportunity_summary_line(result)
        self.assertIn('아직 판단하기 이릅니다', caption)
        self.assertNotIn('가장 취약', caption)
        self.assertEqual(curriculum.opportunity_rows(result)[0][2], '판단 보류')


if __name__ == '__main__':
    unittest.main()
