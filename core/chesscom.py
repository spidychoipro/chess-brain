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

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Dict, Optional

from core import config as cfg_mod
from core import jobs, limits, utils

_SAVED = re.compile(r"새로\s*저장\s*(\d+)\s*개")
_EXE = re.compile(r'"([^"]+\.exe)"', re.IGNORECASE)
LOG_NAME = "chesscom-sync.log"
LAST_FULL_NAME = "last-full-fetch.txt"
SYNC_STATE_NAME = "chesscom-sync-state.json"
FULL_INTERVAL_SECONDS = 6 * 3600  # 전체 훑기는 6시간에 한 번이면 충분하다.
# #213 rate limit 정책: 병렬 요청 금지, 요청 사이 최소 간격, 429/5xx는
# Retry-After를 존중해 지수 백오프. 아카이브 전체 대조는 월 1회면 충분하고
# 그 사이에는 최근 2개월+새 달만 본다(오래된 달 삭제/비공개는 월간 전체에서 감지).
ARCHIVE_MIN_INTERVAL_SECONDS = 0.25
ARCHIVE_FULL_RECONCILE_DAYS = 30
ARCHIVE_RECENT_MONTHS = 2
# #223 봇 조회 fail-fast: 2026-12-19 실사용에서 봇 목록 HTTP 525/403 실패를
# 외부 도구가 분 단위로 재시도해 최근 7일 동기화가 600초대 걸렸다(사람
# 86개 확인은 즉시, 저장 0개). 봇 실패를 감지하면 쿨다운을 기록해 반복
# 동기화가 같은 실패를 다시 오래 붙잡지 않게 하고, 쿨다운이 끝나면 자동
# 재시도해 봇 대국 backfill은 유지한다(영구히 버리지 않음).
BOT_COOLDOWN_SECONDS = 6 * 3600
BOT_STALL_SECONDS_RECENT = 120  # 최근 모드 무출력 상한
BOT_STALL_SECONDS_FULL = 300    # 전체 모드는 몰아서 받는 구간이 길 수 있다
_BOT_HTTP_FAIL = re.compile(r"봇[^\n]*HTTP\s*(403|525)|HTTP\s*(403|525)[^\n]*봇")


def _last_full_path() -> Path:
    return utils.data_dir() / LAST_FULL_NAME


def _sync_state_path() -> Path:
    return utils.data_dir() / SYNC_STATE_NAME


