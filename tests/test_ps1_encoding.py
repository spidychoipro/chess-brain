"""PowerShell 스크립트 한글 깨짐 방지.

Windows PowerShell 5.1(powershell.exe)은 BOM 없는 UTF-8 파일을 ANSI(CP949)로
읽어 한글 문자열이 깨진다. .ps1 에는 UTF-8 BOM 이 있어야 하고, build.ps1 은
자식 스크립트를 powershell.exe 로 강제 실행하지 않아야 한다.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1_FILES = ["build.ps1", "fetch-stockfish.ps1", "make-release.ps1", "run-dev.ps1"]


def test_ps1_files_have_utf8_bom():
    for name in PS1_FILES:
        data = (ROOT / name).read_bytes()
        assert data.startswith(b"\xef\xbb\xbf"), f"{name}: UTF-8 BOM 없음 (한글 깨짐)"
        # BOM 뒤 본문은 정상 UTF-8 이어야 한다.
        data[3:].decode("utf-8")


def test_build_does_not_force_powershell51_for_fetch():
    text = (ROOT / "build.ps1").read_text(encoding="utf-8-sig")
    assert "& powershell -ExecutionPolicy" not in text
    assert "(Get-Process -Id $PID).Path" in text
