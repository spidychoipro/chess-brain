"""running에 갇힌 대국 복구 + game_counts pending = 분석 큐 기준.

실측: bot 대국 1판이 analysis_status=running에 갇혀 '미분석 1판'으로
보이지만 분석 큐에서는 빠져 분석을 눌러도 아무것도 안 됐다.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, pipeline


class StaleRunningRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root",
                             return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def add(self, game_id, source="bot", status=None, analyzed=False):
        db.upsert_game(game_id, source, pgn_text="[Event \"x\"]\n\n1. e4 e5 *",
                       headers={})
        if analyzed:
            db.mark_game_analyzed(game_id)
        if status:
            db.set_game_analysis_status(game_id, status, started_at=1)

    def queue_ids(self, source=None):
        return {g["game_id"] for g in db.games_needing_analysis(source)}

    def test_reset_stale_running_returns_game_to_queue(self):
        self.add("stuck", status="running")
        self.add("done", analyzed=True)
        self.assertNotIn("stuck", self.queue_ids())
        self.assertEqual(db.reset_stale_running_analysis(), 1)
        status = db.get_game_analysis_status("stuck")
        self.assertEqual(status["analysis_status"], "cancelled")
        self.assertIn("stuck", self.queue_ids())
        self.assertNotIn("done", self.queue_ids())
        # 두 번째 호출은 되돌릴 게 없다.
        self.assertEqual(db.reset_stale_running_analysis(), 0)

    def test_reset_running_already_analyzed_becomes_done(self):
        self.add("g", analyzed=True, status="running")
        self.assertEqual(db.reset_stale_running_analysis(), 1)
        self.assertEqual(db.get_game_analysis_status("g")["analysis_status"],
                         "done")
        self.assertNotIn("g", self.queue_ids())

    def test_init_db_recovers_stale_running_on_startup(self):
        self.add("stuck", status="running")
        db.init_db(force=True)  # 앱 재시작에 해당
        self.assertEqual(db.get_game_analysis_status("stuck")
                         ["analysis_status"], "cancelled")
        self.assertIn("stuck", self.queue_ids())

    def test_analysis_start_recovers_stale_running(self):
        self.add("stuck", status="running")
        # 엔진이 없어 분석이 실패하더라도, 시작 시점 복구는 먼저 일어난다.
        with patch("core.pipeline.engine_mod.engine_available",
                   return_value=False):
            with self.assertRaises(ValueError):
                pipeline.analyze_mistakes({}, source="bot")
        self.assertEqual(db.get_game_analysis_status("stuck")
                         ["analysis_status"], "cancelled")
        self.assertIn("stuck", self.queue_ids("bot"))

    def test_pending_count_matches_analysis_queue(self):
        self.add("stuck", status="running")          # 큐 제외 (복구 전)
        self.add("fresh")                            # 큐 포함
        self.add("failed-done", analyzed=True, status="failed")  # 큐 포함
        self.add("done", analyzed=True)              # 큐 제외
        self.add("excluded")
        db.mark_excluded_game("excluded", "variant")  # 큐 제외
        self.add("human-fresh", source="human")      # 큐 포함
        self.assertEqual(db.game_counts()["pending"],
                         len(db.games_needing_analysis()))
        self.assertEqual(db.game_counts("bot")["pending"],
                         len(db.games_needing_analysis("bot")))
        self.assertEqual(db.game_counts("human")["pending"],
                         len(db.games_needing_analysis("human")))
        # 복구 뒤에도 표시와 큐가 함께 움직인다.
        db.reset_stale_running_analysis()
        self.assertIn("stuck", self.queue_ids())
        self.assertEqual(db.game_counts()["pending"],
                         len(db.games_needing_analysis()))


if __name__ == "__main__":
    unittest.main()
