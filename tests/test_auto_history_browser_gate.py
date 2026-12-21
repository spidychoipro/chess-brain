"""자동 동기화가 브라우저를 반복해서 열지 않는지 검증한다.

자동 동기화는 10분마다 돌고, 전체 확인이 미완료로 남으면
should_full_fetch가 계속 True라 full 모드로 들어온다. full 모드가
완료/로그인 대기/실패 쿨다운을 우회하면 앱을 오래 열어둘 때
브라우저가 계속 다시 열린다.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from core import chesscom, db, history_download, pipeline

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True,
                    'history_download_fallback': True},
       'local': {'pgn_folder': ''}}


def fake_reconcile(cfg, known, ingest, **kwargs):
    return {'ok': True, 'missing': 0, 'months_done': 1,
            'months_total': 1, 'months_all': 1, 'new_games': 0,
            'problems': 0, 'error': '', 'games_listed': 373,
            'games_known': 373, 'games_missing': 0, 'failed': 0}


class AutoHistoryBrowserGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)
        self.calls = []

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def fake_history(self, cfg, **kwargs):
        self.calls.append(kwargs)
        return {'complete': True, 'new_games': 0, 'bot_games': 0,
                'bot_tab_new_games': 0, 'bot_tab_status': 'complete',
                'bot_tab_games': 77,
                'tab_counts': {'live': 372, 'daily': 1, 'bot': 77,
                               'coach': 0},
                'problems': 0, 'errors': 0, 'expected_total': 450}

    def run_auto(self, fetch_all=True):
        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
                patch.object(history_download, 'download_all_history',
                             self.fake_history):
            return pipeline.auto_catch_up(CFG, fetch_all=fetch_all)

    def save_state(self, **overrides):
        state = {
            'username': 'Me', 'status': 'complete', 'next_page': 1,
            'pages_done': 9, 'file_hashes': [],
            'cumulative_downloaded_games': 450, 'expected_total': 450,
            'bot_tab_status': 'complete', 'bot_tab_games': 77,
            'tab_counts': {'live': 372, 'daily': 1, 'bot': 77, 'coach': 0},
            'tab_statuses': {k: {'status': 'complete'}
                             for k in ('live', 'daily', 'bot', 'coach')},
            'updated_at': datetime.now().isoformat(timespec='seconds'),
        }
        state.update(overrides)
        history_download.save_state(state)
        return state

    def test_full_mode_recent_complete_does_not_open_browser(self):
        self.save_state()
        counts = {'total': 457, 'human': 379, 'bot': 78, 'coach': 0,
                  'unknown': 0}
        with patch.object(db, 'game_classification_counts',
                          return_value=counts):
            result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertTrue(result['full_complete'], result)

    def test_full_mode_needs_login_cooldown_does_not_reopen(self):
        self.save_state(status='needs_login', error='로그인 필요')
        result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertFalse(result['full_complete'], result)

    def test_full_mode_partial_cooldown_does_not_reopen(self):
        self.save_state(status='partial', error='탭 합계 불일치')
        result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertFalse(result['full_complete'], result)

    def test_partial_after_cooldown_retries(self):
        old = datetime.now() - timedelta(hours=2)
        self.save_state(status='partial', error='탭 합계 불일치',
                        updated_at=old.isoformat(timespec='seconds'))
        self.run_auto(fetch_all=True)
        self.assertEqual(len(self.calls), 1)

    def test_old_exact_complete_never_reopens_browser(self):
        # 전부 가져온 뒤에는 완료 기록이 오래돼도 브라우저를 띄우지 않는다.
        old = datetime.now() - timedelta(days=3)
        self.save_state(updated_at=old.isoformat(timespec='seconds'))
        counts = {'total': 450, 'human': 373, 'bot': 77, 'coach': 0,
                  'unknown': 0}
        with patch.object(db, 'game_classification_counts',
                          return_value=counts):
            result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertTrue(result['full_complete'], result)
        self.assertTrue(result['completeness']['complete'], result)

    def test_old_complete_new_human_game_reopens_for_incremental(self):
        # 새 사람 대국이 아카이브로 먼저 들어오면 개수가 어긋나
        # 봇/코치까지 브라우저로 확인한다.
        old = datetime.now() - timedelta(days=3)
        self.save_state(updated_at=old.isoformat(timespec='seconds'))
        counts = {'total': 451, 'human': 374, 'bot': 77, 'coach': 0,
                  'unknown': 0}
        with patch.object(db, 'game_classification_counts',
                          return_value=counts):
            self.run_auto(fetch_all=True)
        self.assertEqual(len(self.calls), 1)

    def test_recent_running_state_does_not_reopen(self):
        self.save_state(status='running', error='')
        result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertFalse(result['full_complete'], result)

    def test_tabbed_complete_count_mismatch_waits_an_hour(self):
        self.save_state()
        counts = {'total': 377, 'human': 285, 'bot': 77, 'coach': 0,
                  'unknown': 15}
        with patch.object(db, 'game_classification_counts',
                          return_value=counts):
            result = self.run_auto(fetch_all=True)
        self.assertEqual(self.calls, [])
        self.assertFalse(result['full_complete'], result)


if __name__ == '__main__':
    unittest.main()
