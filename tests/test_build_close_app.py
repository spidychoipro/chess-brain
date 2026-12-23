"""빌드 전 앱 종료: 빌드본만이 아니라 개발 실행과 Stockfish 자식까지 닫아야 한다.

run-dev.ps1(python main.py)은 dist 를 데이터 폴더로 공유해 DB 와 dist 안
Stockfish 를 잠그고, Stockfish 자식이 남으면 engines 파일이 잠긴 채 남아
PyInstaller 폴더 삭제가 WinError 5 로 실패했다.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = (ROOT / "build.ps1").read_text(encoding="utf-8-sig")


def test_closes_dev_python_and_children():
    assert "Get-CimInstance Win32_Process" in TEXT
    assert '"python.exe", "pythonw.exe"' in TEXT
    assert 'MainWindowTitle -like "chess-brain*"' in TEXT
    assert "ParentProcessId" in TEXT  # 자식(Stockfish)까지 수집


def test_closes_any_process_under_dist():
    assert 'StartsWith($distHome + "\\"' in TEXT


def test_close_runs_before_stockfish_fetch():
    close_at = TEXT.index("Close-RunningApp (Join-Path (Split-Path -Parent $MyInvocation")
    fetch_at = TEXT.index("Ensure-Stockfish\n} catch")
    assert close_at < fetch_at


def test_stale_old_engine_files_cleared_before_pyinstaller():
    # 앱이 꺼져 있어도 남은 *.old-* (읽기 전용/잠금)가 dist 삭제(WinError 5)를
    # 막았다. 지우기 전에 읽기 전용을 풀고, 못 지우면 backups 로 옮긴다.
    assert "function Clear-StaleOldEngineFiles" in TEXT
    assert '"*.old-*"' in TEXT
    assert "FileAttributes]::ReadOnly" in TEXT
    assert "stale-old-" in TEXT
    clear_at = TEXT.rindex("Clear-StaleOldEngineFiles (Get-Location).Path")
    pyinstaller_at = TEXT.index("& $py -m PyInstaller --noconfirm chess-brain.spec")
    assert clear_at < pyinstaller_at


def test_bundled_engine_has_no_old_files():
    copy_at = TEXT.index("Copy-TreeFast $engineSrc $engineDst")
    cleanup_at = TEXT.index('Get-ChildItem $engineDst -Recurse -Force -Filter "*.old-*"')
    assert copy_at < cleanup_at
