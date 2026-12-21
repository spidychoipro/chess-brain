"""자동 동기화 개수 먼저 확인(생략/증분)과 수동 강제 재실행 테스트."""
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


def pgn(black, moves='1. e4 e5 2. Nf3 Nc6 *'):
    return (f'[Event "Live Chess"]\n[Site "Chess.com"]\n[White "Me"]\n'
            f'[Black "{black}"]\n[Date "2026.12.19"]\n[Result "*"]\n\n'
            f'{moves}\n')


def base_pages():
    return {
        'live': [pgn('HumanA'), pgn('HumanB', '1. d4 d5 2. c4 e6 *')],
        'daily': [pgn('DailyA', '1. c4 e5 2. Nc3 Nf6 *')],
        'bot': [pgn('BotA', '1. e4 c5 2. Nf3 d6 *'),
                pgn('BotB', '1. d4 Nf6 2. c4 g6 *')],
        'coach': [pgn('CoachA', '1. g3 d5 2. Bg2 e5 *')],
    }


class Driver:
    ACTIVE = {'live': 'live', 'daily': 'daily', 'bot': 'vsbot',
              'coach': 'coach'}

    def __init__(self, root, pages, total):
        self.root = Path(root)
        self.pages = pages
        self.total = total
        self.tab = 'all'
        self.page = 1
        self.selected = False
        self.goto_calls = []

    def open(self, url):
        self.tab = 'all'
        self.page = 1

    def snapshot(self):
        pages = self.pages.get(self.tab, [])
        has = self.page <= len(pages)
        return {
            'url': 'https://www.chess.com/member/Me/games',
            'login_required': False,
            'checkbox_count': 0, 'checked_count': 0,
            'row_checkbox_count': 0, 'row_checked_count': 0,
            'all_tab_selected': self.tab == 'all',
            'live_tab_selected': self.tab == 'live',
            'daily_tab_selected': self.tab == 'daily',
            'bot_tab_selected': self.tab == 'bot',
            'coach_tab_selected': self.tab == 'coach',
            'filter_active': False,
            'total_count': self.total,
            'total_pages': None,
            'select_all_available': has,
            'download_available': self.selected and has,
            'next_available': self.page < len(pages),
            'signature': f'{self.tab}-{self.page}',
        }

    def wait_ready(self, previous_signature=None):
        return self.snapshot()

    def ensure_all_games_view(self):
        self.tab = 'all'
        self.page = 1
        self.selected = False
        return self.snapshot()

    def goto_tab(self, key, page=1):
        self.goto_calls.append((key, page))
        self.tab = key
        self.page = page
        self.selected = False
        return True

    def ensure_tab_view(self, key, page=1):
        self.goto_tab(key, page)
        return self.snapshot()

    def select_all(self):
        self.selected = True
        return True

    def click_download(self):
        return True

    def download_snapshot(self):
        return {}

    def wait_download(self, before):
        path = self.root / f'{self.tab}-{self.page}.pgn'
        path.write_text(self.pages[self.tab][self.page - 1],
                        encoding='utf-8')
        return path

    def click_next(self):
        self.page += 1
        self.selected = False
        return True

    def goto_page(self, page):
        self.page = page
        self.selected = False
        return True

    def screenshot(self, path):
        Path(path).write_bytes(b'png')

    def close(self, keep_open=False):
        pass


class CountFirstTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db(force=True)
        first = history_download.download_all_history(
            CFG, driver=Driver(self.root, base_pages(), 6))
        self.assertTrue(first['complete'], first)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_count_match_skips_tab_pass(self):
        driver = Driver(self.root, base_pages(), 6)
        result = history_download.download_all_history(
            CFG, driver=driver, count_first=True,
            db_counts=db.game_classification_counts())
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['count_first_skipped'])
        self.assertEqual(result['new_games'], 0)
        self.assertEqual(driver.goto_calls, [])
        self.assertEqual(history_download.load_state()['status'], 'complete')

    def test_manual_rerun_still_runs_tab_pass(self):
        driver = Driver(self.root, base_pages(), 6)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertFalse(result['count_first_skipped'])
        self.assertIn(('bot', 1), driver.goto_calls)

    def test_db_mismatch_falls_back_to_tab_pass(self):
        driver = Driver(self.root, base_pages(), 6)
        counts = db.game_classification_counts()
        counts['unknown'] = 1
        counts['total'] += 1
        result = history_download.download_all_history(
            CFG, driver=driver, count_first=True, db_counts=counts)
        self.assertTrue(result['complete'], result)
        self.assertFalse(result['count_first_skipped'])
        self.assertIn(('bot', 1), driver.goto_calls)

    def test_new_games_only_incremental_boundary(self):
        pages = base_pages()
        # 봇 새 대국 1판이 첫 페이지 맨 앞에, 기존 BotA와 같은 페이지다.
        pages['bot'] = [
            pgn('BotNew', '1. e4 e6 2. d4 d5 *') + '\n' + pages['bot'][0],
            pages['bot'][1],
        ]
        driver = Driver(self.root, pages, 7)
        result = history_download.download_all_history(
            CFG, driver=driver, count_first=True,
            db_counts=db.game_classification_counts())
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['incremental'])
        self.assertEqual(result['new_games'], 1)
        self.assertEqual(result['tab_counts'],
                         {'live': 2, 'daily': 1, 'bot': 3, 'coach': 1})
        self.assertEqual(result['cumulative_downloaded_games'], 7)
        # 경계 페이지에서 멈춰 오래된 2페이지는 받지 않는다.
        self.assertNotIn(('bot', 2), driver.goto_calls)
        self.assertNotIn(('live', 2), driver.goto_calls)
        self.assertEqual(db.game_classification_counts(),
                         {'total': 7, 'human': 3, 'bot': 3,
                          'coach': 1, 'unknown': 0})

    def test_incremental_mismatch_is_partial_not_complete(self):
        pages = base_pages()
        # 총수는 1 늘었는데 새 대국이 2판이면 삭제+추가 등 설명 안 되는
        # 변화다. 완료로 만들지 않고 다음 전체 확인으로 넘긴다.
        pages['bot'] = [
            pgn('BotNew1', '1. e4 e6 2. d4 d5 *') + '\n'
            + pgn('BotNew2', '1. d4 e6 2. c4 d5 *'),
            pages['bot'][1],
        ]
        driver = Driver(self.root, pages, 7)
        result = history_download.download_all_history(
            CFG, driver=driver, count_first=True,
            db_counts=db.game_classification_counts())
        self.assertFalse(result['complete'], result)
        state = history_download.load_state()
        self.assertEqual(state['status'], 'partial')
        self.assertEqual(state.get('tab_statuses'), {})

    def test_preimported_human_games_skip_tab_pass(self):
        # 사람 아카이브 대조가 새 대국 1판을 먼저 들인 상태: DB는
        # 이전 완료 기록보다 1 많고 전체 총판수도 1 늘었다.
        driver = Driver(self.root, base_pages(), 7)
        counts = {'total': 7, 'human': 4, 'bot': 2, 'coach': 1,
                  'unknown': 0}
        result = history_download.download_all_history(
            CFG, driver=driver, count_first=True, db_counts=counts,
            preimported_new_games=1)
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['count_first_skipped'])
        self.assertEqual(driver.goto_calls, [])
        self.assertEqual(result['tab_counts']['live'], 3)

    def test_auto_sync_enables_count_first_manual_does_not(self):
        calls = []

        def fake_history(cfg, **kwargs):
            calls.append(kwargs)
            return {'complete': True, 'new_games': 0, 'bot_games': 0,
                    'bot_tab_new_games': 0, 'bot_tab_status': 'complete',
                    'bot_tab_games': 2,
                    'tab_counts': {'live': 2, 'daily': 1, 'bot': 2,
                                   'coach': 1},
                    'problems': 0, 'errors': 0, 'expected_total': 6,
                    'count_first_skipped': True}

        def fake_reconcile(cfg, known, ingest, **kwargs):
            return {'ok': True, 'missing': 0, 'months_done': 1,
                    'months_total': 1, 'months_all': 1, 'new_games': 0,
                    'problems': 0, 'error': '', 'games_listed': 3,
                    'games_known': 3, 'games_missing': 0, 'failed': 0}

        # 완료 기록을 7시간 전으로 돌려도 확보/분류가 정확히 맞으면
        # 자동 동기화는 브라우저를 열지 않는다.
        state = history_download.load_state()
        state['updated_at'] = (
            datetime.now() - timedelta(hours=7)).isoformat(timespec='seconds')
        history_download.save_state(state)
        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
                patch.object(history_download, 'download_all_history',
                             fake_history):
            pipeline.auto_catch_up(CFG, fetch_all=True)
        self.assertEqual(calls, [])

        # 개수가 어긋나면(새 대국) count_first로 브라우저 확인한다.
        mismatch = {'total': 7, 'human': 4, 'bot': 2, 'coach': 1,
                    'unknown': 0}
        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
                patch.object(history_download, 'download_all_history',
                             fake_history), \
                patch.object(db, 'game_classification_counts',
                             return_value=mismatch):
            pipeline.auto_catch_up(CFG, fetch_all=True)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].get('count_first'))
        self.assertEqual(calls[0].get('db_counts')['total'], 7)

        calls.clear()
        with patch.object(history_download, 'download_all_history',
                          fake_history):
            pipeline.download_all_history(CFG)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].get('count_first'))


if __name__ == '__main__':
    unittest.main()
