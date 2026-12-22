"""테마 선택 + 시작 속도 회귀 테스트."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ThemePickerTests(unittest.TestCase):
    def test_themes_exist_and_stylesheets_differ(self):
        from ui import theme
        self.assertEqual(
            set(theme.THEMES), {"default", "dracula", "dark", "light"})
        sheets = {name: theme.stylesheet(name) for name in theme.THEMES}
        self.assertEqual(len(set(sheets.values())), len(sheets))
        self.assertIn("#282a36", sheets["dracula"])
        self.assertNotIn("font-variant-numeric", sheets["default"])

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
