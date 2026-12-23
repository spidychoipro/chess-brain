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
    """core.timing 의 단계 로거를 돌려준다 (꺼져 있으면 None)."""
    from core import timing

    return timing.log if timing.enabled() else None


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
    from core import config as _cfg
    _loaded = _cfg.load_config()
    theme.apply(app, _cfg.get(_loaded, "ui.theme", "default"))
    window = MainWindow(cfg=_loaded)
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

    dialog = None
    items = db.problems_due(source=None, soft=True)
    if items:
        dialog = ReviewDialog(
            items, "problem", title="셀프테스트", parent=window
        )
        dialog.show()

    def _finish() -> None:
        # 마커를 먼저 쓴다. closeEvent 가 워커 정리를 기다리다
        # os._exit(0) 으로 끝내는 경로가 있어, exec() 뒤에 쓰면
        # 통과했는데도 마커가 없을 수 있다.
        drive_ok = _drive_ready()
        marker = Path(tempfile.gettempdir()) / "chess_brain_selftest_ok"
        marker.write_text(f"ok drive={drive_ok}", encoding="utf-8")
        try:
            print(f"selftest OK  drive={drive_ok}", flush=True)
        except Exception:
            pass
        if log:
            log("selftest-marker")
        # quit 으로 바로 끝내면 closeEvent 를 건너뛰어, 탭/헤더
        # 새로고침·테마 프리웜 같은 백그라운드 QThread 가 도는 채로
        # 인터프리터/Qt teardown 이 그것들을 파괴하다 abort 한다
        # (마커는 ok 인데 exit=-1073740791 / 0xC0000409).
        # 실제 종료 경로(window.close())로 워커부터 정리한다.
        if dialog is not None:
            dialog.close()
        window.close()

    QTimer.singleShot(1500, _finish)
    # 닫기가 끝나지 않으면 빌드의 60초 타임아웃까지 매달리지 말고 실패로 끝낸다.
    QTimer.singleShot(15000, lambda: os._exit(1))
    app.exec()
    if log:
        log("selftest-exec-done")
    # 검증용 일회성 프로세스다. closeEvent 가 추적하는 워커는 정리됐지만,
    # 추적 밖 스레드가 남아 있으면 return 뒤 teardown 에서 다시 abort 할 수
    # 있어 여기서 바로 끝낸다. 임시 홈 정리는 best-effort 로만 한다.
    import shutil

    home = os.environ.get("CHESS_BRAIN_HOME")
    if home:
        shutil.rmtree(home, ignore_errors=True)
    os._exit(0)


def _make_ctrl_c_handler(window, force_exit=None):
    """터미널 Ctrl+C 핸들러를 만든다.

    첫 번째 Ctrl+C는 창 X 버튼과 같은 경로(window.close())로 안전하게
    닫는다. closeEvent가 작업 정리를 기다리며 종료를 미루는 동안 두 번째
    Ctrl+C가 오면 강제 종료한다.
    """
    import os

    count = 0

    def handler(signum=None, frame=None):
        nonlocal count
        count += 1
        if count >= 2:
            (force_exit or (lambda: os._exit(130)))()
            return
        window.close()

    return handler


def _install_ctrl_c_handler(window):
    """SIGINT(Ctrl+C)를 Qt 이벤트 루프에서 처리하게 연결한다.

    Qt의 C++ 이벤트 루프(app.exec())는 Python 시그널 핸들러를 깨우지
    않으므로, 주기적 QTimer로 Python 바이트코드가 돌 틈을 만들어
    핸들러가 실행되게 한다. 반환한 타이머는 참조를 유지해야 한다.
    """
    import signal

    try:
        signal.signal(signal.SIGINT, _make_ctrl_c_handler(window))
    except (ValueError, OSError, AttributeError):
        return None
    try:
        from PySide6.QtCore import QTimer

        timer = QTimer(window)
        timer.timeout.connect(lambda: None)
        timer.start(200)
        return timer
    except Exception:
        return None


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

    # DB 초기화(백업 회전·마이그레이션·백필)는 창이 뜬 뒤로 미룬다.
    # 아이콘 클릭부터 창 표시까지가 체감 시작 속도라서, 그 구간에는
    # 창을 만드는 데 꼭 필요한 import 만 둔다.
    from ui import theme
    from ui.main import MainWindow

    if log:
        log("import-ui")

    _set_app_identity()
    app = QApplication(sys.argv)
    sys.excepthook = lambda _t, exc, _tb: _crash_log(exc)
    if log:
        log("app-created")
    app.setApplicationName("chess-brain")
    from core import config as _cfg
    _loaded = _cfg.load_config()
    theme.apply(app, _cfg.get(_loaded, "ui.theme", "default"))
    # 아이콘은 테마 적용 뒤에 만들어야 제목 아이콘이 테마 색을 따른다.
    app.setWindowIcon(theme.window_icon())
    window = MainWindow(cfg=_loaded)
    if log:
        log("window-built")
    window.show()
    # 작업표시줄 버튼은 창이 뜬 뒤 생긴다. 뜬 뒤 한 번 더 걸어야
    # python.exe 기본 아이콘이 아니라 앱 아이콘이 붙는다.
    window.setWindowIcon(theme.window_icon())
    app.setWindowIcon(theme.window_icon())
    if log:
        log("shown")
    # 터미널에서 실행(run-dev.ps1)했을 때 Ctrl+C로도 종료할 수 있게 한다.
    _ctrl_c_timer = _install_ctrl_c_handler(window)  # noqa: F841 - 참조 유지

    # 작업표시줄 등록·DWM 스타일은 첫 paint 뒤로 미룬다. exec() 전에
    # 동기 실행하면 그만큼 창이 늦게 뜬다 (2026-12-22 시작 느림).
    def _style_window():
        from ui.window_style import apply_modern_window, apply_taskbar_identity

        # AUMID만으로는 작업표시줄 아이콘이 기본값으로 떨어진다.
        # Relaunch 아이콘 리소스를 창에 직접 등록한다.
        apply_taskbar_identity(window)
        apply_modern_window(window)
        if log:
            log("window-styled")

    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, _style_window)
    rc = app.exec()
    if log:
        log("exec-done")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())