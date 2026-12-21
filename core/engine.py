"""Optional Stockfish bridge.

The engine is only ever used to *find my mistakes* in human games. The
notation training sub-feature never depends on it, so a missing or wrong
path simply disables the mistakes tab instead of breaking the app.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import chess
import chess.engine


def engine_available(path: str) -> bool:
    return bool(path) and os.path.isfile(path)


def default_threads() -> int:
    """분석용 스레드 수.

    이 앱은 depth 6~20 사이의 *짧은* 탐색을 수백 번 돌린다. 이 구간에선
    Stockfish Lazy SMP 의 동기화/하이퍼스레딩 오버헤드가 이득을 넘어서서
    1스레드가 가장 빠르다(실측: depth12 1t 2.5s vs 8t 4.8s). 그래서 기본 1.
    아주 깊게(depth 24+) 돌릴 때만 늘리는 게 낫다.
    """
    return 1


MAX_ANALYSIS_WORKERS = 4


class EngineStartError(RuntimeError):
    """Stockfish 프로세스를 시작하지 못했을 때.

    Windows 리소스 고갈(0xc000012d 등)로 엔진 시작이 실패하면 분석을
    계속 시도하지 않고 즉시 중단해야 한다. 반복 재시도는 셸까지
    멈추게 만든다.
    """


def default_workers(cpu_count: Optional[int] = None) -> int:
    """병렬 분석 워커 수 (#231).

    엔진 하나에 스레드를 몰아주는 대신 1스레드 엔진 여러 개를 동시에
    돌린다. 다만 CPU-1개(최대 8개)까지 쓰면 Windows 셸이 Alt+Tab
    전환을 그릴 여유가 없어지고, 리소스 고갈 오류(0xc000012d)와
    작업표시줄 재시작까지 이어진 실측이 있었다. 그래서 코어 2개를
    시스템/UI 몫으로 남기고 상한도 4개로 낮춘다.
    """
    cpu = cpu_count if cpu_count is not None else (os.cpu_count() or 2)
    return max(1, min(MAX_ANALYSIS_WORKERS, cpu - 2))


def clamp_workers(value: Any) -> int:
    """설정값이 있어도 안전한 워커 수로 자른다. 0/음수는 자동."""
    try:
        workers = int(value or 0)
    except (TypeError, ValueError):
        workers = 0
    if workers <= 0:
        return default_workers()
    return max(1, min(MAX_ANALYSIS_WORKERS, workers))


# -- stockfish 자동 감지 ------------------------------------------------------
#
# 자동 실행 신뢰 경계: 번들 엔진(해시 재검증 통과), 설치 위치
# (Program Files/WinGet/scoop/chocolatey/PATH), 앱 폴더만 자동
# 감지한다. cwd/Downloads/Desktop/Documents/홈 폴더에 떨어진
# stockfish.exe는 이름만으로 실행하지 않는다. 그런 파일은 사용자가
# 설정에서 직접 선택했을 때만 쓴다.

# fetch-stockfish.ps1/자동 준비가 공식 해시로 검증해 받는 번들 엔진.
# 아래 고정 버전은 최신 확인이 실패했을 때의 물러날 자리다.
PINNED_BUNDLED_TAG = "sf_19"
PINNED_BUNDLED_ZIP_SHA256 = (
    "3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7")
PINNED_BUNDLED_EXE = "stockfish-windows-x86-64-universal.exe"
_MARKER_RE = re.compile(r"^\.verified-([A-Za-z0-9_.-]+)-([0-9a-f]{64})$")
_EXE_HASH_RE = re.compile(r"(?:exe_sha256=)?([0-9a-f]{64})")
# (경로, mtime, 크기, 기록 해시)가 같으면 재해시하지 않는다.
_verified_bundled_cache = set()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _project_root() -> Optional[str]:
    try:
        from core.utils import project_root

        return os.path.abspath(str(project_root()))
    except Exception:
        return None


def _is_under(path: str, root: Optional[str]) -> bool:
    if not root:
        return False
    try:
        return os.path.commonpath(
            [os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def _bundled_markers(path: str) -> List[str]:
    folder = os.path.dirname(os.path.abspath(path))
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [os.path.join(folder, name) for name in sorted(names)
            if _MARKER_RE.match(name)]


def _bundled_marker(path: str) -> Optional[str]:
    markers = _bundled_markers(path)
    return markers[0] if markers else None


def _marker_exe_hash(marker: str) -> Optional[str]:
    try:
        with open(marker, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(4096)
    except OSError:
        return None
    match = _EXE_HASH_RE.search(content)
    return match.group(1) if match else None


def _looks_bundled(path: str) -> bool:
    ap = os.path.abspath(path)
    root = _project_root()
    if root and _is_under(ap, os.path.join(root, "engines")):
        return True
    if _bundled_marker(ap):
        return True
    parts = ap.replace("\\", "/").split("/")
    return (len(parts) >= 3 and parts[-1] == PINNED_BUNDLED_EXE
            and parts[-2] == "stockfish" and parts[-3] == "engines")


def verify_bundled_engine(path: str) -> Optional[str]:
    """번들 엔진이면 실행 전 해시를 재검증한다.

    문제가 없으면 None, 번들이 아니면 None, 번들인데 검증에
    실패하면 사유 문자열을 돌려준다. 검증 사슬: 자동 준비가 공식
    릴리스 페이지에 공개된 zip SHA-256과 대조한 뒤 태그/zip 해시를
    마커 파일명에, exe 해시를 마커 내용에 기록하고, 실행 때마다
    exe 해시를 다시 대조한다. 고정 버전(sf_19) 마커는 고정 해시와
    다르면 믿지 않는다.
    """
    if not _looks_bundled(path):
        return None
    markers = _bundled_markers(path)
    if not markers:
        return ("번들 Stockfish 검증 기록이 없어 실행하지 않았어요. "
                "자동으로 검증된 엔진을 준비합니다.")
    saw_exe_record = False
    for marker in markers:
        match = _MARKER_RE.match(os.path.basename(marker))
        if not match:
            continue
        if (match.group(1) == PINNED_BUNDLED_TAG
                and match.group(2) != PINNED_BUNDLED_ZIP_SHA256):
            continue
        recorded = _marker_exe_hash(marker)
        if not recorded:
            continue
        saw_exe_record = True
        try:
            stat = os.stat(path)
            cache_key = (os.path.abspath(path), stat.st_mtime_ns,
                         stat.st_size, recorded)
        except OSError as exc:
            return f"번들 Stockfish를 읽지 못했어요: {exc}"
        if cache_key in _verified_bundled_cache:
            return None
        try:
            actual = _sha256_file(path)
        except OSError as exc:
            return f"번들 Stockfish를 읽지 못했어요: {exc}"
        if actual == recorded:
            _verified_bundled_cache.add(cache_key)
            return None
    if saw_exe_record:
        return ("번들 Stockfish 해시가 검증 기록과 달라 실행하지 "
                "않았어요. 파일이 바뀌었을 수 있어요.")
    return ("번들 Stockfish exe 해시 기록이 없어 실행하지 않았어요. "
            "자동으로 검증된 엔진을 준비합니다.")


# 해시 기록이 없는 구버전 번들은 사용자가 스크립트를 직접 돌릴 필요 없이
# 앱이 공식 최신 릴리스 zip을 받아 공식 해시로 검증한 뒤 교체한다.
# 해시가 기록과 다른 경우(변조 의심)는 자동 교체하지 않고 계속 차단한다.
_ensure_lock = threading.Lock()
_ensure_failed_at = {}
_ensure_failure_message = {}
_ENSURE_RETRY_SECONDS = 60
_BUNDLED_ZIP_NAME = "stockfish-windows-x86-64-universal.zip"
_PINNED_ZIP_NAME = _BUNDLED_ZIP_NAME
# GitHub API(api.github.com)로 자산 주소/해시를 조회하면 무인증 호출이라
# IP당 시간당 60회 제한에 걸려 403이 날 수 있다(실측). 그래서 API 없이
# github.com 웹 주소만 쓴다: releases/latest 리다이렉트로 최신 태그를
# 알아내고, releases/expanded_assets/<태그> 페이지에 GitHub가 공개한
# 자산별 sha256 다이제스트를 읽어 받은 zip과 대조한다.
_LATEST_RELEASE_URL = (
    "https://github.com/official-stockfish/Stockfish/releases/latest")
_EXPANDED_ASSETS_URL = (
    "https://github.com/official-stockfish/Stockfish/releases/"
    "expanded_assets/{tag}")
_DOWNLOAD_URL = (
    "https://github.com/official-stockfish/Stockfish/releases/"
    "download/{tag}/{name}")
_MAX_BUNDLED_ZIP_BYTES = 256 * 1024 * 1024
_MAX_ASSETS_PAGE_BYTES = 4 * 1024 * 1024
_TAG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _bundled_record_missing(path: str) -> bool:
    """마커가 없거나 exe 해시 기록이 없는 구버전 번들인지."""
    if not _looks_bundled(path):
        return False
    markers = _bundled_markers(path)
    if not markers:
        return True
    return all(_marker_exe_hash(marker) is None for marker in markers)


def _parse_expanded_assets_digest(html: str, asset_name: str) -> Optional[str]:
    """expanded_assets 페이지에서 자산의 공식 sha256 다이제스트를 찾는다."""
    for block in html.split("<li"):
        if asset_name not in block:
            continue
        match = re.search(r"sha256:([0-9a-f]{64})", block)
        if match:
            return match.group(1)
    return None


def _resolve_latest_release() -> tuple:
    """최신 태그와 zip의 공식 SHA-256을 API 없이 알아낸다."""
    req = urllib.request.Request(
        _LATEST_RELEASE_URL, headers={"User-Agent": "chess-brain"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()
    match = re.search(r"/releases/tag/([^/?#]+)", final_url)
    if not match:
        raise EngineStartError("Stockfish 최신 버전을 확인하지 못했어요.")
    tag = urllib.parse.unquote(match.group(1))
    if not _TAG_RE.match(tag):
        raise EngineStartError("Stockfish 최신 버전을 확인하지 못했어요.")
    req = urllib.request.Request(
        _EXPANDED_ASSETS_URL.format(tag=urllib.parse.quote(tag)),
        headers={"User-Agent": "chess-brain"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read(_MAX_ASSETS_PAGE_BYTES + 1)
    if len(html) > _MAX_ASSETS_PAGE_BYTES:
        raise EngineStartError("Stockfish 릴리스 정보가 너무 커요.")
    digest = _parse_expanded_assets_digest(
        html.decode("utf-8", errors="replace"), _BUNDLED_ZIP_NAME)
    if not digest:
        raise EngineStartError(
            "공식 릴리스에서 Stockfish 해시를 찾지 못했어요.")
    return tag, digest


def _download_zip_to(dest_path: str, url: str) -> None:
    """공식 릴리스 zip을 받아 파일로 저장한다(크기 상한)."""
    req = urllib.request.Request(url, headers={"User-Agent": "chess-brain"})
    total = 0
    with urllib.request.urlopen(req, timeout=120) as resp, \
            open(dest_path, "wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_BUNDLED_ZIP_BYTES:
                raise EngineStartError("Stockfish 다운로드 크기가 상한을 넘었어요.")
            out.write(chunk)


def _download_pinned_zip_to(dest_path: str) -> None:
    _download_zip_to(dest_path, _DOWNLOAD_URL.format(
        tag=PINNED_BUNDLED_TAG, name=_BUNDLED_ZIP_NAME))


def _fetch_bundled_zip(zip_path: str) -> tuple:
    """최신 릴리스 zip을 받고 (태그, 공식 zip 해시)를 돌려준다.

    최신 확인/다운로드가 실패하면 고정 버전으로 물러난다. 어느 쪽이든
    설치 전에 공식 해시와 대조하므로 검증 없이 실행되지 않는다.
    """
    try:
        tag, digest = _resolve_latest_release()
        _download_zip_to(zip_path, _DOWNLOAD_URL.format(
            tag=urllib.parse.quote(tag), name=_BUNDLED_ZIP_NAME))
        return tag, digest
    except Exception:  # noqa: BLE001 - 고정 버전으로 물러난다
        _download_pinned_zip_to(zip_path)
        return PINNED_BUNDLED_TAG, PINNED_BUNDLED_ZIP_SHA256


def _cleanup_stale_engine_backups(dest_dir: str) -> None:
    """지난 교체에서 남은 .old- 파일을 지운다(실행 중이면 다음에)."""
    try:
        names = os.listdir(dest_dir)
    except OSError:
        return
    for name in names:
        if ".old-" not in name:
            continue
        try:
            os.remove(os.path.join(dest_dir, name))
        except OSError:
            pass


def _replace_installed_file(src: str, dest: str) -> None:
    """설치 파일을 안전하게 교체한다.

    Windows에서는 실행 중인 exe를 덮어쓰거나 지울 수 없어
    Permission denied(Errno 13)가 난다. 하지만 이름 바꾸기는
    허용되므로, 직접 교체가 막히면 기존 파일을 .old- 이름으로
    옆에 옮긴 뒤 새 파일을 제자리에 넣는다. 옮긴 옛 파일은
    바로 지우려 하고, 실행 중이라 못 지우면 다음 설치 때
    _cleanup_stale_engine_backups가 정리한다. 읽기 전용
    파일도 쓰기 권한을 풀고 다시 시도한다.
    """
    try:
        os.replace(src, dest)
        return
    except OSError:
        if not os.path.exists(dest):
            raise
    try:
        os.chmod(dest, os.stat(dest).st_mode | stat.S_IWRITE)
    except OSError:
        pass
    try:
        os.replace(src, dest)
        return
    except OSError:
        pass
    backup = f"{dest}.old-{os.getpid()}-{int(time.time() * 1000)}"
    suffix = 0
    while os.path.exists(backup):
        suffix += 1
        backup = f"{dest}.old-{os.getpid()}-{int(time.time() * 1000)}-{suffix}"
    os.rename(dest, backup)
    try:
        os.replace(src, dest)
    except OSError:
        try:
            os.rename(backup, dest)
        except OSError:
            pass
        raise
    try:
        os.remove(backup)
    except OSError:
        pass


def _install_bundled_zip(zip_path: str, dest_dir: str, tag: str,
                         zip_sha256: str) -> str:
    """공식 해시 검증 후 zip 안 stockfish/ 를 dest_dir에 푼다.

    기존 exe를 직접 덮어쓰지 않는다. 같은 폴더 안 임시 폴더에
    먼저 풀고 파일마다 _replace_installed_file로 교체하므로,
    실행 중인 엔진이 파일을 잠그고 있어도 교체할 수 있고,
    중간에 실패해도 기존 엔진이 반쯤 덮인 상태가 되지 않는다.
    """
    if _sha256_file(zip_path) != zip_sha256:
        raise EngineStartError(
            "받은 Stockfish 체크섬이 공식 해시와 달라 설치하지 않았어요.")
    os.makedirs(dest_dir, exist_ok=True)
    dest_abs = os.path.abspath(dest_dir)
    _cleanup_stale_engine_backups(dest_abs)
    staging = tempfile.mkdtemp(prefix=".install-", dir=dest_abs)
    try:
        total = 0
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if not name.startswith("stockfish/") or name.endswith("/"):
                    continue
                rel = name[len("stockfish/"):]
                target = os.path.abspath(os.path.join(staging, rel))
                if os.path.commonpath([target, staging]) != staging:
                    raise EngineStartError(
                        "Stockfish 압축 파일 경로가 올바르지 않아요.")
                total += info.file_size
                if total > 512 * 1024 * 1024:
                    raise EngineStartError(
                        "Stockfish 압축 해제 크기가 상한을 넘었어요.")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
        staged_exe = os.path.join(staging, PINNED_BUNDLED_EXE)
        if not os.path.isfile(staged_exe):
            # 미래 버전에서 exe 이름이 바뀌어도 번들 경로로 맞춰 둔다.
            candidates = [os.path.join(staging, name)
                          for name in os.listdir(staging)
                          if name.lower().startswith("stockfish")
                          and name.lower().endswith(".exe")]
            if len(candidates) != 1:
                raise EngineStartError(
                    "받은 Stockfish에서 실행 파일을 찾지 못했어요.")
            os.replace(candidates[0], staged_exe)
        for root, _dirs, files in os.walk(staging):
            for name in files:
                src = os.path.join(root, name)
                rel = os.path.relpath(src, staging)
                dest = os.path.join(dest_abs, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                _replace_installed_file(src, dest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    exe = os.path.join(dest_abs, PINNED_BUNDLED_EXE)
    for old in _bundled_markers(exe):
        try:
            os.remove(old)
        except OSError:
            pass
    marker = os.path.join(dest_abs, f".verified-{tag}-{zip_sha256}")
    marker_tmp = f"{marker}.tmp-{os.getpid()}"
    with open(marker_tmp, "w", encoding="ascii") as fh:
        fh.write(f"exe_sha256={_sha256_file(exe)}\n")
    _replace_installed_file(marker_tmp, marker)
    _cleanup_stale_engine_backups(dest_abs)
    return exe


def _install_pinned_zip(zip_path: str, dest_dir: str) -> str:
    return _install_bundled_zip(
        zip_path, dest_dir, PINNED_BUNDLED_TAG, PINNED_BUNDLED_ZIP_SHA256)


def ensure_bundled_engine(path: str) -> Optional[str]:
    """해시 기록 없는 번들이면 자동으로 받아 검증해 준비한다.

    준비됐거나 번들이 아니면 None, 실패하면 사유를 돌려준다.
    사용자가 fetch 스크립트를 직접 실행할 필요는 없다.
    """
    if verify_bundled_engine(path) is None:
        return None
    if not _bundled_record_missing(path):
        return verify_bundled_engine(path)
    dest_dir = os.path.dirname(os.path.abspath(path))
    with _ensure_lock:
        if verify_bundled_engine(path) is None:
            return None
        failed_at = _ensure_failed_at.get(dest_dir, 0)
        if time.monotonic() - failed_at < _ENSURE_RETRY_SECONDS and failed_at:
            # 첫 실패 사유를 그대로 보여준다. 경로 확인 단계에서 이미
            # 한 번 실패한 뒤 분석 시작 단계에서 다시 부르는 흐름이라,
            # 여기서 사유를 지우면 사용자가 원인 없는 안내만 보게 된다.
            return _ensure_failure_message.get(dest_dir) or (
                "Stockfish를 자동으로 받지 못했어요. "
                "인터넷 연결을 확인하고 잠시 뒤 다시 시도해주세요.")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                zip_path = os.path.join(tmp, _BUNDLED_ZIP_NAME)
                tag, digest = _fetch_bundled_zip(zip_path)
                try:
                    _install_bundled_zip(zip_path, dest_dir, tag, digest)
                except EngineStartError:
                    if tag == PINNED_BUNDLED_TAG:
                        raise
                    # 최신 zip 해시가 공식 기록과 다르면 고정 버전으로
                    # 한 번 더 시도한다. 그래도 다르면 차단한다.
                    _download_pinned_zip_to(zip_path)
                    _install_pinned_zip(zip_path, dest_dir)
        except Exception as exc:  # noqa: BLE001 - 사유를 안내로 바꾼다
            _ensure_failed_at[dest_dir] = time.monotonic()
            if isinstance(exc, EngineStartError):
                message = str(exc)
            elif isinstance(exc, PermissionError):
                message = ("Stockfish 파일을 교체하지 못했어요. "
                           "실행 중인 chess-brain이나 Stockfish를 닫고 "
                           f"다시 시도해주세요. (원본 오류: {exc})")
            else:
                message = ("Stockfish를 자동으로 받지 못했어요. "
                           f"인터넷 연결을 확인해주세요. (원본 오류: {exc})")
            _ensure_failure_message[dest_dir] = message
            return message
        _ensure_failed_at.pop(dest_dir, None)
        _ensure_failure_message.pop(dest_dir, None)
    return verify_bundled_engine(path)


def _untrusted_location(path: str) -> bool:
    """자동 실행하면 안 되는 위치(cwd/다운로드/바탕화면/문서)인지.

    앱 폴더 안이면 제외한다. 릴리스 zip을 Downloads에 풀어 실행하는
    경우 번들 엔진까지 막으면 안 되기 때문이다(번들은 해시 검증).
    """
    ap = os.path.abspath(path)
    root = _project_root()
    if root and _is_under(ap, root):
        return False
    if _is_under(ap, os.getcwd()):
        return True
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    for name in ("Downloads", "Desktop", "Documents"):
        if _is_under(ap, os.path.join(home, name)):
            return True
    return False

# 이름에 CPU 명령셋이 들어간 빌드가 여러 개 있으면 빠른 것부터 고른다.
def _sf_rank(name: str) -> int:
    n = name.lower()
    if n == "stockfish.exe":
        return 0
    for i, tag in enumerate(("bmi2", "avx2", "avx", "popcnt", "sse41"), start=1):
        if tag in n:
            return i
    return 6


# 훑을 때 건너뛸 폴더. OneDrive 는 규칙상 아예 열지 않는다(placeholder 다운로드 방지).
_SKIP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "onedrive",
    "node_modules", ".git", ".venv", "venv", "__pycache__", "appdata",
    "saved games", "searches", "links", "favorites", "recent", "contacts",
    "templates", "nethood", "printhood", "start menu", "시작 메뉴",
    "my documents", "application data", "local settings", "cookies",
    "music", "pictures", "videos", "3d objects",
}


def _common_dirs() -> List[str]:
    """자동 감지할 설치 위치만. 홈/다운로드/문서 등은 훑지 않는다."""
    env = os.environ.get
    home = env("USERPROFILE", "")
    local = env("LOCALAPPDATA", "")
    dirs = [
        local + r"\Programs",
        local + r"\Microsoft\WinGet\Links",
        local + r"\Microsoft\WinGet\Packages",
        home + r"\scoop\shims",
        home + r"\scoop\apps",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData\chocolatey\bin",
    ]
    return [d for d in dirs if d and os.path.isdir(d)]


def _app_dirs() -> List[str]:
    """앱 폴더와 그 engines 하위만 본다. 부모 폴더/cwd는 보지 않는다."""
    dirs: List[str] = []
    root = _project_root()
    if root:
        dirs += [root, os.path.join(root, "engines")]
    seen, out = set(), []
    for d in dirs:
        ad = os.path.abspath(d)
        if ad not in seen and os.path.isdir(ad):
            seen.add(ad)
            out.append(ad)
    return out


def _walk_for_sf(root: str, max_depth: int = 3) -> List[str]:
    root = os.path.abspath(root)
    base = root.rstrip("\\/").count(os.sep)
    found: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath.rstrip("\\/").count(os.sep) - base
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS]
        for fn in filenames:
            low = fn.lower()
            if low.startswith("stockfish") and low.endswith(".exe"):
                found.append(os.path.join(dirpath, fn))
    return found


def find_stockfish(fast: bool = False) -> Optional[str]:
    """stockfish.exe 를 찾는다. ``fast=True`` 면 널리 훑지 않고 흔한 자리만 본다.

    PATH → 앱 옆 → 흔한 설치 위치 순. 결과는 CPU 명령셋이 빠른 빌드 우선.
    cwd/Downloads/Desktop/Documents 등 떨어진 파일은 찾지 않는다.
    그런 엔진은 설정에서 직접 선택해야 한다.
    """
    which = shutil.which("stockfish")
    # Windows에서 which는 cwd를 먼저 볼 수 있다. 신뢰 위치가 아니면 무시.
    if which and os.path.isfile(which) and not _untrusted_location(which):
        if verify_bundled_engine(which) is None:
            return which

    candidates: List[str] = []
    # 앱 폴더도 재귀적으로 본다. 번들 엔진은 engines\stockfish\ 안에 있어서
    # 한 겹만 보면 못 찾는다 (릴리스 zip 이 그 구조로 들어간다).
    for d in _app_dirs():
        candidates += _walk_for_sf(d, max_depth=2)

    dirs = _common_dirs()
    # fast 는 한 단계만(=예: Downloads\stockfish\stockfish.exe 같은 한 겹 안쪽까지),
    # 버튼을 눌렀을 땐 몇 단계 더 들어가 본다.
    depth = 1 if fast else 3
    for d in dirs:
        candidates += _walk_for_sf(d, max_depth=depth)

    candidates = [c for c in candidates
                  if not _untrusted_location(c)
                  and verify_bundled_engine(c) is None]
    if not candidates:
        return None
    # 중복 제거 후 CPU 명령셋 빠른 빌드 우선.
    uniq = sorted(set(candidates))
    uniq.sort(key=lambda p: (_sf_rank(os.path.basename(p)), os.path.basename(p).lower()))
    return uniq[0]


def resolve_engine_path(path: str) -> str:
    """설정 경로가 비었거나 깨졌으면 앱 폴더의 번들/시스템 엔진으로 대체한다.

    릴리스 zip 에는 ``engines\\stockfish\\`` 가 같이 들어간다. 새 사용자는 설정을
    하나도 안 건드려도 분석이 돌아야 하므로, 저장된 경로가 없거나 예전 컴퓨터를
    가리키고 있으면 자동 감지로 넘어간다.
    """
    if path:
        p = os.path.expanduser(path)
        root = None
        try:
            from core.utils import project_root

            root = project_root()
        except Exception:
            pass
        if os.path.isabs(p) and os.path.isfile(p):
            ap = os.path.abspath(p)
            ensure_bundled_engine(ap)
            return ap
        # 상대 경로는 cwd 가 아니라 앱 폴더 기준으로 먼저 찾는다. 더블클릭 실행 시
        # cwd 가 어디든 ( 바로가기 '시작 위치' 등 ) 번들 엔진을 찾을 수 있게.
        if root is not None:
            alt = root / p
            if alt.is_file():
                resolved = str(alt.resolve())
                ensure_bundled_engine(resolved)
                return resolved
        # 상대 경로를 cwd 기준으로 풀지 않는다. 실행 위치에 떨어진
        # exe가 설정값 하나로 자동 실행되면 안 된다.
    found = find_stockfish(fast=True)
    if found:
        return found
    # 설정이 비었고 번들 엔진만 있는데 해시 기록이 없는 구버전이면
    # 자동으로 받아 검증해 준비한다. 수동 스크립트 실행은 필요 없다.
    root = _project_root()
    if root:
        bundled = os.path.join(root, "engines", "stockfish", PINNED_BUNDLED_EXE)
        if os.path.isfile(bundled) and ensure_bundled_engine(bundled) is None:
            return bundled
    return ""


def _to_pawns(pov) -> float:
    """Convert a PovScore to pawns from White's point of view."""
    score = pov.white()
    return float(score.score(mate_score=10000) or 0) / 100.0


@dataclass
class MistakeResult:
    eval_before: float
    eval_after: float
    loss: float
    best_san: str
    my_san: str
    reply_san: str = ""   # 내가 둔 수에 대한 상대의 최선 응수(왜 나빴는지)
    accepted_sans: List[str] = field(default_factory=list)
    # #236: MultiPV 후보(둔 쪽 관점 평가)와 배울 수, 어쩔수 판정.
    candidates: List[Dict[str, Any]] = field(default_factory=list)
    learn_san: str = ""
    forced: bool = False
    best_line: List[str] = field(default_factory=list)
    reply_line: List[str] = field(default_factory=list)
    mate_before: Optional[int] = None
    mate_after: Optional[int] = None


def engine_popen_kwargs() -> Dict[str, Any]:
    """엔진 프로세스 실행 옵션 (#240).

    앱은 windowed 빌드(console=False)라 부모 콘솔이 없고, Stockfish는
    콘솔 실행 파일이라 플래그가 없으면 Windows가 엔진마다 새 터미널
    창을 연다. 병렬 분석은 워커마다 엔진을 띄우므로 창이 한꺼번에
    여러 개 열린다. CREATE_NO_WINDOW로 창 없이 실행한다.

    분석은 백그라운드 작업이므로 BELOW_NORMAL 우선순위로 띄운다.
    엔진이 CPU를 다 먹어도 Windows 셸과 다른 앱이 먼저 응답하게
    하기 위해서다.
    """
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        return {"creationflags": flags}
    return {}


def _lower_engine_priority(engine: Any) -> None:
    """POSIX에서 엔진 프로세스 우선순위를 낮춘다. 실패해도 진행한다."""
    if os.name == "nt" or not hasattr(os, "setpriority"):
        return
    pid = getattr(engine, "pid", None)
    if not pid:
        proc = getattr(engine, "process", None)
        pid = getattr(proc, "pid", None)
    if not pid:
        return
    try:
        os.setpriority(os.PRIO_PROCESS, int(pid), 10)
    except (OSError, ValueError):
        pass


class Stockfish:
    """Thin wrapper so callers don't juggle process lifecycles."""

    def __init__(
        self,
        path: str,
        depth: int = 12,
        threads: Optional[int] = None,
        hash_mb: Optional[int] = None,
    ):
        resolved = resolve_engine_path(path) if path else find_stockfish(fast=True) or ""
        if not engine_available(resolved):
            raise FileNotFoundError(f"stockfish not found: {path or '(설정 없음)'}")
        self.path = resolved
        self.depth = depth
        # 0/None 이면 자동. 기본이 1스레드라 분석이 유난히 느렸다.
        self.threads = threads or default_threads()
        self.hash_mb = hash_mb if hash_mb is not None else 256
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self.engine_name = os.path.basename(resolved)
        self.engine_version = ""

    def __enter__(self) -> "Stockfish":
        problem = ensure_bundled_engine(self.path)
        if problem:
            raise EngineStartError(problem)
        try:
            self._engine = chess.engine.SimpleEngine.popen_uci(
                self.path, **engine_popen_kwargs())
        except (OSError, chess.engine.EngineError) as exc:
            self._engine = None
            raise EngineStartError(
                "Stockfish를 시작하지 못해 분석을 중단했어요. "
                "시스템 리소스가 부족할 수 있으니 다른 앱을 닫고 "
                f"잠시 뒤 다시 시도해주세요. (원본 오류: {exc})"
            ) from exc
        _lower_engine_priority(self._engine)
        ident = getattr(self._engine, "id", {}) or {}
        full = str(ident.get("name") or "").strip()
        if full:
            self.engine_name = full
            parts = full.split()
            self.engine_version = parts[-1] if len(parts) > 1 else ""
        # 스레드/해시를 안 주면 1스레드라 실수 분석이 오래 걸린다.
        try:
            self._engine.configure({"Threads": int(self.threads), "Hash": int(self.hash_mb)})
        except Exception:  # noqa: BLE001 - 엔진이 옵션을 안 받아도 그냥 진행
            pass
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._engine is not None:
            try:
                self._engine.quit()
            finally:
                self._engine = None

    def best_move(self, board: chess.Board) -> Dict[str, Any]:
        assert self._engine is not None
        info = self._engine.analyse(board, chess.engine.Limit(depth=self.depth))
        pv = info.get("pv") or []
        best = pv[0] if pv else None
        return {
            "info": info,
            "best": best,
            "best_san": board.san(best) if best else "",
            "pawns_white": _to_pawns(info["score"]),
        }

    def evaluate(self, board: chess.Board) -> float:
        info = self._engine.analyse(board, chess.engine.Limit(depth=self.depth))  # type: ignore[union-attr]
        return _to_pawns(info["score"])

    def candidates(self, board: chess.Board) -> List[Dict[str, Any]]:
        assert self._engine is not None
        infos = self._engine.analyse(board, chess.engine.Limit(depth=self.depth), multipv=3)
        return [{"info": info, "best_san": board.san(info["pv"][0]),
                 "pawns_white": _to_pawns(info["score"])}
                for info in infos if info.get("pv")]

    def screen_loss(self, board: chess.Board, move: chess.Move,
                    depth: int = 8, nodes: int = 20000) -> Dict[str, Any]:
        """2단계 분석의 1단계 스크리닝 (#231).

        MultiPV 1 + 노드 상한으로 빠르게 손실만 추정한다. 여기서 후보로
        걸린 수만 depth 12 MultiPV 3으로 확정 분석하므로, 실수 카드의
        품질은 그대로고 전체 시간은 후보 비율만큼으로 줄어든다.
        반환 loss는 내 관점 폰 단위(양수=손해).
        """
        assert self._engine is not None
        limit = chess.engine.Limit(depth=max(4, depth), nodes=max(1000, nodes))
        sign = 1.0 if board.turn == chess.WHITE else -1.0
        info = self._engine.analyse(board, limit)
        pv = info.get("pv") or []
        best_san = board.san(pv[0]) if pv else ""
        eval_before = _to_pawns(info["score"]) * sign
        mate_before = info["score"].pov(board.turn).mate()
        after_board = board.copy()
        after_board.push(move)
        mate_after = None
        if after_board.is_checkmate():
            eval_after = 100.0
        elif after_board.is_game_over():
            eval_after = 0.0
        else:
            after = self._engine.analyse(after_board, limit)
            eval_after = _to_pawns(after["score"]) * sign
            mate_after = after["score"].pov(board.turn).mate()
        return {
            "loss": round(max(0.0, eval_before - eval_after), 3),
            "eval_before": round(eval_before, 3),
            "eval_after": round(eval_after, 3),
            "best_san": best_san,
            "mate_before": mate_before,
            "mate_after": mate_after,
        }


def find_mistake(
    path: str,
    fen_before: str,
    played_uci: str,
    threshold: float = 0.80,
    depth: int = 12,
    engine: Optional[Stockfish] = None,
    skip_lost: bool = True,
    on_evaluation: Optional[Callable[[float], None]] = None,
    on_candidates: Optional[Callable[[list], None]] = None,
) -> Optional[MistakeResult]:
    """Return a MistakeResult when my move lost >= threshold pawns.

    ``skip_lost`` 가 켜지면 이미 4점 이상 지고 있거나 메이트당하기 직전인
    국면은 건너뛴다. 거기선 무슨 수를 둬도 갈라지지 않아서 복습 카드가
    될 수 없고, 연습 시간만 잡아먹는다.
    """
    board = chess.Board(fen_before)
    try:
        move = chess.Move.from_uci(played_uci)
    except ValueError:
        return None
    if move not in board.legal_moves:
        return None

    owns_engine = engine is None
    if owns_engine:
        engine = Stockfish(path, depth)
        engine.__enter__()

    try:
        candidates = engine.candidates(board)
        if not candidates:
            return None
        before = candidates[0]
        sign = 1.0 if board.turn == chess.WHITE else -1.0
        score_before = before["pawns_white"] * sign
        mate_before = before["info"]["score"].pov(board.turn).mate()
        if on_candidates:
            on_candidates([
                {"san": c["best_san"], "pawns_white": c["pawns_white"],
                 "mate": c["info"]["score"].pov(board.turn).mate()}
                for c in candidates
            ])
        # 패배 국면이어도 손실은 측정해 남긴다 (#189). 실수 카드만 만들지 않는다.
        lost_position = bool(skip_lost and (score_before <= -4.0 or (mate_before is not None and mate_before < 0)))

        my_san = board.san(move)
        best_san = before["best_san"]
        # #236: 후보를 둔 쪽 관점으로 정규화하고 안전 등급까지 인정한다.
        # 최선수가 아니어도 안전하면 실수가 아니고, 훈련에서도 통과다.
        from core import learning

        norm_candidates = [{
            "san": c["best_san"],
            "eval": round(c["pawns_white"] * sign, 3),
            "mate": c["info"]["score"].pov(board.turn).mate(),
            "rank": i + 1,
        } for i, c in enumerate(candidates)]
        accepted = learning.accepted_sans(norm_candidates, score_before)
        if best_san not in accepted:
            accepted.insert(0, best_san)
        learn = learning.choose_learn_move(
            fen_before, norm_candidates, score_before)
        forced = learning.is_forced(norm_candidates)
        obvious_forced = learning.is_obvious_forced(
            fen_before, norm_candidates)

        # 엔진 최선수를 그대로 둔 건 실수가 아니다. 메이트 수용 포함해
        # 측정된 손실은 항상 남긴다 (#189): 메이트를 유지하면 손실 0.
        if my_san in accepted:
            if on_evaluation:
                candidate = next(c for c in candidates if c["best_san"] == my_san)
                cand_mate = candidate["info"]["score"].pov(board.turn).mate()
                if mate_before is not None and mate_before > 0 and cand_mate is not None and cand_mate > 0:
                    on_evaluation(0.0)
                elif mate_before is not None and mate_before < 0 and cand_mate is not None and cand_mate < 0:
                    on_evaluation(0.0)
                else:
                    on_evaluation(max(0.0, score_before - candidate["pawns_white"] * sign))
            return None

        after_board = board.copy()
        after_board.push(move)
        after = None
        mate_after = None
        # 수를 둔 뒤 국면이 끝났으면 엔진 점수를 믿지 말고 직접 판정한다.
        # 체크메이트 직후 Stockfish 는 Mate(0) 을 주는데, _to_pawns 가 부호를
        # 못 살려서 -100 으로 뒤집히는 문제가 있었다(메이트를 걸었는데 손실 200).
        if after_board.is_checkmate():
            score_after = 100.0              # 내가 메이트를 걸었다
        elif after_board.is_game_over():     # 스테일메이트/기물부족/50수 = 무승부
            score_after = 0.0
        else:
            after = engine.best_move(after_board)
            score_after = after["pawns_white"] * sign
            mate_after = after["info"]["score"].pov(board.turn).mate()

        loss = score_before - score_after
        if on_evaluation:
            on_evaluation(max(0.0, loss))

        # #238: obvious한 어쩔수는 학습 가치가 낮아 카드를 만들지 않는다.
        # 손실 측정은 위에 남겼으므로 기회 대비 통계는 그대로다.
        if obvious_forced:
            return None
        if lost_position:
            return None
        if loss >= threshold:
            # 왜 나빴는지: 상대가 어떻게 응수했을지(처벌 수)를 같이 남긴다.
            # 국면이 끝났으면(메이트/무승부) 응수가 없으니 건너뛴다.
            reply_san = ""
            if not after_board.is_game_over():
                try:
                    reply_san = (after.get("best_san") or "") if after else ""
                except Exception:  # noqa: BLE001 - 응수 못 구해도 실수 자체는 살린다
                    reply_san = ""
            return MistakeResult(
                eval_before=round(score_before, 3),
                eval_after=round(score_after, 3),
                loss=round(loss, 3),
                best_san=best_san,
                my_san=my_san,
                reply_san=reply_san,
                accepted_sans=accepted,
                candidates=norm_candidates,
                learn_san=learn.get("san") or best_san,
                forced=forced,
                best_line=[m.uci() for m in before["info"].get("pv", [])[:8]],
                reply_line=([move.uci()] + [m.uci() for m in after["info"].get("pv", [])[:7]]) if after else [move.uci()],
                mate_before=mate_before,
                mate_after=mate_after,
            )
        return None
    finally:
        if owns_engine and engine is not None:
            engine.__exit__(None, None, None)
