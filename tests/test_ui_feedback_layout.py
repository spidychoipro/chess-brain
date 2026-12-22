"""UI 피드백·레이아웃 회귀: 빈 상태 버튼, 최소 창, 줄바꿈, 설정 저장/작업 중."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from core import config, db
from ui.main import MainWindow
from ui.tabs.mistakes import MistakesTab
from ui.tabs.pages import ExplorePage, GrowthPage
from ui.tabs.settings import SettingsTab
from ui.widgets import FlowLayout

APP = QApplication.instance() or QApplication([])


def wait_worker(page):
    for _ in range(50):
        worker = getattr(page, "_refresh_worker", None)
        if worker is not None:
            worker.wait(5000)
        APP.processEvents()
        if getattr(page, "_refresh_worker", None) is None:
            return
    raise AssertionError("refresh worker did not finish")


class UiFeedbackLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patcher = patch("core.utils.project_root",
                             return_value=Path(self.temp.name))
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

    def track(self, widget):
        self.widgets.append(widget)
        return widget

    # -- 1. 성장/탐색 빈 상태 버튼 -------------------------------------------

    def test_growth_prepare_button_disabled_until_counts_known(self):
        page = self.track(GrowthPage())
        self.assertIsNone(page._games_total)
        self.assertFalse(page.btn_prepare.isEnabled())
        # 조회 실패 뒤에는 '다시 확인하기'로 재시도할 수 있고,
        # 모르는 상태로 가져오기/내 대국 어느 쪽으로도 보내지 않는다.
        emitted = []
        page.openImport.connect(lambda: emitted.append("import"))
        page.openGames.connect(lambda: emitted.append("games"))
        page._apply_failed("boom")
        self.assertTrue(page.btn_prepare.isEnabled())
        self.assertEqual(page.btn_prepare.text(), "다시 확인하기")
        page.btn_prepare.click()
        self.assertEqual(emitted, [])
        wait_worker(page)
        # 빈 DB 조회가 끝나면 가져오기로 안내하고 버튼이 켜진다.
        self.assertEqual(page._games_total, 0)
        self.assertTrue(page.btn_prepare.isEnabled())
        self.assertEqual(page.btn_prepare.text(), "대국 파일 가져오기")
        page.btn_prepare.click()
        self.assertEqual(emitted, ["import"])

    def test_growth_prepare_routes_to_games_when_games_exist(self):
        db.upsert_game("g", "human", pgn_text="", headers={})
        page = self.track(GrowthPage())
        page.refresh()  # 동기 조회: _games_total이 채워져야 한다
        self.assertEqual(page._games_total, 1)
        self.assertTrue(page.btn_prepare.isEnabled())
        self.assertEqual(page.btn_prepare.text(), "내 대국에서 분석 준비하기")
        emitted = []
        page.openGames.connect(lambda: emitted.append("games"))
        page.openImport.connect(lambda: emitted.append("import"))
        page.btn_prepare.click()  # 예전에는 AttributeError였다
        self.assertEqual(emitted, ["games"])

    def test_explore_prepare_disabled_until_counts_known(self):
        db.upsert_game("g", "human", pgn_text="", headers={})
        page = self.track(ExplorePage())
        # 조회 완료 전에는 비활성: 대국이 있어도 가져오기로 보내지 않는다.
        self.assertFalse(page.btn_prepare.isEnabled())
        emitted = []
        page.openGames.connect(lambda: emitted.append("games"))
        page.openImport.connect(lambda: emitted.append("import"))
        page.btn_prepare.click()
        self.assertEqual(emitted, [])
        wait_worker(page)
        self.assertTrue(page.btn_prepare.isEnabled())
        self.assertEqual(page.btn_prepare.text(), "내 대국에서 국면 선택하기")
        page.btn_prepare.click()
        self.assertEqual(emitted, ["games"])

    def test_explore_prepare_empty_routes_to_import_after_lookup(self):
        page = self.track(ExplorePage())
        wait_worker(page)
        self.assertTrue(page.btn_prepare.isEnabled())
        self.assertEqual(page.btn_prepare.text(), "대국 파일 가져오기")
        emitted = []
        page.openImport.connect(lambda: emitted.append("import"))
        page.btn_prepare.click()
        self.assertEqual(emitted, ["import"])

    # -- 2. 최소 창 크기 + 줄바꿈 ---------------------------------------------

    def test_main_window_minimum_size_and_compact_sidebar(self):
        window = self.track(MainWindow())
        window._selftest = True
        # #291 UX-16: 150% 배율·분할 화면을 위해 최소 너비를 낮췄다.
        self.assertEqual(window.minimumWidth(), 720)
        self.assertEqual(window.minimumHeight(), 560)
        window.show()
        window.resize(700, 500)  # 최소 크기 아래로는 줄지 않는다
        APP.processEvents()
        self.assertGreaterEqual(window.width(), 720)
        self.assertGreaterEqual(window.height(), 560)
        # 860px 미만: 헤더 버튼은 '더보기' 메뉴로 접힌다.
        self.assertTrue(window.btn_overflow.isVisible())
        self.assertFalse(window.btn_refresh.isVisible())
        self.assertFalse(window.btn_update.isVisible())
        # 좁은 구간: 사이드바 아이콘만 + 툴팁, 브랜드/부제 숨김
        self.assertEqual(window.nav.width(), 72)
        self.assertEqual(window.nav.item(0).text(), "")
        self.assertEqual(window.nav.item(0).toolTip(), "오늘")
        self.assertFalse(window.brand.isVisible())
        self.assertFalse(window.lbl_sub.isVisible())
        window.resize(1080, 680)
        APP.processEvents()
        self.assertEqual(window.nav.width(), 190)
        self.assertEqual(window.nav.item(0).text(), "오늘")
        self.assertTrue(window.brand.isVisible())
        self.assertFalse(window.btn_overflow.isVisible())
        self.assertTrue(window.btn_refresh.isVisible())

    def test_flow_layout_wraps_instead_of_clipping(self):
        host = self.track(QWidget())
        layout = FlowLayout(spacing=8)
        buttons = []
        for i in range(4):
            btn = QPushButton(f"버튼 {i}")
            btn.setFixedWidth(140)
            buttons.append(btn)
            layout.addWidget(btn)
        host.setLayout(layout)
        host.resize(320, 200)
        host.show()
        APP.processEvents()
        rows = {btn.y() for btn in buttons}
        self.assertGreater(len(rows), 1)  # 한 줄에 다 넣지 않고 넘긴다
        for btn in buttons:
            self.assertLessEqual(btn.x() + btn.width(), host.width())

    def test_mistakes_action_buttons_wrap_in_narrow_window(self):
        tab = self.track(MistakesTab())
        tab.resize(640, 760)
        tab.show()
        APP.processEvents()
        buttons = [tab.btn_analyze_h, tab.btn_analyze_b, tab.btn_analyze_all,
                   tab.btn_review, tab.btn_cleanup, tab.btn_restore,
                   tab.btn_refresh]
        rows = {btn.mapTo(tab, btn.rect().topLeft()).y() for btn in buttons}
        self.assertGreater(len(rows), 1)
        for btn in buttons:
            right = btn.mapTo(tab, btn.rect().bottomRight()).x()
            self.assertLessEqual(right, tab.width())

    def test_mistakes_page_scrolls_instead_of_clipping(self):
        tab = self.track(MistakesTab())
        tab.resize(848, 550)
        tab.show()
        APP.processEvents()
        # 예전에는 최소 높이 672px가 강제돼 작은 창에서 잘렸다.
        self.assertEqual(tab.height(), 550)
        self.assertGreater(tab.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(tab.scroll.horizontalScrollBar().maximum(), 0)

    def test_settings_advanced_tab_has_no_huge_horizontal_scroll(self):
        tab = self.track(SettingsTab())
        tab.resize(848, 550)
        tab.show()
        tab.settings_tabs.setCurrentIndex(1)
        APP.processEvents()
        # 줄바꿈 없는 긴 라벨이 최소 너비를 2700px까지 밀던 문제.
        self.assertEqual(tab.scroll.horizontalScrollBar().maximum(), 0)

    # -- 3. 설정 저장·작업 중 피드백 ------------------------------------------

    def test_settings_dirty_marker_and_save_status(self):
        tab = self.track(SettingsTab())
        self.assertFalse(tab._dirty)
        self.assertEqual(tab.btn_save.text(), "설정 저장")
        tab.in_username.setText("someone")
        self.assertTrue(tab._dirty)
        self.assertIn("●", tab.btn_save.text())
        self.assertIn("저장되지 않은 변경", tab.lbl_status.text())
        tab._save()
        self.assertFalse(tab._dirty)
        self.assertEqual(tab.btn_save.text(), "설정 저장")
        self.assertIn("저장됨", tab.lbl_status.text())
        self.assertEqual(
            config.get(config.load_config(), "chesscom.username"), "someone")

    def test_settings_save_failure_keeps_dirty_and_shows_status(self):
        tab = self.track(SettingsTab())
        tab.in_username.setText("someone")
        with patch("ui.tabs.settings.cfg_mod.save_config",
                   side_effect=OSError("disk full")):
            tab._save()
        self.assertTrue(tab._dirty)
        self.assertIn("저장 실패", tab.lbl_status.text())

    def test_settings_busy_disables_actions_and_cancel_works(self):
        tab = self.track(SettingsTab())
        tab.show()

        def slow(on_progress=None, is_cancelled=None):
            for _ in range(200):
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                time.sleep(0.05)
            return {}

        self.assertTrue(tab._run(tab.btn_fetch_now, slow, "받는 중…"))
        APP.processEvents()
        self.assertFalse(tab.btn_dedupe.isEnabled())
        self.assertFalse(tab.btn_save.isEnabled())
        self.assertTrue(tab.btn_cancel_work.isVisible())
        # 작업 중 다른 동작을 시도하면 상태 라벨에 안내가 남는다.
        self.assertFalse(tab._run(tab.btn_dedupe, slow, "정리 중…"))
        self.assertIn("이미 작업이 실행 중", tab.lbl_status.text())
        tab.btn_cancel_work.click()
        self.assertTrue(tab._worker.wait(10000))
        APP.processEvents()
        self.assertIn("취소", tab.lbl_status.text())
        self.assertTrue(tab.btn_dedupe.isEnabled())
        self.assertTrue(tab.btn_save.isEnabled())
        self.assertFalse(tab.btn_cancel_work.isVisible())


if __name__ == "__main__":
    unittest.main()
