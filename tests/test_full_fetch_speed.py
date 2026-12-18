"""chess.com 전체 확인 속도 (#209) 회귀 테스트."""
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess.pgn

from core import db, parser, pipeline


def pgn(link_id=1, white="Me", black="Other", extra=""):
    return (
        f'[Event "Live Chess"]\n[Site "Chess.com"]\n'
        f'[Link "https://www.chess.com/game/live/{link_id}"]\n'
        f'[White "{white}"]\n[Black "{black}"]\n[Date "2026.12.01"]\n'
        f'[Result "*"]\n{extra}\n1. e4 e5 2. Nf3 Nc6 *'
    )


class FullFetchSpeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch("core.utils.project_root", return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def cfg(self, folder=None, username="Me"):
        return {
            "chesscom": {"username": username, "fallback_color": "white",
                         "auto_fetch": False},
            "local": {"pgn_folder": str(folder or self.root / "pgn")},
            "rclone": {"binary": "", "config": "", "remote": "", "mount_point": ""},
            "stockfish": {"path": "", "depth": 12},
        }

    def test_game_id_from_headers_matches_full_parse(self):
        text = pgn(42)
        game = chess.pgn.read_game(io.StringIO(text))
        headers = chess.pgn.read_game(
            io.StringIO(text), Visitor=chess.pgn.HeadersBuilder)
        self.assertEqual(parser.game_id_from_headers(headers), parser.game_id(game))
        # Link 없는 게임은 헤더만으로 확정할 수 없다.
        plain = '[White "Me"]\n[Black "Other"]\n\n1. e4 e5 *'
        headers = chess.pgn.read_game(
            io.StringIO(plain), Visitor=chess.pgn.HeadersBuilder)
        self.assertIsNone(parser.game_id_from_headers(headers))

    def test_canonical_games_fast_skipped_on_reingest(self):
        folder = self.root / "pgn"
        (folder / "Human").mkdir(parents=True)
        text = "\n\n".join(pgn(i) for i in range(5))
        (folder / "Human" / "a.pgn").write_text(text, encoding="utf-8")
        first = pipeline.sync_local_folder(self.cfg(folder))
        self.assertEqual(first["new_games"], 5)
        # 파일이 다시 쓰인 상황(전체 확인): 본문 파싱 없이 건너뛰어야 한다.
        path = folder / "Human" / "a.pgn"
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with patch.object(pipeline.parser, "extract_user_lines",
                          side_effect=AssertionError("추출하면 안 됨")):
            second = pipeline.sync_local_folder(self.cfg(folder))
        self.assertEqual(second["games"], 5)
        self.assertEqual(second["new_games"], 0)
        self.assertEqual(second["errors"], 0)

    def test_variant_still_excluded_after_fast_path(self):
        text = pgn(7, extra='[Variant "Atomic"]\n')
        stats = pipeline.ingest_pgn_text(text, "human", self.cfg())
        self.assertEqual(stats["skipped_variant"], 1)
        self.assertEqual(stats["new_games"], 0)

    def test_username_mismatch_not_fast_skipped(self):
        folder = self.root / "pgn"
        (folder / "Human").mkdir(parents=True)
        (folder / "Human" / "a.pgn").write_text(pgn(9), encoding="utf-8")
        pipeline.sync_local_folder(self.cfg(folder))
        path = folder / "Human" / "a.pgn"
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        # 아이디가 바뀌면 빠른 건너뛰기로 오류를 숨기지 않는다.
        result = pipeline.sync_local_folder(self.cfg(folder, username="SomeoneElse"))
        self.assertEqual(result["errors"], 1)

    def test_batch_import_signatures_roundtrip(self):
        db.mark_import_files({"local:a": "1:2", "local:b": "3:4"})
        sigs = db.import_file_signatures()
        self.assertEqual(sigs["local:a"], "1:2")
        self.assertEqual(sigs["local:b"], "3:4")


if __name__ == "__main__":
    unittest.main()
