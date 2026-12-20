"""chess-brain entry point.

    python main.py
    chess-brain.exe            # PyInstaller 빌드본 (더블클릭)
    chess-brain.exe --selftest # 빌드 검증용: 오프스크린으로 1.5초 띄우고 종료

Needs PySide6 + python-chess. Google Drive and Stockfish are optional and
only light up the features that use them.
"""
from __future__ import annotations

import sys


def _set_app_identity() -> None:
    """Windows 작업표시줄에서 이 앱을 자기 아이콘/ID로 묶는다."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "spidychoipro.chess-brain"
        )
    except Exception:
        pass


def _timing():
    """Env-guarded phase logger (CHESS_BRAIN_TIMING=1 로 켬).

    Windows GUI exe 는 stdout 이 없어서 temp 파일로 기록한다.
    """
    import os
    import tempfile
    import time
    from pathlib import Path

    if os.environ.get("CHESS_BRAIN_TIMING") != "1":
        return None
    path = Path(tempfile.gettempdir()) / "chess_brain_timing.txt"
    t0 = time.perf_counter()

    def log(label: str) -> None:
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{label} {time.perf_counter() - t0:.3f}\n")

    return log


def _crash_log(exc: BaseException) -> None:
    """GUI 빌드는 콘솔이 없어 시작 예외가 조용히 사라진다. 파일로 남긴다 (#219)."""
    import tempfile
    import traceback
    from datetime import datetime
    from pathlib import Path

    try:
        path = Path(tempfile.gettempdir()) / "chess_brain_crash.txt"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n=== {datetime.now().isoformat()} ===\n")
            f.write("".join(traceback.format_exception(exc)))
    except Exception:
        pass


def _drive_ready() -> bool:
    """Whether the Google Drive client libs made it into this build."""
    try:
        import google.auth  # noqa: F401
        import google.auth.transport.requests  # noqa: F401
        import google_auth_oauthlib.flow  # noqa: F401
        import googleapiclient.discovery  # noqa: F401
        import googleapiclient.http  # noqa: F401
        return True
    except Exception:
        return False


def _selftest() -> int:
    """Offscreen launch check, isolated from the user's real data (#221).

    Runs against a throwaway empty home (temp DB/config) so a huge
    imported database cannot make the build check crawl, and the check
    never touches real data. CHESS_BRAIN_HOME must be set before any
    core/ui import resolves data/config paths.
    """
    import os
    import shutil
    import tempfile

    home = tempfile.mkdtemp(prefix="chess-brain-selftest-")
    prev = os.environ.get("CHESS_BRAIN_HOME")
    os.environ["CHESS_BRAIN_HOME"] = home
    try:
        return _run_selftest()
    finally:
        if prev is None:
            os.environ.pop("CHESS_BRAIN_HOME", None)
        else:
            os.environ["CHESS_BRAIN_HOME"] = prev
        shutil.rmtree(home, ignore_errors=True)


def _run_selftest() -> int:
    """Offscreen launch check for packaged builds.

    Requires a working Qt platform plugin; the marker file proves the
    window was created and the event loop ran at least 1.5s.
    """
    import os
    import tempfile
    from pathlib import Path

    log = _timing()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from core import db
    from ui import theme
    from ui.main import MainWindow

    db.init_db()
    app = QApplication(sys.argv)
    theme.apply(app)
    window = MainWindow()
    window._selftest = True
    window.show()
    if log:
        log("selftest-shown")

    # 모든 탭을 한 번씩 열어본다. frozen 빌드에서 탭별 import 가 깨지면
    # (예전의 unittest 처럼) 여기서 바로 예외가 나서 빌드 단계에서 잡힌다.
    for i in range(window.nav.count()):
        window.nav.setCurrentRow(i)
        app.processEvents()
    if log:
        log("selftest-tabs")

    from ui.widgets import ReviewDialog

    items = db.problems_due(source=None, soft=True)
    if items:
        dialog = ReviewDialog(
            items, "problem", title="셀프테스트", parent=window
        )
        dialog.show()

    QTimer.singleShot(1500, app.quit)
    app.exec()
    if log:
        log("selftest-exec-done")
    drive_ok = _drive_ready()
    marker = Path(tempfile.gettempdir()) / "chess_brain_selftest_ok"
    marker.write_text(f"ok drive={drive_ok}", encoding="utf-8")
    try:
        print(f"selftest OK  drive={drive_ok}")
    except Exception:
        pass
    return 0


def main() -> int:
    try:
        return _main()
    except Exception as exc:
        _crash_log(exc)
        return 1


def _blocked_environment_screen() -> int:
    """Mac(네이티브/Wine)이면 차단 화면만 보여주고 종료한다. Linux Wine은 허용."""
    from core.platform_guard import blocking_message, detect_blocked_environment

    reason = detect_blocked_environment()
    if not reason:
        return -1
    msg = blocking_message(reason)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication(sys.argv)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("chess-brain — Windows/Linux 전용")
        box.setText(msg)
        box.setStandardButtons(QMessageBox.StandardButton.Close)
        box.exec()
    except Exception:
        print(msg)
    return 1


def _main() -> int:
    blocked = _blocked_environment_screen()
    if blocked >= 0:
        return blocked
    if "--selftest" in sys.argv:
        return _selftest()

    log = _timing()

    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        print("PySide6 가 필요합니다:  pip install -r requirements.txt")
        return 1
    if log:
        log("import-pyside")

    from core import db
    from ui import theme
    from ui.main import MainWindow

    db.init_db()
    if log:
        log("db-init")

    _set_app_identity()
    app = QApplication(sys.argv)
    sys.excepthook = lambda _t, exc, _tb: _crash_log(exc)
    if log:
        log("app-created")
    app.setApplicationName("chess-brain")
    app.setWindowIcon(theme.icon("logo", theme.ACCENT))
    theme.apply(app)
    window = MainWindow()
    if log:
        log("window-built")
    window.show()

    from ui.window_style import apply_modern_window

    apply_modern_window(window)
    if log:
        log("shown")
    rc = app.exec()
    if log:
        log("exec-done")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())