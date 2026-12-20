"""Exercise the real PGN -> decisions -> labels -> evaluation -> UI path."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import chess
import chess.engine
from PySide6.QtWidgets import QApplication
from core import curriculum, db, engine, opportunities, pipeline
from ui.tabs.curriculum import CurriculumTab

APP = QApplication.instance() or QApplication([])
FEN = "4k3/8/8/3q4/8/4P3/8/3RK3 w - - 0 1"
PGN = f'[White "Me"]\n[Black "Other"]\n[Result "*"]\n[SetUp "1"]\n[FEN "{FEN}"]\n\n1. Ke2 Kf8 2. Kf2 *'


class OpportunityPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patcher = patch("core.utils.project_root", return_value=self.root)
        self.patcher.start()
        db.init_db()
        self.cfg = {"chesscom": {"username": "Me", "fallback_color": "white", "auto_fetch": False},
                    "stockfish": {"path": "fake"}}

    def tearDown(self):
        APP.processEvents()
        self.patcher.stop()
        self.temp.cleanup()

    def import_game(self):
        path = self.root / "fixture.pgn"
        path.write_text(PGN, encoding="utf-8")
        return pipeline.ingest_pgn_text(PGN, "human", self.cfg, file_id="local:" + str(path))

    def test_import_populates_all_decisions_and_real_opportunity_statistics(self):
        self.import_game()
        result = curriculum.opportunity_weakness_stats()
        capture = next(p for p in result["patterns"] if p["pattern"] == "capture")
        self.assertEqual(capture["opportunities"], 2)
        self.assertEqual(capture["unmeasured"], 2)
        self.assertIsNone(capture["error_rate"])
        self.assertIsNone(capture["avg_loss"])
        self.assertEqual(result["strong"], [])
        self.assertNotIn("missed_capture", [p["pattern"] for p in result["patterns"]])

    def test_reimport_preserves_ids_labels_engine_losses_and_created_at(self):
        self.import_game()
        with closing(db.connect()) as conn:
            old = [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY ply")]
            conn.execute("UPDATE decisions SET created_at=12345, engine_loss=0.2")
            conn.commit()
        self.import_game()
        with closing(db.connect()) as conn:
            new = [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY ply")]
        self.assertEqual([r["id"] for r in old], [r["id"] for r in new])
        self.assertTrue(all(r["engine_loss"] == 0.2 and r["created_at"] == 12345 for r in new))
        self.assertEqual(opportunities.backfill_decision_labels(), 0)
        self.assertTrue(db.list_decision_labels(new[0]["id"]))

    def test_existing_unlabelled_decisions_are_backfilled_on_startup_once(self):
        db.replace_decisions("old", [{"ply": 1, "side": "white", "move_san": "Ke2",
                                      "fen_before": FEN, "source": "human", "created_at": 12345}])
        row = db.get_decision("old", 1)
        db.init_db()
        labels = db.list_decision_labels(row["id"])
        self.assertTrue(any(l["label_key"] == "capture" for l in labels))
        self.assertTrue(all(l["created_at"] == 12345 for l in labels))
        db.init_db()
        self.assertEqual(db.list_decision_labels(row["id"]), labels)

    def test_pipeline_saves_below_threshold_engine_evaluations(self):
        self.import_game()
        def evaluate(*args, **kwargs):
            kwargs["on_evaluation"](0.15)
            return None
        with patch("core.pipeline.engine_mod.engine_available", return_value=True), \
                patch("core.pipeline.engine_mod.Stockfish") as sf, \
                patch("core.pipeline.engine_mod.find_mistake", side_effect=evaluate):
            sf.return_value.__enter__.return_value = SimpleNamespace(threads=1, path="fake")
            result = pipeline.analyze_mistakes(self.cfg, source="human")
        self.assertEqual(result["games"], 1)
        capture = next(p for p in curriculum.opportunity_weakness_stats()["patterns"] if p["pattern"] == "capture")
        self.assertEqual(capture["measured"], 2)
        self.assertEqual(capture["avg_loss"], 0.15)
        self.assertEqual(capture["error_rate"], 0)

    def test_engine_reports_accepted_and_small_loss_moves_without_creating_mistakes(self):
        class Fake:
            def candidates(self, board):
                return [{"info": {"score": chess.engine.PovScore(chess.engine.Cp(cp), chess.WHITE)},
                         "best_san": san, "pawns_white": cp / 100}
                        for san, cp in (("e4", 40), ("d4", 30))]
            def best_move(self, board):
                return {"info": {"score": chess.engine.PovScore(chess.engine.Cp(10), chess.WHITE)},
                        "best_san": "e5", "pawns_white": 0.1}
        for uci, expected in (("d2d4", 0.1), ("g1f3", 0.3)):
            values = []
            self.assertIsNone(engine.find_mistake("", chess.STARTING_FEN, uci, engine=Fake(), on_evaluation=values.append))
            self.assertEqual(len(values), 1)
            self.assertAlmostEqual(values[0], expected)

    def test_period_report_compares_rates_despite_different_opportunity_counts(self):
        now = 2_000_000_000
        records = ([{"pattern": "fork", "loss": 3 if i < 2 else 0, "created_at": now - 35 * 86400} for i in range(10)]
                   + [{"pattern": "fork", "loss": 3 if i < 5 else 0, "created_at": now} for i in range(50)])
        pattern = curriculum.weakness_vs_opportunity(records, now=now)["patterns"][0]
        line = curriculum.opportunity_period_line(pattern)
        self.assertIn("2/10회 (20%)", line)
        self.assertIn("5/50회 (10%)", line)

    def test_unknown_measurements_never_become_strength_and_ui_shows_actual_strength(self):
        unknown = curriculum.weakness_vs_opportunity([{"pattern": "capture", "loss": None} for _ in range(40)])
        self.assertEqual(unknown["strong"], [])
        self.assertIn("미측정", curriculum.opportunity_rows(unknown)[0][3])
        now = 2_000_000_000
        records = ([{"pattern": "capture", "loss": 0, "created_at": now} for _ in range(30)]
                   + [{"pattern": "fork", "loss": 3, "created_at": now} for _ in range(30)])
        result = curriculum.weakness_vs_opportunity(records, now=now)
        with patch("core.curriculum.opportunity_weakness_stats", return_value=result):
            tab = CurriculumTab()
            tab.refresh()
        self.assertIn("강점 후보", tab.lbl_note.text())
        self.assertIn("큰 손실 0회", tab.lbl_note.text())
        self.assertIn("포크", tab.lbl_summary.text())
        tab.close()
        tab.deleteLater()


if __name__ == "__main__":
    unittest.main()
