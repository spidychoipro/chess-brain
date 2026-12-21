"""중복 다운로드 파일 정리 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, dedupe


class DuplicateDownloadFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        self.downloads = self.root / 'data' / 'chesscom-downloads'
        (self.downloads / 'imported').mkdir(parents=True)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_removes_hash_duplicates_keeps_imported_representative(self):
        content = b'[Event "x"]\n\n1. e4 e5 *\n'
        kept = self.downloads / 'imported' / 'games.pgn'
        kept.write_bytes(content)
        dup1 = self.downloads / 'games.pgn'
        dup1.write_bytes(content)
        dup2 = self.downloads / 'imported' / 'games-123.pgn'
        dup2.write_bytes(content)
        other = self.downloads / 'imported' / 'other.pgn'
        other.write_bytes(b'[Event "y"]\n\n1. d4 d5 *\n')
        zip_dup = self.downloads / 'games.zip'
        zip_dup.write_bytes(b'PK-fake')
        zip_kept = self.downloads / 'imported' / 'games.zip'
        zip_kept.write_bytes(b'PK-fake')
        ignored = self.downloads / 'notes.txt'
        ignored.write_bytes(content)

        result = dedupe.cleanup_duplicate_download_files(self.downloads)

        self.assertEqual(result['groups'], 2)
        self.assertEqual(result['removed'], 3)
        self.assertEqual(result['bytes_removed'],
                         len(content) * 2 + len(b'PK-fake'))
        self.assertEqual(result['failed'], 0)
        self.assertTrue(kept.exists())
        self.assertTrue(zip_kept.exists())
        self.assertTrue(other.exists())
        self.assertTrue(ignored.exists())
        self.assertFalse(dup1.exists())
        self.assertFalse(dup2.exists())
        self.assertFalse(zip_dup.exists())

    def test_no_duplicates_and_missing_dir_are_safe(self):
        (self.downloads / 'imported' / 'a.pgn').write_bytes(b'a')
        result = dedupe.cleanup_duplicate_download_files(self.downloads)
        self.assertEqual((result['removed'], result['groups']), (0, 0))
        missing = dedupe.cleanup_duplicate_download_files(
            self.root / 'nope')
        self.assertEqual(missing['removed'], 0)

    def test_cancel_stops_before_deleting(self):
        content = b'same'
        (self.downloads / 'imported' / 'a.pgn').write_bytes(content)
        dup = self.downloads / 'a.pgn'
        dup.write_bytes(content)
        result = dedupe.cleanup_duplicate_download_files(
            self.downloads, is_cancelled=lambda: True)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['removed'], 0)
        self.assertTrue(dup.exists())

    def test_merge_duplicate_games_also_cleans_files(self):
        db.init_db()
        content = b'[Event "x"]\n\n1. e4 e5 *\n'
        kept = self.downloads / 'imported' / 'games.pgn'
        kept.write_bytes(content)
        dup = self.downloads / 'games.pgn'
        dup.write_bytes(content)
        seen = []
        result = dedupe.merge_duplicate_games(on_progress=seen.append)
        self.assertEqual(result['duplicate_files_removed'], 1)
        self.assertEqual(result['duplicate_files_bytes'], len(content))
        self.assertTrue(kept.exists())
        self.assertFalse(dup.exists())
        self.assertTrue(any('중복 다운로드 파일' in str(s) for s in seen))


if __name__ == '__main__':
    unittest.main()
