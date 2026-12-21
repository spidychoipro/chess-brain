"""평소 브라우저로 가져오기 — 로그인된 평소 브라우저 화면을 그대로 쓴다.

앱 전용 프로필/CDP 경로(core/history_download.py)와 달리, 이 경로는
OS 기본 브라우저로 Game History 페이지를 열어주기만 한다. 사용자가
평소 브라우저에 이미 로그인돼 있으면 그 화면이 그대로 보인다.
페이지 안 자동화(전체 선택 → 다운로드 → 다음 페이지)는 사용자가
설치한 유저스크립트(userscript/chess-brain-history-download.user.js)가
담당하고, 앱은 다운로드 폴더에 떨어진 PGN/ZIP을 감지해 기존
import 파이프라인(Link 분류)으로 가져오기만 한다.

쿠키/세션 추출, 자동 로그인, 비밀번호 수집, 평소 프로필 접근은 없다.
앱이 평소 브라우저를 제어하지도 않는다.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
import webbrowser
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import quote

from core import config as cfg_mod, limits

USERSCRIPT_REL = "userscript/chess-brain-history-download.user.js"
USERSCRIPT_RAW_URL = (
    "https://raw.githubusercontent.com/spidychoipro/chess-brain/main/"
    + USERSCRIPT_REL
)

# 감시 기본값: 전체 30분, 첫 파일을 받은 뒤 90초 동안 새 파일이
# 없으면 끝난 것으로 본다(유저스크립트 완료를 앱이 알 방법이 없어서).
DEFAULT_TIMEOUT_SEC = 30 * 60
DEFAULT_IDLE_SEC = 90
DEFAULT_POLL_SEC = 2.0

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PARTIAL_SUFFIXES = (".crdownload", ".part", ".partial", ".tmp", ".download")


def games_url(username: str) -> str:
    """Game History URL. 아이디가 이상하면 ValueError."""
    name = (username or "").strip()
    if not _USERNAME_RE.match(name):
        raise ValueError("chess.com 아이디 형식이 올바르지 않습니다.")
    return f"https://www.chess.com/member/{quote(name)}/games"


def default_download_dir() -> Path:
    """OS 기본 다운로드 폴더. Windows Known Folder를 우선 확인한다."""
    if os.name == "nt":
        try:
            import winreg

            key = (
                r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                r"\User Shell Folders"
            )
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as reg:
                # {374DE290-123F-4565-9164-39C4925E467B} = Downloads
                value, _ = winreg.QueryValueEx(
                    reg, "{374DE290-123F-4565-9164-39C4925E467B}")
            path = Path(os.path.expandvars(str(value)))
            if str(path):
                return path
        except Exception:
            pass
    return Path.home() / "Downloads"


def is_candidate_name(name: str) -> bool:
    """감시 대상 파일명인지(.pgn/.zip, 부분 다운로드 제외)."""
    lower = name.lower()
    if lower.endswith(_PARTIAL_SUFFIXES):
        return False
    return lower.endswith((".pgn", ".zip"))


def looks_like_chesscom_download(path: Path) -> bool:
    """내용에 chess.com 흔적이 있는지. 무관한 PGN/ZIP을 가져오지 않기 위함."""
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as zf:
                # 항목 전체를 해제하지 않고 앞부분만 스트리밍으로 본다.
                for info in limits.pgn_zip_entries(zf):
                    with zf.open(info) as stream:
                        text = stream.read(65536).decode(
                            "utf-8", errors="replace")
                    if "chess.com" in text.lower():
                        return True
                return False
        with path.open("rb") as fh:
            text = fh.read(65536).decode("utf-8", errors="replace")
        return "chess.com" in text.lower()
    except Exception:
        return False


def _snapshot(folder: Path) -> Dict[str, tuple]:
    snap: Dict[str, tuple] = {}
    try:
        entries = list(folder.iterdir())
    except OSError:
        return snap
    for entry in entries:
        try:
            if entry.is_file() and is_candidate_name(entry.name):
                st = entry.stat()
                snap[entry.name] = (st.st_size, st.st_mtime)
        except OSError:
            continue
    return snap


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_and_watch(
    cfg: Dict[str, Any],
    on_progress=None,
    is_cancelled=None,
    *,
    download_dir: Optional[Path] = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    idle_sec: float = DEFAULT_IDLE_SEC,
    poll_sec: float = DEFAULT_POLL_SEC,
    opener: Optional[Callable[[str], Any]] = None,
    import_file: Optional[Callable[[Path], Dict[str, int]]] = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """기본 브라우저로 Game History를 열고 다운로드 폴더를 감시한다.

    새로 생긴(또는 감시 시작 후 바뀐) Chess.com PGN/ZIP만 가져온다.
    첫 파일을 받은 뒤 idle_sec 동안 새 파일이 없으면 완료로 끝내고,
    timeout_sec까지 아무것도 없으면 미완료로 끝낸다.
    """
    username = (cfg_mod.get(cfg, "chesscom.username", "") or "").strip()
    result: Dict[str, Any] = {
        "ok": False, "complete": False, "error": "",
        "games": 0, "new_games": 0, "problems": 0, "files": 0,
        "bot_games": 0, "human_games": 0, "coach_games": 0, "unknown_games": 0,
        "skipped_variant": 0, "errors": 0,
    }
    if not username:
        result["error"] = "설정에서 chess.com 아이디를 먼저 입력하세요."
        return result
    try:
        url = games_url(username)
    except ValueError as exc:
        result["error"] = str(exc)
        return result

    folder = Path(download_dir) if download_dir else default_download_dir()

    def _note(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    if import_file is None:
        from core import history_download

        def import_file(path: Path) -> Dict[str, int]:  # noqa: F811
            return history_download.import_download_file(
                path, cfg, on_progress=on_progress,
                is_cancelled=is_cancelled)

    # 브라우저를 열기 전에 스냅샷을 떠야 기존 파일을 새 파일로
    # 오인하지 않는다.
    before = _snapshot(folder)
    _note(f"평소 브라우저로 Game History를 엽니다: {url}")
    _note("이미 로그인된 평소 브라우저 화면이 보이면, 페이지의 "
          "'chess-brain 전체 다운로드' 버튼을 눌러주세요. "
          "버튼이 안 보이면 유저스크립트 설치가 먼저 필요합니다.")
    _note(f"다운로드 폴더를 지켜봅니다: {folder}")
    (opener or webbrowser.open)(url)

    started = clock()
    last_new_at: Optional[float] = None
    seen_hashes = set()
    sizes: Dict[str, int] = {}

    while True:
        if is_cancelled and is_cancelled():
            raise InterruptedError("평소 브라우저 가져오기를 중단했어요.")
        now = clock()
        if now - started >= timeout_sec:
            if result["files"]:
                result["ok"] = True
                _note("감시 시간이 끝나 가져오기를 마칩니다. "
                      "더 받을 페이지가 남았으면 버튼을 다시 눌러주세요.")
            else:
                result["error"] = (
                    "다운로드 폴더에서 새 Chess.com 대국 파일을 찾지 "
                    "못했습니다. 유저스크립트 버튼을 눌렀는지, "
                    "다운로드가 평소 다운로드 폴더로 가는지 확인하세요.")
                _note(result["error"])
            return result
        if (last_new_at is not None
                and now - last_new_at >= idle_sec):
            result["ok"] = True
            result["complete"] = True
            _note(f"평소 브라우저 가져오기 완료: 파일 {result['files']}개, "
                  f"새 대국 {result['new_games']}판 "
                  f"(사람 {result['human_games']} · 봇 {result['bot_games']} "
                  f"· 모름 {result['unknown_games']})")
            return result

        current = _snapshot(folder)
        for name, (size, mtime) in sorted(current.items()):
            if before.get(name) == (size, mtime):
                continue  # 감시 시작 전부터 있던 파일
            if sizes.get(name) != size:
                sizes[name] = size
                continue  # 크기가 안정될 때까지 한 박자 기다린다
            path = folder / name
            try:
                digest = _file_hash(path)
            except OSError:
                continue
            if digest in seen_hashes:
                before[name] = (size, mtime)
                continue
            seen_hashes.add(digest)
            before[name] = (size, mtime)
            if not looks_like_chesscom_download(path):
                _note(f"Chess.com 파일이 아니라 건너뜁니다: {name}")
                continue
            _note(f"새 다운로드 감지: {name} — 가져오는 중…")
            stats = import_file(path)
            for key in ("games", "new_games", "problems", "bot_games",
                        "human_games", "coach_games", "unknown_games", "skipped_variant",
                        "errors"):
                result[key] += int(stats.get(key) or 0)
            result["files"] += 1
            last_new_at = clock()
            _note(f"가져옴: {name} · 새 대국 "
                  f"{int(stats.get('new_games') or 0)}판 "
                  f"(누적 파일 {result['files']}개)")
        sleep(poll_sec)
