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

    def tearDown(self):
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

    def test_configured_zen_skipped_for_chromium(self):
        zen = self._exe('Programs/Zen Browser/zen.exe')
        brave = self._exe('BraveSoftware/Brave-Browser/Application/brave.exe')
        cfg = {'chesscom': {'browser_path': str(zen)}}
        self.assertEqual(history_download.find_browser(cfg), str(brave))

    def test_configured_chromium_path_preferred(self):
        custom = self.root / 'my-brave.exe'
        custom.write_bytes(b'')
        # 이름이 달라도 설정 경로는 존중한다 (firefox 이름만 제외).
        cfg = {'chesscom': {'browser_path': str(custom)}}
        self.assertEqual(history_download.find_browser(cfg), str(custom))

    def test_browser_family(self):
        self.assertEqual(history_download.browser_family('C:/x/zen.exe'),
                         'firefox')
        self.assertEqual(history_download.browser_family('C:/x/brave.exe'),
                         'chromium')
        self.assertEqual(history_download.browser_family('C:/x/unknown.exe'),
                         '')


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


if __name__ == '__main__':
    unittest.main()
