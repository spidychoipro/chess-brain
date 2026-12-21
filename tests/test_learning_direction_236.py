"""#236/#237/#238/#239 학습 방향 개편 테스트 (Qt 없이 핵심 판정만)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess
import chess.engine

from core import card_filter, db, engine, learning

CFG = {"mistakes": {"loss_threshold": 0.80, "skip_lost_positions": True}}


def cand(san, ev, rank, mate=None, maia=None):
    row = {"san": san, "eval": ev, "mate": mate, "rank": rank}
    if maia is not None:
        row["maia_prob"] = maia
    return row


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.cands = [cand("e4", 0.4, 1), cand("d4", 0.0, 2),
                      cand("Nf3", -0.2, 3)]

    def test_best_good_safe_unsafe(self):
        self.assertEqual(learning.grade_move(self.cands, "e4", 0.4)["grade"],
                         "best")
        good = [cand("e4", 0.4, 1), cand("d4", 0.3, 2)]
        self.assertEqual(learning.grade_move(good, "d4", 0.4)["grade"], "good")
        # 최선수가 아니어도 안전 등급이면 통과한다 (#236 핵심).
        self.assertEqual(learning.grade_move(self.cands, "d4", 0.4)["grade"],
                         "safe")
        self.assertEqual(learning.grade_move(self.cands, "Nf3", 0.4)["grade"],
                         "unsafe")
        self.assertEqual(learning.accepted_sans(self.cands, 0.4), ["e4", "d4"])

    def test_allowance_by_position_and_time_control(self):
        # 크게 이긴 국면은 넓고, 지는 국면은 좁다.
        self.assertEqual(learning.safe_allowance(3.0), 0.75)
        self.assertEqual(learning.safe_allowance(0.0), 0.50)
        self.assertEqual(learning.safe_allowance(-3.0), 0.35)
        # 불릿·블리츠는 +0.25, 상한 0.75.
        self.assertEqual(learning.safe_allowance(0.0, "60"), 0.75)
        self.assertEqual(learning.safe_allowance(0.0, "180+2"), 0.75)
        self.assertEqual(learning.safe_allowance(3.0, "60"), 0.75)
        self.assertEqual(learning.safe_allowance(0.0, "600"), 0.75)
        self.assertEqual(learning.safe_allowance(0.0, "900"), 0.50)
        # 같은 수라도 불릿에서는 안전, 래피드에서는 위험일 수 있다.
        self.assertIn("Nf3", learning.accepted_sans(self.cands, 0.4, "60"))
        self.assertNotIn("Nf3", learning.accepted_sans(self.cands, 0.4, "900"))

    def test_mate_maintaining_is_safe_or_above(self):
        cands = [cand("Qh7#", 100.0, 1, mate=1), cand("Qg7#", 100.0, 2, mate=2),
                 cand("e4", 1.0, 3)]
        self.assertEqual(learning.grade_move(cands, "Qg7#", 100.0)["grade"],
                         "good")
        self.assertEqual(learning.grade_move(cands, "e4", 100.0)["grade"],
                         "unsafe")


class ForcedTests(unittest.TestCase):
    def test_forced_gap_and_mate(self):
        self.assertTrue(learning.is_forced(
            [cand("e4", 2.0, 1), cand("d4", 0.5, 2)]))
        self.assertFalse(learning.is_forced(
            [cand("e4", 0.4, 1), cand("d4", 0.0, 2)]))
        self.assertTrue(learning.is_forced(
            [cand("Qh7#", 100.0, 1, mate=1), cand("e4", 1.0, 2)]))
        self.assertFalse(learning.is_forced(
            [cand("Qh7#", 100.0, 1, mate=1), cand("Qg7#", 100.0, 2, mate=2)]))

    def test_obvious_forced_excluded_complex_kept(self):
        # 합법수가 하나뿐인 체크 회피: obvious.
        fen_only = "R6k/7p/7R/8/8/8/8/K7 b - - 0 1"
        forced = [cand("Kg7", 0.0, 1), cand("Kh8", -3.0, 2)]
        self.assertTrue(learning.is_obvious_forced(fen_only, forced))
        # 합법수가 많은 국면의 어쩔수는 복잡한 어쩔수로 남는다.
        complex_forced = [cand("e4", 2.0, 1), cand("d4", 0.0, 2)]
        self.assertTrue(learning.is_forced(complex_forced))
        self.assertFalse(
            learning.is_obvious_forced(chess.STARTING_FEN, complex_forced))
        # Maia 85% 이상이면 obvious 신호.
        self.assertTrue(learning.is_obvious_forced(
            chess.STARTING_FEN, complex_forced, maia_prob=0.9))
        # 어쩔수가 아니면 obvious도 아니다.
        self.assertFalse(learning.is_obvious_forced(
            fen_only, [cand("Kg7", 0.0, 1), cand("Kh8", -0.2, 2)]))


class LearnMoveTests(unittest.TestCase):
    def test_complex_forced_learns_only_move(self):
        chosen = learning.choose_learn_move(
            chess.STARTING_FEN, [cand("e4", 2.0, 1), cand("d4", 0.0, 2)], 2.0)
        self.assertEqual((chosen["san"], chosen["role"]), ("e4", "어쩔수"))

    def test_threat_fixing_safe_move_preferred(self):
        # Rd1이 Qd5에 무방비로 공격받는 국면. Rd3가 위협을 직접 막는다.
        fen = "4k3/8/8/3q4/8/8/4P3/K2R4 w - - 0 1"
        chosen = learning.choose_learn_move(
            fen, [cand("e4", 0.4, 1), cand("Rd3", 0.0, 2)], 0.4)
        self.assertEqual((chosen["san"], chosen["role"]), ("Rd3", "안전한 수"))

    def test_maia_findable_safe_move_preferred(self):
        fen = "4k3/8/8/3q4/8/8/4P3/K2R4 w - - 0 1"
        chosen = learning.choose_learn_move(
            fen, [cand("e4", 0.4, 1, maia=0.05),
                  cand("Rxd5", 0.1, 2, maia=0.6)], 0.4)
        self.assertEqual((chosen["san"], chosen["role"]),
                         ("Rxd5", "찾기 쉬운 수"))

    def test_default_is_best_move(self):
        chosen = learning.choose_learn_move(
            chess.STARTING_FEN, [cand("e4", 0.4, 1), cand("d4", 0.0, 2)], 0.4)
        self.assertEqual((chosen["san"], chosen["role"]),
                         ("e4", "가장 좋은 수"))

    def test_candidate_lines_have_rank_and_roles(self):
        lines = learning.candidate_lines(
            chess.STARTING_FEN,
            [cand("e4", 0.4, 1), cand("d4", 0.0, 2)], "d4", 0.4)
        self.assertIn("엔진 1순위 e4 (가장 좋은 수)", lines[0])
        self.assertIn("엔진 2순위 d4 (배울 수 · 안전한 수)", lines[1])


class EngineIntegrationTests(unittest.TestCase):
    def fake(self, rows):
        class Fake:
            def candidates(self, board):
                return [{"info": {"score": chess.engine.PovScore(
                            chess.engine.Cp(cp), chess.WHITE), "pv": []},
                         "best_san": san, "pawns_white": cp / 100}
                        for san, cp in rows]

            def best_move(self, board):
                return {"best_san": "e5",
                        "pawns_white": -1.0,
                        "info": {"score": chess.engine.PovScore(
                            chess.engine.Cp(-100), chess.WHITE), "pv": []}}
        return Fake()

    def test_safe_alternative_is_not_a_mistake(self):
        # d4는 최선수와 0.4폰 차이로 안전 등급이라 실수 카드가 안 된다.
        fake = self.fake([("e4", 40), ("d4", 0), ("Nf3", -20)])
        self.assertIsNone(
            engine.find_mistake("", chess.STARTING_FEN, "d2d4", engine=fake))

    def test_mistake_carries_candidates_and_learn_move(self):
        fake = self.fake([("e4", 40), ("d4", 0), ("Nf3", -20)])
        result = engine.find_mistake(
            "", chess.STARTING_FEN, "a2a3", engine=fake)
        self.assertIsNotNone(result)
        self.assertEqual([c["san"] for c in result.candidates],
                         ["e4", "d4", "Nf3"])
        self.assertEqual(result.accepted_sans, ["e4", "d4"])
        self.assertEqual(result.learn_san, "e4")
        self.assertFalse(result.forced)

    def test_obvious_forced_makes_no_card_but_measures_loss(self):
        # 합법수 2개(gxh3/Kg1)뿐인 국면의 어쩔수는 obvious다.
        fen = "k7/8/8/8/8/p5pp/P5P1/7K w - - 0 1"
        losses = []
        fake = self.fake([("gxh3", 200), ("Kg1", -100)])
        result = engine.find_mistake(
            "", fen, "h1g1", engine=fake, on_evaluation=losses.append)
        self.assertIsNone(result)
        self.assertEqual(len(losses), 1)


class DbAndFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.patcher = patch("core.utils.project_root",
                             return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db(force=True)

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_candidates_learn_and_attempt_fields_saved(self):
        candidates = [cand("e4", 0.4, 1), cand("d4", 0.0, 2)]
        mid = db.add_mistake(
            fen=chess.STARTING_FEN, context_sans="", my_san="a3",
            best_san="e4", eval_before=0.4, eval_after=-1.0, loss=1.4,
            source_game_id="g1", source="human", ply=1,
            accepted_sans=["e4", "d4"], candidates=candidates,
            learn_san="d4", forced=False)
        row = db.get_mistake(mid)
        self.assertEqual(row["learn_san"], "d4")
        self.assertEqual(
            [c["san"] for c in learning.parse_candidates(row["candidates_json"])],
            ["e4", "d4"])
        db.save_training_attempt(
            item_type="mistake", item_id=mid, candidate_san="d4",
            grade="first_try", move_grade="safe", threat_choice="capture",
            cause="missed", learn_san="d4")
        attempt = db.list_training_attempts("mistake", mid)[0]
        self.assertEqual(
            (attempt["move_grade"], attempt["threat_choice"],
             attempt["cause"], attempt["learn_san"]),
            ("safe", "capture", "missed", "d4"))

    def test_card_filter_excludes_obvious_forced(self):
        fen = "k7/8/8/8/8/p5pp/P5P1/7K w - - 0 1"
        mid = db.add_mistake(
            fen=fen, context_sans="", my_san="Kg1", best_san="gxh3",
            eval_before=2.0, eval_after=-1.0, loss=3.0,
            source_game_id="g1", source="human", ply=10,
            candidates=[cand("gxh3", 2.0, 1), cand("Kg1", -1.0, 2)],
            learn_san="gxh3", forced=True)
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result["by_reason"].get("obvious_forced"), 1)
        self.assertEqual(db.get_mistake(mid)["filter_reason"], "obvious_forced")
        # 삭제가 아니라 제외라 되돌릴 수 있다.
        self.assertEqual(card_filter.restore_filtered(), 1)
        self.assertEqual(db.get_mistake(mid)["excluded"], 0)


class SuccessVerdictTests(unittest.TestCase):
    def test_insufficient_sample_not_claimed(self):
        self.assertIn("표본이 부족", learning.success_verdict([]))
        self.assertIn("표본이 부족", learning.success_verdict(
            [{"label": "매달리기", "direction": "줄어드는 중",
              "enough_sample": False, "strong_sample": False}]))

    def test_strong_sample_improvement_claimed(self):
        text = learning.success_verdict(
            [{"label": "매달리기", "direction": "줄어드는 중",
              "enough_sample": True, "strong_sample": True}])
        self.assertIn("매달리기", text)
        self.assertIn("줄어드는 중", text)


if __name__ == "__main__":
    unittest.main()
