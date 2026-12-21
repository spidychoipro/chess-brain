"""#288 설정 안전(UX-06·13): 복구 후 위젯 갱신, 자동 감지 저장,
실행 버튼 상단·접이식 도움말, 자동 저장 정책 통일, 실패 상태 표시."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from core import config, db
from ui.tabs.settings import SettingsTab

APP = QApplication.instance() or QApplication([])


class SettingsSafety288Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patcher = patch("core.utils.project_root", return_value=self.root)
        self.patcher.start()
        db.init_db()
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            for attr in ("_worker", "_refresh_worker"):
                worker = getattr(widget, attr, None)
                if worker is not None:
                    worker.wait(10000)
            widget.close()
            widget.deleteLater()
        APP.processEvents()
        self.patcher.stop()
        self.temp.cleanup()

    def settings(self):
        widget = SettingsTab()
        self.widgets.append(widget)
        widget.show()
        APP.processEvents()
        return widget

    def stored(self, key):
        return config.get(config.load_config(), key)

    # -- UX-06 복구 ------------------------------------------------------
    def test_restore_refreshes_widgets_and_next_save_keeps_restored(self):
        cfg = config.load_config()
        config.set_(cfg, "chesscom.username", "before")
        config.set_(cfg, "stockfish.depth", 12)
        config.save_config(cfg)
        tab = self.settings()
        tab.in_username.setText("stale-unsaved")
        self.assertTrue(tab._dirty)

        def fake_restore(_path):
            restored = config.load_config()
            config.set_(restored, "chesscom.username", "restored-user")
            config.set_(restored, "stockfish.depth", 9)
            config.save_config(restored)
            return self.root / "config.json"

        with patch("core.backup.backup_dir", return_value=self.root), \
                patch("ui.tabs.settings.QFileDialog.getOpenFileName",
                      return_value=(str(self.root / "backup.json"), "")), \
                patch("ui.tabs.settings.QMessageBox.question",
                      return_value=QMessageBox.Yes), \
                patch("core.backup.restore_backup", side_effect=fake_restore), \
                patch.object(tab, "refresh_async"):
            tab._restore_backup()
        self.assertEqual(tab.in_username.text(), "restored-user")
        self.assertEqual(tab.sp_depth.value(), 9)
        self.assertFalse(tab._dirty)
        self.assertEqual(tab.btn_save.text(), "설정 저장")
        self.assertIn("복구 완료", tab.lbl_status.text())
        # 다음 저장이 복구 설정을 옛 위젯 값으로 덮지 않는다.
        tab._save()
        self.assertEqual(self.stored("chesscom.username"), "restored-user")
        self.assertEqual(self.stored("stockfish.depth"), 9)

    def test_restore_failure_shows_status_label(self):
        tab = self.settings()
        with patch("core.backup.backup_dir", return_value=self.root), \
                patch("ui.tabs.settings.QFileDialog.getOpenFileName",
                      return_value=(str(self.root / "backup.json"), "")), \
                patch("ui.tabs.settings.QMessageBox.question",
                      return_value=QMessageBox.Yes), \
                patch("ui.tabs.settings.QMessageBox.warning"), \
                patch("core.backup.restore_backup",
                      side_effect=ValueError("무결성 검사 실패")):
            tab._restore_backup()
        self.assertIn("복구 실패", tab.lbl_status.text())
        self.assertIn("무결성", tab.lbl_status.text())

    # -- UX-06 자동 감지 --------------------------------------------------
    def test_quiet_detect_persists_only_stockfish_and_keeps_other_dirty(self):
        tab = self.settings()
        tab.in_username.setText("unsaved-name")
        self.assertTrue(tab._dirty)
        tab._apply_stockfish("/engines/stockfish.exe", quiet=True)
        self.assertEqual(tab.in_stockfish.text(), "/engines/stockfish.exe")
        self.assertEqual(self.stored("stockfish.path"), "/engines/stockfish.exe")
        # 다른 미저장 입력은 몰래 저장되지 않고 dirty로 남는다.
        self.assertNotEqual(self.stored("chesscom.username"), "unsaved-name")
        self.assertTrue(tab._dirty)
        self.assertIn("●", tab.btn_save.text())
        self.assertIn("자동 감지해 저장", tab.lbl_status.text())
        self.assertIn("미저장 변경", tab.lbl_status.text())

    def test_detect_when_clean_stays_clean_and_not_found_shows_status(self):
        tab = self.settings()
        tab._apply_stockfish("/engines/stockfish.exe")
        self.assertFalse(tab._dirty)
        self.assertEqual(self.stored("stockfish.path"), "/engines/stockfish.exe")
        tab._apply_stockfish(None)
        self.assertIn("찾지 못했어요", tab.lbl_status.text())

    def test_detect_failure_shows_status_label(self):
        tab = self.settings()
        with patch("core.engine.find_stockfish",
                   side_effect=OSError("탐색 실패")):
            tab._detect_stockfish(quick=True)
        self.assertIn("자동 감지 실패", tab.lbl_status.text())

    def test_browse_local_persists_only_folder(self):
        tab = self.settings()
        tab.in_username.setText("unsaved-name")
        folder = str(self.root / "games")
        with patch("ui.tabs.settings.QFileDialog.getExistingDirectory",
                   return_value=folder):
            tab._browse_local()
        self.assertEqual(self.stored("local.pgn_folder"), folder)
        self.assertNotEqual(self.stored("chesscom.username"), "unsaved-name")
        self.assertTrue(tab._dirty)
        self.assertIn("저장했어요", tab.lbl_status.text())

    # -- UX-13 레이아웃·도움말·정책 고지 ---------------------------------
    def test_chesscom_actions_above_browser_and_help(self):
        tab = self.settings()
        layout = tab._chesscom_layout
        order = []
        for i in range(layout.count()):
            item = layout.itemAt(i)
            order.append(item.layout() or item.widget())
        def pos(widget):
            return order.index(widget)
        # 실행 버튼 묶음(FlowLayout)이 브라우저 선택·레거시·도움말보다 위
        fetch_pos = next(i for i, o in enumerate(order)
                         if o is not None and hasattr(o, "count")
                         and any(o.itemAt(j).widget() is tab.btn_history_download
                                 for j in range(o.count())))
        self.assertLess(fetch_pos, pos(tab.cb_browser))
        self.assertLess(fetch_pos, pos(tab.in_fetch_script))
        self.assertLess(fetch_pos, pos(tab.lbl_history_help))
        self.assertLess(fetch_pos, pos(tab.lbl_everyday_help))

    def test_chesscom_help_is_collapsible(self):
        tab = self.settings()
        for help_widget in (tab.lbl_history_help, tab.lbl_everyday_help):
            buttons = help_widget.findChildren(QPushButton)
            self.assertTrue(any("자세히" in b.text() for b in buttons))

    def test_save_policy_is_disclosed(self):
        tab = self.settings()
        self.assertIn("자동 저장", tab.lbl_save_policy.text())
        self.assertIn("설정 저장", tab.lbl_save_policy.text())

    # -- UX-13 자동 저장 정책 통일 ---------------------------------------
    def test_history_download_validates_before_autosave_then_saves(self):
        tab = self.settings()
        tab.in_username.setText("someone")
        tab.in_local.setText("/tmp/games")
        self.assertTrue(tab._dirty)
        with patch.object(tab, "_run", return_value=True) as run:
            tab._history_download()
        run.assert_called_once()
        self.assertEqual(self.stored("chesscom.username"), "someone")
        self.assertFalse(tab._dirty)

        tab.in_username.setText("")
        tab.in_local.setText("/tmp/other")
        with patch.object(tab, "_run", return_value=True) as run:
            tab._history_download()
        run.assert_not_called()
        self.assertIn("아이디가 필요", tab.lbl_status.text())
        # 검증 실패 시 다른 미저장 입력까지 저장하지 않는다.
        self.assertNotEqual(self.stored("local.pgn_folder"), "/tmp/other")

    def test_fetch_now_autosaves_dirty_inputs(self):
        tab = self.settings()
        tab.in_username.setText("fetcher")
        with patch.object(tab, "_run", return_value=True) as run, \
                patch("core.chesscom.should_full_fetch", return_value=False):
            tab._fetch_now()
        run.assert_called_once()
        self.assertEqual(self.stored("chesscom.username"), "fetcher")
        self.assertFalse(tab._dirty)

    def test_action_aborts_when_autosave_fails(self):
        tab = self.settings()
        tab.in_username.setText("someone")
        with patch("ui.tabs.settings.cfg_mod.save_config",
                   side_effect=OSError("disk full")), \
                patch.object(tab, "_run", return_value=True) as run:
            tab._history_download()
        run.assert_not_called()
        self.assertTrue(tab._dirty)
        self.assertIn("저장 실패", tab.lbl_status.text())

    # -- 모든 실패는 상태 라벨에 -----------------------------------------
    def test_validation_and_open_failures_show_status(self):
        tab = self.settings()
        tab.in_local.setText("")
        tab._open_local()
        self.assertIn("폴더를 선택", tab.lbl_status.text())
        tab._pull_drive()
        self.assertIn("로컬 PGN 폴더", tab.lbl_status.text())
        tab._pull_rclone()
        self.assertIn("로컬 PGN 폴더", tab.lbl_status.text())
        tab.in_local.setText(str(self.root))
        tab.in_rclone_remote.setText("")
        tab._pull_rclone()
        self.assertIn("rclone 원격", tab.lbl_status.text())
        tab._mount_drive()
        self.assertIn("rclone 원격", tab.lbl_status.text())
        tab._use_mount_as_local()
        self.assertIn("드라이브 문자", tab.lbl_status.text())
        with patch("ui.tabs.settings.QDesktopServices.openUrl",
                   return_value=False):
            tab._userscript_install()
        self.assertIn("열지 못했어요", tab.lbl_status.text())

    def test_drive_failures_show_status(self):
        tab = self.settings()
        with patch("ui.tabs.settings.QFileDialog.getOpenFileName",
                   return_value=(str(self.root / "credentials.json"), "")), \
                patch("ui.tabs.settings.drive.install_credentials",
                      side_effect=OSError("쓰기 실패")):
            tab._pick_credentials()
        self.assertIn("credentials.json 저장 실패", tab.lbl_status.text())
        with patch("ui.tabs.settings.drive.build_service",
                   side_effect=FileNotFoundError):
            tab._authorize()
        self.assertIn("인증 실패", tab.lbl_status.text())
        with patch("ui.tabs.settings.drive.build_service", return_value=None):
            tab._check_folder()
        self.assertIn("폴더 확인 실패", tab.lbl_status.text())

    def test_update_failure_shows_status(self):
        tab = self.settings()
        tab._on_update_failed("네트워크 오류")
        self.assertIn("업데이트 확인 실패", tab.lbl_status.text())


if __name__ == "__main__":
    unittest.main()