def load_sync_state() -> Dict[str, Any]:
    """부분 진행 기록. 없거나 깨졌으면 빈 상태(완료로 간주하지 않음)."""
    try:
        data = json.loads(_sync_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_sync_state(state: Dict[str, Any]) -> None:
    """원자적으로 저장해 종료/취소 순간에도 부분 진행이 남게 한다 (#211)."""
    try:
        path = _sync_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def update_sync_state(section: str, **fields: Any) -> Dict[str, Any]:
    state = load_sync_state()
    cur = state.get(section) if isinstance(state.get(section), dict) else {}
    cur.update(fields)
    cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
    state[section] = cur
    save_sync_state(state)
    return state


def bot_cooldown_until() -> Optional[datetime]:
    """봇 조회 쿨다운 종료 시각. 없거나 지났으면 None (#223)."""
    bot = load_sync_state().get("bot")
    if not isinstance(bot, dict) or bot.get("status") != "cooldown":
        return None
    try:
        until = datetime.fromisoformat(str(bot.get("until") or ""))
    except ValueError:
        return None
    return until if until > datetime.now() else None


def _record_bot_cooldown(reason: str) -> datetime:
    until = datetime.now() + timedelta(seconds=BOT_COOLDOWN_SECONDS)
    update_sync_state("bot", status="cooldown", error=reason,
                      until=until.isoformat(timespec="seconds"))
    return until


def _incomplete(section: Any) -> bool:
    return isinstance(section, dict) and section.get("status") in (
        "running", "cancelled", "failed", "partial")


def should_full_fetch() -> bool:
    """마지막 전체 수집이 오래됐거나, 부분 진행이 남아 있으면 재개한다.

    취소·실패·종료로 끝나지 못한 전체 확인/아카이브 대조는 완료 기록이
    없으므로 다음 실행에서 이어서 한다 (#211). 자동 동기화는 끄지 않는다.
    """
    state = load_sync_state()
    if (_incomplete(state.get("reconcile")) or _incomplete(state.get("full"))
            or _incomplete(state.get("bot_sync"))):
        return True
    try:
        raw = _last_full_path().read_text(encoding="utf-8").strip()
        last = datetime.fromisoformat(raw)
    except (OSError, ValueError):
        return True
    return (datetime.now() - last).total_seconds() >= FULL_INTERVAL_SECONDS


def mark_full_fetch() -> None:
    """전체 수집이 끝났을 때만 기록한다. 실패하면 다음에 다시 시도한다."""
    update_sync_state("full", status="complete", error="",
                      completed_at=datetime.now().isoformat(timespec="seconds"))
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
        "cancelled": False, "bot_cooldown": False
    }
    if not cfg_mod.get(cfg, "chesscom.auto_fetch", False):
        return result

    until = bot_cooldown_until()
    if until is not None:
        # 봇 조회가 막힌 동안 외부 도구를 다시 돌리지 않는다. 사람 대국은
        # 호출자(pipeline)가 아카이브 대조로 반영하고, 봇은 쿨다운 뒤
        # 자동 재시도된다 (#223).
        result["ok"] = True
        result["bot_cooldown"] = True
        msg = f"봇 대국 조회 보류 중 ({until:%H:%M} 이후 재시도) · 사람 대국만 확인합니다"
        _append_log(f"[보류] {msg}")
        if on_progress:
            on_progress(msg)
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
    cmd = [python, "-u", script] + (["--all"] if full else [])  # -u: 실시간 감지 (#223)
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
    if full:
        # 부분 진행을 남긴다: 취소·종료해도 완료로 기록되지 않고 재개된다.
        update_sync_state("full", status="running", error="", done=0, total=0,
                          started_at=datetime.now().isoformat(timespec="seconds"))

    proc = None
    lines: list[str] = []
    try:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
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
                on_progress({"done": min(done, total), "total": total, "message": text,
                             "phase": "full" if full else "recent"})
            else:
                on_progress(text)

        deadline = time.monotonic() + timeout
        stall_limit = BOT_STALL_SECONDS_FULL if full else BOT_STALL_SECONDS_RECENT
        last_output = deadline - timeout
        bot_failed = ""
        while True:
            try:
                line = queue.get(timeout=0.5)
            except Empty:
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                now = time.monotonic()
                if now > deadline:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                if now - last_output > stall_limit:
                    # 무출력 stall 상한 (#223): 봇 조회 재시도에 붙잡힌
                    # 도구를 끊고 쿨다운으로 넘긴다. 이미 저장된 파일은
                    # 호출자의 로컬 스캔이 반영한다.
                    raise TimeoutError(
                        f"수집 도구가 {stall_limit}초 동안 응답이 없어 중단했어요")
                if proc.poll() is not None and queue.empty():
                    break
                continue
            if is_cancelled and is_cancelled():
                raise InterruptedError("작업이 중단되었습니다.")
            if line is None:
                break
            if line.strip():
                last_output = time.monotonic()
                if _BOT_HTTP_FAIL.search(line):
                    bot_failed = line.strip()[-200:]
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
        if bot_failed or _BOT_HTTP_FAIL.search(output):
            _record_bot_cooldown(bot_failed or "봇 조회 HTTP 403/525")
            result["bot_cooldown"] = True
        elif code == 0:
            update_sync_state("bot", status="ok", error="", until="")
        if code != 0:
            result["error"] = output.strip()[-300:] or f"종료 코드 {code}"
            if full:
                update_sync_state("full", status="failed", error=result["error"])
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
        if full:
            update_sync_state("full", status="cancelled", error=result["error"])
        _append_log("[취소] chess.com 수집 취소")
        raise
    except TimeoutError as exc:
        _flush_log()
        if proc is not None:
            jobs.terminate_tree(proc)
        _record_bot_cooldown(str(exc))
        result["ran"] = True
        result["bot_cooldown"] = True
        result["error"] = f"{exc}. 봇 대국은 나중에 다시 시도합니다."
        if full:
            update_sync_state("full", status="partial", error=result["error"])
        _append_log(f"[보류] {result['error']}")
        if on_progress:
            on_progress(result["error"])
    except subprocess.TimeoutExpired:
        _flush_log()
        if proc is not None:
            jobs.terminate_tree(proc)
        result["error"] = (
            f"chess.com 수집이 {timeout}초 안에 안 끝났어요. 다음 번에 다시 시도합니다."
        )
        if full:
            update_sync_state("full", status="partial", error=result["error"])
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


