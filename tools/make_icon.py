"""assets/chess-brain.ico 를 현재 테마(초록) 로고로 재생성한다.

옛 .ico 는 파란 테마 시절 색이라 탐색기/바로가기 아이콘만 파랗게 남았다.
build.ps1 이 PyInstaller 전에 이 스크립트를 돌려 exe 아이콘을 맞춘다.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)  # noqa: F841 - QPixmap 생성에 필요
    out = Path(__file__).resolve().parent.parent / "assets" / "chess-brain.ico"
    pixmap = theme.window_icon().pixmap(256, 256)
    if pixmap.isNull() or not pixmap.save(str(out), "ICO"):
        print(f"아이콘 저장 실패: {out}", file=sys.stderr)
        return 1
    print(f"아이콘 재생성: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
