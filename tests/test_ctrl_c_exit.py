"""터미널 Ctrl+C 종료: 첫 번째는 안전 종료, 두 번째는 강제 종료."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_main():
    spec = importlib.util.spec_from_file_location(
        "chess_brain_main", ROOT / "main.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeWindow:
    def __init__(self):
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


class CtrlCExitTests(unittest.TestCase):
    def test_first_ctrl_c_closes_window(self):
        main = load_main()
        window = FakeWindow()
        forced = []
        handler = main._make_ctrl_c_handler(
            window, force_exit=lambda: forced.append(True)
        )
        handler()
        self.assertEqual(window.close_calls, 1)
        self.assertEqual(forced, [])

    def test_second_ctrl_c_forces_exit(self):
        main = load_main()
        window = FakeWindow()
        forced = []
        handler = main._make_ctrl_c_handler(
            window, force_exit=lambda: forced.append(True)
        )
        handler()
        handler()
        self.assertEqual(window.close_calls, 1)
        self.assertEqual(forced, [True])

    def test_sigint_installed_with_qt_timer_wakeup(self):
        src = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("signal.signal(signal.SIGINT", src)
        self.assertIn("timer.start(200)", src)
        main_fn = src.split("def _main()")[1]
        self.assertIn("_install_ctrl_c_handler(window)", main_fn)


if __name__ == "__main__":
    unittest.main()
