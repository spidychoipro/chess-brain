"""2페이지 선택 유지로 같은 파일이 다시 오는 문제와 Event 분류 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, history_download, pipeline

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}


def pgn(event, black, moves='1. e4 e5 2. Nf3 Nc6 *'):
    return (f'[Event "{event}"]\n[Site "Chess.com"]\n[White "Me"]\n'
            f'[Black "{black}"]\n[Date "2026.12.19"]\n[Result "*"]\n\n{moves}\n')


class GotoDriver:
    """goto_page로만 선택이 초기화되는 가짜 드라이버."""

    def __init__(self, root, pages):
        self.root = Path(root)
        self.pages = pages
        self.page = 1
        self.selected_page = None
        self.goto_calls = []
        self.bot_mode = False

    def open(self, url):
        self.opened = url

    def snapshot(self):
        if self.bot_mode:
            return {'url': 'https://www.chess.com/member/Me/games?activeTab=vsbot',
                    'login_required': False, 'checkbox_count': 0,
                    'checked_count': 0, 'row_checkbox_count': 0,
                    'row_checked_count': 0, 'all_tab_selected': False,
                    'bot_tab_selected': True, 'filter_active': False,
                    'total_count': len(self.pages), 'total_pages': None,
                    'select_all_available': False,
                    'download_available': False, 'next_available': False,
                    'signature': 'bot-empty'}
        return {
            'url': f'https://www.chess.com/member/Me/games?page={self.page}',
            'login_required': False, 'checkbox_count': 0,
            'checked_count': 0, 'row_checkbox_count': 0,
            'row_checked_count': 0, 'all_tab_selected': True,
            'filter_active': False, 'total_count': len(self.pages),
            'total_pages': None, 'select_all_available': True,
            'download_available': self.selected_page is not None,
            'next_available': self.page < len(self.pages),
            'signature': f'page-{self.page}',
        }

    def wait_ready(self, previous_signature=None):
        return self.snapshot()

    def ensure_bot_view(self):
        self.bot_mode = True
        return self.snapshot()

    def select_all(self):
        # 선택이 남아 있으면 모두 선택 클릭이 아무것도 바꾸지 않는다.
        if self.selected_page is None:
            self.selected_page = self.page
        return True

    def click_download(self):
        return True

    def download_snapshot(self):
        return {}

    def wait_download(self, before):
        path = self.root / f'dl{self.page}-{len(self.goto_calls)}.pgn'
        path.write_text(self.pages[self.selected_page - 1], encoding='utf-8')
        return path

    def click_next(self):
        # SPA 이동: 선택 상태가 남는다 (실기기 재현).
        self.page += 1
        return True

    def goto_page(self, page):
        self.goto_calls.append(page)
        self.page = page
        self.selected_page = None
        return True

    def screenshot(self, path):
        Path(path).write_bytes(b'png')

    def close(self, keep_open=False):
        pass


class Page2Tests(unittest.TestCase):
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

    def test_goto_page_clears_selection_between_pages(self):
        pages = [pgn('Live Chess', 'HumanA'),
                 pgn('Vs. Computer', 'BotB', '1. d4 d5 2. c4 e6 *')]
        driver = GotoDriver(self.root, pages)
        result = history_download.download_all_history(CFG, driver=driver)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['pages_done'], 2)
        self.assertEqual(driver.goto_calls, [2])
        self.assertEqual(result['unknown_games'], 1)
        self.assertEqual(result['bot_games'], 1)

    def test_event_classification_without_link(self):
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Event': 'Vs. Computer', 'Site': 'Chess.com'}), 'bot')
        # Live Chess는 봇 아카이브에도 붙어 사람 근거가 아니다.
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Event': 'Live Chess', 'Site': 'Chess.com'}), 'unknown')
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Event': 'Casual game', 'Site': 'Chess.com'}), 'unknown')

    def test_no_link_download_merges_with_existing_and_resolves_unknown(self):
        # API로 받은 같은 대국이 unknown으로 이미 있는 상태.
        with_link = ('[Event "Live Chess"]\n[Site "Chess.com"]\n'
                     '[White "Me"]\n[Black "HumanA"]\n'
                     '[Date "2026.12.19"]\n[Result "*"]\n'
                     '[Link "https://www.chess.com/game/555"]\n\n'
                     '1. e4 e5 2. Nf3 Nc6 *\n')
        pipeline.ingest_pgn_text(with_link, 'human', CFG,
                                 opponent_type='unknown')
        counts = db.game_classification_counts()
        self.assertEqual(counts['unknown'], 1)
        # Link 없는 공식 다운로드본이 와도 중복 행 없이 분류만 해소된다.
        stats = pipeline.ingest_pgn_text(
            pgn('Live Chess', 'HumanA'), 'unknown', CFG,
            opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link')
        self.assertEqual(stats['new_games'], 0)
        counts = db.game_classification_counts()
        self.assertEqual(counts['total'], 1)
        # Live Chess Event만으로는 사람으로 확정하지 않는다.
        self.assertEqual(counts['unknown'], 1)


if __name__ == '__main__':
    unittest.main()
