"""빈 games 행(껍데기) 정리와 헤더 False 접두사 회귀 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, dedupe, pipeline

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}

REAL_PGN = ('[Event "Live Chess"]\n[Site "Chess.com"]\n[White "Me"]\n'
            '[Black "Opp"]\n[Date "2026.12.19"]\n[Result "1-0"]\n\n'
            '1. e4 e5 2. Nf3 Nc6 1-0\n')


class EmptyGameShellTests(unittest.TestCase):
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

    def _insert_shell(self, gid, **overrides):
        cols = {'game_id': gid, 'source': 'human'}
        cols.update(overrides)
        conn = db.connect()
        try:
            names = ','.join(cols)
            marks = ','.join('?' for _ in cols)
            conn.execute(
                f"INSERT INTO games ({names}) VALUES ({marks})",
                tuple(cols.values()))
            conn.commit()
        finally:
            conn.close()

    def test_purge_removes_only_identity_less_shells(self):
        pipeline.ingest_pgn_text(REAL_PGN, 'human', CFG,
                                 opponent_type='human')
        self._insert_shell('shell1')
        self._insert_shell('shell2')
        # pgn_text에 헤더가 있으면 지우지 않고 신원을 복구한다.
        self._insert_shell(
            'recoverable',
            pgn_text='[White "Me"]\n[Black "Botty"]\n'
                     '[Date "2026.12.01"]\n[Result "0-1"]\n\n1. e4 e5 0-1\n')
        # 수순만 있는 행은 실제 대국일 수 있어 남긴다.
        self._insert_shell('moves-only', pgn_text='1. e4 e5 *\n')
        removed = db.purge_empty_game_shells()
        self.assertEqual(removed, 2)
        counts = db.game_classification_counts()
        self.assertEqual(counts['total'], 3)
        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT white_name, black_name FROM games "
                "WHERE game_id='recoverable'").fetchone()
        finally:
            conn.close()
        self.assertEqual((row[0], row[1]), ('Me', 'Botty'))

    def test_purge_keeps_explicit_classification_and_refs(self):
        self._insert_shell('classified')
        db.record_game_classification('classified', 'bot', 'test')
        self._insert_shell('with-problem')
        conn = db.connect()
        try:
            conn.execute(
                "INSERT INTO problems (fen, target_san, source, origin, "
                "source_game_id) VALUES ('fen', 'e4', 'human', 'line', "
                "'with-problem')")
            conn.commit()
        finally:
            conn.close()
        # 명시 분류 행은 남고, 문제만 연결된 껍데기는 문제가 보존된 채 지워진다.
        self.assertEqual(db.purge_empty_game_shells(), 1)
        self.assertEqual(db.game_classification_counts()['total'], 1)

    def test_ingest_skips_empty_chunks_but_keeps_zero_move_game(self):
        empty = '[White ""]\n[Black ""]\n[Result ""]\n[Date ""]\n\n*\n'
        stats = pipeline.ingest_pgn_text(empty + '\n' + REAL_PGN,
                                         'human', CFG,
                                         opponent_type='human')
        self.assertEqual(stats['games'], 1)
        self.assertEqual(db.game_classification_counts()['total'], 1)
        # 선수/날짜가 있는 0수 대국은 실제 대국이라 남긴다.
        zero = ('[Event "Live Chess"]\n[White "Me"]\n[Black "Opp"]\n'
                '[Date "2026.12.20"]\n[Result "*"]\n\n*\n')
        pipeline.ingest_pgn_text(zero, 'human', CFG,
                                 opponent_type='human')
        self.assertEqual(db.game_classification_counts()['total'], 2)

    def test_dedupe_purges_shells(self):
        pipeline.ingest_pgn_text(REAL_PGN, 'human', CFG,
                                 opponent_type='human')
        self._insert_shell('shell1')
        result = dedupe.merge_duplicate_games()
        self.assertEqual(result['empty_removed'], 1)
        self.assertEqual(result['counts']['total'], 1)
        self.assertEqual(result['counts']['unknown'], 0)

    def test_header_prefix_ignores_bool(self):
        # 새로고침 버튼 clicked(bool)가 접두사로 새면 "False"가 붙는다.
        src = (Path(__file__).resolve().parent.parent
               / 'ui' / 'main.py').read_text(encoding='utf-8')
        self.assertNotIn(
            'self.btn_refresh.clicked.connect(self._refresh_all)', src)
        self.assertIn('isinstance(prefix, str)', src)


if __name__ == '__main__':
    unittest.main()


class ShellWithProblemsTests(unittest.TestCase):
    setUp = EmptyGameShellTests.setUp
    tearDown = EmptyGameShellTests.tearDown
    _insert_shell = EmptyGameShellTests._insert_shell
    def test_shell_with_only_problems_purged_problems_kept(self):
        self._insert_shell('shell-problems')
        conn = db.connect()
        try:
            for i in range(3):
                conn.execute(
                    "INSERT INTO problems (fen, target_san, source_game_id,"
                    " source, origin) VALUES (?,?,?,?,?)",
                    (f'8/8/8/8/8/8/8/4K2k w - - 0 {i}', 'Ke2',
                     'shell-problems', 'human', 'line'))
            conn.commit()
        finally:
            conn.close()
        removed = db.purge_empty_game_shells()
        self.assertEqual(removed, 1)
        conn = db.connect()
        try:
            rows = conn.execute(
                "SELECT source_game_id, target_san FROM problems").fetchall()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(r[0] == '' for r in rows))
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM games WHERE game_id='shell-problems'"
            ).fetchone())
        finally:
            conn.close()
