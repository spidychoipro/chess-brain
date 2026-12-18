import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess

from core import config as cfg_mod, db, pipeline
from core.engine import MistakeResult


class Audit174177Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"CHESS_BRAIN_DATA_DIR": self.tmp.name})
        self.env.start()
        # data_dir may not use env; patch db_path/config paths directly
        self.db_patch = patch.object(db, "db_path", lambda: Path(self.tmp.name) / "app.db")
        self.db_patch.start()
        db.init_db()

    def tearDown(self):
        self.db_patch.stop(); self.env.stop(); self.tmp.cleanup()

    def test_cache_second_call_hits(self):
        calls = {"n": 0}
        def fake(*a, **k):
            calls["n"] += 1
            k["on_evaluation"](1.5)
            return MistakeResult(0.0, -1.5, 1.5, "Nf3", "e4")
        sf = type("SF", (), {"engine_name": "Stockfish 17", "engine_version": "17", "threads": 1, "hash_mb": 16})()
        with patch.object(pipeline.engine_mod, "find_mistake", fake):
            r1, hit1 = pipeline._find_mistake_cached(sf, "stockfish", chess.STARTING_FEN, "e2e4", threshold=.8, depth=12, skip_lost=True)
            losses=[]
            r2, hit2 = pipeline._find_mistake_cached(sf, "stockfish", chess.STARTING_FEN, "e2e4", threshold=.8, depth=12, skip_lost=True, on_evaluation=losses.append)
        self.assertFalse(hit1); self.assertTrue(hit2); self.assertEqual(calls["n"], 1)
        self.assertEqual(r2.best_san, "Nf3"); self.assertEqual(losses, [1.5])

    def test_canonical_date_context_and_training_attempt(self):
        pgn = '[White "me"]\n[Black "opp"]\n[WhiteElo "500"]\n[BlackElo "700"]\n[Opening "Reti"]\n[ECO "A04"]\n[UTCDate "2020.01.02"]\n[UTCTime "03:04:05"]\n[Result "*"]\n\n1. Nf3 {[%clk 0:02:59]} d5 *\n'
        pipeline.ingest_pgn_text(pgn, "human", {"chesscom": {"username": "me"}})
        conn = db.connect()
        game = dict(conn.execute("SELECT * FROM games").fetchone())
        dec = dict(conn.execute("SELECT * FROM decisions").fetchone())
        conn.close()
        self.assertEqual(game["white_elo"], 500); self.assertEqual(game["opening"], "Reti")
        self.assertTrue(game["content_hash"])
        self.assertEqual(dec["created_at"], db.parse_game_timestamp({"UTCDate":"2020.01.02","UTCTime":"03:04:05"}))
        self.assertEqual(dec["clock_seconds"], 179.0); self.assertEqual(dec["phase"], "opening")
        aid = db.save_training_attempt(item_type="problem", item_id=3, attempts=2, hint_used=True, grade="retry")
        rows = db.list_training_attempts("problem", 3)
        self.assertEqual(rows[0]["id"], aid); self.assertEqual(rows[0]["hint_used"], 1)

    def test_config_atomic_and_corrupt_backup(self):
        cfg_path = Path(self.tmp.name) / "config.json"
        with patch.object(cfg_mod, "config_path", lambda: cfg_path):
            cfg_mod.save_config({"x": 1})
            self.assertEqual(json.loads(cfg_path.read_text())["x"], 1)
            cfg_path.write_text("{broken", encoding="utf-8")
            loaded = cfg_mod.load_config()
            self.assertIn("chesscom", loaded)
            self.assertTrue(cfg_mod.LAST_LOAD_WARNING)
            self.assertTrue(list(Path(self.tmp.name).glob("config.corrupt-*.json")))


if __name__ == "__main__":
    unittest.main()
