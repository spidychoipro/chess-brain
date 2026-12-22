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


_taskbar_hicons: list = []
_taskbar_theme_applied = None


def _themed_ico():
    """현재 테마 색 로고를 .ico 파일로 만들어 경로를 돌려준다.

    assets/chess-brain.ico는 옛 파란 테마 색이라, 기본(초록) 테마인데
    작업표시줄만 파랗게 보였다 (2026-12-22). 창 아이콘과 같은
    theme.window_icon()을 파일로 저장해 쓰면 테마 색을 그대로 따른다.
    파일명에 테마·색을 넣어 Windows 아이콘 캐시가 옛 색을 붙잡지
    않게 한다. 실패하면 None (호출부가 assets .ico로 폴백).
    """
    try:
        import tempfile
        from pathlib import Path

        from ui import theme

        accent = theme.ACCENT.lstrip("#")
        path = (Path(tempfile.gettempdir())
                / f"chess-brain-{theme._current_theme}-{accent}.ico")
        if not path.exists():
            pixmap = theme.window_icon().pixmap(256, 256)
            if pixmap.isNull() or not pixmap.save(str(path), "ICO"):
                return None
        return path
    except Exception:
        return None


def apply_taskbar_identity(window) -> None:
    """작업표시줄 버튼 아이콘을 앱 아이콘으로 강제한다 (Windows).

    run-dev는 python.exe로 도는데, 프로세스에 AppUserModelID만 걸고
    그 ID에 연결된 바로가기/아이콘 리소스가 없으면 Windows는 작업표시줄
    버튼에 기본 창 아이콘을 쓴다. Qt setWindowIcon(제목표시줄)은 먹어도
    작업표시줄은 안 바뀌었다 (2026-12-22, PR #315로도 동일).
    그래서 창 속성스토어에 RelaunchIconResource/Command/DisplayName을
    직접 등록하고, WM_SETICON으로 .ico HICON도 직접 건다.
    """
    import sys

    if sys.platform != "win32":
        return
    global _taskbar_theme_applied
    try:
        from ui import theme as _theme
        _taskbar_theme_applied = _theme._current_theme
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        from pathlib import Path

        hwnd = int(window.winId())
        if not hwnd:
            return

        root = Path(__file__).resolve().parent.parent
        # 테마 색 .ico가 있으면 그걸, 없으면 assets .ico를 쓴다.
        # frozen 빌드도 exe 내장 아이콘(옛 파란색) 대신 테마 색을 쓴다.
        ico = _themed_ico() or (root / "assets" / "chess-brain.ico")
        frozen = bool(getattr(sys, "frozen", False))
        if not ico.exists():
            icon_resource = f"{sys.executable},0"
        else:
            icon_resource = f"{ico},0"
        if frozen:
            relaunch = f'"{sys.executable}"'
        else:
            relaunch = f'"{sys.executable}" "{root / "main.py"}"'

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        def guid(text: str) -> GUID:
            parts = text.strip("{}").split("-")
            tail = bytes.fromhex(parts[3] + parts[4])
            return GUID(int(parts[0], 16), int(parts[1], 16),
                        int(parts[2], 16),
                        (ctypes.c_ubyte * 8)(*tail))

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.WORD), ("r1", wintypes.WORD),
                        ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                        ("ptr", ctypes.c_void_p),
                        ("extra", ctypes.c_void_p)]

        # PKEY_AppUserModel_* (fmtid 공통, pid: 2=Command 3=Icon 4=Name 5=ID)
        fmtid = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
        props = [
            (5, "spidychoipro.chess-brain"),
            (3, icon_resource),
            (2, relaunch),
            (4, "chess-brain"),
        ]
        store = ctypes.c_void_p()
        iid = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreForWindow.argtypes = [
            wintypes.HWND, ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p)]
        shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
        if shell32.SHGetPropertyStoreForWindow(
                wintypes.HWND(hwnd), ctypes.byref(iid),
                ctypes.byref(store)) == 0 and store.value:
            vtable = ctypes.cast(
                store.value, ctypes.POINTER(ctypes.c_void_p)).contents
            funcs = ctypes.cast(
                vtable, ctypes.POINTER(ctypes.c_void_p * 8)).contents
            set_value = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p,
                ctypes.POINTER(PROPERTYKEY),
                ctypes.POINTER(PROPVARIANT))(funcs[6])
            commit = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p)(funcs[7])
            release = ctypes.WINFUNCTYPE(
                ctypes.c_ulong, ctypes.c_void_p)(funcs[2])
            keepalive = []
            for pid, value in props:
                buf = ctypes.create_unicode_buffer(value)
                keepalive.append(buf)
                key = PROPERTYKEY(guid(fmtid), pid)
                var = PROPVARIANT(31, 0, 0, 0,  # VT_LPWSTR
                                  ctypes.cast(buf, ctypes.c_void_p), None)
                set_value(store, ctypes.byref(key), ctypes.byref(var))
            commit(store)
            release(store)

        # 벨트+멜빵: .ico HICON을 WM_SETICON으로 직접 건다.
        if ico.exists():
            user32 = ctypes.windll.user32
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT,
                ctypes.c_size_t, ctypes.c_ssize_t]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            for size, which in ((32, 1), (16, 0)):  # ICON_BIG, ICON_SMALL
                hicon = user32.LoadImageW(
                    None, str(ico), 1, size, size, 0x10)  # IMAGE_ICON|FROMFILE
                if hicon:
                    _taskbar_hicons.append(hicon)
                    user32.SendMessageW(
                        wintypes.HWND(hwnd), 0x0080, which, hicon)
    except Exception:
        pass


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

        # 테마가 바뀌면 작업표시줄 아이콘도 새 테마 색으로 다시 건다.
        global _taskbar_theme_applied
        from ui import theme as _theme
        if _taskbar_theme_applied != _theme._current_theme:
            _taskbar_theme_applied = _theme._current_theme
            apply_taskbar_identity(window)
    except Exception:
        pass
