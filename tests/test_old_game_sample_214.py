"""오래된 대국 표본 정책 회귀 테스트 (#214)."""
import unittest

from core import config as cfg_mod
from core import pipeline


def games(n, source="human"):
    # 최근순 입력(큐 계약). played_at은 연도로 구분한다.
    return [{"game_id": f"g{i}", "source": source,
             "played_at": f"{2100 - i}.01.01"} for i in range(n)]


class OldGameSampleTests(unittest.TestCase):
    def test_recent_full_then_stratified_old_sample(self):
        ordered = pipeline.order_analysis_queue(games(100), 10, 9)
        self.assertEqual([g["game_id"] for g in ordered[:10]],
                         [f"g{i}" for i in range(10)])
        sample = ordered[10:19]
        self.assertTrue(all(g["_analysis_tier"] == "old_sample" for g in sample))
        # 오래된 구간 전체에 고르게 퍼져야 한다(최근 쪽에 몰리면 표본이 아님).
        idx = sorted(int(g["game_id"][1:]) for g in sample)
        self.assertEqual(idx[0], 10)
        self.assertGreaterEqual(idx[-1], 90)
        self.assertEqual(len(ordered), 100)
        self.assertEqual(len({g["game_id"] for g in ordered}), 100)

    def test_sample_proportional_by_source(self):
        pending = games(60, "human") + [
            {**g, "game_id": "b" + g["game_id"][1:]} for g in games(20, "bot")]
        ordered = pipeline.order_analysis_queue(pending, 0, 8)
        sample = [g for g in ordered if g["_analysis_tier"] == "old_sample"]
        self.assertEqual(len(sample), 8)
        self.assertEqual(sum(g["source"] == "human" for g in sample), 6)
        self.assertEqual(sum(g["source"] == "bot" for g in sample), 2)

    def test_small_backlog_unchanged_order(self):
        pending = games(5)
        ordered = pipeline.order_analysis_queue(pending, 500, 500)
        self.assertEqual([g["game_id"] for g in ordered],
                         [g["game_id"] for g in pending])

    def test_defaults_keep_depth_and_budget(self):
        self.assertEqual(cfg_mod.DEFAULTS["stockfish"]["depth"], 12)
        self.assertEqual(cfg_mod.DEFAULTS["analysis"]["recent_full_games"], 500)
        self.assertEqual(cfg_mod.DEFAULTS["analysis"]["old_sample_games"], 500)
        self.assertEqual(cfg_mod.DEFAULTS["analysis"]["max_minutes_per_run"], 60)


if __name__ == "__main__":
    unittest.main()
