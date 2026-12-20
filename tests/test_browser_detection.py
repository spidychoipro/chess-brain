"""공식 다운로드 브라우저 탐지: Chromium 계열 확장 + Zen/Firefox 안내."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core import db, history_download

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}
BOT = ('[White "Me"]\n[Black "Iron-Pawn-BOT"]\n[Date "2026.12.19"]\n'
       '[Result "*"]\n[Link "https://www.chess.com/game/computer/111"]\n\n'
       '1. e4 e5 2. Nf3 Nc6 *\n')
HUMAN = ('[White "Me"]\n[Black "Someone"]\n[Date "2026.12.19"]\n'
         '[Result "*"]\n[Link "https://www.chess.com/game/live/222"]\n\n'
         '1. e4 e5 2. Nf3 Nc6 *\n')


class BrowserDetectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {
            'ProgramFiles': str(self.root / 'pf'),
            'ProgramFiles(x86)': str(self.root / 'pf86'),
            'LocalAppData': str(self.root / 'local'),
        })
        self.env.start()
        self.which = patch.object(history_download.shutil, 'which',
                                  return_value=None)
        self.which.start()
        self.registry = patch.object(
            history_download, '_registry_browser_paths', return_value=[])
        self.registry.start()
        self.default_browser = patch.object(
            history_download, 'default_browser_path', return_value='')
        self.default_browser.start()
        # 최근 사용 신호는 실제 머신 상태와 분리한다.
        self.running = patch.object(
            history_download, '_running_process_names',
            return_value=frozenset())
        self.running.start()
        self.profile_mtime = patch.object(
            history_download, '_profile_dir_mtime', return_value=0.0)
        self.profile_mtime.start()

    def tearDown(self):
        self.profile_mtime.stop()
        self.running.stop()
        self.default_browser.stop()
        self.registry.stop()
        self.which.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _exe(self, rel):
        path = self.root / 'local' / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'')
        return path

    def test_finds_brave_without_edge_or_chrome(self):
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        self.assertEqual(history_download.find_browser(CFG), str(brave))

    def test_finds_vivaldi_opera_arc_whale(self):
        for rel in ('Vivaldi/Application/vivaldi.exe',
                    'Programs/Opera/opera.exe',
                    'Microsoft/WindowsApps/Arc.exe',
                    'Naver/Naver Whale/Application/whale.exe'):
            with self.subTest(rel=rel):
                exe = self._exe(rel)
                self.assertEqual(history_download.find_browser(CFG), str(exe))
                exe.unlink()

    def test_zen_only_is_not_used_and_message_explains(self):
        self._exe('Programs/Zen Browser/zen.exe')
        self.assertEqual(history_download.find_browser(CFG), '')
        self.assertEqual(history_download.find_unsupported_browser(CFG),
                         'Zen Browser')
        msg = history_download.no_browser_message(CFG)
        self.assertIn('Zen Browser', msg)
        self.assertIn('Firefox 계열', msg)
        self.assertIn('PGN 파일 가져오기', msg)
        self.assertIn('Link', msg)

    def test_configured_zen_choice_respected_not_silently_swapped(self):
        # picker에서 Zen을 골랐으면 Brave를 몰래 쓰지 않고 수동 안내로 간다.
        zen = self._exe('Programs/Zen Browser/zen.exe')
        self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        cfg = {'chesscom': {'browser_path': str(zen)}}
        self.assertEqual(history_download.find_browser(cfg), '')
        self.assertIn('수동', history_download.no_browser_message(cfg))

    def test_configured_chromium_path_preferred(self):
        custom = self.root / 'my-brave.exe'
        custom.write_bytes(b'')
        # 이름이 달라도 설정 경로는 존중한다 (firefox 이름만 제외).
        cfg = {'chesscom': {'browser_path': str(custom)}}
        self.assertEqual(history_download.find_browser(cfg), str(custom))

    def test_many_browsers_all_listed_and_choice_required(self):
        # Chromium 3개 + Firefox 계열 2개: 전부 목록에, 임의 선택 금지.
        self._exe('Microsoft/Edge/Application/msedge.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        self._exe('Vivaldi/Application/vivaldi.exe')
        self._exe('Programs/Zen Browser/zen.exe')
        self._exe('Mozilla Firefox/firefox.exe')
        browsers = history_download.detected_browsers(CFG)
        self.assertEqual(len(browsers), 5)
        self.assertEqual(
            sum(b['family'] == 'chromium' for b in browsers), 3)
        self.assertEqual(
            sum(b['family'] == 'firefox' for b in browsers), 2)
        # 고른 게 없으면 안 쓰는 Edge를 임의로 열지 않는다.
        self.assertEqual(history_download.find_browser(CFG), '')
        msg = history_download.no_browser_message(CFG)
        self.assertIn('3개', msg)
        self.assertIn('Brave', msg)
        # 고르면 그 선택이 저장 경로로 존중된다.
        cfg = {'chesscom': {'browser_path': str(brave)}}
        self.assertEqual(history_download.find_browser(cfg), str(brave))

    def test_single_chromium_auto_selected_with_firefox_present(self):
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        self._exe('Programs/Zen Browser/zen.exe')
        self._exe('Mozilla Firefox/firefox.exe')
        self.assertEqual(history_download.find_browser(CFG), str(brave))

    def test_browser_family(self):
        self.assertEqual(history_download.browser_family('C:/x/zen.exe'),
                         'firefox')
        self.assertEqual(history_download.browser_family('C:/x/brave.exe'),
                         'chromium')
        self.assertEqual(history_download.browser_family('C:/x/unknown.exe'),
                         '')

    def test_default_chromium_wins_over_edge_first_order(self):
        # 기본 브라우저가 Brave면 Edge가 깔려 있어도 Brave를 쓴다.
        self._exe('Microsoft/Edge/Application/msedge.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        self._exe('Vivaldi/Application/vivaldi.exe')
        with patch.object(history_download, 'default_browser_path',
                          return_value=str(brave)):
            self.assertEqual(history_download.find_browser(CFG), str(brave))
            browsers = history_download.detected_browsers(CFG)
            self.assertEqual(browsers[0]['path'], str(brave))
            self.assertTrue(browsers[0]['default'])
            self.assertEqual(browsers[0]['name'], 'Brave')

    def test_default_firefox_manual_guidance_picker_override(self):
        # 기본이 Zen이면 Brave를 몰래 쓰지 않고 수동 안내, picker 선택은 우선.
        zen = self._exe('Programs/Zen Browser/zen.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        with patch.object(history_download, 'default_browser_path',
                          return_value=str(zen)):
            self.assertEqual(history_download.find_browser(CFG), '')
            msg = history_download.no_browser_message(CFG)
            self.assertIn('기본 브라우저인 Zen Browser', msg)
            self.assertIn('PGN 파일 가져오기', msg)
            cfg = {'chesscom': {'browser_path': str(brave)}}
            self.assertEqual(history_download.find_browser(cfg), str(brave))

    def test_picker_override_beats_default_chromium(self):
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        vivaldi = self._exe('Vivaldi/Application/vivaldi.exe')
        cfg = {'chesscom': {'browser_path': str(vivaldi)}}
        with patch.object(history_download, 'default_browser_path',
                          return_value=str(brave)):
            self.assertEqual(history_download.find_browser(cfg), str(vivaldi))

    def test_no_default_picks_most_recently_used_chromium(self):
        # 기본 브라우저 없음 + Chromium 3개: 프로필이 가장 최근에
        # 바뀐 Brave를 자동 선택한다 (방문 기록은 읽지 않음).
        self._exe('Microsoft/Edge/Application/msedge.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        self._exe('Vivaldi/Application/vivaldi.exe')
        mtimes = {'msedge.exe': 100.0, 'brave.exe': 300.0,
                  'vivaldi.exe': 200.0}
        with patch.object(history_download, '_profile_dir_mtime',
                          side_effect=lambda p: mtimes.get(
                              Path(p).name.lower(), 0.0)):
            self.assertEqual(history_download.find_browser(CFG), str(brave))
            browsers = history_download.detected_browsers(CFG)
            last = [b for b in browsers if b['last_active']]
            self.assertEqual([b['name'] for b in last], ['Brave'])

    def test_no_default_running_browser_wins(self):
        # 실행 중인 브라우저가 프로필 시각보다 우선한다.
        self._exe('Microsoft/Edge/Application/msedge.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        with patch.object(history_download, '_running_process_names',
                          return_value=frozenset({'brave.exe'})), \
                patch.object(history_download, '_profile_dir_mtime',
                             side_effect=lambda p: 999.0
                             if Path(p).name.lower() == 'msedge.exe'
                             else 1.0):
            self.assertEqual(history_download.find_browser(CFG), str(brave))

    def test_no_default_last_used_zen_manual_guidance(self):
        # 최근에 쓴 게 Zen이면 Brave를 몰래 쓰지 않고 수동 안내.
        self._exe('Programs/Zen Browser/zen.exe')
        self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        with patch.object(history_download, '_running_process_names',
                          return_value=frozenset({'zen.exe'})):
            self.assertEqual(history_download.find_browser(CFG), '')
            msg = history_download.no_browser_message(CFG)
            self.assertIn('최근에 쓴 Zen Browser', msg)
            self.assertIn('PGN 파일 가져오기', msg)

    def test_default_browser_beats_last_active(self):
        # 기본 브라우저가 있으면 최근 사용보다 우선한다.
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        vivaldi = self._exe('Vivaldi/Application/vivaldi.exe')
        with patch.object(history_download, 'default_browser_path',
                          return_value=str(brave)), \
                patch.object(history_download, '_running_process_names',
                             return_value=frozenset({'vivaldi.exe'})):
            self.assertEqual(history_download.find_browser(CFG), str(brave))

    def test_parse_browser_command(self):
        parse = history_download._parse_browser_command
        self.assertEqual(
            parse(r'"C:\Program Files\BraveSoftware\brave.exe" -- "%1"'),
            r'C:\Program Files\BraveSoftware\brave.exe')
        self.assertEqual(
            parse(r'C:\Program Files\Zen Browser\zen.exe -osint -url "%1"'),
            r'C:\Program Files\Zen Browser\zen.exe')
        self.assertEqual(parse('/usr/bin/brave %U'), '/usr/bin/brave')
        self.assertEqual(parse(''), '')


class ManualImportClassificationTest(unittest.TestCase):
    """Zen에서 직접 받은 PGN/ZIP도 Link로 봇/사람 분류돼야 한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_manual_pgn_import_classifies_by_link(self):
        try:
            from ui.tabs.settings import import_pgn_files
        except ImportError as exc:  # Qt 없는 환경 (libEGL 등)
            self.skipTest(f'Qt import 불가: {exc}')
        path = self.root / 'games.pgn'
        path.write_text(BOT + '\n' + HUMAN, encoding='utf-8')
        stats = import_pgn_files([str(path)], CFG)
        self.assertEqual(stats['bot_games'], 1)
        self.assertEqual(stats['human_games'], 1)
        self.assertEqual(stats['unknown_games'], 0)

    def test_manual_zip_import_classifies_by_link(self):
        try:
            from ui.tabs.settings import import_pgn_files
        except ImportError as exc:  # Qt 없는 환경 (libEGL 등)
            self.skipTest(f'Qt import 불가: {exc}')
        path = self.root / 'games.zip'
        with zipfile.ZipFile(path, 'w') as zf:
            zf.writestr('games.pgn', BOT + '\n' + HUMAN)
        stats = import_pgn_files([str(path)], CFG)
        self.assertEqual(stats['bot_games'], 1)
        self.assertEqual(stats['human_games'], 1)


