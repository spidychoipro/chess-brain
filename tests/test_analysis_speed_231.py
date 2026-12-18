import os, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
import chess
from core import db, pipeline
from core.engine import MistakeResult, default_workers

class AnalysisSpeed231Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db_patch=patch.object(db,"db_path",lambda: Path(self.tmp.name)/"app.db")
        self.db_patch.start(); db.init_db(); pipeline._ENGINE_CACHE_MEMORY.clear()
    def tearDown(self):
        self.db_patch.stop(); self.tmp.cleanup(); pipeline._ENGINE_CACHE_MEMORY.clear()

    def test_cache_ignores_threads_and_fen_counters(self):
        calls={"n":0}
        def fake(*a,**k):
            calls["n"]+=1; k["on_evaluation"](1.5)
            if "on_candidates" in k: k["on_candidates"]([{"san":"Nf3","pawns_white":0.3,"mate":None}])
            return MistakeResult(0.0,-1.5,1.5,"Nf3","e4")
        sf1=type("SF",(),{"engine_name":"Stockfish 17","engine_version":"17","threads":1,"hash_mb":16})()
        sf2=type("SF",(),{"engine_name":"Stockfish 17","engine_version":"17","threads":8,"hash_mb":1024})()
        fen2=chess.STARTING_FEN.replace(" 0 1"," 7 42")
        with patch.object(pipeline.engine_mod,"find_mistake",fake):
            _,hit1=pipeline._find_mistake_cached(sf1,"stockfish",chess.STARTING_FEN,"e2e4",threshold=.8,depth=12,skip_lost=True)
            _,hit2=pipeline._find_mistake_cached(sf2,"stockfish",fen2,"e2e4",threshold=.8,depth=12,skip_lost=True)
        self.assertFalse(hit1); self.assertTrue(hit2); self.assertEqual(calls["n"],1)

    def test_eta_format(self):
        self.assertIn("예상 남은 시간", pipeline.format_eta(60,10,110))
        self.assertIn("10분", pipeline.format_eta(60,10,110))

    def test_default_workers_capped(self):
        self.assertGreaterEqual(default_workers(),1); self.assertLessEqual(default_workers(),4)

    def test_batch_save(self):
        conn=db.connect(); conn.execute("INSERT INTO games(game_id,source) VALUES('g','human')")
        conn.execute("INSERT INTO decisions(game_id,ply,side,move_san,fen_before,source,created_at) VALUES('g',1,'white','e4',?,'human',0)",(chess.STARTING_FEN,)); conn.commit(); conn.close()
        dec=db.get_decisions_map("g")[1]
        db.save_analysis_batch("g",[(1,0.5)],[{"decision_id":dec["id"],"fen":chess.STARTING_FEN,"played_uci":"e2e4","loss":0.5,"depth":12,"multipv":3,"candidates":[]}])
        self.assertEqual(db.get_decision("g",1)["engine_loss"],0.5)
        conn=db.connect(); rows=list(conn.execute("SELECT loss FROM engine_evaluations")); conn.close()
        self.assertEqual(len(rows),1)

    def test_pool_dedupes_same_position(self):
        calls={"n":0}
        def fake(*a,**k):
            calls["n"]+=1; k["on_evaluation"](0.1)
            if "on_candidates" in k: k["on_candidates"]([{"san":"e4","pawns_white":0.3,"mate":None}])
            return None
        sf=type("SF",(),{"engine_name":"Stockfish 17","engine_version":"17","threads":1,"hash_mb":16,"path":"fake"})()
        pool=pipeline._EnginePool(sf,"stockfish",12,256,1)
        with patch.object(pipeline.engine_mod,"find_mistake",fake):
            out=pool.compute([(chess.STARTING_FEN,"e2e4")]*5,threshold=.8,skip_lost=True)
        self.assertEqual(len(out),5); self.assertEqual(calls["n"],1)

if __name__=="__main__": unittest.main()
