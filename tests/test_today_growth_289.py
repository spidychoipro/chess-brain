"""#289 UX-09·10: 체크리스트 유지·시간 기준 통일, 성장 표 단일화·실행 연결.

Qt·chess 없이 실행할 수 있게 순수 로직(core.home_state, core.config)과
소스 구조만 검사한다.
"""
import unittest
from pathlib import Path

from core import config, home_state

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class ChecklistTests(unittest.TestCase):
    def state(self, **kw):
        base = dict(games_total=0, games_analyzed=0, games_pending=0,
                    stockfish_configured=False)
        base.update(kw)
        return home_state.setup_checklist(**base)

    def test_visible_before_any_game(self):
        s = self.state()
        self.assertTrue(s["visible"])
        self.assertEqual(s["steps"],
                         {"pgn": False, "stockfish": False, "analysis": False})

    def test_one_game_does_not_hide_checklist(self):
        # 대국 1판만 있어도 분석·세션 안내가 사라지면 안 된다.
        s = self.state(games_total=1, games_pending=1)
        self.assertTrue(s["visible"])
        self.assertTrue(s["steps"]["pgn"])
        self.assertFalse(s["steps"]["analysis"])

    def test_partial_analysis_keeps_checklist(self):
        s = self.state(games_total=10, games_analyzed=3, games_pending=7)
        self.assertTrue(s["visible"])
        # 분석이 한 번이라도 됐으면 설정 단계는 통한 것으로 본다.
        self.assertTrue(s["steps"]["stockfish"])

    def test_hidden_after_analysis_complete(self):
        s = self.state(games_total=10, games_analyzed=10, games_pending=0)
        self.assertFalse(s["visible"])
        self.assertTrue(s["analysis_complete"])
        self.assertTrue(all(s["steps"].values()))

    def test_dismissed_hides_even_when_pending(self):
        s = self.state(games_total=1, games_pending=1, dismissed=True)
        self.assertFalse(s["visible"])


class PrimaryActionTests(unittest.TestCase):
    def test_session_wins_when_available(self):
        self.assertEqual(
            home_state.primary_action(session_count=3, games_total=5,
                                      games_pending=2),
            ("session", "오늘 복습 시작"))

    def test_no_games_suggests_import(self):
        action, _ = home_state.primary_action(
            session_count=0, games_total=0, games_pending=0)
        self.assertEqual(action, "import")

    def test_pending_games_suggest_analysis(self):
        self.assertEqual(
            home_state.primary_action(session_count=0, games_total=4,
                                      games_pending=4),
            ("analyze", "전체 분석 시작"))

    def test_all_done_suggests_new_import(self):
        action, label = home_state.primary_action(
            session_count=0, games_total=4, games_pending=0)
        self.assertEqual(action, "import")
        self.assertIn("새 대국", label)


class TimeBasisTests(unittest.TestCase):
    def test_single_seconds_per_problem(self):
        self.assertEqual(config.SECONDS_PER_PROBLEM, 72)
        coach = read("core/coach.py")
        self.assertIn("SECONDS_PER_PROBLEM = cfg_mod.SECONDS_PER_PROBLEM", coach)
        self.assertNotIn("SECONDS_PER_PROBLEM = 72", coach)

    def test_limit_uses_same_basis_as_estimate(self):
        def cfg(minutes):
            return {"training": {"session_minutes": minutes}}

        self.assertEqual(config.session_minutes(cfg(7)), 7)
        # 7분 설정이면 72초 기준 5문제, 예상 시간도 6.0분으로 맞는다.
        self.assertEqual(config.session_problem_limit(cfg(7)), 5)
        self.assertEqual(config.session_problem_limit(cfg(12)), 10)
        self.assertEqual(config.session_problem_limit(cfg(1)), 1)
        self.assertEqual(config.session_problem_limit(cfg(60)), 10)
        for minutes in (3, 7, 12, 20):
            limit = config.session_problem_limit(cfg(minutes))
            estimate = limit * config.SECONDS_PER_PROBLEM / 60
            self.assertLessEqual(estimate, minutes + 1.2)

    def test_home_uses_configured_minutes_not_fixed_twelve(self):
        home = read("ui/tabs/home.py")
        self.assertIn("minutes=cfg_mod.session_minutes(cfg)", home)
        self.assertNotIn("minutes=12", home)
        self.assertNotIn("// 40", read("core/config.py"))


class GrowthSingleTableTests(unittest.TestCase):
    def test_table_only_in_curriculum_tab(self):
        stats = read("ui/tabs/stats.py")
        curriculum = read("ui/tabs/curriculum.py")
        self.assertNotIn("QTableWidget", stats)
        self.assertNotIn("self.table", stats)
        self.assertIn("QTableWidget(0, 5)", curriculum)
        header = '["패턴", "기회 수", "큰 손실 비율", "평균 손실", "표본 상태"]'
        self.assertEqual(stats.count(header), 0)
        self.assertEqual(curriculum.count(header), 1)

    def test_summary_only_in_stats_tab(self):
        self.assertIn("opportunity_summary_line", read("ui/tabs/stats.py"))
        self.assertNotIn("opportunity_summary_line",
                         read("ui/tabs/curriculum.py"))

    def test_stats_has_recommend_button_wired_to_training(self):
        stats = read("ui/tabs/stats.py")
        self.assertIn("self.btn_recommend", stats)
        self.assertIn("start_recommended_training(self, source=self._src())",
                      stats)
        curriculum = read("ui/tabs/curriculum.py")
        self.assertIn("def start_recommended_training", curriculum)
        # 추천 문제 수도 훈련 시간 설정과 같은 기준을 쓴다.
        self.assertIn("limit=cfg_mod.session_problem_limit(cfg)", curriculum)
        self.assertNotIn("recommend(limit=10", curriculum)

    def test_loading_clears_stale_table_and_text(self):
        curriculum = read("ui/tabs/curriculum.py")
        loading = curriculum.split("def set_loading")[1].split("def set_load_failed")[0]
        self.assertIn("self.table.setRowCount(0)", loading)
        self.assertIn("self.lbl_report.setText(\"\")", loading)
        stats = read("ui/tabs/stats.py")
        s_loading = stats.split("def set_loading")[1].split("def set_load_failed")[0]
        self.assertIn("self.lbl_next.setText(\"\")", s_loading)
        self.assertIn("self.lbl_time_pressure.setText(\"\")", s_loading)
        # 공유 집계 실패 경로도 같은 정리를 거친다.
        pages = read("ui/tabs/pages.py")
        self.assertIn("self.stats.set_load_failed(msg)", pages)
        self.assertIn("self.curriculum.set_load_failed(msg)", pages)


class HomeWiringTests(unittest.TestCase):
    def test_checklist_uses_home_state_and_dismiss_persists(self):
        home = read("ui/tabs/home.py")
        self.assertIn("home_state.setup_checklist(", home)
        self.assertIn("home_state.primary_action(", home)
        self.assertIn("btn_setup_dismiss", home)
        self.assertIn('"ui.setup_checklist_dismissed", True', home)
        self.assertIn('"setup_checklist_dismissed": False',
                      read("core/config.py"))
        # 예전의 '대국 있으면 무조건 숨김' 조건이 남아 있으면 안 된다.
        self.assertNotIn("setup_card.setVisible(not games", home)


if __name__ == "__main__":
    unittest.main()
