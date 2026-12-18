import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from core import db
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
        self.assertEqual([title for title, _ in PAGES], ["오늘", "탐색", "내 대국", "성장", "설정"])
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

    def test_today_and_basic_settings_fit_a_notebook_window(self):
        self.window.resize(1080, 720)
        self.window.show()
        APP.processEvents()
        self.assertEqual(self.window.height(), 720)
        self.window._navigate("settings")
        APP.processEvents()
        self.assertEqual(self.window._page("settings").basic_scroll.horizontalScrollBar().maximum(), 0)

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


if __name__ == "__main__":
    unittest.main()