# ---- 아카이브 대조: 초기 대국 누락까지 ID로 찾기 (#211) ----
_ARCHIVE_ID = re.compile(r"chess\.com/game/(?:live|daily)/(\d+)")


_last_http_at = 0.0


def _http_get(url: str, _sleep=time.sleep, _now=time.monotonic) -> bytes:
    """순차 요청 + 최소 간격 + 429/5xx 백오프 (#213). 병렬로 쏘지 않는다."""
    import urllib.error
    import urllib.request
    global _last_http_at
    delay = 1.0
    for attempt in range(5):
        wait = ARCHIVE_MIN_INTERVAL_SECONDS - (_now() - _last_http_at)
        if wait > 0:
            _sleep(wait)
        req = urllib.request.Request(
            url, headers={"User-Agent": "chess-brain (local chess coach)"})
        try:
            _last_http_at = _now()
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - 고정 API
                return limits.read_stream_capped(
                    resp, limits.MAX_HTTP_BYTES, "Chess.com API 응답")
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 4:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                backoff = min(120.0, max(delay, float(retry_after)))
            except (TypeError, ValueError):
                backoff = delay
            _sleep(backoff)
            delay = min(60.0, delay * 2)
        except urllib.error.URLError:
            if attempt == 4:
                raise
            _sleep(delay)
            delay = min(60.0, delay * 2)
    raise RuntimeError("unreachable")


