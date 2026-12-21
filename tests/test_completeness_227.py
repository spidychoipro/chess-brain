"""#227 completeness visibility: 401이어도 확보 현황과 다음 행동이 보여야 한다."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from core import bot_sync, chesscom, db, pipeline, sync_status


def pgn(link):
    return (f'[White "Me"]\n[Black "Other"]\n[Date "2024.01.01"]\n'
            f'[Result "*"]\n[Link "{link}"]\n\n1. e4 e5 *\n\n')


class CompletenessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)
        self.cfg = {
            'chesscom': {'username': 'Me', 'fallback_color': 'white',
                         'auto_fetch': True,
                         'history_download_fallback': False},
            'local': {'pgn_folder': ''},
            'stockfish': {'path': '', 'depth': 12},
        }

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_counts_use_link_classification_and_unknown_stays_unknown(self):
        pipeline.ingest_pgn_text(
            pgn('https://www.chess.com/game/computer/101'), 'unknown',
            self.cfg, opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link')
        pipeline.ingest_pgn_text(
            pgn('https://www.chess.com/game/live/102'), 'unknown',
            self.cfg, opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link')
        pipeline.ingest_pgn_text(
            pgn('https://www.chess.com/game/daily/103'), 'unknown',
            self.cfg, opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link')
        pipeline.ingest_pgn_text(
            '[White "Me"]\n[Black "Other"]\n[Date "2024.01.02"]\n[Result "*"]\n\n1. e4 c5 2. Nf3 d6 *\n',
            'human', self.cfg, opponent_type='unknown')
        self.assertEqual(
            db.game_classification_counts(),
            {'total': 4, 'human': 2, 'bot': 1, 'coach': 0, 'unknown': 1})

    def test_401_snapshot_does_not_invent_expected_bot_count(self):
        snap = sync_status.build_snapshot(
            {'total': 375, 'human': 373, 'bot': 2, 'unknown': 0},
            {'bot': {'status': 'cooldown',
                     'error': '봇 목록 조회 HTTP 401'}},
            {'bot_cooldown': True, 'bot_listed': 0,
             'warnings': ['봇 목록 조회 HTTP 401']})
        self.assertFalse(snap['complete'])
        self.assertIsNone(snap['expected_bot'])
        self.assertTrue(snap['history_download_recommended'])
        text = sync_status.format_snapshot(snap)
        self.assertIn('봇 2판 확보 · 예상 확인 못 함', text)
        self.assertIn('공식 다운로드', text)
        self.assertIn('전체 확보 미완료', sync_status.format_snapshot(snap, compact=True))

    def test_expected_only_from_explicit_full_check(self):
        snap = sync_status.build_snapshot(
            {'total': 450, 'human': 373, 'bot': 77, 'unknown': 0},
            {'full': {'status': 'complete',
                      'completed_at': '2026-12-19T16:00:00'}},
            {'full_complete': True, 'expected_human': 373,
             'expected_bot': 77, 'human_listed': 373, 'bot_listed': 77})
        self.assertTrue(snap['complete'])
        self.assertEqual(snap['expected_total'], 450)
        self.assertIn('확보 450/450판', sync_status.format_snapshot(snap, compact=True))

    def test_auto_catch_up_401_recommends_official_download(self):
        def fake_reconcile(cfg, known, ingest, **kwargs):
            return {'ok': True, 'missing': 0, 'months_done': 1,
                    'months_total': 1, 'months_all': 12, 'new_games': 2,
                    'problems': 0, 'error': '', 'games_listed': 373,
                    'games_known': 371, 'games_missing': 2, 'failed': 0}

        def fake_bot(cfg, known, ingest, full=False, **kwargs):
            return {'ran': True, 'ok': False, 'complete': False,
                    'new_games': 0, 'errors': 0,
                    'error': '봇 목록 조회 HTTP 401. 봇 대국은 나중에 다시 시도합니다.',
                    'bot_cooldown': True, 'listed': 0,
                    'known_games': 0, 'failed': 0}

        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
             patch.object(bot_sync, 'sync_bot_games', fake_bot):
            result = pipeline.auto_catch_up(self.cfg, fetch_all=False)
        self.assertTrue(result['history_download_recommended'])
        self.assertFalse(result['completeness']['complete'])
        self.assertIsNone(result['completeness']['expected_bot'])
        self.assertIn('공식 전체 다운로드', ' '.join(result['warnings']))
        self.assertIn('전체 확보 미완료', result['sync_status_text'])
        saved = chesscom.load_sync_state()['completeness']
        self.assertTrue(saved['history_download_recommended'])


if __name__ == '__main__':
    unittest.main()
