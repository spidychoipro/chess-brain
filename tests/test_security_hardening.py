"""보안 하드닝 회귀 테스트.

1. CDP ws URL 검증/target 인코딩/로그인 대기 자동 종료
2. Stockfish 자동 탐색 신뢰 경계 + 번들 해시 재검증
3. 가져온 PGN의 위조 Link로 기존 대국 삭제/제외 오염 차단
4. ZIP/PGN/HTTP 입력 크기 상한
"""
from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import db, engine, history_download, limits, pipeline

CFG = {"chesscom": {"username": "me", "fallback_color": "white"}}

REAL_PGN = """[Event "Live Chess"]
[Site "Chess.com"]
[Date "2026.12.01"]
[White "me"]
[Black "other"]
[Result "1-0"]
[Link "https://www.chess.com/game/live/123456789"]

1. e4 e5 2. Nf3 Nc6 1-0
"""

# 같은 Chess.com ID를 주장하지만 변종으로 위조한 PGN.
FORGED_VARIANT_PGN = """[Event "Live Chess - Atomic"]
[Site "Chess.com"]
[Date "2026.12.01"]
[White "me"]
[Black "other"]
[Result "1-0"]
[Variant "Atomic"]
[Link "https://www.chess.com/game/live/123456789"]

1. e4 e5 2. Nf3 Nc6 1-0
"""


class CdpValidationTests(unittest.TestCase):
    def test_rejects_remote_ws_url(self):
        for url in (
            "ws://evil.example.com:9222/devtools/page/ABC",
            "ws://192.168.0.10:9222/devtools/page/ABC",
            "wss://127.0.0.1:9222/devtools/page/ABC",
            "ws://127.0.0.1:9222/other/ABC",
            "ws://user@127.0.0.1:9222/devtools/page/ABC",
            "",
        ):
            with self.assertRaises(history_download.HistoryDownloadError):
                history_download._validate_cdp_ws_url(url)

    def test_accepts_loopback_and_checks_port(self):
        url = "ws://127.0.0.1:9222/devtools/page/ABC"
        self.assertEqual(
            history_download._validate_cdp_ws_url(url, expected_port=9222),
            url)
        with self.assertRaises(history_download.HistoryDownloadError):
            history_download._validate_cdp_ws_url(url, expected_port=1234)

    def test_choose_page_target_skips_remote(self):
        targets = [
            {"type": "page", "id": "1", "url": "https://www.chess.com/x",
             "webSocketDebuggerUrl": "ws://evil.example.com:9/devtools/page/1"},
            {"type": "page", "id": "2", "url": "about:blank",
             "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/2"},
        ]
        chosen = history_download._choose_page_target(targets)
        self.assertEqual(chosen["id"], "2")

    def test_target_id_is_url_encoded(self):
        driver = history_download.CdpHistoryDriver({})
        keep = {"id": "keep", "type": "page"}
        targets = [keep, {"id": "../../json/new?x=1", "type": "page"}]
        seen = {}

        def fake_urlopen(url, timeout=0):
            seen["url"] = url
            return io.BytesIO(b"")

        with patch.object(history_download.urllib.request, "urlopen",
                          fake_urlopen):
            driver._close_blank_tabs(9222, targets, keep=keep)
        self.assertIn("/json/close/..%2F..%2Fjson%2Fnew%3Fx%3D1", seen["url"])

    def test_login_wait_close_scheduled_and_cancelled_on_reuse(self):
        driver = history_download.CdpHistoryDriver({})
        driver.ws_url = "ws://127.0.0.1:9222/devtools/page/ABC"
        with patch.object(history_download.threading, "Timer") as timer_cls:
            timer = timer_cls.return_value
            driver.close(keep_open=True)
            timer_cls.assert_called_once()
            self.assertEqual(
                timer_cls.call_args.args[0],
                history_download.LOGIN_WAIT_TIMEOUT_SECONDS)
            timer.start.assert_called_once()
            # 새 실행이 열면 자동 종료 타이머가 취소돼야 한다.
            with patch.object(history_download, "find_browser",
                              return_value=""):
                with self.assertRaises(
                        history_download.HistoryDownloadError):
                    driver.open("https://www.chess.com/member/me/games")
            timer.cancel.assert_called_once()

    def test_browser_launch_binds_loopback(self):
        source = Path(history_download.__file__).read_text(encoding="utf-8")
        self.assertIn('"--remote-debugging-address=127.0.0.1"', source)


class EngineTrustTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def _bundled(self, marker_content=None, exe_bytes=b"stub"):
        folder = self.root / "engines" / "stockfish"
        folder.mkdir(parents=True, exist_ok=True)
        exe = folder / engine.PINNED_BUNDLED_EXE
        exe.write_bytes(exe_bytes)
        if marker_content is not None:
            marker = folder / (
                f".verified-{engine.PINNED_BUNDLED_TAG}-"
                f"{engine.PINNED_BUNDLED_ZIP_SHA256}")
            marker.write_text(marker_content, encoding="ascii")
        return exe

    def test_bundled_hash_mismatch_blocks_execution(self):
        exe = self._bundled("exe_sha256=" + "0" * 64)
        self.assertIsNotNone(engine.verify_bundled_engine(str(exe)))
        with patch.object(engine.chess.engine.SimpleEngine, "popen_uci") as popen:
            with self.assertRaises(engine.EngineStartError):
                with engine.Stockfish(str(exe)):
                    pass
            popen.assert_not_called()

    def test_bundled_without_marker_blocked(self):
        exe = self._bundled(marker_content=None)
        self.assertIsNotNone(engine.verify_bundled_engine(str(exe)))

    def test_bundled_legacy_empty_marker_blocked(self):
        exe = self._bundled(marker_content="")
        self.assertIsNotNone(engine.verify_bundled_engine(str(exe)))

    def test_bundled_verified_hash_passes(self):
        exe = self._bundled(
            "exe_sha256=" + hashlib.sha256(b"stub").hexdigest())
        self.assertIsNone(engine.verify_bundled_engine(str(exe)))

    def test_unverified_bundled_not_auto_found(self):
        exe = self._bundled(marker_content=None)
        with patch.object(engine, "_app_dirs", return_value=[str(self.root)]), \
                patch.object(engine, "_common_dirs", return_value=[]), \
                patch.object(engine.shutil, "which", return_value=None), \
                patch("core.utils.project_root", return_value=self.root):
            self.assertIsNone(engine.find_stockfish(fast=True))
        self.assertTrue(exe.exists())

    def test_common_dirs_exclude_drop_folders(self):
        with patch.dict(os.environ, {
                "USERPROFILE": str(self.root),
                "LOCALAPPDATA": str(self.root / "Local")}):
            for name in ("Downloads", "Desktop", "Documents", "Projects"):
                (self.root / name).mkdir(exist_ok=True)
            dirs = engine._common_dirs()
        for d in dirs:
            for name in ("Downloads", "Desktop", "Documents", "Projects"):
                self.assertNotIn(name, d)

    def test_which_in_downloads_ignored(self):
        downloads = self.root / "Downloads"
        downloads.mkdir()
        exe = downloads / "stockfish.exe"
        exe.write_bytes(b"stub")
        with patch.dict(os.environ, {"USERPROFILE": str(self.root)}), \
                patch.object(engine, "_app_dirs", return_value=[]), \
                patch.object(engine, "_common_dirs", return_value=[]), \
                patch.object(engine.shutil, "which", return_value=str(exe)), \
                patch("core.utils.project_root",
                      return_value=self.root / "app"):
            self.assertIsNone(engine.find_stockfish(fast=True))

    def test_relative_config_path_not_resolved_from_cwd(self):
        exe = self.root / "stockfish.exe"
        exe.write_bytes(b"stub")
        old_cwd = os.getcwd()
        os.chdir(self.root)
        try:
            with patch.object(engine, "find_stockfish", return_value=None), \
                    patch("core.utils.project_root",
                          return_value=self.root / "app"):
                self.assertEqual(
                    engine.resolve_engine_path("stockfish.exe"), "")
        finally:
            os.chdir(old_cwd)

    def test_explicit_path_in_downloads_still_allowed(self):
        # 사용자가 직접 선택한 경로는 자동 탐색 제외와 무관하게 쓴다.
        downloads = self.root / "Downloads"
        downloads.mkdir()
        exe = downloads / "stockfish.exe"
        exe.write_bytes(b"stub")
        self.assertEqual(engine.resolve_engine_path(str(exe)), str(exe))
        self.assertIsNone(engine.verify_bundled_engine(str(exe)))


class ForgedPgnTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch("core.utils.project_root", return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_untrusted_variant_cannot_delete_existing_game(self):
        stats = pipeline.ingest_pgn_text(REAL_PGN, "human", CFG)
        self.assertEqual(stats["new_games"], 1)
        self.assertEqual(db.game_count() if hasattr(db, "game_count")
                         else len(db.canonical_game_ids()), 1)

        forged = pipeline.ingest_pgn_text(FORGED_VARIANT_PGN, "human", CFG)
        self.assertEqual(forged["skipped_variant"], 1)
        self.assertEqual(forged["purged_variant"], 0)
        # 기존 대국이 그대로 있고, 제외 기록으로 오염되지 않았다.
        self.assertEqual(len(db.canonical_game_ids()), 1)
        self.assertEqual(db.excluded_game_ids(), set())

        # 이후 공식 경로로 같은 대국이 다시 와도 정상 처리된다.
        again = pipeline.ingest_pgn_text(
            REAL_PGN, "human", CFG, trusted_official=True)
        self.assertEqual(again["games"], 1)
        self.assertEqual(len(db.canonical_game_ids()), 1)

    def test_untrusted_variant_does_not_poison_future_import(self):
        pipeline.ingest_pgn_text(FORGED_VARIANT_PGN, "human", CFG)
        self.assertEqual(db.excluded_game_ids(), set())
        stats = pipeline.ingest_pgn_text(REAL_PGN, "human", CFG)
        self.assertEqual(stats["new_games"], 1)

    def test_trusted_variant_still_purges(self):
        pipeline.ingest_pgn_text(REAL_PGN, "human", CFG)
        stats = pipeline.ingest_pgn_text(
            FORGED_VARIANT_PGN, "human", CFG, trusted_official=True)
        self.assertEqual(stats["purged_variant"], 1)
        self.assertEqual(len(db.canonical_game_ids()), 0)
        self.assertTrue(db.excluded_game_ids())


class InputLimitTests(unittest.TestCase):
    def test_read_stream_capped(self):
        with self.assertRaises(limits.InputTooLargeError):
            limits.read_stream_capped(io.BytesIO(b"x" * 100), 10, "테스트")
        self.assertEqual(
            limits.read_stream_capped(io.BytesIO(b"x" * 10), 10, "테스트"),
            b"x" * 10)

    def test_declared_content_length_checked_first(self):
        stream = io.BytesIO(b"x")
        stream.headers = {"Content-Length": str(limits.MAX_HTTP_BYTES + 1)}
        with self.assertRaises(limits.InputTooLargeError):
            limits.read_stream_capped(stream, limits.MAX_HTTP_BYTES, "응답")

    def test_zip_entry_declared_size_checked_before_read(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.pgn", "x" * (2 * limits.MiB))
        buf.seek(0)
        with zipfile.ZipFile(buf) as zf, \
                patch.object(limits, "MAX_ZIP_ENTRY_BYTES", limits.MiB):
            with self.assertRaises(limits.InputTooLargeError):
                limits.pgn_zip_entries(zf)

    def test_zip_entry_streaming_cap(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("a.pgn", "x" * 100000)
        buf.seek(0)
        with zipfile.ZipFile(buf) as zf:
            info = zf.infolist()[0]
            with patch.object(limits, "MAX_ZIP_ENTRY_BYTES", 1000):
                with self.assertRaises(limits.InputTooLargeError):
                    limits.read_zip_entry_text(zf, info)

    def test_import_download_file_rejects_oversized_zip_entry(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "games.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("big.pgn", "x" * (2 * limits.MiB))
            with patch.object(limits, "MAX_ZIP_ENTRY_BYTES", limits.MiB):
                with self.assertRaises(
                        history_download.HistoryDownloadError):
                    history_download.import_download_file(path, CFG)

    def test_import_download_file_rejects_oversized_pgn(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "games.pgn"
            path.write_bytes(b"x" * (2 * limits.MiB))
            with patch.object(limits, "MAX_PGN_BYTES", limits.MiB):
                with self.assertRaises(
                        history_download.HistoryDownloadError):
                    history_download.import_download_file(path, CFG)

    def test_ingest_rejects_oversized_text(self):
        with patch.object(limits, "MAX_PGN_BYTES", 10):
            with self.assertRaises(limits.InputTooLargeError):
                pipeline.ingest_pgn_text(REAL_PGN, "human", CFG)

    def test_header_shape_limits(self):
        self.assertTrue(limits.header_shape_ok({"White": "me"}))
        self.assertFalse(limits.header_shape_ok(
            {"White": "x" * (limits.MAX_HEADER_VALUE_CHARS + 1)}))
        self.assertFalse(limits.header_shape_ok(
            {f"K{i}": "v" for i in range(limits.MAX_HEADER_COUNT + 1)}))

    def test_http_clients_use_capped_read(self):
        from core import bot_sync, chesscom, update

        for module in (bot_sync, chesscom, update):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertIn("read_stream_capped", source, module.__name__)
            self.assertNotIn("resp.read()", source, module.__name__)
            self.assertNotIn("response.read()", source, module.__name__)


if __name__ == "__main__":
    unittest.main()