def reconcile_archives(cfg, known_ids, ingest_month, on_progress=None,
                       is_cancelled=None, opener=None, force_full=False):
    """chess.com 월별 아카이브와 DB 게임 ID를 대조해 누락을 백필한다.

    최근 월부터 오래된 월 순으로 진행하고, 월을 끝낼 때마다 체크포인트를
    저장한다. 취소·실패·종료 후에는 끝난 월을 건너뛰고 이어서 한다.
    2년·5000판 계정에서 첫 달의 #5·#8 같은 초기 누락도, 그 달 차례가
    오면 ID 대조로 발견해 그 달 PGN만 받아 채운다. 표준(rules=chess)만
    대상으로 하며 변종은 들이지 않는다.
    """
    result = {"ran": False, "ok": False, "months_total": 0, "months_done": 0,
              "missing": 0, "new_games": 0, "problems": 0, "error": "",
              "cancelled": False, "skipped": "", "games_listed": 0,
              "games_known": 0, "games_missing": 0, "failed": 0,
              "force_full": bool(force_full)}
    username = (cfg_mod.get(cfg, "chesscom.username", "") or "").strip()
    if not username:
        result["skipped"] = "username 없음"
        return result
    if not cfg_mod.get(cfg, "chesscom.auto_fetch", False):
        result["skipped"] = "auto_fetch 꺼짐"
        return result
    get = opener or _http_get
    known = set(known_ids or set())
    base = f"https://api.chess.com/pub/player/{username}/games"
    try:
        archives = json.loads(get(base + "/archives").decode("utf-8")).get("archives") or []
    except Exception as exc:
        result["error"] = f"아카이브 목록 실패: {exc}"; result["failed"] = 1
        update_sync_state("reconcile", status="failed", username=username,
                          error=result["error"])
        return result
    all_months = list(reversed([str(u) for u in archives]))  # 최근 -> 오래된 순
    prev = load_sync_state().get("reconcile") or {}
    months = all_months
    # 최근에 전체 대조를 마쳤으면 오래된 달을 매번 다시 받지 않는다 (#213).
    # 최근 2개월과 그때 없던 새 달만 보고, 전체는 30일에 한 번 돈다.
    if (not force_full and prev.get("status") == "complete" and prev.get("username") == username
            and prev.get("full_completed_at")):
        try:
            age_days = (datetime.now() - datetime.fromisoformat(
                str(prev["full_completed_at"]))).total_seconds() / 86400
        except ValueError:
            age_days = 999
        if age_days < ARCHIVE_FULL_RECONCILE_DAYS:
            seen = set(prev.get("months") or [])
            months = [m for i, m in enumerate(all_months)
                      if i < ARCHIVE_RECENT_MONTHS or m not in seen]
    result["ran"] = True
    result["months_total"] = len(months)
    result["months_all"] = len(all_months)
    resume = (
        _incomplete(prev) and prev.get("username") == username
        and set(prev.get("months") or []) == set(all_months)
    )
    done_months = list(prev.get("done_months") or []) if resume else []
    done_set = set(done_months)
    missing_total = int(prev.get("missing_total") or 0) if resume else 0
    update_sync_state(
        "reconcile", status="running", username=username, months=all_months,
        done_months=done_months, months_total=len(months),
        missing_total=missing_total, error="",
        started_at=(prev.get("started_at") if resume else
                    datetime.now().isoformat(timespec="seconds")))

    def _progress(message, refresh=False):
        if on_progress:
            on_progress({"done": len(done_set), "total": len(months),
                         "message": message, "phase": "reconcile",
                         "refresh": bool(refresh)})

    _progress(f"과거 대국 대조 중 · {len(done_set)}/{len(months)}개월"
              + (" (이어서)" if resume and done_set else ""))
    try:
        for month_url in months:
            if month_url in done_set:
                continue
            if is_cancelled and is_cancelled():
                raise InterruptedError("작업이 중단되었습니다.")
            label = "/".join(month_url.rstrip("/").split("/")[-2:])
            try:
                payload = json.loads(get(month_url).decode("utf-8"))
            except Exception as exc:
                result["error"] = f"{label} 아카이브 실패: {exc}"; result["failed"] += 1
                update_sync_state("reconcile", status="partial",
                                  done_months=done_months,
                                  missing_total=missing_total,
                                  error=result["error"])
                result["months_done"] = len(done_set)
                result["missing"] = missing_total
                return result
            ids = []
            for game in payload.get("games") or []:
                if str(game.get("rules") or "chess") != "chess":
                    continue  # 변종 제외 (#188)
                m = _ARCHIVE_ID.search(str(game.get("url") or ""))
                if m:
                    ids.append(m.group(1))
            missing = [i for i in ids if i not in known]
            result["games_listed"] += len(ids)
            result["games_known"] += len(ids) - len(missing)
            result["games_missing"] += len(missing)
            new_here = 0
            if missing:
                _progress(f"{label} 누락 {len(missing)}판 백필 중…")
                try:
                    pgn_text = get(month_url.rstrip("/") + "/pgn").decode(
                        "utf-8", errors="replace")
                except Exception as exc:
                    result["error"] = f"{label} PGN 받기 실패: {exc}"; result["failed"] += 1
                    update_sync_state("reconcile", status="partial",
                                      done_months=done_months,
                                      missing_total=missing_total,
                                      error=result["error"])
                    result["months_done"] = len(done_set)
                    result["missing"] = missing_total
                    return result
                stats = ingest_month(pgn_text, month_url) or {}
                if int(stats.get("errors") or 0):
                    result["error"] = f"{label} PGN 처리 오류 {stats.get('errors')}개"; result["failed"] += 1
                    update_sync_state("reconcile", status="partial",
                                      done_months=done_months,
                                      missing_total=missing_total,
                                      error=result["error"])
                    result["months_done"] = len(done_set)
                    result["missing"] = missing_total
                    return result
                new_here = int(stats.get("new_games") or 0)
                result["new_games"] += new_here
                result["problems"] += int(stats.get("problems") or 0)
                missing_total += len(missing)
            known.update(ids)
            done_months.append(month_url)
            done_set.add(month_url)
            # 월 단위 체크포인트: 여기서 죽어도 이 달은 다시 안 한다.
            update_sync_state("reconcile", status="running",
                              done_months=done_months,
                              missing_total=missing_total, error="")
            _progress(f"과거 대국 대조 {len(done_set)}/{len(months)}개월 · {label}"
                      + (f" · 누락 {len(missing)}판 채움" if missing else ""),
                      refresh=bool(new_here))
    except InterruptedError:
        update_sync_state("reconcile", status="cancelled",
                          done_months=done_months, missing_total=missing_total,
                          error="취소됨 — 다음 실행에서 이어서 합니다")
        result["cancelled"] = True
        result["months_done"] = len(done_set)
        result["missing"] = missing_total
        raise
    _done = {"status": "complete", "done_months": done_months,
             "missing_total": missing_total, "error": "",
             "completed_at": datetime.now().isoformat(timespec="seconds")}
    if len(months) == len(all_months):
        _done["full_completed_at"] = _done["completed_at"]
    update_sync_state("reconcile", **_done)
    result["ok"] = True
    result["months_done"] = len(done_set)
    result["missing"] = missing_total
    _progress(f"과거 대국 대조 완료 · {len(all_months)}개월 중 {len(months)}개월 · "
              f"목록 {result['games_listed']}판 · 이미 있음 {result['games_known']}판 · "
              f"누락 {missing_total}판 채움",
              refresh=bool(result["new_games"]))
    return result
