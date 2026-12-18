"""대규모 대국 수 확장성 회귀 테스트 (#213)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import chesscom, coach, curriculum, db, pipeline


def pgn(link_id, date="2024.01.01"):
    return (f'[White "Me"]\n[Black "Other"]\n[Date "{date}"]\n[Result "*"]\n'
            f'[Link "https://www.chess.com/game/live/{link_id}"]\n\n'
            '1. e4 e5 2. Nf3 Nc6 *\n\n')


class ScaleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)
        self.cfg = {'chesscom': {'username': 'Me', 'fallback_color': 'white',
                                 'auto_fetch': True},
                    'local': {'pgn_folder': str(self.root)}}

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_queue_recent_first_without_pgn(self):
        pipeline.ingest_pgn_text(pgn(1, "2020.01.01"), 'human', self.cfg)
        pipeline.ingest_pgn_text(pgn(2, "2025.01.01"), 'human', self.cfg)
        pending = db.games_needing_analysis('human')
        self.assertEqual(len(pending), 2)
        self.assertEqual(pending[0]['played_at'], '2025.01.01')
        self.assertEqual(pending[0]['pgn_text'], '')
        self.assertTrue(pending[0]['has_pgn'])
        self.assertIn('e4', db.get_game_pgn(pending[0]['game_id']))
        self.assertEqual(len(db.games_needing_analysis('human', limit=1)), 1)

    def test_chesscom_id_column(self):
        pipeline.ingest_pgn_text(pgn(42), 'human', self.cfg)
        self.assertEqual(db.chesscom_link_ids(), {'42'})
        conn = db.connect()
        try:
            row = conn.execute("SELECT chesscom_id FROM games").fetchone()
        finally:
            conn.close()
        self.assertEqual(row['chesscom_id'], '42')

    def test_init_does_not_rescan_after_migration(self):
        pipeline.ingest_pgn_text(pgn(7), 'human', self.cfg)
        conn = db.connect()
        try:
            ver = conn.execute("SELECT MAX(version) v FROM schema_version").fetchone()['v']
            # 마이그레이션 후에는 헤더가 바뀌어도 시작 시 다시 쓰지 않는다.
            conn.execute("UPDATE games SET opening='KEEP'")
            conn.commit()
        finally:
            conn.close()
        self.assertGreaterEqual(ver, 3)
        db.init_db(force=True)
        conn = db.connect()
        try:
            opening = conn.execute("SELECT opening FROM games").fetchone()['opening']
        finally:
            conn.close()
        self.assertEqual(opening, 'KEEP')

    def test_sql_aggregation_matches_records(self):
        pipeline.ingest_pgn_text(pgn(9), 'human', self.cfg)
        conn = db.connect()
        try:
            did = conn.execute("SELECT id FROM decisions LIMIT 1").fetchone()['id']
            conn.execute("UPDATE decisions SET engine_loss=3.0 WHERE id=?", (did,))
            conn.commit()
        finally:
            conn.close()
        db.add_decision_label(did, 'opportunity', 'fork', 1.0, 'board')
        stats = curriculum.opportunity_weakness_stats()
        fork = [p for p in stats['patterns'] if p['pattern'] == 'fork'][0]
        self.assertEqual(fork['opportunities'], 1)
        self.assertEqual(fork['big_losses'], 1)
        metrics = coach.pattern_period_metrics()
        self.assertEqual(metrics['patterns'][0]['all']['opportunities'], 1)
        self.assertEqual(coach.time_pressure_metrics()['buckets']['unknown']['opportunities'], 1)
        self.assertTrue(coach.opening_personalization())

    def test_reconcile_recent_months_after_full(self):
        months = [f'https://api.chess.com/pub/player/me/games/202{i}/01'
                  for i in range(5)]
        chesscom.update_sync_state(
            'reconcile', status='complete', username='Me', months=months,
            done_months=months,
            full_completed_at=__import__('datetime').datetime.now().isoformat())
        calls = []

        def opener(url):
            calls.append(url)
            if url.endswith('/archives'):
                return json.dumps({'archives': months}).encode()
            return json.dumps({'games': []}).encode()

        result = chesscom.reconcile_archives(
            self.cfg, set(), lambda text, url: {}, opener=opener)
        self.assertTrue(result['ok'])
        self.assertEqual(result['months_total'], 2)
        self.assertEqual(result['months_all'], 5)
        # 아카이브 목록 1 + 최근 2개월만 받는다.
        self.assertEqual(len(calls), 3)

    def test_mark_analysis_cancelled_bulk(self):
        pipeline.ingest_pgn_text(pgn(11), 'human', self.cfg)
        ids = [g['game_id'] for g in db.games_needing_analysis('human')]
        self.assertEqual(db.mark_analysis_cancelled(ids), 1)
        self.assertEqual(db.get_game_analysis_status(ids[0])['analysis_status'],
                         'cancelled')


if __name__ == '__main__':
    unittest.main()
