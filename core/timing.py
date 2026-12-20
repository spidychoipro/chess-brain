"""Env-guarded phase timing (CHESS_BRAIN_TIMING=1 로 켬).

Windows GUI exe 는 stdout 이 없어서 temp 파일로 기록한다.
시작 구간(아이콘 클릭 → 창 표시)과 종료 구간을 같은 파일에서
비교할 수 있도록 프로세스 시작 기준 경과 시간을 남긴다.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

_T0 = time.perf_counter()


def enabled() -> bool:
    return os.environ.get("CHESS_BRAIN_TIMING") == "1"


def log(label: str) -> None:
    if not enabled():
        return
    try:
        path = Path(tempfile.gettempdir()) / "chess_brain_timing.txt"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{label} {time.perf_counter() - _T0:.3f}\n")
    except Exception:
        pass
