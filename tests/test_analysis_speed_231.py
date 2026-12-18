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
        self.assertGreaterEqual(default_workers(),1); self.assertLessEqual(default_workers(),8)

    def test_screening_skips_confirm_for_small_loss(self):
        confirms={"n":0}
        def fake_confirm(*a,**k):
            confirms["n"]+=1; k["on_evaluation"](1.5)
            if "on_candidates" in k: k["on_candidates"]([{"san":"Nf3","pawns_white":0.3,"mate":None}])
            return MistakeResult(0.0,-1.5,1.5,"Nf3","e4")
        class FakeSF:
            engine_name="Stockfish 17"; engine_version="17"; path="fake"
            def screen_loss(self, board, move, depth=8, nodes=20000):
                loss = 1.2 if move.uci()=="e2e4" else 0.05
                return {"loss":loss,"eval_before":0.3,"eval_after":0.3-loss,
                        "best_san":"Nf3","mate_before":None,"mate_after":None}
        pool=pipeline._EnginePool(FakeSF(),"stockfish",12,256,1)
        with patch.object(pipeline.engine_mod,"find_mistake",fake_confirm):
            out=pool.compute([(chess.STARTING_FEN,"e2e4"),(chess.STARTING_FEN,"d2d4")],
                             threshold=.8,skip_lost=True)
        # 큰 손실만 확정 분석, 작은 손실은 스크리닝으로 끝난다.
        self.assertEqual(confirms["n"],1)
        self.assertIsNotNone(out[0][0]); self.assertEqual(out[0][2]["stage"],"confirmed")
        self.assertIsNone(out[1][0]); self.assertEqual(out[1][2]["stage"],"screening")
        self.assertEqual(out[1][2]["multipv"],1); self.assertEqual(out[1][2]["depth"],8)
        self.assertEqual(pool.screened,2); self.assertEqual(pool.confirmed,1)

    def test_screen_candidate_mate_swing(self):
        self.assertTrue(pipeline._is_screen_candidate(
            {"loss":0.0,"mate_before":3,"mate_after":None},0.35))
        self.assertFalse(pipeline._is_screen_candidate(
            {"loss":0.1,"mate_before":None,"mate_after":None},0.35))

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

class MissedMistakeAudit231Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db_patch=patch.object(db,"db_path",lambda: Path(self.tmp.name)/"app.db")
        self.db_patch.start(); db.init_db(); pipeline._ENGINE_CACHE_MEMORY.clear()
    def tearDown(self):
        self.db_patch.stop(); self.tmp.cleanup(); pipeline._ENGINE_CACHE_MEMORY.clear()

    def test_audit_queue_dedupe_and_stats(self):
        item={"game_id":"g","ply":1,"fen":chess.STARTING_FEN,"played_uci":"e2e4",
              "context_sans":"1. e4","source":"human","screen_loss":0.2}
        self.assertEqual(db.enqueue_analysis_audit([item,item]),1)
        self.assertEqual(db.enqueue_analysis_audit([item]),0)
        pending=db.pending_analysis_audit()
        self.assertEqual(len(pending),1); self.assertEqual(pending[0]["context_sans"],"1. e4")
        stats=db.analysis_audit_stats()
        self.assertEqual(stats["pending"],1); self.assertTrue(stats["recall_is_lower_bound"])

    def test_audit_adds_late_mistake_once(self):
        db.enqueue_analysis_audit([{"game_id":"g","ply":1,"fen":chess.STARTING_FEN,
            "played_uci":"e2e4","context_sans":"1. e4","source":"human","screen_loss":0.2}])
        class FakeSF:
            engine_name="Stockfish 17"; engine_version="17"; path="fake"
            def __enter__(self): return self
            def __exit__(self,*a): pass
        def fake_confirm(*a,**k):
            k["on_evaluation"](1.5)
            if "on_candidates" in k: k["on_candidates"]([{"san":"Nf3","pawns_white":0.3,"mate":None}])
            return MistakeResult(0.0,-1.5,1.5,"Nf3","e4")
        cfg={"analysis":{"audit_enabled":True,"audit_seconds_per_run":60,"workers":1},
             "stockfish":{"path":"fake","depth":12}}
        with patch.object(pipeline.engine_mod,"engine_available",lambda p: True), \
             patch.object(pipeline.engine_mod,"resolve_engine_path",lambda p: "fake"), \
             patch.object(pipeline.engine_mod,"Stockfish",lambda *a,**k: FakeSF()), \
             patch.object(pipeline.engine_mod,"find_mistake",fake_confirm):
            out=pipeline._audit_screening_queue(cfg)
            out2=pipeline._audit_screening_queue(cfg)
        self.assertEqual(out["audited"],1); self.assertEqual(out["missed"],1)
        self.assertEqual(out2["audited"],0)
        conn=db.connect(); rows=list(conn.execute("SELECT analysis_stage FROM mistakes")); conn.close()
        self.assertEqual([r[0] for r in rows],["audit_confirmed"])
        stats=db.analysis_audit_stats()
        self.assertEqual(stats["pending"],0); self.assertEqual(stats["missed"],1)
