"""#170/#171/#172: 변종 필터, 취소 전파, 변경 없는 파일 건너뛰기."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, pipeline, utils


def pgn(moves='1. e4 e5 2. Nf3 Nc6', variant=None, extra=''):
    v = f'[Variant "{variant}"]\n' if variant else ''
    return (f'[White "Me"]\n[Black "Other"]\n[Date "2026.11.20"]\n'
            f'[Result "*"]\n{v}{extra}\n{moves} *')


class VariantCancelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def cfg(self, folder=None):
        return {
            'chesscom': {'username': '', 'fallback_color': 'white', 'auto_fetch': False},
            'local': {'pgn_folder': str(folder or self.root / 'pgn')},
            'rclone': {'binary': '', 'config': '', 'remote': '', 'mount_point': ''},
        }

    def test_variants_skipped_standard_kept(self):
        text = '\n\n'.join([
            pgn(),
            pgn('1. d4 d5 2. c4 e6', variant='Atomic'),
            pgn('1. c4 e5 2. Nc3 Nf6', variant='King of the Hill'),
            pgn('1. e4 c5 2. Nf3 d6', variant='Chess960'),
            pgn('1. e4 e6 2. d4 d5', variant='Crazyhouse'),
            pgn('1. g3 d5 2. Bg2 c6', variant='Standard'),
        ])
        stats = pipeline.ingest_pgn_text(text, 'human', self.cfg())
        self.assertEqual(stats['skipped_variant'], 4)
        self.assertEqual(stats['new_games'], 2)
        counts = db.game_counts('human')
        self.assertEqual(counts['total'], 2)

    def test_nonstandard_fen_skipped(self):
        fen = '[SetUp "1"]\n[FEN "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"]\n'
        stats = pipeline.ingest_pgn_text(pgn('1... e5 2. Nf3 Nc6', extra=fen),
                                         'human', self.cfg())
        self.assertEqual(stats['skipped_variant'], 1)
        self.assertEqual(stats['new_games'], 0)

    def test_existing_variant_game_purged_on_reimport(self):
        # 변종 필터 이전에 들어간 것처럼 흉내낸 뒤, 같은 게임 재가져오기로 정리되는지 본다.
        text = pgn(variant='Atomic')
        with patch.object(pipeline.parser, 'is_standard_game', return_value=True):
            pipeline.ingest_pgn_text(text, 'human', self.cfg())
        self.assertEqual(db.game_counts('human')['total'], 1)
        stats = pipeline.ingest_pgn_text(text, 'human', self.cfg())
        self.assertEqual(stats['skipped_variant'], 1)
        self.assertEqual(db.game_counts('human')['total'], 0)

    def test_ingest_cancelled(self):
        with self.assertRaises(InterruptedError):
            pipeline.ingest_pgn_text(pgn(), 'human', self.cfg(),
                                     is_cancelled=lambda: True)

    def test_sync_skips_unchanged_files_and_cancel(self):
        folder = self.root / 'pgn'
        folder.mkdir()
        (folder / 'a.pgn').write_text(pgn(), encoding='utf-8')
        cfg = self.cfg(folder)
        first = pipeline.sync_local_folder(cfg)
        self.assertEqual(first['new_games'], 1)
        second = pipeline.sync_local_folder(cfg)
        self.assertEqual(second['skipped_files'], 1)
        self.assertEqual(second['files'], 0)
        with self.assertRaises(InterruptedError):
            pipeline.sync_local_folder(cfg, is_cancelled=lambda: True)

    def test_auto_catch_up_cancelled(self):
        folder = self.root / 'pgn'
        folder.mkdir()
        with self.assertRaises(InterruptedError):
            pipeline.auto_catch_up(self.cfg(folder), is_cancelled=lambda: True)


if __name__ == '__main__':
    unittest.main()
