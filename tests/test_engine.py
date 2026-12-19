"""Engine path resolution and cache tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, engine


class EngineResolveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        bundled = self.root / "engines" / "stockfish"
        bundled.mkdir(parents=True)
        self.exe = bundled / "stockfish-windows-x86-64-universal.exe"
        self.exe.write_bytes(b"stub")

    def tearDown(self):
        self.temp.cleanup()

    def _patched(self):
        return (
            patch.object(engine, "_app_dirs", return_value=[str(self.root)]),
            patch.object(engine, "_common_dirs", return_value=[]),
            patch.object(engine.shutil, "which", return_value=None),
        )

    def test_finds_bundled_engine_one_level_down(self):
        a, b, c = self._patched()
        with a, b, c:
            self.assertEqual(engine.find_stockfish(fast=True), str(self.exe))

    def test_empty_config_falls_back_to_bundled(self):
        a, b, c = self._patched()
        with a, b, c:
            self.assertEqual(engine.resolve_engine_path(""), str(self.exe))

    def test_stale_config_falls_back_to_bundled(self):
        a, b, c = self._patched()
        with a, b, c:
            stale = str(self.root / "old-pc" / "stockfish.exe")
            self.assertEqual(engine.resolve_engine_path(stale), str(self.exe))

    def test_valid_absolute_path_is_kept(self):
        self.assertTrue(engine.engine_available(str(self.exe)))
        self.assertEqual(engine.resolve_engine_path(str(self.exe)), str(self.exe))

    def test_relative_path_resolves_from_app_root(self):
        a, b, c = self._patched()
        rel = os.path.join("engines", "stockfish", self.exe.name)
        with a, b, c, patch("core.utils.project_root", return_value=self.root):
            self.assertEqual(engine.resolve_engine_path(rel), str(self.exe.resolve()))


class EngineCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch("core.utils.project_root", return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_cache_hit_and_miss_by_depth(self):
        key = "k1"
        db.put_engine_cache(
            key,
            fen="fen1",
            engine_name="stockfish",
            engine_version="sf",
            depth=10,
            multipv=1,
            options_hash="h",
            payload={"best": "e4"},
        )
        self.assertEqual(db.get_engine_cache(key), {"best": "e4"})
        key2 = "k2"
        db.put_engine_cache(
            key2,
            fen="fen1",
            engine_name="stockfish",
            engine_version="sf",
            depth=12,
            multipv=1,
            options_hash="h",
            payload={"best": "d4"},
        )
        self.assertIsNone(db.get_engine_cache("missing"))
        self.assertEqual(db.get_engine_cache(key2), {"best": "d4"})


class EngineConsoleWindowTests(unittest.TestCase):
    """#240: 분석 시 Stockfish 터미널 창이 열리면 안 된다."""

    def test_windows_engine_starts_without_console_window(self):
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "stockfish.exe"
            exe.write_bytes(b"stub")
            fake = MagicMock()
            fake.id = {}
            with patch.object(engine.os, "name", "nt"), \
                    patch.object(engine.subprocess, "CREATE_NO_WINDOW",
                                 0x08000000, create=True), \
                    patch.object(engine.chess.engine.SimpleEngine,
                                 "popen_uci", return_value=fake) as popen:
                with engine.Stockfish(str(exe)):
                    pass
            kw = popen.call_args.kwargs
            self.assertTrue(kw["creationflags"] & 0x08000000)

    def test_non_windows_engine_kwargs_empty(self):
        with patch.object(engine.os, "name", "posix"):
            self.assertEqual(engine.engine_popen_kwargs(), {})


if __name__ == "__main__":
    unittest.main()
