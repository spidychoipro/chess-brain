"""#170/#171/#172: 변종 필터, 취소 전파, 변경 없는 파일 건너뛰기."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, parser, pipeline, utils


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

    def test_standard_header_cannot_mask_other_variant_headers(self):
        cases = [
            '[Variant "Standard"]\n[Rules "atomic"]\n',
            '[Variant "Standard"]\n[GameType "kingofthehill"]\n',
            '[Variant "Standard, Crazyhouse"]\n',
            '[Event "Live Chess - Chess960"]\n[Variant "Standard"]\n',
            '[Rules "threecheck"]\n',
        ]
        for extra in cases:
            game = next(parser.iter_games(pgn(extra=extra)))
            self.assertFalse(parser.is_standard_game(game), extra)
        game = next(parser.iter_games(pgn(extra='[Variant "Standard"]\n[Rules "chess"]\n')))
        self.assertTrue(parser.is_standard_game(game))

    def test_same_placement_but_nonstandard_fen_state_skipped(self):
        board = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR'
        for fen in (f'{board} b KQkq - 0 1', f'{board} w - - 0 1',
                    f'{board} w KQkq - 1 1', f'{board} w KQkq e3 0 1'):
            game = next(parser.iter_games(pgn(extra=f'[SetUp "1"]\n[FEN "{fen}"]\n')))
            self.assertFalse(parser.is_standard_game(game), fen)

    def test_existing_variant_purged_without_reimport_and_no_orphans(self):
        text = pgn(variant='Atomic', extra='[Link "https://www.chess.com/game/live/123"]\n')
        with patch.object(pipeline.parser, 'is_standard_game', return_value=True):
            pipeline.ingest_pgn_text(text, 'human', self.cfg())
        conn = db.connect()
        try:
            gid = conn.execute('SELECT game_id FROM games').fetchone()['game_id']
            did = conn.execute('SELECT id FROM decisions WHERE game_id=?', (gid,)).fetchone()['id']
            conn.execute("INSERT INTO decision_labels(decision_id,label_type,label_key,created_at) VALUES(?,?,?,1)", (did, 'x', 'y'))
            mid = conn.execute(
                "INSERT INTO mistakes(fen,my_san,best_san,source_game_id,source,ply) VALUES(?,?,?,?,?,?)",
                ('fen', 'e4', 'd4', gid, 'human', 1)).lastrowid
            pid = conn.execute(
                "INSERT INTO problems(fen,target_san,source_game_id,source,ply,origin,mistake_id) VALUES(?,?,?,?,?,?,?)",
                ('fen', 'd4', gid, 'human', 1, 'mistake', mid)).lastrowid
            conn.execute("INSERT INTO review_events(item_type,item_id,source,grade,first_try,reviewed_at) VALUES('problem',?,'human',1,1,1)", (pid,))
            conn.execute("INSERT INTO review_events(item_type,item_id,source,grade,first_try,reviewed_at) VALUES('mistake',?,'human',1,1,1)", (mid,))
            conn.execute("INSERT INTO training_attempts(item_type,item_id,problem_id,mistake_id,created_at) VALUES('problem',?,?,?,1)", (pid, pid, mid))
            conn.execute("INSERT INTO engine_evaluations(game_id,decision_id,fen,created_at) VALUES(?,?,?,1)", (gid, did, 'fen'))
            conn.execute("INSERT INTO explorations(game_id,decision_id,start_fen,created_at) VALUES(?,?,?,1)", (gid, did, 'fen'))
            conn.commit()
        finally:
            conn.close()

        self.assertEqual(pipeline.purge_existing_variant_games(), 1)
        conn = db.connect()
        try:
            for table in ('games', 'decisions', 'decision_labels', 'mistakes', 'problems',
                          'review_events', 'training_attempts', 'engine_evaluations',
                          'explorations'):
                self.assertEqual(conn.execute(f'SELECT COUNT(*) c FROM {table}').fetchone()['c'], 0, table)
        finally:
            conn.close()
        # 헤더가 표준으로 바뀌어 다시 와도 Chess.com 링크 기준 제외 목록이 막는다.
        stats = pipeline.ingest_pgn_text(
            pgn(extra='[Link "https://www.chess.com/game/live/123"]\n'), 'human', self.cfg())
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

    def test_sync_purges_variants_once_per_sync(self):
        # #203: 파일마다 전체 DB 변종 정리를 반복하지 않는다.
        folder = self.root / 'pgn'
        folder.mkdir()
        (folder / 'a.pgn').write_text(pgn(), encoding='utf-8')
        (folder / 'b.pgn').write_text(pgn('1. d4 d5 2. c4 e6'), encoding='utf-8')
        (folder / 'c.pgn').write_text(pgn('1. c4 e5 2. Nc3 Nf6'), encoding='utf-8')
        with patch.object(pipeline, 'purge_existing_variant_games',
                          wraps=pipeline.purge_existing_variant_games) as purge:
            stats = pipeline.sync_local_folder(self.cfg(folder))
        self.assertEqual(purge.call_count, 1)
        self.assertEqual(stats['new_games'], 3)

    def test_add_problems_batch_counts_duplicates_like_add_problem(self):
        row = {'fen': 'fen', 'context_sans': '', 'target_san': 'e4',
               'source_game_id': 'g', 'source': 'human', 'ply': 1, 'origin': 'line'}
        self.assertEqual(db.add_problems_batch([row, dict(row)]), 2)
        conn = db.connect()
        try:
            self.assertEqual(
                conn.execute('SELECT COUNT(*) c FROM problems').fetchone()['c'], 1)
        finally:
            conn.close()

    def test_auto_catch_up_cancelled(self):
        folder = self.root / 'pgn'
        folder.mkdir()
        with self.assertRaises(InterruptedError):
            pipeline.auto_catch_up(self.cfg(folder), is_cancelled=lambda: True)


if __name__ == '__main__':
    unittest.main()
