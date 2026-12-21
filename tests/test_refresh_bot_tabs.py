"""헤더 새로고침과 탭별(실시간/일일/봇/코치) 다운로드 분류 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from core import chesscom, db, history_download, pipeline, sync_status

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True,
                    'history_download_fallback': True},
       'local': {'pgn_folder': ''}}
ROOT = Path(__file__).resolve().parent.parent


def pgn(black, moves='1. e4 e5 2. Nf3 Nc6 *', event='Live Chess'):
    return (f'[Event "{event}"]\n[Site "Chess.com"]\n[White "Me"]\n'
            f'[Black "{black}"]\n[Date "2026.12.19"]\n[Result "*"]\n\n'
            f'{moves}\n')


class TabDriver:
    """activeTab URL 이동을 흉내 내는 가짜 Game History.

    실시간 2판(2페이지), 일일 1판, 봇 2판(2페이지), 코치 1판.
    전체 총판수는 6이다. 봇 대국도 Event는 Live Chess라 헤더만으로는
    분류할 수 없고, 봇 탭 출처로만 봇이 확정돼야 한다.
    """

    PAGES = {
        'live': [pgn('HumanA'), pgn('HumanB', '1. d4 d5 2. c4 e6 *')],
        'daily': [pgn('DailyA', '1. c4 e5 2. Nc3 Nf6 *')],
        'bot': [pgn('BotA', '1. e4 c5 2. Nf3 d6 *'),
                pgn('BotB', '1. d4 Nf6 2. c4 g6 *')],
        'coach': [pgn('CoachA', '1. g3 d5 2. Bg2 e5 *')],
    }
    ACTIVE = {'live': 'live', 'daily': 'daily', 'bot': 'vsbot',
              'coach': 'coach'}

    def __init__(self, root, fail_bot=False):
        self.root = Path(root)
        self.tab = 'all'
        self.page = 1
        self.selected = False
        self.fail_bot = fail_bot
        self.goto_calls = []
        self.opened = ''

    @property
    def total(self):
        return sum(len(v) for v in self.PAGES.values())

    def open(self, url):
        self.opened = url
        self.tab = 'all'
        self.page = 1

    def snapshot(self):
        pages = self.PAGES.get(self.tab, [])
        has = self.page <= len(pages)
        return {
            'url': ('https://www.chess.com/member/Me/games'
                    + ('' if self.tab == 'all'
                       else f'?activeTab={self.ACTIVE[self.tab]}')
                    + (f'&page={self.page}' if self.page > 1 else '')),
            'login_required': False,
            'checkbox_count': 0,
            'checked_count': 0,
            'row_checkbox_count': 0,
            'row_checked_count': 0,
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
        if key == 'bot' and self.fail_bot:
            return False
        self.tab = key
        self.page = page
        self.selected = False
        return True

    def ensure_tab_view(self, key, page=1):
        if not self.goto_tab(key, page):
            # 이동 실패 시 탭 선택이 안 된 스냅샷을 돌려준다.
            snap = self.snapshot()
            snap[f'{key}_tab_selected'] = False
            return snap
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
        path.write_text(self.PAGES[self.tab][self.page - 1],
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
        self.closed_keep_open = keep_open


class RefreshBotTabsTests(unittest.TestCase):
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

    def test_tabbed_download_classifies_by_tab_and_reconciles_total(self):
        driver = TabDriver(self.root)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['tabbed_download'])
        self.assertEqual(result['tab_counts'],
                         {'live': 2, 'daily': 1, 'bot': 2, 'coach': 1})
        self.assertEqual(result['cumulative_downloaded_games'], 6)
        self.assertEqual(result['expected_total'], 6)
        self.assertTrue(result['reconciled'])
        self.assertEqual(result['bot_tab_status'], 'complete')
        self.assertEqual(result['bot_tab_games'], 2)
        counts = db.game_classification_counts()
        # 실시간+일일=사람 3, 봇=2, 코치=1(별도 분류). 합은 확보와 같다.
        self.assertEqual(counts, {'total': 6, 'human': 3, 'bot': 2,
                                  'coach': 1, 'unknown': 0})
        self.assertEqual(counts['human'] + counts['bot'] + counts['coach']
                         + counts['unknown'], counts['total'])
        state = history_download.load_state()
        self.assertEqual(state['status'], 'complete')
        self.assertEqual(state['bot_tab_status'], 'complete')
        self.assertEqual(state['tab_counts']['bot'], 2)
        # 탭 이동은 activeTab URL(goto_tab)로 했다.
        self.assertIn(('bot', 1), driver.goto_calls)
        self.assertIn(('bot', 2), driver.goto_calls)

    def test_manual_rerun_after_complete_still_runs_bot_tab(self):
        first = history_download.download_all_history(
            CFG, driver=TabDriver(self.root))
        self.assertTrue(first['complete'], first)
        driver = TabDriver(self.root)
        again = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(again['complete'], again)
        self.assertIn(('bot', 1), driver.goto_calls)
        counts = db.game_classification_counts()
        self.assertEqual((counts['bot'], counts['coach']), (2, 1))
        self.assertEqual(db.game_classification_counts()['total'], 6)

    def test_bot_tab_failure_is_partial_not_complete(self):
        driver = TabDriver(self.root, fail_bot=True)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertFalse(result['complete'], result)
        self.assertEqual(result['bot_tab_status'], 'failed')
        self.assertIn('봇', result['error'])
        state = history_download.load_state()
        self.assertEqual(state['status'], 'partial')
        self.assertEqual(state['bot_tab_status'], 'failed')
        self.assertTrue(state['bot_tab_error'])

    def test_snapshot_missing_and_unknown_without_bot_tab(self):
        snap = sync_status.build_snapshot(
            {'total': 377, 'human': 285, 'bot': 0, 'unknown': 92},
            {'completeness': {'expected_total': 450,
                              'last_complete_at': '2026-12-21T01:39:04'}},
            {})
        self.assertFalse(snap['complete'])
        self.assertEqual(snap['missing_games'], 73)
        self.assertTrue(snap['history_download_recommended'])
        snap = sync_status.build_snapshot(
            {'total': 450, 'human': 358, 'bot': 0, 'unknown': 92},
            {'completeness': {'expected_total': 450,
                              'last_complete_at': '2026-12-21T01:39:04'}},
            {})
        self.assertFalse(snap['complete'])
        self.assertEqual(snap['bot_tab_status'], 'not_run')
        self.assertTrue(snap['history_download_recommended'])

    def test_recent_skip_requires_tabbed_complete(self):
        counts = {'total': 450, 'human': 373, 'bot': 77, 'unknown': 0}
        legacy = {'status': 'complete', 'expected_total': 450}
        self.assertFalse(pipeline._recent_history_skip(legacy, counts))
        tabs = {k: {'status': 'complete'}
                for k in ('live', 'daily', 'bot', 'coach')}
        done = {'status': 'complete', 'expected_total': 450,
                'bot_tab_status': 'complete', 'tab_statuses': tabs}
        self.assertTrue(pipeline._recent_history_skip(done, counts))
        # 확보가 부족하거나 봇 0+모름이면 건너뛰지 않는다.
        self.assertFalse(pipeline._recent_history_skip(
            done, {'total': 377, 'human': 285, 'bot': 0, 'unknown': 92}))
        self.assertFalse(pipeline._recent_history_skip(
            done, {'total': 450, 'human': 358, 'bot': 0, 'unknown': 92}))

    def test_auto_recent_legacy_complete_runs_official_download(self):
        history_download.save_state({
            'username': 'Me', 'status': 'complete', 'next_page': 1,
            'pages_done': 9, 'file_hashes': [],
            'cumulative_downloaded_games': 450, 'expected_total': 450,
            'updated_at': datetime.now().isoformat(timespec='seconds')})
        calls = []

        def fake_reconcile(cfg, known, ingest, **kwargs):
            return {'ok': True, 'missing': 0, 'months_done': 1,
                    'months_total': 1, 'months_all': 1, 'new_games': 0,
                    'problems': 0, 'error': '', 'games_listed': 373,
                    'games_known': 373, 'games_missing': 0, 'failed': 0}

        def fake_history(cfg, **kwargs):
            calls.append(kwargs)
            return {'complete': True, 'new_games': 0, 'bot_games': 0,
                    'bot_tab_new_games': 0, 'bot_tab_status': 'complete',
                    'bot_tab_games': 77,
                    'tab_counts': {'live': 372, 'daily': 1, 'bot': 77,
                                   'coach': 0},
                    'problems': 0, 'errors': 0, 'expected_total': 450}

        with patch.object(chesscom, 'reconcile_archives', fake_reconcile), \
                patch.object(history_download, 'download_all_history',
                             fake_history):
            result = pipeline.auto_catch_up(CFG, fetch_all=False)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].get('force_bot_tab'))
        self.assertEqual(result['bot_tab_games'], 77)

    def test_header_refresh_and_data_changed_wiring(self):
        main = (ROOT / 'ui/main.py').read_text(encoding='utf-8')
        refresh = main.split('def _refresh_all')[1].split(
            '# -- automatic import')[0]
        self.assertIn('_refresh_header', refresh)
        self.assertIn('completeness_snapshot', main)
        self.assertIn('page.data_changed.connect(self._refresh_all)', main)
        settings = (ROOT / 'ui/tabs/settings.py').read_text(
            encoding='utf-8')
        self.assertIn('data_changed = Signal()', settings)
        on_done = settings.split('def _on_done')[1]
        self.assertIn('self.data_changed.emit()', on_done)
        mistakes = (ROOT / 'ui/tabs/mistakes.py').read_text(
            encoding='utf-8')
        self.assertIn('data_changed = Signal()', mistakes)
        self.assertGreaterEqual(mistakes.count('self.data_changed.emit()'), 3)


class EmptyCoachTabTests(RefreshBotTabsTests):
    def test_empty_coach_tab_completes_with_zero(self):
        class EmptyCoachDriver(TabDriver):
            PAGES = {**TabDriver.PAGES, 'coach': []}

            def snapshot(self):
                snap = super().snapshot()
                if self.tab == 'coach':
                    # 실기기: 빈 탭에도 모두 선택 버튼은 보이지만
                    # 선택할 행이 없어 전체 선택이 실패한다.
                    snap['select_all_available'] = True
                    snap['empty_state'] = True
                return snap

            def select_all(self):
                if self.tab == 'coach':
                    return False
                self.selected = True
                return True

        driver = EmptyCoachDriver(self.root)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['tab_counts']['coach'], 0)
        self.assertEqual(result['cumulative_downloaded_games'], 5)
        counts = db.game_classification_counts()
        self.assertEqual(counts, {'total': 5, 'human': 3, 'bot': 2, 'coach': 0,
                                  'unknown': 0})


if __name__ == '__main__':
    unittest.main()


class EmptyTabsHeaderTests(unittest.TestCase):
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

    def test_all_tabs_zero_with_expected_total_is_not_complete(self):
        class EmptyDriver(TabDriver):
            PAGES = {'live': [], 'daily': [], 'bot': [], 'coach': []}

            @property
            def total(self):
                return 450

        result = history_download.download_all_history(
            CFG, driver=EmptyDriver(self.root))
        self.assertFalse(result['complete'], result)
        self.assertIn('하나도 읽지 못했습니다', result['error'])
        self.assertIn('진단 파일이 data 폴더에', result['error'])
        self.assertNotIn('진단 화면:', result['error'])
        state = history_download.load_state()
        self.assertEqual(state['status'], 'partial')
        # 0판 완료로 캐시하면 재실행해도 다시 읽지 않는다.
        self.assertEqual(state['tab_statuses'], {})

    def test_header_sync_text_is_elided_with_tooltip(self):
        source = (ROOT / 'ui' / 'main.py').read_text(encoding='utf-8')
        self.assertIn('def _set_sync_text', source)
        self.assertIn('self.lbl_sync.setToolTip(full)', source)
        self.assertIn('self.lbl_sync.setMaximumWidth(520)', source)
        self.assertIn('self.lbl_sync.setWordWrap(False)', source)
