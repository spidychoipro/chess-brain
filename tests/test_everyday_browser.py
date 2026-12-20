"""평소 브라우저로 가져오기: URL, 파일 필터, 폴더 감시, 유저스크립트."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from core import everyday_browser

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / everyday_browser.USERSCRIPT_REL

CHESSCOM_PGN = (
    '[Event "Live Chess"]\n[Site "Chess.com"]\n'
    '[White "spidychoi"]\n[Black "bot"]\n'
    '[Link "https://www.chess.com/game/computer/123"]\n\n1. e4 e5 *\n'
)


class GamesUrlTest(unittest.TestCase):
    def test_url(self):
        self.assertEqual(
            everyday_browser.games_url("spidychoi"),
            "https://www.chess.com/member/spidychoi/games")

    def test_bad_username_rejected(self):
        for bad in ("", "a/b", "a b", "../x", "a?b"):
            with self.assertRaises(ValueError):
                everyday_browser.games_url(bad)


class CandidateNameTest(unittest.TestCase):
    def test_candidates(self):
        self.assertTrue(everyday_browser.is_candidate_name("games.pgn"))
        self.assertTrue(everyday_browser.is_candidate_name("GAMES.ZIP"))
        self.assertFalse(everyday_browser.is_candidate_name("games.pgn.crdownload"))
        self.assertFalse(everyday_browser.is_candidate_name("photo.png"))
        self.assertFalse(everyday_browser.is_candidate_name("games.part"))


class LooksLikeChesscomTest(unittest.TestCase):
    def test_pgn_and_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            good = folder / "a.pgn"
            good.write_text(CHESSCOM_PGN, encoding="utf-8")
            bad = folder / "b.pgn"
            bad.write_text('[Event "OTB"]\n\n1. d4 d5 *\n', encoding="utf-8")
            zipped = folder / "c.zip"
            with zipfile.ZipFile(zipped, "w") as zf:
                zf.writestr("games.pgn", CHESSCOM_PGN)
            self.assertTrue(everyday_browser.looks_like_chesscom_download(good))
            self.assertFalse(everyday_browser.looks_like_chesscom_download(bad))
            self.assertTrue(everyday_browser.looks_like_chesscom_download(zipped))


class WatchTest(unittest.TestCase):
    def _cfg(self):
        return {"chesscom": {"username": "spidychoi"}}

    def test_opens_default_browser_and_imports_new_file_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            old = folder / "old.pgn"
            old.write_text(CHESSCOM_PGN, encoding="utf-8")
            opened = []
            imported = []
            ticks = {"t": 0.0}

            def clock():
                return ticks["t"]

            def sleep(sec):
                ticks["t"] += sec
                if ticks["t"] == 2.0:
                    (folder / "new.pgn").write_text(
                        CHESSCOM_PGN, encoding="utf-8")
                    (folder / "unrelated.pgn").write_text(
                        '[Event "OTB"]\n\n1. d4 d5 *\n', encoding="utf-8")

            def import_file(path):
                imported.append(path.name)
                return {"games": 1, "new_games": 1, "bot_games": 1}

            result = everyday_browser.open_and_watch(
                self._cfg(), download_dir=folder, timeout_sec=600,
                idle_sec=10, poll_sec=2.0,
                opener=opened.append, import_file=import_file,
                clock=clock, sleep=sleep)
            self.assertEqual(
                opened, ["https://www.chess.com/member/spidychoi/games"])
            self.assertEqual(imported, ["new.pgn"])
            self.assertTrue(result["ok"])
            self.assertTrue(result["complete"])
            self.assertEqual(result["files"], 1)
            self.assertEqual(result["new_games"], 1)

    def test_timeout_without_file_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            ticks = {"t": 0.0}
            result = everyday_browser.open_and_watch(
                self._cfg(), download_dir=Path(tmp), timeout_sec=10,
                idle_sec=5, poll_sec=2.0, opener=lambda url: None,
                import_file=lambda path: {},
                clock=lambda: ticks["t"],
                sleep=lambda sec: ticks.__setitem__("t", ticks["t"] + sec))
            self.assertFalse(result["ok"])
            self.assertIn("찾지 못했습니다", result["error"])

    def test_no_username(self):
        result = everyday_browser.open_and_watch(
            {"chesscom": {"username": ""}}, opener=lambda url: None)
        self.assertFalse(result["ok"])
        self.assertIn("아이디", result["error"])


class UserscriptTest(unittest.TestCase):
    def test_script_exists_and_no_cookie_access(self):
        self.assertTrue(SCRIPT.exists(), SCRIPT)
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("@match        https://www.chess.com/member/*/games*",
                      source)
        self.assertIn("chess-brain 전체 다운로드", source)
        self.assertIn("sessionStorage", source)
        self.assertNotIn("document.cookie", source)
        self.assertNotIn("GM_xmlhttpRequest", source)
        self.assertNotIn("fetch(", source)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_script_syntax(self):
        proc = subprocess.run(
            ["node", "--check", str(SCRIPT)],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