UNKNOWN_LINK = ('[White "Me"]\n[Black "Coach"]\n[Date "2026.12.19"]\n'
                '[Result "*"]\n[Link "https://www.chess.com/game/coach/333"]\n\n'
                '1. e4 e5 2. Nf3 Nc6 *\n')


class UnknownAndDedupeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_unknown_link_game_saves_as_unknown(self):
        # 예전: source CHECK(bot/human)에 걸려 저장 실패 -> 완료 불가.
        path = self.root / 'coach.pgn'
        path.write_text(UNKNOWN_LINK, encoding='utf-8')
        stats = history_download.import_download_file(path, CFG)
        self.assertEqual(stats['unknown_games'], 1)
        self.assertEqual(stats['errors'], 0)
        counts = db.game_classification_counts()
        self.assertEqual(counts['unknown'], 1)
        self.assertEqual(counts['total'], 1)

    def test_same_chesscom_id_different_headers_no_duplicate(self):
        path = self.root / 'a.pgn'
        path.write_text(HUMAN, encoding='utf-8')
        history_download.import_download_file(path, CFG)
        # 같은 live/222, 날짜 표기만 다름 -> 중복 행 금지.
        path.write_text(HUMAN.replace('2026.12.19', '2026.12.20'),
                        encoding='utf-8')
        stats = history_download.import_download_file(path, CFG)
        self.assertEqual(stats['new_games'], 0)
        self.assertEqual(db.game_classification_counts()['total'], 1)


if __name__ == '__main__':
    unittest.main()


class PlatformGuardTest(unittest.TestCase):
    def test_only_mac_blocked(self):
        from core.platform_guard import detect_blocked_environment as detect
        # Mac은 네이티브든 Wine이든 어떤 경우에도 차단.
        self.assertEqual(detect('darwin', {}), 'macOS')
        self.assertEqual(
            detect('win32', {'WINEPREFIX': '/Users/x/.wine'},
                   wine_present=True, wine_host_system='Darwin'),
            'macOS (Wine)')
        self.assertEqual(
            detect('win32', {'WINEPREFIX': '/Users/x/.wine'},
                   wine_present=True, wine_host_system=''),
            'macOS (Wine)')
        # Windows 네이티브, Linux 네이티브, Linux 위 Wine은 허용.
        self.assertEqual(detect('win32', {}, wine_present=False), '')
        self.assertEqual(detect('linux', {}), '')
        self.assertEqual(
            detect('win32', {'WINEPREFIX': '/home/x/.wine'},
                   wine_present=True, wine_host_system='Linux'), '')
        self.assertEqual(detect('linux', {'WINEPREFIX': '/x'}), '')
