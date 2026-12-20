"""#227 공식 Game History 전체 다운로드 fallback 테스트.

실제 브라우저/네트워크 없이 가짜 드라이버로 페이지 반복·체크포인트·
Link 분류를 검증한다. 실제 로그인/셀렉터 검증은 Windows 수동 확인이
남아 있으며, 이 테스트가 그걸 대신하지 않는다.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import chess.pgn
from core import db, history_download, parser, pipeline

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}


def game_pgn(black, link, moves='1. e4 e5 2. Nf3 Nc6 *'):
    return (f'[White "Me"]\n[Black "{black}"]\n[Date "2026.12.19"]\n'
            f'[Result "*"]\n[Link "{link}"]\n\n{moves}\n')


BOT = game_pgn('Iron-Pawn-BOT', 'https://www.chess.com/game/computer/111')
HUMAN = game_pgn('Someone', 'https://www.chess.com/game/live/222')
DAILY = game_pgn('DailyFoe', 'https://www.chess.com/game/daily/333')
UNKNOWN = game_pgn('Mystery', 'https://www.chess.com/game/999')
VARIANT = ('[White "Me"]\n[Black "VarBot"]\n[Variant "Crazyhouse"]\n'
           '[Link "https://www.chess.com/game/computer/444"]\n\n'
           '1. e4 e5 *\n')


def gid_of(text):
    return parser.game_id(chess.pgn.read_game(io.StringIO(text)))


class FakeDriver:
    """페이지별 PGN 파일을 내려주는 가짜 Game History."""

    def __init__(self, root, pages, login_first=False):
        self.root = Path(root)
        self.pages = pages
        self.page = 1
        self.login_first = login_first
        self.opened = None
        self.closed_keep_open = None
        self.selected = False
        self.bot_mode = False

    def open(self, url):
        self.opened = url

    def snapshot(self):
        if self.bot_mode:
            return {'url': self.opened or '', 'login_required': False,
                    'checkbox_count': 0, 'checked_count': 0,
                    'row_checkbox_count': 0, 'row_checked_count': 0,
                    'all_tab_selected': False, 'bot_tab_selected': True,
                    'filter_active': False, 'total_count': len(self.pages),
                    'total_pages': None, 'download_available': False,
                    'select_all_available': False, 'next_available': False,
                    'signature': 'bot-empty'}
        return {
            'url': self.opened or '',
            'login_required': self.login_first,
            'checkbox_count': 1 if self.page <= len(self.pages) else 0,
            'checked_count': 1 if self.selected else 0,
            'row_checkbox_count': 1 if self.page <= len(self.pages) else 0,
            'row_checked_count': 1 if self.selected else 0,
            'all_tab_selected': True,
            'filter_active': False,
            'total_count': len(self.pages),
            'total_pages': len(self.pages),
            'download_available': True,
            'next_available': self.page < len(self.pages),
            'signature': f'page-{self.page}',
        }

    def wait_ready(self, previous_signature=None):
        return self.snapshot()

    def ensure_bot_view(self):
        self.bot_mode = True
        return self.snapshot()

    def select_all(self):
        self.selected = True
        return True

    def click_download(self):
        return True

    def download_snapshot(self):
        return {}

    def wait_download(self, before):
        path = self.root / f'page{self.page}.pgn'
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


class HistoryDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_classify_link(self):
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Link': 'https://www.chess.com/game/computer/1'}), 'bot')
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Link': 'https://www.chess.com/game/live/1'}), 'human')
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Link': 'https://www.chess.com/game/daily/1'}), 'human')
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Link': 'https://www.chess.com/game/1'}), 'unknown')
        self.assertEqual(pipeline.classify_chesscom_link({}), 'unknown')

    def test_mixed_file_classified_by_link_and_variant_filtered(self):
        stats = pipeline.ingest_pgn_text(
            BOT + '\n' + HUMAN + '\n' + DAILY + '\n' + UNKNOWN + '\n' + VARIANT,
            'unknown', CFG, opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link',
            classification_confidence=0.99)
        self.assertEqual(stats['bot_games'], 1)
        self.assertEqual(stats['human_games'], 2)
        self.assertEqual(stats['unknown_games'], 1)
        self.assertEqual(stats['skipped_variant'], 1)
        self.assertEqual(db.game_classification(gid_of(BOT))['opponent_type'],
                         'bot')
        self.assertEqual(
            db.game_classification(gid_of(HUMAN))['opponent_type'], 'human')
        self.assertEqual(
            db.game_classification(gid_of(UNKNOWN))['opponent_type'], 'unknown')
        prov = db.game_classification(gid_of(BOT))
        self.assertEqual(prov['classification_source'],
                         'chesscom-official-history-download:link')
        self.assertEqual(prov['opponent_name'], 'Iron-Pawn-BOT')
        # 중복 실행해도 새 대국이 늘지 않는다.
        again = pipeline.ingest_pgn_text(
            BOT + '\n' + HUMAN, 'unknown', CFG, opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link',
            classification_confidence=0.99)
        self.assertEqual(again['new_games'], 0)

    def test_page_loop_downloads_every_page_and_completes(self):
        driver = FakeDriver(self.root, [BOT, HUMAN])
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['pages_done'], 2)
        self.assertEqual(result['bot_games'], 1)
        self.assertEqual(result['human_games'], 1)
        self.assertFalse(driver.closed_keep_open)
        self.assertEqual(history_download.load_state()['status'], 'complete')

    def test_login_required_keeps_browser_open(self):
        driver = FakeDriver(self.root, [BOT], login_first=True)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['needs_login'])
        self.assertFalse(result['complete'])
        self.assertTrue(driver.closed_keep_open)
        self.assertEqual(history_download.load_state()['status'], 'needs_login')

    def test_snapshot_js_detects_logged_out_profile_page(self):
        # 2026-12-20 Windows 실기기: 로그아웃 공개 프로필 페이지는
        # 비밀번호 칸도 /login 경로도 없이 상단에 Sign Up / Log In
        # 버튼만 있어 login_required=false로 오판했고, 체크박스를
        # 못 찾았다며 브라우저를 닫았다. 두 버튼이 헤더에서 함께
        # 보일 때만 로그인 필요로 판단해야 한다.
        js = history_download._JS_HELPERS
        self.assertIn('__cbLoginRequired', js)
        self.assertIn('log in|로그인', js)
        self.assertIn('sign up|회원가입', js)
        self.assertIn("kinds.has('login') && kinds.has('signup')", js)
        self.assertIn('input[type="password"]', js)
        self.assertIn('login_required: __cbLoginRequired()',
                      history_download._JS_SNAPSHOT)

    def test_snapshot_js_accepts_custom_checkbox_elements(self):
        # 로그아웃 페이지의 체크박스 모양 요소는 input이 아닐 수 있다.
        # 커스텀 요소도 후보로 보되 중첩 후보는 가장 안쪽만 세어
        # 행 수 검증을 부풀리지 않는다.
        js = history_download._JS_HELPERS
        self.assertIn('[class*="checkbox" i]', js)
        self.assertIn('[data-testid*="checkbox" i]', js)
        self.assertIn('el.contains(other)', js)
        self.assertIn("getAttribute('aria-checked') === 'true'", js)

    def test_checkpoint_resume_skips_done_pages(self):
        # 1페이지까지 끝낸 상태에서 재개하면 2페이지부터 받는다.
        history_download.save_state({
            'username': 'Me', 'status': 'partial', 'next_page': 2,
            'pages_done': 1, 'file_hashes': []})
        driver = FakeDriver(self.root, [BOT, HUMAN])
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['pages_done'], 2)
        self.assertEqual(result['human_games'], 1)
        # 누적 건수 없는 옛 체크포인트는 총판수 대조를 위해 처음부터 다시 훑는다.
        self.assertEqual(result['bot_games'], 1)

    def test_zip_download_import(self):
        path = self.root / 'games.zip'
        with zipfile.ZipFile(path, 'w') as zf:
            zf.writestr('games.pgn', BOT + '\n' + HUMAN)
        stats = history_download.import_download_file(path, CFG)
        self.assertEqual(stats['bot_games'], 1)
        self.assertEqual(stats['human_games'], 1)
        self.assertEqual(stats['files'], 1)

    def test_find_browser_prefers_configured_path(self):
        fake = self.root / 'msedge.exe'
        fake.write_bytes(b'')
        cfg = {'chesscom': {'browser_path': str(fake)}}
        self.assertEqual(history_download.find_browser(cfg), str(fake))


if __name__ == '__main__':
    unittest.main()
