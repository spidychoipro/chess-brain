import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from core import db
from core import curriculum
from ui.main import MainWindow, PAGES

APP = QApplication.instance() or QApplication([])


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root", return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db()
        self.window = MainWindow()
        self.window._selftest = True

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()
        self.patcher.stop()
        self.temp.cleanup()

    def test_five_destinations_and_window_titles(self):
        self.assertEqual([title for title, _ in PAGES], ["오늘", "복습", "탐색", "성장", "설정"])
        self.assertEqual(self.window.nav.count(), 5)
        for title, key in PAGES:
            self.window._navigate(key)
            self.assertIs(self.window.stack.currentWidget(), self.window._page(key))
            self.assertEqual(self.window.windowTitle(), f"chess-brain · {title}")

    def test_legacy_training_and_curriculum_routes_remain_accessible(self):
        self.window._navigate("training")
        self.assertIs(self.window._page("home").tabs.currentWidget(), self.window._page("training"))
        self.window._navigate("curriculum")
        self.assertIs(self.window._page("stats").tabs.currentWidget(), self.window._page("curriculum"))
        self.window._navigate("home")
        self.assertIs(self.window._page("home").tabs.currentWidget(), self.window._page("home").home_scroll)

    def test_today_has_visible_entry_to_training(self):
        home = self.window._page("home").home
        home.btn_training.click()
        self.assertIs(self.window._page("home").tabs.currentWidget(),
                      self.window._page("training"))

    def test_today_and_basic_settings_fit_a_notebook_window(self):
        self.window.resize(1080, 720)
        self.window.show()
        APP.processEvents()
        self.assertEqual(self.window.height(), 720)
        self.window._navigate("settings")
        APP.processEvents()
        self.assertEqual(self.window._page("settings").basic_scroll.horizontalScrollBar().maximum(), 0)
        for key in ("explore", "stats"):
            self.window._navigate(key)
            APP.processEvents()
            self.assertEqual(self.window.width(), 1080)

    def test_today_review_and_setup_signals_route_to_existing_screens(self):
        home = self.window._page("home").home
        mistakes = self.window._page("mistakes")
        with patch.object(mistakes, "_review") as review:
            home.openReview.emit()
            review.assert_called_once()
        self.assertIs(self.window.stack.currentWidget(), mistakes)
        settings = self.window._page("settings")
        with patch.object(settings, "focus_field") as focus:
            home.openSetup.emit("pgn")
            focus.assert_called_once_with("pgn")
        self.assertIs(self.window.stack.currentWidget(), settings)

    def test_empty_explore_routes_to_import_without_technical_setup(self):
        with patch.object(self.window, "_goto_import") as importing:
            page = self.window._page("explore")
            # 조회 전에는 버튼이 비활성이다. 조회가 끝난 뒤 눌러야 한다.
            self.assertFalse(page.btn_prepare.isEnabled())
            page.refresh()
            self.assertTrue(page.btn_prepare.isEnabled())
            page.btn_prepare.click()
            importing.assert_called_once()
        self.assertIn("PGN", page.lbl_empty.text())

    def test_existing_games_route_explore_and_growth_back_to_games(self):
        db.upsert_game("g", "human", pgn_text="", headers={})
        for key in ("explore", "stats"):
            page = self.window._page(key)
            self.window._navigate(key)
            page.refresh()  # 조회 완료 전 버튼은 비활성이므로 먼저 채운다
            self.assertTrue(page.btn_prepare.isEnabled())
            page.btn_prepare.click()
            self.assertIs(self.window.stack.currentWidget(), self.window._page("mistakes"))
        self.assertIn("모으고", self.window._page("stats").lbl_empty.text())

    def test_growth_preparation_disappears_when_measured_records_exist(self):
        result = curriculum.weakness_vs_opportunity([{"pattern": "fork", "loss": 0.3}])
        with patch("core.curriculum.opportunity_weakness_stats", return_value=result):
            page = self.window._page("stats")
            page.refresh()
        self.assertTrue(page.empty_card.isHidden())

    def test_invalid_route_and_nav_index_preserve_current_page(self):
        before = self.window.stack.currentWidget()
        title = self.window.windowTitle()
        self.assertFalse(self.window._navigate("missing"))
        self.window._on_nav(-1)
        self.window._on_nav(99)
        self.assertIs(self.window.stack.currentWidget(), before)
        self.assertEqual(self.window.windowTitle(), title)
        with self.assertRaises(ValueError):
            self.window._page("missing")


if __name__ == "__main__":
    unittest.main()
