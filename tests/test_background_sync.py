"""백그라운드 동기화/아카이브 대조 회귀 테스트 (#211)."""
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import chess.pgn
from core import bot_sync, chesscom, config as cfg_mod, db, jobs, parser, pipeline, utils


def pgn(link_id, moves='1. e4 e5 2. Nf3 Nc6'):
    return (f'[White "Me"]\n[Black "Other"]\n[Date "2024.01.01"]\n'
            f'[Result "*"]\n[Link "https://www.chess.com/game/live/{link_id}"]\n\n'
            f'{moves} *\n\n')


class BackgroundSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)
        self.cfg = {
            'chesscom': {'username': 'Me', 'fallback_color': 'white',
                         'auto_fetch': True},
            'local': {'pgn_folder': str(self.root / 'pgn')},
            'rclone': {'binary': '', 'config': '', 'remote': '', 'mount_point': ''},
            'stockfish': {'path': '', 'depth': 12},
        }
        (self.root / 'pgn').mkdir()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_sync_lock_does_not_block_analysis(self):
        with jobs.named_job('sync', '가져오기'):
            with jobs.named_job('analysis', '분석'):
                pass
            with self.assertRaises(RuntimeError):
                # 다른 스레드의 같은 카테고리는 막힌다.
                def other():
                    try:
                        with jobs.named_job('sync', '또 가져오기'):
                            pass
                    except RuntimeError as exc:
                        errors.append(exc)
                errors = []
                t = threading.Thread(target=other)
                t.start(); t.join()
                if errors:
                    raise errors[0]

    def test_reconcile_backfills_early_missing_and_resumes(self):
        # 첫 달 10판 중 #5, #8만 빠져 있는 상황.
        for i in range(1, 11):
            if i in (5, 8):
                continue
            pipeline.ingest_pgn_text(pgn(i), 'human', self.cfg)
        self.assertEqual(db.chesscom_link_ids(),
                         {str(i) for i in range(1, 11)} - {'5', '8'})

        months = ['https://api.chess.com/pub/player/me/games/2024/01',
                  'https://api.chess.com/pub/player/me/games/2024/02']
        calls = []

        def opener(url):
            calls.append(url)
            if url.endswith('/archives'):
                return json.dumps({'archives': months}).encode()
            if url.endswith('/2024/02'):
                return json.dumps({'games': [
                    {'url': 'https://www.chess.com/game/live/11', 'rules': 'chess'},
                    {'url': 'https://www.chess.com/game/live/99', 'rules': 'chess960'},
                ]}).encode()
            if url.endswith('/2024/01'):
                return json.dumps({'games': [
                    {'url': f'https://www.chess.com/game/live/{i}', 'rules': 'chess'}
                    for i in range(1, 11)]}).encode()
            if url.endswith('/2024/02/pgn'):
                return pgn(11).encode()
            if url.endswith('/2024/01/pgn'):
                return ''.join(pgn(i) for i in range(1, 11)).encode()
            raise AssertionError(url)

        def ingest(text, month):
            return pipeline.ingest_pgn_text(text, 'human', self.cfg,
                                            purge_variants=False)

        # 2024/02(최근)까지만 하고 취소 -> 체크포인트가 남아야 한다.
        state = {'cancel': False}
        orig_update = chesscom.update_sync_state

        def cancelling_update(section, **fields):
            out = orig_update(section, **fields)
            if fields.get('done_months'):
                state['cancel'] = True
            return out

        with patch.object(chesscom, 'update_sync_state', cancelling_update):
            with self.assertRaises(InterruptedError):
                chesscom.reconcile_archives(
                    self.cfg, db.chesscom_link_ids(), ingest,
                    is_cancelled=lambda: state['cancel'], opener=opener)
        saved = chesscom.load_sync_state()['reconcile']
        self.assertEqual(saved['status'], 'cancelled')
        self.assertEqual(len(saved['done_months']), 1)
        self.assertTrue(chesscom.should_full_fetch())  # 재개 대상

        # 재개: 끝난 최근 월은 다시 받지 않고 초기 월 누락 #5·#8을 채운다.
        calls.clear()
        result = chesscom.reconcile_archives(
            self.cfg, db.chesscom_link_ids(), ingest, opener=opener)
        self.assertTrue(result['ok'])
        self.assertEqual(result['missing'], 3)  # 최근 월 1판 + 초기 월 #5·#8
        self.assertNotIn(months[1], calls)
        self.assertEqual(db.chesscom_link_ids(),
                         {str(i) for i in range(1, 12)})

    def test_full_catch_up_human_reconcile_then_native_bot(self):
        # #243: 공식 다운로드를 끈 경우에만 RPC 보조 경로를 쓴다.
        self.cfg['chesscom']['history_download_fallback'] = False
        order = []

        def fake_bot(cfg, known, ingest, full=False, **kwargs):
            order.append(('bot', full))
            return {'ran': True, 'ok': True, 'complete': True, 'new_games': 1,
                    'errors': 0, 'error': '', 'bot_cooldown': False,
                    'listed': 5, 'known_games': 4, 'failed': 0}

        def fake_reconcile(cfg, known, ingest, on_progress=None, is_cancelled=None, force_full=False):
            order.append(('reconcile', force_full))
            return {'ok': True, 'missing': 2, 'months_done': 24,
                    'months_total': 24, 'new_games': 2, 'problems': 3,
                    'error': '', 'games_listed': 10, 'games_known': 8,
                    'games_missing': 2, 'failed': 0}

        with patch.object(bot_sync, 'sync_bot_games', fake_bot), \
             patch.object(chesscom, 'reconcile_archives', fake_reconcile):
            result = pipeline.auto_catch_up(self.cfg, fetch_all=True)
        self.assertEqual(order, [('reconcile', True), ('bot', True)])
        self.assertTrue(result['full_complete'])
        self.assertEqual((result['human_listed'], result['human_known'], result['bot_listed']), (10, 8, 5))
        self.assertEqual(result['reconciled_missing'], 2)
        self.assertEqual(result['bot_new_games'], 1)
        self.assertEqual(result['months_total'], 24)

    def test_force_full_rechecks_old_months_despite_recent_full(self):
        # 최근 전체 완료 기록이 있어도 전체 모드는 첫 달까지 다시 대조한다.
        months = ['https://api.chess.com/pub/player/me/games/2024/01',
                  'https://api.chess.com/pub/player/me/games/2024/02',
                  'https://api.chess.com/pub/player/me/games/2024/03']
        from datetime import datetime
        chesscom.update_sync_state(
            'reconcile', status='complete', username='Me', months=months,
            full_completed_at=datetime.now().isoformat(timespec='seconds'))
        calls = []
        def opener(url):
            calls.append(url)
            if url.endswith('/archives'):
                return json.dumps({'archives': months}).encode()
            if url.endswith('/pgn'):
                return pgn(5).encode()
            gid = {'01': '5', '02': '6', '03': '7'}[url[-2:]]
            return json.dumps({'games': [
                {'url': f'https://www.chess.com/game/live/{gid}', 'rules': 'chess'}]}).encode()
        def ingest(text, month):
            return pipeline.ingest_pgn_text(text, 'human', self.cfg, purge_variants=False)
        result = chesscom.reconcile_archives(
            self.cfg, {'6', '7'}, ingest, opener=opener, force_full=True)
        self.assertTrue(result['ok'])
        self.assertIn(months[0], calls)  # 첫 달 누락 #5를 찾았다
        self.assertEqual((result['games_listed'], result['games_known'],
                          result['games_missing']), (3, 2, 1))
        self.assertIn('5', db.chesscom_link_ids())

    def test_partial_state_is_not_complete(self):
        chesscom.update_sync_state('full', status='cancelled', error='취소')
        self.assertTrue(chesscom.should_full_fetch())
        chesscom.mark_full_fetch()
        # reconcile 부분 진행이 남아 있으면 여전히 재개 대상이다.
        chesscom.update_sync_state('reconcile', status='partial', error='x')
        self.assertTrue(chesscom.should_full_fetch())


if __name__ == '__main__':
    unittest.main()
