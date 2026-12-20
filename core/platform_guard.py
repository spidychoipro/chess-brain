"""Windows 전용 차단: macOS / Wine 환경 감지.

chess-brain 배포본은 Windows 전용이다. Mac에서 소스로 실행하거나
Wine으로 exe를 돌리면 브라우저 탐지·Stockfish·경로 가정이 깨져
이상하게 동작하므로, 시작하자마자 차단 화면을 보여주고 종료한다.
"""
from __future__ import annotations

import os
import sys
from typing import Mapping, Optional


def _wine_registry_present() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Wine"):
            return True
    except OSError:
        return False


def _wine_ntdll_present() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return hasattr(ctypes.windll.ntdll, "wine_get_version")
    except Exception:
        return False


def detect_blocked_environment(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None) -> str:
    """차단 사유 이름('macOS'/'Wine') 또는 ''(정상 Windows 등)."""
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if platform == "darwin":
        return "macOS"
    if any(environ.get(k) for k in
           ("WINEPREFIX", "WINELOADER", "WINEDLLOVERRIDES", "WINEDEBUG")):
        return "Wine"
    if platform == "win32" and (_wine_registry_present()
                                or _wine_ntdll_present()):
        return "Wine"
    return ""


def blocking_message(reason: str) -> str:
    return (f"chess-brain은 Windows 전용 앱입니다.\n\n"
            f"지금 환경({reason})에서는 실행할 수 없습니다. "
            "Windows PC에서 실행해 주세요.\n"
            "Mac/Wine에서는 브라우저 연동과 엔진 실행이 보장되지 않아 "
            "데이터가 깨지는 것을 막기 위해 차단합니다.")
