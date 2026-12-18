import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import chess
from PySide6.QtWidgets import QApplication
from core import config, db
from ui.main import MainWindow
from ui.tabs.home import HomeTab
from ui.tabs.settings import SettingsTab

APP = QApplication.instance() or QApplication([])


class SettingsSectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patcher = patch("core.utils.project_root", return_value=self.root)
        self.patcher.start()
        self.detect = patch("ui.tabs.settings.SettingsTab._detect_stockfish")
        self.detect.start()
        db.init_db()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            worker = getattr(widget, "_worker", None)
            if worker is not None:
                worker.wait(10000)
            widget.close()
            widget.deleteLater()
        APP.processEvents()
        self.detect.stop()
        self.patcher.stop()
        self.temp.cleanup()

    def settings(self):
        widget = SettingsTab()
        self.widgets.append(widget)
        widget.show()
        APP.processEvents()
        return widget

    def test_technical_fields_are_hidden_until_advanced_and_shortcuts_reveal_them(self):
        tab = self.settings()
        self.assertEqual(tab.settings_tabs.currentIndex(), 0)
        self.assertTrue(tab.in_username.isVisible())
        self.assertTrue(tab.btn_import_files.isVisible())
        self.assertTrue(tab.lbl_free.isVisible())
        for widget in (tab.in_local, tab.in_stockfish, tab.sp_depth, tab.sp_threshold,
                       tab.in_api_key, tab.in_parent, tab.in_rclone_remote, tab.log):
            self.assertFalse(widget.isVisible())
        tab.focus_field("stockfish")
        self.assertEqual(tab.settings_tabs.currentIndex(), 1)
        self.assertTrue(tab.in_stockfish.isVisible())
        tab.focus_field("username")
        self.assertEqual(tab.settings_tabs.currentIndex(), 0)

    def test_quality_custom_depth_minutes_and_existing_advanced_values_survive_save(self):
        cfg = config.load_config()
        config.set_(cfg, "google_drive.api_key", "fixture-key")
        config.set_(cfg, "stockfish.depth", 9)
        config.save_config(cfg)
        tab = self.settings()
        self.assertIsNone(tab.cb_quality.currentData())
        tab.sp_minutes.setValue(3)
        tab._save()
        stored = config.load_config()
        self.assertEqual(config.get(stored, "stockfish.depth"), 9)
        self.assertEqual(config.get(stored, "training.session_minutes"), 3)
        self.assertEqual(config.get(stored, "google_drive.api_key"), "fixture-key")
        tab.cb_quality.setCurrentIndex(tab.cb_quality.findData(16))
        tab._save()
        self.assertEqual(config.get(config.load_config(), "stockfish.depth"), 16)

    def test_file_import_and_first_session_work_without_path_or_engine_configuration(self):
        path = self.root / "game.pgn"
        path.write_text('[White "Me"]\n[Black "Other"]\n[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 *', encoding="utf-8")
        window = MainWindow()
        window._selftest = True
        self.widgets.append(window)
        settings = window._page("settings")
        failures = []
        with patch("ui.tabs.settings.QFileDialog.getOpenFileNames", return_value=([str(path)], "")):
            window._goto_import()
        settings._worker.failed.connect(failures.append)
        self.assertTrue(settings._worker.wait(15000))
        APP.processEvents()
        self.assertEqual(failures, [])
        self.assertGreater(db.game_counts()["total"], 0)
        self.assertFalse(settings.in_local.text())
        home = window._page("home").home
        home.refresh()
        self.assertTrue(home.btn_review.isEnabled())
        with patch("ui.tabs.training.ReviewDialog") as review:
            home.btn_review.click()
            self.assertGreater(len(review.call_args.args[0]), 0)
            self.assertEqual(review.call_args.args[1], "problem")

    def test_cancel_file_picker_does_not_start_a_worker(self):
        tab = self.settings()
        with patch("ui.tabs.settings.QFileDialog.getOpenFileNames", return_value=([], "")):
            tab.btn_import_files.click()
        self.assertIsNone(tab._worker)

    def test_training_time_limits_today_and_session_item_count(self):
        cfg = config.load_config()
        config.set_(cfg, "training.session_minutes", 1)
        config.save_config(cfg)
        for san in ("e4", "d4"):
            db.add_problem(fen=chess.STARTING_FEN, context_sans="", target_san=san,
                source_game_id="g", source="human", ply=1, origin="line")
        home = HomeTab()
        home.refresh()
        self.widgets.append(home)
        self.assertIn("1문제", home.lbl_now.text())
        self.assertEqual(config.session_problem_limit(cfg), 1)


if __name__ == "__main__":
    unittest.main()
