"""지원 플랫폼 정책: Windows + Linux만, Mac은 어떤 경우에도 지원하지 않는다.

- Windows 네이티브: 허용 (현재 안정화 우선순위 1순위)
- Linux 네이티브: 허용 (Arch 기반 우선, 그 외 배포판은 추후 고려)
- Linux 위 Wine: 허용
- macOS 네이티브: 차단
- Mac 위 Wine(CrossOver 등 포함): 차단
- 유일한 예외: Wine 없이 macOS에서 Windows EXE를 직접 설치·실행할 수
  있게 되면 그때 지원을 재검토한다. 그 전까지 Mac 지원 계획은 없다.

Wine으로 Windows exe를 돌리면 ``sys.platform``이 ``win32``로 보이므로,
Wine의 ``wine_get_host_version``으로 실제 호스트 OS를 확인해
Mac 위 Wine과 Linux 위 Wine을 구분한다.
"""
from __future__ import annotations

import os
import sys
from typing import Mapping, Optional

_WINE_ENV_KEYS = ("WINEPREFIX", "WINELOADER", "WINEDLLOVERRIDES", "WINEDEBUG")


def _wine_registry_present() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Wine"):
            return True
    except OSError:
        return False


def _wine_ntdll():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        ntdll = ctypes.windll.ntdll
        return ntdll if hasattr(ntdll, "wine_get_version") else None
    except Exception:
        return None


def _wine_host_system() -> str:
    """Wine 호스트 OS 이름('Darwin'/'Linux' 등) 또는 ''(알 수 없음)."""
    ntdll = _wine_ntdll()
    if ntdll is None or not hasattr(ntdll, "wine_get_host_version"):
        return ""
    try:
        import ctypes
        sysname = ctypes.c_char_p()
        release = ctypes.c_char_p()
        ntdll.wine_get_host_version(
            ctypes.byref(sysname), ctypes.byref(release))
        return (sysname.value or b"").decode("utf-8", "replace")
    except Exception:
        return ""


def _wine_graphics_driver() -> str:
    """Wine 그래픽 드라이버 이름. Mac은 'mac.drv', Linux는 x11/wayland."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Wine\Drivers") as key:
            value, _ = winreg.QueryValueEx(key, "Graphics")
            return str(value)
    except OSError:
        return ""


def _looks_like_mac_host(host_system: str, environ: Mapping[str, str]) -> bool:
    host = host_system.strip().lower()
    if host in ("darwin", "macos", "mac os", "mac"):
        return True
    if host:
        return False
    if _wine_graphics_driver().lower().startswith("mac"):
        return True
    prefix = environ.get("WINEPREFIX", "")
    return prefix.startswith(("/Users/", "/Applications/"))


def detect_blocked_environment(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        *,
        wine_present: Optional[bool] = None,
        wine_host_system: Optional[str] = None) -> str:
    """차단 사유 이름('macOS'/'macOS (Wine)') 또는 ''(허용 환경).

    Windows, Linux, Linux 위 Wine은 허용한다. Mac은 네이티브든
    Wine이든 어떤 경우에도 차단한다.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ

    if platform == "darwin":
        return "macOS"
    if platform != "win32":
        return ""

    if wine_present is None:
        wine_present = (
            any(environ.get(k) for k in _WINE_ENV_KEYS)
            or _wine_registry_present()
            or _wine_ntdll() is not None)
    if not wine_present:
        return ""

    host = _wine_host_system() if wine_host_system is None else wine_host_system
    if _looks_like_mac_host(host, environ):
        return "macOS (Wine)"
    return ""


def blocking_message(reason: str) -> str:
    return (f"chess-brain은 Windows와 Linux만 지원하는 앱입니다.\n\n"
            f"지금 환경({reason})에서는 실행할 수 없습니다. "
            "Mac은 지원하지 않으며 지원 계획도 없습니다. Wine 없이 macOS에서 "
            "Windows EXE를 직접 설치·실행할 수 있게 되는 경우에만 재검토합니다.\n"
            "Windows PC 또는 Linux에서 실행해 주세요. "
            "Linux 위 Wine 실행은 허용됩니다.")
