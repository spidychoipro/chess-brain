"""chess.com → 로컬 PGN 수집.

앱이 chess.com API 를 직접 다시 구현하지 않고, 이미 검증된 외부 동기화 도구
(``chess_pgn_sync.py``)를 호출한다. 이 도구가 사람 게임은 공개 아카이브 API로,
봇 게임은 게임 아카이브에서 받아서 로컬 PGN 폴더와 Drive 에 저장한다.
앱은 그 뒤 기존 로컬 스캔으로 DB 에 넣는다.

도구가 찍는 줄을 한 줄씩 그대로 ``on_progress`` 로 흘려보내고
``data/chesscom-sync.log`` 에도 남긴다. 창에 로그창이 없어도 진행 상황을 볼 수
있게 하려는 것. 실패해도 예외를 던지지 않고 ``error`` 에 담는다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Dict, Optional

from core import config as cfg_mod
from core import jobs, utils

_SAVED = re.compile(r"새로\s*저장\s*(\d+)\s*개")
_EXE = re.compile(r'"([^"]+\.exe)"', re.IGNORECASE)
LOG_NAME = "chesscom-sync.log"
LAST_FULL_NAME = "last-full-fetch.txt"
FULL_INTERVAL_SECONDS = 6 * 3600  # 전체 훑기는 6시간에 한 번이면 충분하다.


def _last_full_path() -> Path:
    return utils.data_dir() / LAST_FULL_NAME


def should_full_fetch() -> bool:
    """마지막 전체 수집이 오래됐거나 기록이 없으면 켤 때 전체를 훑는다."""
    try:
        raw = _last_full_path().read_text(encoding="utf-8").strip()
        last = datetime.fromisoformat(raw)
    except (OSError, ValueError):
        return True
    return (datetime.now() - last).total_seconds() >= FULL_INTERVAL_SECONDS


def mark_full_fetch() -> None:
    """전체 수집이 끝났을 때만 기록한다. 실패하면 다음에 다시 시도한다."""
    try:
        path = _last_full_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    except OSError:
        pass


def script_path(cfg: Dict[str, Any]) -> str:
    """동기화 도구 경로. 설정에 없으면 흔한 위치를 확인한다."""
    val = (cfg_mod.get(cfg, "chesscom.sync_script", "") or "").strip()
    if val:
        return os.path.expanduser(val)
    guess = Path.home() / "chesscom_pgn_auto" / "chess_pgn_sync.py"
    return str(guess) if guess.is_file() else ""


def log_path() -> Path:
    return utils.data_dir() / LOG_NAME


_LOG_BUFFER: list = []
_LOG_BUFFER_MAX = 200


def _append_log(line: str, flush: bool = False) -> None:
    """도구 출력을 파일에도 남긴다. 로그 실패가 수집을 막으면 안 된다.

    전체 확인에서는 출력이 수천 줄이라 줄마다 파일을 열면 그 자체가
    병목이 된다. 모아서 한 번에 쓴다 (#209).
    """
    _LOG_BUFFER.append(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
    if flush or len(_LOG_BUFFER) >= _LOG_BUFFER_MAX:
        _flush_log()


def _flush_log() -> None:
    if not _LOG_BUFFER:
        return
    chunk = "".join(_LOG_BUFFER)
    _LOG_BUFFER.clear()
    try:
        with log_path().open("a", encoding="utf-8") as f:
            f.write(chunk)
    except OSError:
        pass


def _python_for(script: str, cfg: Dict[str, Any]) -> str:
    """도구를 돌릴 파이썬. frozen 앱의 sys.executable 은 exe 라서 못 쓴다."""
    val = (cfg_mod.get(cfg, "chesscom.python", "") or "").strip()
    if val:
        return os.path.expanduser(val)
    cmd = Path(script).with_name("python.cmd")
    if cmd.is_file():
        try:
            match = _EXE.search(cmd.read_text(encoding="utf-8", errors="replace"))
            if match and Path(match.group(1)).is_file():
                return match.group(1)
        except OSError:
            pass
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or shutil.which("py") or ""


def fetch_recent(
    cfg: Dict[str, Any],
    on_progress: Optional[Any] = None,
    full: bool = False,
    is_cancelled=None,
) -> Dict[str, Any]:
    """chess.com 에서 새 PGN 을 받는다. 출력을 실시간으로 보여준다.

    ``full=True`` 면 ``--all`` 로 아직 안 받은 과거 게임 전부를 훑는다. 사람이든
    봇이든 판 수 상관없이 전부 가져온다. 앱을 켠 뒤 첫 따라잡기에서 쓴다.
    그 외에는 도구 기본값(최근 7일)으로 가볍게 확인한다.
    """
    result: Dict[str, Any] = {
        "ran": False, "ok": False, "new": 0, "error": "", "full": bool(full),
        "cancelled": False
    }
    if not cfg_mod.get(cfg, "chesscom.auto_fetch", False):
        return result

    script = script_path(cfg)
    if not script or not Path(script).is_file():
        result["error"] = "chess.com 수집 도구를 찾지 못했어요. (설정에서 경로 지정)"
        return result
    python = _python_for(script, cfg)
    if not python:
        result["error"] = "수집 도구를 돌릴 파이썬을 찾지 못했어요."
        return result

    # --all 은 사람+봇 과거 전부를 뜻한다. --all-humans 는 봇을 최근 7일로
    # 제한했기 때문에 봇 게임을 많이 둔 사용자는 예전 대국을 영원히 못 받았다.
    # 도구가 브라우저는 한 번만 띄우고 몰아서 받으므로 전체 모드도 쓸 만하다.
    cmd = [python, script] + (["--all"] if full else [])
    # 제일 느린 건 드라이브 파일 목록 읽기(20~40초)였다. 도구가 로컬 파일과
    # processed 만으로 중복을 판단하도록 해서 3분의 2 정도를 줄인다.
    if cfg_mod.get(cfg, "chesscom.skip_drive_list", True):
        cmd.append("--no-drive-list")
    # 전체 수집은 봇 PGN 을 몰아서 받느라 기본 900초를 넘길 수 있다.
    key = "chesscom.full_fetch_timeout" if full else "chesscom.fetch_timeout"
    timeout = int(cfg_mod.get(cfg, key, 3600 if full else 900) or (3600 if full else 900))
    mode = "전체" if full else "최근 7일"
    banner = f"chess.com에서 새 대국 확인 ({mode})…"
    if on_progress:
        on_progress(banner)
    _append_log(f"===== {banner} =====")

    proc = None
    lines: list[str] = []
    try:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            cmd,
            cwd=str(Path(script).parent),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            # GUI 앱에서 자식 콘솔 창이 튀어나오지 않게 한다 (rclone 쪽도 동일).
            creationflags=jobs.creation_flags(), start_new_session=(os.name!="nt"),
        )
        queue: Queue = Queue()

        def _read() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    queue.put(line.rstrip("\r\n"))
            finally:
                queue.put(None)

        threading.Thread(target=_read, daemon=True).start()

        # 도구 출력에서 단계별 전체/현재 개수를 뽑아 진행률로 보낸다.
        # "몇 판 봤고 몇 판 남았는지"가 보여야 언제 끝나는지 감이 온다.
        total = 0
        done = 0
        last_report = 0.0

        def _report(line: str) -> None:
            nonlocal total, done, last_report
            if not on_progress:
                return
            text = line.strip()
            found = re.search(r"(?:후보|API\s*에서|에서)\s*(\d+)\s*개", text)
            found = found or re.search(r"(\d+)\s*개\s*확인", text)
            if found and ("게임" in text or "후보" in text or "확인" in text):
                count = int(found.group(1))
                if count != total:
                    total, done = count, 0
            if ".pgn" in text.lower():
                done += 1
            # 줄마다 UI로 보내면 전체 확인에서 콜백 자체가 병목이 된다 (#209).
            now = time.monotonic()
            if now - last_report < 0.15 and done < total:
                return
            last_report = now
            if total:
                on_progress({"done": min(done, total), "total": total, "message": text})
            else:
                on_progress(text)

        deadline = time.monotonic() + timeout
        while True:
            try:
                line = queue.get(timeout=0.5)
            except Empty:
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                if proc.poll() is not None and queue.empty():
                    break
                continue
            if is_cancelled and is_cancelled():
                raise InterruptedError("작업이 중단되었습니다.")
            if line is None:
                break
            if line.strip():
                lines.append(line)
                _append_log(line)
                _report(line)

        code = proc.wait(timeout=max(1, deadline - time.monotonic()))
        _flush_log()
        output = "\n".join(lines)
        match = _SAVED.search(output)
        result["ran"] = True
        result["ok"] = code == 0
        result["new"] = int(match.group(1)) if match else 0
        if code != 0:
            result["error"] = output.strip()[-300:] or f"종료 코드 {code}"
            _append_log(f"[실패] {result['error']}")
        else:
            done = f"chess.com PGN {result['new']}개 저장"
            _append_log(f"[완료] {done}")
            if full:
                mark_full_fetch()
            if on_progress:
                on_progress(done)
    except InterruptedError:
        _flush_log()
        if proc is not None and proc.poll() is None:
            jobs.terminate_tree(proc)
        result["cancelled"] = True
        result["error"] = "chess.com 수집이 취소됐어요."
        _append_log("[취소] chess.com 수집 취소")
        raise
    except subprocess.TimeoutExpired:
        _flush_log()
        if proc is not None:
            jobs.terminate_tree(proc)
        result["error"] = (
            f"chess.com 수집이 {timeout}초 안에 안 끝났어요. 다음 번에 다시 시도합니다."
        )
        _append_log(f"[실패] {result['error']}")
        if on_progress:
            on_progress(result["error"])
    except Exception as exc:
        _flush_log()
        result["error"] = f"chess.com 수집 실패: {exc}"
        _append_log(f"[실패] {result['error']}")
        if on_progress:
            on_progress(result["error"])
    return result
