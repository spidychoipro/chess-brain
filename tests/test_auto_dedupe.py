"""중복 대국 자동 정리 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, dedupe, pipeline

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}
PGN = ('[Event "Live Chess"]\n[Site "Chess.com"]\n[White "Me"]\n'
       '[Black "HumanA"]\n[Date "2026.12.19"]\n[Result "*"]\n\n'
       '1. e4 e5 2. Nf3 Nc6 *\n')


class AutoDedupeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()
        pipeline._auto_dedupe_checked = False

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def _make_duplicate(self):
        pipeline.ingest_pgn_text(PGN, 'human', CFG, opponent_type='human')
        conn = db.connect()
        row = conn.execute("SELECT * FROM games LIMIT 1").fetchone()
        cols = [d[0] for d in conn.execute(
            "SELECT * FROM games LIMIT 0").description]
        values = [row[c] for c in cols]
        values[cols.index('game_id')] = row['game_id'] + '-dup'
        conn.execute(
            f"INSERT INTO games ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})", values)
        conn.commit()

    def test_no_duplicate_no_backup(self):
        pipeline.ingest_pgn_text(PGN, 'human', CFG, opponent_type='human')
        result = dedupe.auto_merge_if_needed()
        self.assertTrue(result['skipped'])
        self.assertEqual(result['removed'], 0)
        backups = list(Path(db.db_path()).parent.glob('app-before-dedupe-*.db'))
        self.assertEqual(backups, [])

    def test_duplicate_merged_with_backup(self):
        self._make_duplicate()
        result = dedupe.auto_merge_if_needed()
        self.assertFalse(result['skipped'])
        self.assertEqual(result['removed'], 1)
        self.assertTrue(Path(result['backup']).exists())
        self.assertEqual(db.game_classification_counts()['total'], 1)

    def test_pipeline_first_sync_checks_existing(self):
        self._make_duplicate()
        result = pipeline._auto_dedupe({'new_games': 0, 'warnings': []})
        self.assertEqual(result['dedupe_removed'], 1)
        self._make_duplicate()
        result = pipeline._auto_dedupe({'new_games': 0, 'warnings': []})
        self.assertNotIn('dedupe_removed', result)
        result = pipeline._auto_dedupe({'new_games': 1, 'warnings': []})
        self.assertEqual(result['dedupe_removed'], 1)


if __name__ == '__main__':
    unittest.main()
