"""테마 선택 + 시작 속도 회귀 테스트."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ThemePickerTests(unittest.TestCase):
    def test_themes_exist_and_stylesheet_is_palette_based(self):
        # 색이 palette() 참조라 스타일시트는 전 테마 공용 한 장이다.
        # 전환 때 setStyleSheet를 다시 부르지 않는 게 속도 핵심이다.
        from ui import theme
        self.assertEqual(
            set(theme.THEMES), {"default", "dracula", "dark", "light"})
        sheets = {name: theme.stylesheet(name) for name in theme.THEMES}
        self.assertEqual(len(set(sheets.values())), 1)
        sheet = sheets["default"]
        self.assertIn("palette(window)", sheet)
        self.assertNotIn("#282a36", sheet)
        self.assertNotIn("font-variant-numeric", sheet)
        # 색 리터럴이 남아 있으면 그 부분만 테마 전환에 안 따라온다.
        import re
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{6}\b", sheet), [])
        # 모든 토큰이 역할로 접혀 있어야 한다.
        self.assertLessEqual(set(theme._DEFAULT_PALETTE),
                             set(theme._TOKEN_ROLE))

    def test_unknown_theme_falls_back(self):
        from ui import theme
        self.assertEqual(theme.normalize_theme("nope"), "default")
        self.assertEqual(theme.stylesheet("nope"), theme.stylesheet("default"))

    def test_config_default_theme(self):
        from core import config
        self.assertEqual(config.DEFAULTS["ui"]["theme"], "default")

    def test_settings_has_theme_picker(self):
        src = (ROOT / "ui/tabs/settings.py").read_text(encoding="utf-8")
        self.assertIn("self.cb_theme", src)
        self.assertIn('"ui.theme"', src)

    def test_db_not_imported_before_window(self):
        src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        head = src.split("class MainWindow")[0]
        self.assertNotIn(", db", head.split("from core import")[1].split("#")[0])


if __name__ == "__main__":
    unittest.main()


class ProgressContrastTests(unittest.TestCase):
    @staticmethod
    def _lum(hex_color):
        h = hex_color.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
               for c in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]

    def _contrast(self, a, b):
        la, lb = sorted((self._lum(a), self._lum(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    def test_progress_text_readable_all_themes(self):
        from ui import theme
        for name, (_title, pal) in theme.THEMES.items():
            for bg_key in ("PROGRESS_BG", "ACCENT_STRONG"):
                self.assertGreaterEqual(
                    self._contrast(pal["PROGRESS_TEXT"], pal[bg_key]), 4.5,
                    f"{name} progress text on {bg_key}")

    def test_stylesheet_cached_and_window_colorref(self):
        from ui import theme
        from ui.window_style import _colorref, _is_dark
        self.assertIs(theme.stylesheet("dracula"), theme.stylesheet("dracula"))
        self.assertEqual(_colorref("#2e3a28"), 0x00283A2E)
        self.assertTrue(_is_dark("#282a36"))
        self.assertFalse(_is_dark("#f3efe4"))

    def test_theme_change_skips_full_refresh(self):
        src = (ROOT / "ui/tabs/settings.py").read_text(encoding="utf-8")
        self.assertIn("emit_saved=False", src)
        self.assertIn("refresh_theme_chrome", src)
        main_src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        self.assertIn("def refresh_theme_chrome", main_src)


class ThemeSwitchSpeedTests(unittest.TestCase):
    def test_icon_sizes_only_what_is_used(self):
        from ui import theme
        # 내비 아이콘은 20px 한 장만 렌더링한다 (전환 딜레이 방지).
        self.assertEqual(theme._ICON_SIZES_DEFAULT, (20,))
        self.assertIn(32, theme._ICON_SIZES["logo"])

    def test_prewarm_fills_caches_without_changing_theme(self):
        from ui import theme
        before = theme._current_theme
        theme.prewarm()
        self.assertEqual(theme._current_theme, before)
        for name in theme.THEMES:
            self.assertIn(name, theme._SHEET_CACHE)

    def test_hidden_drain_does_not_block_first_paint(self):
        # 첫 전환 paint 727/643ms (2026-12-22 Windows): 숨은 위젯
        # drain이 singleShot(0)로 첫 paint와 경쟁하면 안 된다.
        from ui import theme
        self.assertGreaterEqual(theme._DRAIN_DELAY_MS, 300)
        self.assertGreaterEqual(theme._DRAIN_INTERVAL_MS, 16)
        self.assertLessEqual(theme._DRAIN_SLICE_S, 0.004)
        src = (ROOT / "ui/theme.py").read_text(encoding="utf-8")
        self.assertNotIn("singleShot(0, lambda: _drain_stale", src)
        self.assertIn("def prewarm_async", src)
        main_src = (ROOT / "ui/main.py").read_text(encoding="utf-8")
        self.assertIn("theme.prewarm_async", main_src)
        ws = (ROOT / "ui/window_style.py").read_text(encoding="utf-8")
        self.assertIn("_mica_applied", ws)

    def test_no_universal_selector(self):
        from ui import theme
        self.assertNotIn("\n* {", theme.stylesheet("default"))

    def test_switch_is_palette_only_and_timing_logged(self):
        theme_src = (ROOT / "ui/theme.py").read_text(encoding="utf-8")
        # setStyleSheet는 첫 적용 가드 안에서 한 번만.
        self.assertEqual(theme_src.count("app.setStyleSheet("), 1)
        self.assertIn("_cb_sheet_applied", theme_src)
        self.assertIn("app.setPalette(build_palette(", theme_src)
        self.assertIn("LAST_APPLY_STATS", theme_src)
        settings_src = (ROOT / "ui/tabs/settings.py").read_text(
            encoding="utf-8")
        self.assertIn("[theme]", settings_src)
        self.assertIn("paint=", settings_src)


class ThemeSwitchColorTests(unittest.TestCase):
    def test_existing_widget_follows_theme_switch(self):
        # setPalette만으로는 polish된 위젯 색이 안 바뀐다.
        # apply가 보이는 위젯을 repolish해야 Dracula 배경이 된다.
        from PySide6.QtWidgets import QApplication, QWidget
        from ui import theme
        app = QApplication.instance() or QApplication([])
        theme.apply(app, "light")
        root = QWidget()
        root.setObjectName("Root")
        root.resize(120, 80)
        root.show()
        app.processEvents()
        try:
            self.assertEqual(
                root.grab().toImage().pixelColor(2, 2).name(),
                theme.THEMES["light"][1]["BG"])
            theme.apply(app, "dracula")
            app.processEvents()
            self.assertEqual(
                root.grab().toImage().pixelColor(2, 2).name(),
                theme.THEMES["dracula"][1]["BG"])
        finally:
            root.close()
            theme.apply(app, "default")


class WindowIconTests(unittest.TestCase):
    def test_window_icon_physical_sizes_no_dpr(self):
        # run-dev 작업표시줄에 기본 창 아이콘이 떴다 (2026-12-22).
        # 창 아이콘은 DPR 태그 없는 물리 크기 픽스맵이어야 한다.
        from ui import theme
        self.assertIn(32, theme._WINDOW_ICON_SIZES)
        self.assertIn(48, theme._WINDOW_ICON_SIZES)
        src = (ROOT / "ui/theme.py").read_text(encoding="utf-8")
        body = src.split("def window_icon", 1)[1].split("def icon_label", 1)[0]
        self.assertNotIn("setDevicePixelRatio", body)
        for rel in ("main.py", "ui/main.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("theme.window_icon()", text)
            self.assertNotIn('setWindowIcon(theme.icon("logo"', text)


class TaskbarIdentityTests(unittest.TestCase):
    def test_relaunch_icon_registered_on_window(self):
        # PR #315(물리 크기 QIcon) 후에도 작업표시줄은 기본 아이콘이었다.
        # AUMID에 연결된 아이콘 리소스가 없어서이므로 창 속성스토어에
        # RelaunchIconResource를 등록해야 한다 (2026-12-22).
        src = (ROOT / "ui/window_style.py").read_text(encoding="utf-8")
        self.assertIn("SHGetPropertyStoreForWindow", src)
        self.assertIn("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3", src)
        self.assertIn("chess-brain.ico", src)
        self.assertIn("0x0080", src)  # WM_SETICON
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("apply_taskbar_identity(window)", main)
