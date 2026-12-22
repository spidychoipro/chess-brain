"""숫자 신뢰 테스트 (#287 UX-04·05·11).

- UX-04: 등급 필터가 LIMIT 전 DB 조회 단계에서 적용된다.
- UX-05: 훈련 통계가 모드별로 다르게 집계된다.
- UX-11: 상대 필터 기본값이 전체로 통일되고 코치가 봇/사람과 분리된다.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config, db

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class NumberTrust287Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.tmp.name)
        self.env = patch("core.utils.project_root", return_value=self.root)
        self.env.start()
        db.init_db(force=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _mistake(self, loss, source="human", game_id="g", ply=1, wrong=0):
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO mistakes (fen, my_san, best_san, loss, "
                "source_game_id, source, ply, wrong) "
                "VALUES ('fen', 'e4', 'd4', ?, ?, ?, ?, ?)",
                (loss, game_id, source, ply, wrong),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def _problem(self, origin="line", source="human", exploration_id=None,
                 wrong=0, target="e4"):
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO problems (fen, target_san, source_game_id, "
                "source, ply, origin, exploration_id, wrong) "
                "VALUES ('fen', ?, 'g', ?, 1, ?, ?, ?)",
                (target, source, origin, exploration_id, wrong),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    # -- UX-04 -------------------------------------------------------------
    def test_grade_filter_applies_before_limit(self):
        # 손실 큰 블런더 105개 뒤에 부정확 3개가 있어도, 부정확 필터는
        # 100개 제한에 가려지지 않고 3개를 찾아야 한다.
        for i in range(105):
            self._mistake(3.0, ply=i + 1)
        for i in range(3):
            self._mistake(0.5, ply=200 + i)
        rows = db.list_mistakes(limit=100, grade="inaccuracy")
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["loss"] < 1.0 for r in rows))
        # 카운트도 같은 조건으로 센다.
        self.assertEqual(db.mistake_counts(grade="inaccuracy")["total"], 3)
        self.assertEqual(db.mistake_counts(grade="blunder")["total"], 105)
        self.assertEqual(db.mistake_counts(grade="mistake")["total"], 105)
        self.assertEqual(db.mistake_counts()["total"], 108)
        self.assertEqual(db.mistake_counts(grade="all")["total"], 108)

    def test_mistakes_tab_no_longer_filters_grade_after_limit(self):
        src = read("ui/tabs/mistakes.py")
        self.assertNotIn("_filter_by_grade", src)
        self.assertIn('grade=state["grade"]', src)

    # -- UX-05 -------------------------------------------------------------
    def test_training_counts_differ_by_mode(self):
        self._problem(origin="line", target="e4")
        self._problem(origin="line", target="d4", wrong=1)
        self._problem(origin="mistake", target="c4")  # recall 집합 아님
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO explorations (start_fen, created_at) "
                "VALUES ('fen', 1)")
            exploration_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
        self._problem(origin="line", exploration_id=exploration_id,
                      target="g3")
        self._mistake(2.5)
        self._mistake(1.5, ply=2, wrong=1)

        recall = db.training_counts("recall")
        drill = db.training_counts("drill")
        exploration = db.training_counts("exploration")
        notation = db.training_counts("notation")
        self.assertEqual(recall, {"total": 2, "due": 2})
        self.assertEqual(drill, {"total": 2, "due": 2})
        self.assertEqual(exploration, {"total": 1, "due": 1})
        self.assertEqual(notation, {"total": 0, "due": 0})
        # 틀린 문제만도 모드별 집합 안에서 적용된다.
        self.assertEqual(db.training_counts("recall", only_wrong=True)["total"], 1)
        self.assertEqual(db.training_counts("drill", only_wrong=True)["total"], 1)
        self.assertEqual(
            db.training_counts("exploration", only_wrong=True)["total"], 0)

    def test_training_tab_hides_orphan_label_and_stats_in_notation(self):
        src = read("ui/tabs/training.py")
        self.assertIn("self.lbl_source.setVisible(mode != \"notation\")", src)
        self.assertIn("self.lbl_stats.setVisible(mode != \"notation\")", src)
        self.assertIn("db.training_counts(", src)
        self.assertNotIn("db.problem_counts(", src)

    # -- UX-11 -------------------------------------------------------------
    def test_coach_mistakes_separated_from_bot_and_human(self):
        # 코치 대국: 분석 버킷은 bot, 분류 provenance는 coach.
        conn = db.connect()
        try:
            conn.execute(
                "INSERT INTO games (game_id, source) VALUES ('coach-g', 'bot')")
            conn.execute(
                "INSERT INTO game_classification_provenance "
                "(game_id, opponent_type, observed_at) "
                "VALUES ('coach-g', 'coach', 1)")
            conn.commit()
        finally:
            conn.close()
        coach_id = self._mistake(2.0, source="bot", game_id="coach-g")
        bot_id = self._mistake(2.0, source="bot", game_id="bot-g", ply=2)
        human_id = self._mistake(2.0, source="human", game_id="human-g", ply=3)

        coach_rows = db.list_mistakes(source="coach")
        self.assertEqual([r["id"] for r in coach_rows], [coach_id])
        self.assertEqual(coach_rows[0]["opponent_type"], "coach")
        self.assertEqual(
            [r["id"] for r in db.list_mistakes(source="bot")], [bot_id])
        self.assertEqual(
            [r["id"] for r in db.list_mistakes(source="human")], [human_id])
        self.assertEqual(len(db.list_mistakes()), 3)
        self.assertEqual(db.mistake_counts("coach")["total"], 1)
        self.assertEqual(db.mistake_counts("bot")["total"], 1)
        self.assertEqual(
            [r["id"] for r in db.mistakes_due(source="coach")], [coach_id])
        self.assertEqual(
            [r["id"] for r in db.mistakes_due(source="bot")], [bot_id])
        self.assertEqual(db.game_counts("coach")["total"], 1)

    def test_coach_label_and_filter_in_mistakes_tab(self):
        src = read("ui/tabs/mistakes.py")
        self.assertIn('addItem("코치", "coach")', src)
        # #290: 상대 이름 열로 바뀌어도 코치 유형 판정은 그대로다.
        self.assertIn('row.get("opponent_type") == "coach"', src)
        self.assertIn('return "코치"', src)

    def test_source_defaults_unified_to_both(self):
        self.assertEqual(
            config.DEFAULTS["training"]["default_source"], "both")
        for rel in ("ui/tabs/mistakes.py", "ui/tabs/stats.py",
                    "ui/tabs/curriculum.py"):
            self.assertIn('findData("both")', read(rel), rel)
        self.assertIn(
            '"training.default_source", "both"', read("ui/tabs/training.py"))
        self.assertIn(
            '"training.default_source", "both"', read("ui/tabs/settings.py"))


if __name__ == "__main__":
    unittest.main()
