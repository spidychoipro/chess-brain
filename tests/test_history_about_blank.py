"""앱 전용 브라우저 about:blank 버그 회귀 테스트.

로그인 대기 때 열어 둔 브라우저가 살아 있는데 버튼을 다시 누르면,
같은 프로필로 새 프로세스를 띄우는 바람에 기존 창에 about:blank
탭만 열렸다 (2026-12-20 실기기 보고). 이미 열린 브라우저를
재사용하고, 새로 띄울 때도 URL을 인자로 넘기는지 검증한다.
실제 브라우저 없이 가짜 CDP/프로세스로 확인한다.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import history_download as hd

CFG = {'chesscom': {'username': 'Me'}}
URL = 'https://www.chess.com/member/Me/games'


class FakeCdp:
    instances = []

    def __init__(self, ws_url):
        self.ws_url = ws_url
        self.calls = []
        self.ws = MagicMock()
        FakeCdp.instances.append(self)

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, params or {}))
        return {}


class AboutBlankTests(unittest.TestCase):
    def setUp(self):
        FakeCdp.instances = []
        self.tmp = tempfile.TemporaryDirectory()
        self.profile = Path(self.tmp.name)
        patches = [
            patch.object(hd, 'find_browser', return_value='/fake/brave'),
            patch.object(hd, 'profile_dir', return_value=self.profile),
            patch.object(hd, 'downloads_dir', return_value=self.profile),
            patch.object(hd, '_Cdp', FakeCdp),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_parse_devtools_port(self):
        self.assertEqual(hd._parse_devtools_port('9222\n/devtools/browser/x'), 9222)
        self.assertIsNone(hd._parse_devtools_port(''))
        self.assertIsNone(hd._parse_devtools_port('abc'))
        self.assertIsNone(hd._parse_devtools_port('99999'))

    def test_choose_page_target_prefers_chess_tab_over_blank(self):
        targets = [
            {'type': 'page', 'url': 'about:blank',
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/blank'},
            {'type': 'page', 'url': URL,
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/games'},
            {'type': 'service_worker', 'url': URL,
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/sw'},
        ]
        self.assertEqual(
            hd._choose_page_target(targets)['webSocketDebuggerUrl'], 'ws://127.0.0.1:9222/devtools/page/games')
        self.assertEqual(
            hd._choose_page_target(targets[:1])['webSocketDebuggerUrl'], 'ws://127.0.0.1:9222/devtools/page/blank')
        self.assertIsNone(hd._choose_page_target([]))

    def test_open_reuses_running_browser_without_new_process(self):
        (self.profile / 'DevToolsActivePort').write_text('9222\n/x')
        driver = hd.CdpHistoryDriver(CFG)
        targets = [{'id': 'games', 'type': 'page', 'url': URL,
                    'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/games'}]
        with patch.object(driver, '_list_targets', return_value=targets), \
                patch.object(hd.subprocess, 'Popen') as popen:
            driver.open(URL)
        popen.assert_not_called()
        self.assertTrue(driver.reused)
        self.assertEqual(FakeCdp.instances[0].ws_url, 'ws://127.0.0.1:9222/devtools/page/games')
        self.assertIn(('Page.navigate', {'url': URL}),
                      FakeCdp.instances[0].calls)
        # 살아 있는 브라우저의 포트 파일을 지우지 않는다.
        self.assertTrue((self.profile / 'DevToolsActivePort').exists())

    def test_repeated_open_does_not_accumulate_tabs(self):
        """버튼을 여러 번 눌러도 새 프로세스/탭이 생기지 않고,
        이전 실행이 남긴 빈 탭은 정리된다."""
        (self.profile / 'DevToolsActivePort').write_text('9222\n/x')
        targets = [
            {'id': 'blank1', 'type': 'page', 'url': 'about:blank',
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/blank1'},
            {'id': 'blank2', 'type': 'page', 'url': 'about:blank',
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/blank2'},
            {'id': 'games', 'type': 'page', 'url': URL,
             'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/games'},
        ]
        closed = []

        def fake_urlopen(url, timeout=None):
            closed.append(url)
            return MagicMock(__enter__=lambda s: s, __exit__=lambda *a: False)

        with patch.object(hd.subprocess, 'Popen') as popen, \
                patch.object(hd.urllib.request, 'urlopen', fake_urlopen):
            for _ in range(3):
                driver = hd.CdpHistoryDriver(CFG)
                with patch.object(driver, '_list_targets',
                                  return_value=targets):
                    driver.open(URL)
                self.assertTrue(driver.reused)
        popen.assert_not_called()
        # 매번 같은 작업 탭에 붙고, 빈 탭 2개만 닫으려 한다.
        self.assertEqual([c.ws_url for c in FakeCdp.instances],
                         ['ws://127.0.0.1:9222/devtools/page/games'] * 3)
        self.assertTrue(all('/json/close/blank' in u for u in closed))
        self.assertEqual(len(closed), 6)

    def test_open_fresh_launch_passes_url_not_about_blank(self):
        driver = hd.CdpHistoryDriver(CFG)
        proc = MagicMock()
        proc.poll.return_value = None

        def fake_popen(args, **kwargs):
            (self.profile / 'DevToolsActivePort').write_text('9333\n/x')
            return proc

        with patch.object(driver, '_probe_page_target',
                          return_value={'webSocketDebuggerUrl': 'ws://127.0.0.1:9333/devtools/page/new'}), \
                patch.object(hd.subprocess, 'Popen',
                             side_effect=fake_popen) as popen:
            driver.open(URL)
        args = popen.call_args[0][0]
        self.assertIn(URL, args)
        self.assertNotIn('about:blank', args)
        self.assertFalse(driver.reused)

    def test_wait_ready_renavigates_from_about_blank(self):
        driver = hd.CdpHistoryDriver(CFG)
        driver.url = URL
        driver.cdp = FakeCdp('ws://127.0.0.1:9222/devtools/page/games')
        snaps = iter([
            {'url': 'about:blank', 'login_required': False,
             'checkbox_count': 0, 'signature': 'a'},
            {'url': URL, 'login_required': False,
             'checkbox_count': 10, 'signature': 'b'},
        ])
        with patch.object(driver, 'snapshot', side_effect=lambda: next(snaps)), \
                patch.object(hd.time, 'sleep', return_value=None):
            snap = driver.wait_ready()
        self.assertEqual(snap['checkbox_count'], 10)
        self.assertIn(('Page.navigate', {'url': URL}), driver.cdp.calls)


class BlankDriver:
    """about:blank에 머무는 가짜 드라이버 (엉뚱한 총판수 22 포함)."""

    def __init__(self):
        self.closed_keep_open = None

    def open(self, url):
        self.opened = url

    def _snap(self):
        return {'url': 'about:blank', 'login_required': False,
                'checkbox_count': 0, 'all_tab_selected': False,
                'filter_active': False, 'total_count': 22,
                'signature': 'blank'}

    def wait_ready(self, previous_signature=None):
        return self._snap()

    def snapshot(self):
        return self._snap()

    def ensure_all_games_view(self):
        return self._snap()

    def screenshot(self, path):
        raise RuntimeError('no screenshot')

    def close(self, keep_open=False):
        self.closed_keep_open = keep_open


class BlankSnapshotStateTests(unittest.TestCase):
    def test_blank_page_does_not_pollute_expected_total(self):
        from core import db
        with tempfile.TemporaryDirectory() as tmp:
            with patch('core.utils.project_root', return_value=Path(tmp)):
                db.init_db()
                # 이전 실행이 남긴 오염된 상태 (expected_total=22).
                hd.save_state({'username': 'Me', 'status': 'partial',
                               'next_page': 1, 'pages_done': 0,
                               'file_hashes': [],
                               'cumulative_downloaded_games': 0,
                               'expected_total': 22, 'error': 'x'})
                result = hd.download_all_history(CFG, driver=BlankDriver())
                state = hd.load_state()
        self.assertFalse(result['complete'])
        self.assertIn('빈 페이지', result['error'])
        self.assertIsNone(result.get('expected_total'))
        self.assertIsNone(state['expected_total'])
        self.assertEqual(state['status'], 'partial')


if __name__ == '__main__':
    unittest.main()
