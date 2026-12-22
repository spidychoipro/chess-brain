"""Windows 제목표시줄을 앱 다크 테마에 맞춘다.

Qt가 그리는 클라이언트 영역은 그대로 두고, OS가 그리는 제목표시줄과
테두리만 어둡게 맞춘다. 프레임을 직접 만들지 않아서 스냅/최소화 같은
기본 동작은 그대로 살아 있다.
"""
from __future__ import annotations

# Mica(38)는 테마와 무관한 창 속성이라 한 번만 건다. 전환 때마다
# 다시 걸면 DWM이 프레임 전체를 다시 합성해 chrome 구간이
# 첫 전환들에서만 90ms 가까이 찍혔다 (2026-12-22 Windows 로그).
_mica_applied: set = set()


def _colorref(hex_color: str) -> int:
    """#rrggbb -> Windows COLORREF(0x00bbggrr)."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def _is_dark(hex_color: str) -> bool:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


def apply_modern_window(window, palette=None) -> None:
    import sys

    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(window.winId())
        if not hwnd:
            return

        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
        ]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long

        def set_attr(attr: int, value: int) -> bool:
            val = wintypes.DWORD(value)
            rc = dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), attr, ctypes.byref(val), ctypes.sizeof(val)
            )
            return rc == 0

        if palette is None:
            from ui import theme
            palette = theme.THEMES[theme._current_theme][1]
        # 제목표시줄 명암은 테마 배경을 따른다 (라이트 테마는 밝게).
        # 구버전 빌드는 속성 번호가 19였다.
        for attr in (20, 19):
            if set_attr(attr, 1 if _is_dark(palette["BG"]) else 0):
                break
        # 창 외곽 테두리·제목표시줄·제목 글자를 현재 테마 색으로 맞춘다
        # (Windows 11 DWMWA_BORDER/CAPTION/TEXT_COLOR = 34/35/36).
        # 밝은 색으로 칠하면 창 전체를 둘러 기괴해 보여 BORDER_SOFT 사용.
        set_attr(34, _colorref(palette["BORDER_SOFT"]))
        set_attr(35, _colorref(palette["SURFACE"]))
        set_attr(36, _colorref(palette["TEXT"]))

        # Mica 배경은 지원되는 빌드에서만 적용된다. 창당 한 번만.
        if hwnd not in _mica_applied:
            _mica_applied.add(hwnd)
            set_attr(38, 2)
    except Exception:
        pass
