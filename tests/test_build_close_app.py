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
