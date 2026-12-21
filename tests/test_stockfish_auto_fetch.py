import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core import engine


class StockfishAutoFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "engines" / "stockfish"
        self.folder.mkdir(parents=True)
        self.exe = self.folder / engine.PINNED_BUNDLED_EXE
        self.exe.write_bytes(b"old-stub")
        # 구버전 빈 마커 (해시 기록 없음)
        self.marker = self.folder / (
            f".verified-{engine.PINNED_BUNDLED_TAG}-"
            f"{engine.PINNED_BUNDLED_ZIP_SHA256}")
        self.marker.write_text("", encoding="ascii")
        engine._ensure_failed_at.clear()

    def tearDown(self):
        self.temp.cleanup()

    def _fake_zip(self, exe_bytes=b"new-engine"):
        zip_path = self.root / "pinned.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(f"stockfish/{engine.PINNED_BUNDLED_EXE}", exe_bytes)
            zf.writestr("stockfish/Copying.txt", "GPL")
        return zip_path, hashlib.sha256(zip_path.read_bytes()).hexdigest()

    def test_empty_marker_auto_fetches_and_verifies(self):
        zip_path, zip_hash = self._fake_zip()

        def fake_download(dest):
            Path(dest).write_bytes(zip_path.read_bytes())

        with patch.object(engine, "PINNED_BUNDLED_ZIP_SHA256", zip_hash), \
                patch.object(engine, "_download_pinned_zip_to", fake_download):
            # 마커 파일명이 패치된 해시와 달라지므로 새 마커 기준으로 맞춘다
            self.marker.rename(self.folder / (
                f".verified-{engine.PINNED_BUNDLED_TAG}-{zip_hash}"))
            self.assertIsNone(engine.ensure_bundled_engine(str(self.exe)))
            self.assertEqual(self.exe.read_bytes(), b"new-engine")
            self.assertIsNone(engine.verify_bundled_engine(str(self.exe)))

    def test_resolve_empty_config_auto_fetches_bundled(self):
        zip_path, zip_hash = self._fake_zip()

        def fake_download(dest):
            Path(dest).write_bytes(zip_path.read_bytes())

        with patch.object(engine, "PINNED_BUNDLED_ZIP_SHA256", zip_hash), \
                patch.object(engine, "_download_pinned_zip_to", fake_download), \
                patch.object(engine, "find_stockfish", return_value=None), \
                patch("core.utils.project_root", return_value=self.root):
            self.marker.rename(self.folder / (
                f".verified-{engine.PINNED_BUNDLED_TAG}-{zip_hash}"))
            self.assertEqual(engine.resolve_engine_path(""), str(self.exe))

    def test_hash_mismatch_does_not_auto_fetch(self):
        self.marker.write_text("exe_sha256=" + "0" * 64, encoding="ascii")
        with patch.object(engine, "_download_pinned_zip_to") as download:
            self.assertIsNotNone(engine.ensure_bundled_engine(str(self.exe)))
            download.assert_not_called()
        self.assertEqual(self.exe.read_bytes(), b"old-stub")

    def test_bad_zip_checksum_blocks_install(self):
        zip_path, _ = self._fake_zip()

        def fake_download(dest):
            Path(dest).write_bytes(zip_path.read_bytes())

        with patch.object(engine, "_download_pinned_zip_to", fake_download):
            problem = engine.ensure_bundled_engine(str(self.exe))
        self.assertIsNotNone(problem)
        self.assertEqual(self.exe.read_bytes(), b"old-stub")


if __name__ == "__main__":
    unittest.main()
