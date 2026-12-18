"""탐색 예측/결과 요약 저장 테스트 (#82-4)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess

from core import db
from core.exploration import (
    ExploreState,
    build_result_summary,
    normalize_prediction,
    save_exploration_record,
)


class ExploreRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.patcher = patch("core.utils.project_root", return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_normalize_prediction(self):
        self.assertEqual(normalize_prediction("좋음"), "good")
        self.assertEqual(normalize_prediction("나쁨"), "bad")
        self.assertEqual(normalize_prediction("모르겠음"), "unsure")
        self.assertEqual(normalize_prediction("bad"), "bad")
        self.assertEqual(normalize_prediction(None), "unsure")
        self.assertEqual(normalize_prediction("???"), "unsure")

    def test_build_result_summary(self):
        compare = {
            "best": {"san": "Nxd5", "uci": "f4d5", "eval": 1.0},
            "original": {"san": "Bxd5", "uci": "c4d5", "eval": 0.5},
            "alternatives": [{"san": "Bxd5", "uci": "c4d5", "eval": 0.5}],
        }
        s = build_result_summary(compare)
        self.assertIn("최선 Nxd5", s)
        self.assertIn("원래 수 Bxd5", s)
        self.assertIn("대안 Bxd5", s)
        self.assertEqual(build_result_summary(None), "비교 결과 없음")

    def test_save_exploration_record_with_prediction(self):
        state = ExploreState(start_fen=chess.STARTING_FEN)
        state.push_uci("e2e4")
        compare = {
            "best": {"san": "Nf3", "uci": "g1f3", "eval": 0.3},
            "original": None,
            "alternatives": [],
        }
        row_id = save_exploration_record(state, prediction="나쁨", compare=compare)
        row = db.get_exploration(row_id)
        self.assertIsNotNone(row)
        self.assertEqual(row["prediction"], "bad")
        self.assertIn("최선 Nf3", row["result_summary"])
        self.assertEqual(row["moves"], ["e2e4"])
        self.assertIsNone(row["game_id"])
        self.assertIsNone(row["decision_id"])

    def test_save_exploration_record_links_game_and_decision(self):
        db.upsert_game("g1", "human", pgn_text="", headers={"Result": "1-0", "Date": "2026.01.01"})
        state = ExploreState()
        row_id = save_exploration_record(state, prediction="good", compare=None, game_id="g1", decision_id=None)
        row = db.get_exploration(row_id)
        self.assertEqual(row["prediction"], "good")
        self.assertEqual(row["game_id"], "g1")
        self.assertEqual(row["result_summary"], "비교 결과 없음")


if __name__ == "__main__":
    unittest.main()
