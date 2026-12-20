# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['googleapiclient', 'googleapiclient.discovery', 'googleapiclient.http', 'google_auth_oauthlib', 'google_auth_oauthlib.flow', 'google.auth', 'google.auth.transport', 'google.auth.transport.requests', 'PySide6.QtSvg'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'lib2to3', 'test', 'curses', 'turtledemo', 'turtle', 'idlelib', 'pydoc', 'pydoc_data', 'doctest', 'ensurepip', 'venv', 'xmlrpc', '__main__'],
    noarchive=False,
    optimize=0,
)
# Qt on this Windows build uses the OS ICU API. A MinGW/rclone ICU with
# version-suffixed exports can be picked up from PATH and break QtCore import.
a.binaries = [entry for entry in a.binaries
              if entry[0].replace('\\', '/').rsplit('/', 1)[-1].lower()
              not in {'icuuc.dll', 'icudt78.dll'}]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='chess-brain',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX 압축은 빌드 때 모든 바이너리를 다시 압축해 시간을 쓰고,
    # 백신 오탐과 시작 지연의 원인이 되기도 한다. 압축을 꺼도 동작은
    # 같고 파일 크기만 커지므로 안전하게 끈다 (#217).
    upx=False,
    console=False,
    icon='assets/chess-brain.ico',
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='chess-brain',
)

