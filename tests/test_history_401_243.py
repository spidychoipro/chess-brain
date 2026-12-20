"""#243: 공식 다운로드 주 경로와 거짓 완료 방지 테스트."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from core import bot_sync, chesscom, config, db, history_download, pipeline, sync_status

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True,
                    'history_download_fallback': True},
       'local': {'pgn_folder': ''}}


def pgn(link, black='Other'):
    return (f'[White "Me"]\n[Black "{black}"]\n[Date "2026.12.19"]\n'
            f'[Result "*"]\n[Link "{link}"]\n\n1. e4 e5 *\n')


BOT = pgn('https://www.chess.com/game/computer/111', 'Bot')
HUMAN = pgn('https://www.chess.com/game/live/222')


class Driver:
    def __init__(self, root, pages, **overrides):
        self.root = Path(root)
        self.pages = pages
        self.page = 1
        self.selected = False
        self.overrides = overrides
        self.ensure_calls = 0
        self.bot_mode = False

    def open(self, url):
        self.opened = url

    def snapshot(self):
        if self.bot_mode:
            return {'url': getattr(self, 'opened', ''),
                    'login_required': False, 'checkbox_count': 0,
                    'checked_count': 0, 'row_checkbox_count': 0,
                    'row_checked_count': 0, 'download_available': False,
                    'select_all_available': False, 'next_available': False,
                    'all_tab_selected': False, 'bot_tab_selected': True,
                    'filter_active': False,
                    'total_count': len(self.pages), 'total_pages': None,
                    'signature': 'bot-empty'}
        snap = {
            'url': getattr(self, 'opened', ''),
            'login_required': False,
            'checkbox_count': 1 if self.page <= len(self.pages) else 0,
            'checked_count': 1 if self.selected else 0,
            'row_checkbox_count': 1 if self.page <= len(self.pages) else 0,
            'row_checked_count': 1 if self.selected else 0,
            'download_available': True,
            'next_available': self.page < len(self.pages),
            'all_tab_selected': True,
            'filter_active': False,
            'total_count': len(self.pages),
            'total_pages': len(self.pages),
            'signature': f'page-{self.page}',
        }
        snap.update(self.overrides)
        if callable(snap.get('total_count')):
            snap['total_count'] = snap['total_count'](self)
        if callable(snap.get('total_pages')):
            snap['total_pages'] = snap['total_pages'](self)
        if callable(snap.get('next_available')):
            snap['next_available'] = snap['next_available'](self)
        return snap

    def wait_ready(self, previous_signature=None):
        return self.snapshot()

    def ensure_all_games_view(self):
        self.ensure_calls += 1
        if self.overrides.get('ensure_fixes_view'):
            self.overrides['all_tab_selected'] = True
            self.overrides['filter_active'] = False
        return self.snapshot()

    def ensure_bot_view(self):
        self.bot_mode = True
        return self.snapshot()

    def select_all(self):
        self.selected = not self.overrides.get('partial_select')
        return True

    def click_download(self):
        return True

    def download_snapshot(self):
        return {}

    def wait_download(self, before):
        path = self.root / f'download-{self.page}.pgn'
        path.write_text(self.pages[self.page - 1], encoding='utf-8')
        return path

    def click_next(self):
        if self.page >= len(self.pages):
            return False
        self.page += 1
        self.selected = False
        return True

    def screenshot(self, path):
        Path(path).write_bytes(b'png')

    def close(self, keep_open=False):
        self.closed_keep_open = keep_open


class History243Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def run_driver(self, driver):
        return history_download.download_all_history(CFG, driver=driver)

    def test_default_is_official_main_path(self):
        self.assertTrue(
            config.DEFAULTS['chesscom']['history_download_fallback'])

    def test_old_false_default_migrates_to_official_main(self):
        path = config.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'chesscom': {
            'username': 'Me', 'history_download_fallback': False}}),
            encoding='utf-8')
        loaded = config.load_config()
        self.assertTrue(loaded['chesscom']['history_download_fallback'])
        loaded['chesscom']['history_download_fallback'] = False
        config.save_config(loaded)
        self.assertFalse(
            config.load_config()['chesscom']['history_download_fallback'])

    def test_all_tab_and_filter_are_forced(self):
        driver = Driver(self.root, [BOT], all_tab_selected=False,
                        filter_active=True, ensure_fixes_view=True)
        result = self.run_driver(driver)
        self.assertTrue(result['complete'], result)
        self.assertGreaterEqual(driver.ensure_calls, 1)
        self.assertTrue(result['all_tab_verified'])
        self.assertTrue(result['filter_verified'])
        self.assertTrue(result['reconciled'])

    def test_unverified_all_tab_is_not_complete(self):
        driver = Driver(self.root, [BOT], all_tab_selected=False)
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertIn('All 탭', result['error'])

    def test_partial_select_all_is_not_complete(self):
        driver = Driver(self.root, [BOT], partial_select=True)
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertIn('전체 선택이 완전하지 않습니다', result['error'])

    def test_empty_page_is_not_complete(self):
        driver = Driver(self.root, [BOT, HUMAN], total_count=2,
                        total_pages=2)
        original_snapshot = driver.snapshot

        def snapshot():
            snap = original_snapshot()
            if driver.page == 2:
                snap.update(checkbox_count=0, row_checkbox_count=0,
                            row_checked_count=0, next_available=False)
            return snap

        driver.snapshot = snapshot
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertIn('빈 페이지를 마지막 페이지로 단정하지 않습니다',
                      result['error'])

    def test_total_count_mismatch_is_not_complete(self):
        driver = Driver(self.root, [BOT], total_count=450, total_pages=1)
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertIn('총 450판', result['error'])
        self.assertEqual(result['expected_total'], 450)

    def test_100_page_cap_without_reconciliation_is_incomplete(self):
        pages = [pgn(f'https://www.chess.com/game/computer/{1000 + i}')
                 for i in range(100)]
        driver = Driver(self.root, pages, total_count=None, total_pages=100)
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertTrue(result['page_cap_reached'])
        self.assertIn('100페이지 표시 상한', result['error'])

    def test_ingest_error_is_not_complete(self):
        driver = Driver(self.root, [BOT])

        def bad_ingest(path):
            return {'games': 0, 'new_games': 0, 'problems': 0,
                    'bot_games': 0, 'human_games': 0, 'unknown_games': 0,
                    'skipped_variant': 0, 'errors': 1}

        result = history_download.run_download_loop(
            driver, CFG, ingest_file=bad_ingest)
        self.assertFalse(result['complete'])
        self.assertIn('읽지 못했습니다', result['error'])

    def test_duplicate_page_file_is_not_complete(self):
        driver = Driver(self.root, [BOT, BOT], total_count=2, total_pages=2)
        result = self.run_driver(driver)
        self.assertFalse(result['complete'])
        self.assertIn('이전 페이지와 같습니다', result['error'])

    def test_official_path_runs_before_bot_rpc(self):
        calls = []

        def fake_reconcile(cfg, known, ingest, **kwargs):
            calls.append('human')
            return {'ok': True, 'missing': 0, 'months_done': 1,
                    'months_total': 1, 'months_all': 1, 'new_games': 0,
                    'problems': 0, 'error': '', 'games_listed': 1,
                    'games_known': 1, 'games_missing': 0, 'failed': 0}

        def fake_history(cfg, **kwargs):
            calls.append('official')
            return {'complete': True, 'new_games': 1, 'bot_games': 1,
                    'problems': 0, 'errors': 0, 'expected_total': 2}

        def forbidden_rpc(*args, **kwargs):
            calls.append('rpc')
            raise AssertionError('official main path must run before RPC')

        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
             patch.object(history_download, 'download_all_history',
                          fake_history), \
             patch.object(bot_sync, 'sync_bot_games', forbidden_rpc):
            result = pipeline.auto_catch_up(CFG, fetch_all=True)
        self.assertEqual(calls, ['human', 'official'])
        self.assertTrue(result['full_complete'])
        self.assertEqual(result['expected_total'], 2)
        # DB 확보 건수를 예상 사람/봇 수로 복사하지 않는다.
        self.assertEqual(result['expected_human'], 1)  # 공개 아카이브 목록값
        self.assertNotIn('expected_bot', result)

    def test_expected_total_is_independent_not_masked(self):
        snap = sync_status.build_snapshot(
            {'total': 10, 'human': 8, 'bot': 2, 'unknown': 0}, {},
            {'expected_total': 450, 'expected_human': 373,
             'expected_bot': 77, 'full_complete': False,
             'history_download': True, 'complete': False,
             'error': '총판수 대조 실패'})
        self.assertEqual(snap['expected_total'], 450)
        self.assertFalse(snap['complete'])
        self.assertEqual(snap['incomplete_reason'], '총판수 대조 실패')


if __name__ == '__main__':
    unittest.main()
