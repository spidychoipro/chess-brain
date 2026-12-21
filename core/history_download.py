"""공식 Game History 전체 다운로드 자동화 (#227/#243 주 경로).

봇 대국은 로그인 세션이 필요한 본인 전용 자료라, 세션 없는 비공식
봇 목록 RPC는 401로 거절될 수 있다. 그래서 공식 다운로드를 주 경로로
두고 RPC는 보조/쿨다운 경로로만 쓴다. 앱 전용 브라우저
프로필에서 사용자가 처음 한 번 직접 로그인하면, 이후에는 설치된
Chromium 계열 브라우저를 CDP(DevTools Protocol)로 조종해 Game History의
페이지 단위 전체 선택 → Download → 다음 페이지를 반복한다.
한 판씩 열지 않으므로 병목은 판 수가 아니라 페이지 수다.

- 비밀번호를 받지/저장하지 않는다. 로그인 쿠키는 앱 전용 프로필에만 남는다.
- 쿠키 추출, CAPTCHA 우회, 헤더 위장은 하지 않는다. 로그인/CAPTCHA가
  필요하면 브라우저를 열어 둔 채 사용자에게 직접 하라고 안내한다.
- Playwright를 번들하지 않는다(드라이버 크기). 설치된 Chromium 계열
  (Edge/Chrome/Brave/Vivaldi/Opera/Arc/Whale 등)을 찾는다. Zen/Firefox는
  Firefox 계열이라 CDP 조종이 안 돼 수동 다운로드 가져오기로 안내한다.
  새 의존성 없음 = 평생 무료 유지.
- 받은 PGN은 Link(game/computer=봇, game/live·daily=사람)로 분류해
  기존 가져오기 파이프라인에 넣는다. 중복/변종 필터는 기존 경로 그대로다.
- CDP는 루프백 포트 방식이다. --remote-debugging-pipe는 부모 프로세스가
  파이프를 소유해야 해서, 로그인 대기로 열어 둔 브라우저를 앱 재시작
  뒤에도 재사용하는 흐름(DevToolsActivePort)과 양립하지 않는다.
  대신 루프백 바인딩 명시, ws URL 호스트/포트 검증, 로그인 대기
  자동 종료로 노출 시간을 줄인다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import config as cfg_mod, limits
from core import utils

HISTORY_URL = "https://www.chess.com/member/{username}/games"
MAX_PAGES = 10000
# Chess.com Game History는 한 검색 조건에서 최대 100페이지까지만
# 표시한다. 100페이지에서 Next가 사라져도 총판수 대조 없이는
# 마지막 페이지라고 단정하지 않는다 (#243).
HISTORY_PAGE_CAP = 100
DOWNLOAD_TIMEOUT_SECONDS = 90
PAGE_TIMEOUT_SECONDS = 30
# 로그인 대기 브라우저는 CDP 포트가 열린 채 남으므로 무기한 두지 않는다.
# 시간이 지나면 자동으로 닫는다. 로그인 쿠키는 프로필에 남아 다음
# 실행에서 다시 열면 로그인 상태가 유지된다.
LOGIN_WAIT_TIMEOUT_SECONDS = 15 * 60


class HistoryDownloadError(RuntimeError):
    pass


def profile_dir() -> Path:
    d = utils.data_dir() / "chesscom-browser-profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


def downloads_dir() -> Path:
    d = utils.data_dir() / "chesscom-downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _file_sha256_capped(path: Path) -> str:
    """다운로드 파일을 스트리밍으로 해시한다. 비정상 크기면 중단한다."""
    digest = hashlib.sha256()
    total = 0
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            total += len(chunk)
            if total > limits.MAX_ZIP_TOTAL_BYTES:
                raise HistoryDownloadError(
                    "다운로드 파일이 비정상적으로 커서 중단했습니다: "
                    f"{Path(path).name}")
            digest.update(chunk)
    return digest.hexdigest()


def state_path() -> Path:
    return utils.data_dir() / "history-download-state.json"


def diagnostic_paths() -> Dict[str, Path]:
    return {
        "screenshot": utils.data_dir() / "history-download-diagnostic.png",
        "log": utils.data_dir() / "history-download-diagnostic.json",
    }


def load_state() -> Dict[str, Any]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: Dict[str, Any]) -> None:
    try:
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


# CDP(--remote-debugging-port + DevToolsActivePort + Page/Runtime 도메인)로
# 조종할 수 있는 건 Chromium 계열뿐이다. Zen/Firefox는 Firefox 포크라
# 같은 방식이 통하지 않으므로, 찾더라도 자동화에 쓰지 않고 수동
# 다운로드 가져오기로 안내한다.
_CHROMIUM_BROWSERS = (
    ("Edge", ("Microsoft/Edge/Application/msedge.exe",), ("msedge.exe", "msedge")),
    ("Chrome", ("Google/Chrome/Application/chrome.exe",),
     ("chrome.exe", "google-chrome", "chrome")),
    ("Brave", ("BraveSoftware/Brave-Browser/Application/brave.exe",),
     ("brave.exe", "brave", "brave-browser")),
    ("Vivaldi", ("Vivaldi/Application/vivaldi.exe",), ("vivaldi.exe", "vivaldi")),
    ("Opera", ("Programs/Opera/opera.exe", "Opera/opera.exe",
               "Programs/Opera GX/opera.exe"),
     ("opera.exe", "opera")),
    ("Arc", ("Microsoft/WindowsApps/Arc.exe", "Programs/Arc/Arc.exe",
             "Arc/Arc.exe"),
     ("Arc.exe", "arc")),
    ("Whale", ("Naver/Naver Whale/Application/whale.exe",),
     ("whale.exe", "whale")),
    ("Chromium", ("Chromium/Application/chrome.exe",),
     ("chromium.exe", "chromium")),
)
_FIREFOX_BROWSERS = (
    ("Zen Browser", ("Zen Browser/zen.exe", "Programs/Zen Browser/zen.exe",
                     "Zen/zen.exe"),
     ("zen.exe", "zen", "zen-browser")),
    ("Firefox", ("Mozilla Firefox/firefox.exe", "Programs/Mozilla Firefox/firefox.exe"),
     ("firefox.exe", "firefox")),
    ("Waterfox", ("Waterfox/waterfox.exe",), ("waterfox.exe", "waterfox")),
    ("LibreWolf", ("LibreWolf/librewolf.exe",), ("librewolf.exe", "librewolf")),
)
_FIREFOX_EXES = {"zen.exe", "zen", "firefox.exe", "firefox",
                 "waterfox.exe", "waterfox", "librewolf.exe", "librewolf"}


def browser_family(path: str) -> str:
    """실행 파일 이름으로 'chromium' / 'firefox' / ''(모름)를 가른다."""
    name = Path(path or "").name.lower()
    if name in _FIREFOX_EXES:
        return "firefox"
    for _label, _rels, exes in _CHROMIUM_BROWSERS:
        if name in {e.lower() for e in exes}:
            return "chromium"
    return ""


def _configured_browser(cfg: Optional[Dict[str, Any]]) -> str:
    if not cfg:
        return ""
    configured = (cfg_mod.get(cfg, "chesscom.browser_path", "") or "").strip()
    return os.path.expandvars(os.path.expanduser(configured)) if configured else ""



def _parse_browser_command(command: str) -> str:
    """레지스트리/.desktop 실행 명령에서 실행 파일 경로만 뽑는다."""
    command = os.path.expandvars((command or "").strip())
    if not command:
        return ""
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 1 else ""
    # 따옴표 없는 Windows 경로(C:\Program Files\...\brave.exe %1) 대응
    m = re.match(r"(.+?\.exe)(?:\s|$)", command, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    try:
        parts = shlex.split(command)
    except ValueError:
        parts = command.split()
    parts = [x for x in parts if not x.startswith("%")]
    return parts[0] if parts else ""


def _windows_default_browser_path() -> str:
    try:
        import winreg
    except ImportError:
        return ""
    for scheme in ("https", "http"):
        try:
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\Shell\Associations"
                    r"\UrlAssociations" + "\\" + scheme + r"\UserChoice") as k:
                prog_id, _ = winreg.QueryValueEx(k, "ProgId")
        except OSError:
            continue
        if not prog_id:
            continue
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE,
                     winreg.HKEY_CLASSES_ROOT):
            try:
                with winreg.OpenKey(
                        hive, str(prog_id) + r"\shell\open\command") as k:
                    command, _ = winreg.QueryValueEx(k, None)
            except OSError:
                continue
            path = _parse_browser_command(str(command or ""))
            if path:
                return path
    return ""


def _linux_default_browser_path() -> str:
    # BROWSER 환경변수(콜론 구분 첫 항목) 우선, 그다음 xdg-settings.
    env_browser = (os.environ.get("BROWSER") or "").split(":")[0].strip()
    if env_browser:
        path = _parse_browser_command(env_browser)
        resolved = shutil.which(path) if path and "/" not in path else path
        if resolved:
            return resolved
    desktop_id = ""
    try:
        out = subprocess.run(
            ["xdg-settings", "get", "default-web-browser"],
            capture_output=True, text=True, timeout=5)
        desktop_id = (out.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        pass
    if not desktop_id:
        for mimeapps in (
                Path.home() / ".config/mimeapps.list",
                Path("/etc/xdg/mimeapps.list")):
            try:
                for line in mimeapps.read_text(
                        encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith(("x-scheme-handler/https=",
                                        "x-scheme-handler/http=")):
                        desktop_id = line.split("=", 1)[1].split(";")[0].strip()
                        break
            except OSError:
                continue
            if desktop_id:
                break
    if not desktop_id:
        return ""
    if not desktop_id.endswith(".desktop"):
        desktop_id += ".desktop"
    for base in (Path.home() / ".local/share/applications",
                 Path("/usr/local/share/applications"),
                 Path("/usr/share/applications")):
        desktop_file = base / desktop_id
        try:
            for line in desktop_file.read_text(
                    encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("Exec="):
                    path = _parse_browser_command(line[5:])
                    if path:
                        return shutil.which(path) or path \
                            if "/" not in path else path
        except OSError:
            continue
    return ""


def default_browser_path() -> str:
    """시스템 기본 브라우저 실행 파일 (못 찾으면 '')."""
    if os.name == "nt":
        path = _windows_default_browser_path()
    elif os.name == "posix":
        path = _linux_default_browser_path()
    else:
        path = ""
    path = os.path.expandvars(os.path.expanduser(path or ""))
    return path if path and Path(path).is_file() else ""

# 최근 사용(last active) 판정용 프로필 폴더. 개인정보 보호: 폴더의
# 수정 시각(stat)만 보고, 안의 파일(방문 기록·쿠키 등)은 열지 않는다.
_PROFILE_DIRS_WIN = {
    "msedge.exe": (("LocalAppData", "Microsoft/Edge/User Data"),),
    "chrome.exe": (("LocalAppData", "Google/Chrome/User Data"),),
    "brave.exe": (("LocalAppData", "BraveSoftware/Brave-Browser/User Data"),),
    "vivaldi.exe": (("LocalAppData", "Vivaldi/User Data"),),
    "opera.exe": (("AppData", "Opera Software/Opera Stable"),
                  ("AppData", "Opera Software/Opera GX Stable")),
    "arc.exe": (("LocalAppData", "Packages/TheBrowserCompany.Arc_ttt1ap7aakyb4/LocalCache/Local/Arc/User Data"),),
    "whale.exe": (("LocalAppData", "Naver/Naver Whale/User Data"),),
    "chromium.exe": (("LocalAppData", "Chromium/User Data"),),
    "zen.exe": (("AppData", "zen/Profiles"), ("AppData", "Zen/Profiles")),
    "firefox.exe": (("AppData", "Mozilla/Firefox/Profiles"),),
    "waterfox.exe": (("AppData", "Waterfox/Profiles"),),
    "librewolf.exe": (("AppData", "librewolf/Profiles"),),
}
_PROFILE_DIRS_LINUX = {
    "microsoft-edge": (".config/microsoft-edge",),
    "msedge": (".config/microsoft-edge",),
    "google-chrome": (".config/google-chrome",),
    "chrome": (".config/google-chrome",),
    "brave": (".config/BraveSoftware/Brave-Browser",),
    "brave-browser": (".config/BraveSoftware/Brave-Browser",),
    "vivaldi": (".config/vivaldi",),
    "opera": (".config/opera",),
    "whale": (".config/naver-whale",),
    "chromium": (".config/chromium",),
    "zen": (".zen", ".config/zen"),
    "zen-browser": (".zen", ".config/zen"),
    "firefox": (".mozilla/firefox",),
    "waterfox": (".waterfox",),
    "librewolf": (".librewolf",),
}
_running_cache = {"at": 0.0, "names": frozenset()}


def _running_process_names():
    """지금 실행 중인 프로세스 이름만 (명령줄·기록은 읽지 않는다)."""
    now = time.time()
    if now - _running_cache["at"] < 5:
        return _running_cache["names"]
    names = set()
    try:
        if os.name == "nt":
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=10)
            for line in (out.stdout or "").splitlines():
                m = re.match(r'"([^"]+)"', line.strip())
                if m:
                    names.add(m.group(1).lower())
        elif os.name == "posix":
            for comm in Path("/proc").glob("[0-9]*/comm"):
                try:
                    names.add(comm.read_text(
                        encoding="utf-8", errors="ignore").strip().lower())
                except OSError:
                    continue
    except (OSError, subprocess.SubprocessError):
        names = set()
    _running_cache.update(at=now, names=frozenset(names))
    return _running_cache["names"]


def _profile_dir_mtime(path: str) -> float:
    """브라우저 프로필 폴더의 수정 시각 (내용은 읽지 않음, 없으면 0)."""
    name = Path(path or "").name.lower()
    dirs = []
    if os.name == "nt":
        for env, rel in _PROFILE_DIRS_WIN.get(name, ()):
            base = os.environ.get(env, "")
            if base:
                dirs.append(Path(base).joinpath(*rel.split("/")))
    else:
        dirs = [Path.home() / rel
                for rel in _PROFILE_DIRS_LINUX.get(name, ())]
    best = 0.0
    for d in dirs:
        try:
            best = max(best, d.stat().st_mtime)
        except OSError:
            continue
    return best


def _last_active_score(path: str, running=None):
    """(실행 중 여부, 프로필 폴더 수정 시각). 신호가 없으면 (False, 0)."""
    if running is None:
        running = _running_process_names()
    return (Path(path or "").name.lower() in running,
            _profile_dir_mtime(path))


def last_active_browser(browsers):
    """최근에 쓴 브라우저 하나 (신호 없거나 동률이면 None).

    실행 중인 브라우저가 가장 최근으로 보고, 그다음 프로필 폴더
    수정 시각이 가장 늦은 쪽을 고른다. 방문 기록은 읽지 않는다.
    """
    scored = []
    running = _running_process_names()
    for b in browsers:
        score = _last_active_score(b["path"], running)
        if score != (False, 0.0):
            scored.append((score, b))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None  # 동률이면 임의로 고르지 않는다
    return scored[0][1]


def _registry_browser_paths(exe_names) -> List[str]:
    """Windows App Paths 레지스트리에서 설치 경로를 찾는다 (없으면 빈 목록)."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    found: List[str] = []
    for exe in exe_names:
        if not exe.lower().endswith(".exe"):
            continue
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                        hive,
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
                        "\\" + exe) as key:
                    value, _kind = winreg.QueryValueEx(key, None)
            except OSError:
                continue
            if value:
                found.append(os.path.expandvars(str(value).strip().strip('"')))
    return found


def _browser_candidates(browsers) -> List[str]:
    candidates: List[str] = []
    for _label, rels, exes in browsers:
        candidates += _registry_browser_paths(exes)
        for env in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            base = os.environ.get(env, "")
            if base:
                candidates += [str(Path(base).joinpath(*rel.split("/")))
                               for rel in rels]
        for name in exes:
            found = shutil.which(name)
            if found:
                candidates.append(found)
    return candidates


def detected_browsers(cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """설치된 브라우저 전부 (개수 제한 없음, 경로 중복 제거).

    시스템 기본 브라우저를 맨 앞에 두고 ``default=True``로 표시한다.
    Chromium/Firefox 계열 몇 개가 깔려 있어도 모두 목록에 넣는다.
    설정에 지정된 경로는 목록에 없으면 '사용자 지정'으로 포함한다.
    """
    found: List[Dict[str, Any]] = []
    seen = set()
    default = default_browser_path()
    default_key = (os.path.normcase(os.path.abspath(default))
                   if default else "")

    def _add(name: str, family: str, path: str) -> None:
        if not path or not Path(path).is_file():
            return
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            return
        seen.add(key)
        found.append({"name": name, "family": family, "path": path,
                      "default": key == default_key, "last_active": False})

    if default:
        label = Path(default).stem
        for _family, browsers in (("chromium", _CHROMIUM_BROWSERS),
                                  ("firefox", _FIREFOX_BROWSERS)):
            for name, _rels, exes in browsers:
                if Path(default).name.lower() in {e.lower() for e in exes}:
                    label = name
        _add(label, browser_family(default), default)

    for family, browsers in (("chromium", _CHROMIUM_BROWSERS),
                             ("firefox", _FIREFOX_BROWSERS)):
        for label, rels, exes in browsers:
            for cand in _browser_candidates(((label, rels, exes),)):
                _add(label, family, cand)
    configured = _configured_browser(cfg)
    if configured:
        _add("사용자 지정", browser_family(configured) or "chromium", configured)
    last = last_active_browser(found)
    if last is not None:
        last["last_active"] = True
    return found


def find_browser(cfg: Optional[Dict[str, Any]] = None) -> str:
    """CDP 자동화에 쓸 Chromium 계열 브라우저 실행 파일.

    우선순위: ① 설정 picker에서 고른 브라우저(override) ② 시스템
    기본 브라우저 ③ 기본 브라우저가 없으면 최근에 쓴 브라우저
    (실행 중이거나 프로필 폴더가 가장 최근에 바뀐 쪽, 방문 기록은
    읽지 않음) ④ 신호가 없고 Chromium이 정확히 1개일 때 그 브라우저.

    - picker에서 Firefox 계열을 골랐으면 다른 Chromium을 몰래 쓰지
      않고 ''를 돌려줘 수동 다운로드 안내로 간다.
    - 기본 브라우저가 Chromium이면 개수와 무관하게 그걸 쓴다
      (안 쓰는 Edge를 고정 순서로 먼저 여는 일 없음).
    - 기본 브라우저가 Firefox/Zen이면 ''를 돌려줘 수동 안내로 간다.
      다른 Chromium을 쓰려면 picker에서 직접 고르면 된다.
    - 기본 브라우저를 못 찾으면 최근에 쓴 브라우저를 자동 선택한다.
      그게 Firefox/Zen이면 기본 브라우저일 때와 같이 수동 안내로 간다.
    - 최근 사용 신호도 없고 Chromium이 2개 이상이면 임의로 고르지
      않고 ''를 돌려줘 설정에서 고르게 한다.
    """
    configured = _configured_browser(cfg)
    if configured and Path(configured).is_file():
        return "" if browser_family(configured) == "firefox" else configured
    default = default_browser_path()
    if default:
        return default if browser_family(default) == "chromium" else ""
    browsers = detected_browsers(cfg)
    last = next((b for b in browsers if b.get("last_active")), None)
    if last is not None:
        return last["path"] if last["family"] == "chromium" else ""
    chromium = [b for b in browsers if b["family"] == "chromium"]
    return chromium[0]["path"] if len(chromium) == 1 else ""


def find_unsupported_browser(cfg: Optional[Dict[str, Any]] = None) -> str:
    """설치돼 있지만 CDP 자동화에 못 쓰는 Firefox 계열 브라우저 이름."""
    configured = _configured_browser(cfg)
    if configured and browser_family(configured) == "firefox" \
            and Path(configured).is_file():
        return Path(configured).stem
    if not configured:
        default = default_browser_path()
        if default and browser_family(default) == "firefox":
            for b in detected_browsers(cfg):
                if b.get("default"):
                    return b["name"]
            return Path(default).stem
    browsers = detected_browsers(cfg)
    for b in browsers:
        if b.get("last_active") and b["family"] == "firefox":
            return b["name"]
    for b in browsers:
        if b["family"] == "firefox":
            return b["name"]
    return ""


def no_browser_message(cfg: Optional[Dict[str, Any]] = None) -> str:
    """자동 다운로드 브라우저를 못 정했을 때의 안내 (수동 가져오기 포함)."""
    manual = ("지금 쓰는 브라우저에서 Chess.com Game History를 직접 수동 "
              "다운로드한 뒤, 설정의 'PGN 파일 가져오기'로 그 PGN/ZIP 파일을 "
              "넣으세요. 봇/사람 분류는 PGN Link로 자동 판별됩니다.")
    configured = _configured_browser(cfg)
    if configured and browser_family(configured) == "firefox" \
            and Path(configured).is_file():
        return (f"선택한 {Path(configured).stem}은(는) Firefox 계열이라 "
                "자동 다운로드(CDP 조종)에 쓸 수 없습니다. 설정의 "
                "'공식 다운로드 브라우저'에서 Chromium 계열을 고르거나, "
                + manual)
    default = default_browser_path()
    if default and browser_family(default) == "firefox":
        name = find_unsupported_browser(cfg) or Path(default).stem
        return (f"기본 브라우저인 {name}은(는) Firefox 계열이라 "
                "자동 다운로드(CDP 조종)에 쓸 수 없습니다. 설정의 "
                "'공식 다운로드 브라우저'에서 Chromium 계열을 고르면 "
                "그 선택이 기본 브라우저보다 우선합니다. 아니면 "
                + manual)
    browsers = detected_browsers(cfg)
    last = next((b for b in browsers if b.get("last_active")), None)
    if last is not None and last["family"] == "firefox":
        return (f"최근에 쓴 {last['name']}은(는) Firefox 계열이라 "
                "자동 다운로드(CDP 조종)에 쓸 수 없습니다. 설정의 "
                "'공식 다운로드 브라우저'에서 Chromium 계열을 고르면 "
                "그 선택이 우선합니다. 아니면 " + manual)
    chromium = [b for b in browsers if b["family"] == "chromium"]
    if len(chromium) > 1:
        names = ", ".join(b["name"] for b in chromium)
        return (f"Chromium 계열 브라우저가 {len(chromium)}개 설치돼 있어요"
                f"({names}). 안 쓰는 브라우저를 임의로 열지 않도록, 설정의 "
                "'공식 다운로드 브라우저' 목록에서 쓸 브라우저를 골라주세요. "
                "고른 선택은 저장됩니다.")
    unsupported = find_unsupported_browser(cfg)
    head = ""
    if unsupported:
        head = (f"{unsupported}은(는) Firefox 계열이라 이 자동 다운로드"
                "(CDP 조종)에 쓸 수 없습니다. ")
    return (
        head
        + "자동 다운로드에는 Chrome·Brave·Vivaldi·Opera·Arc·Whale·Edge 같은 "
        "Chromium 계열 브라우저가 필요합니다. 설치돼 있으면 설정의 "
        "'공식 다운로드 브라우저' 목록에서 고르거나 실행 파일(.exe)을 "
        "직접 지정하세요. 설치하기 싫으면 " + manual)


def _record_header_sample(text: str) -> None:
    """분류 근거 확인용 헤더 샘플(개인정보 제외: 키와 Event/Site만)."""
    try:
        import io as _io
        import chess.pgn as _pgn
        game = _pgn.read_game(_io.StringIO(text),
                              Visitor=_pgn.HeadersBuilder)
        if game is None:
            return
        headers = dict(game.headers)
        link = str(headers.get("Link") or "")
        sample = {"keys": sorted(headers.keys()),
                  "Event": headers.get("Event", ""),
                  "Site": headers.get("Site", ""),
                  "Link_kind": ("computer" if "/game/computer/" in link else
                                "live" if "/game/live/" in link else
                                "daily" if "/game/daily/" in link else
                                "other" if link else "none")}
        (utils.data_dir() / "history-download-header-sample.json").write_text(
            json.dumps(sample, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except Exception:
        pass


def import_download_file(path: Path, cfg: Dict[str, Any], on_progress=None,
                         is_cancelled=None,
                         opponent_type: str = "auto_link",
                         trusted_official: bool = False) -> Dict[str, int]:
    """다운로드 파일(.pgn/.zip) 하나를 가져온다.

    opponent_type이 탭 이름(live/daily/bot/coach)이면 탭 출처 자체가
    분류 근거다: 실시간·일일=사람, 봇=봇, 코치=코치. 코치 대국은 봇과 별도
    분류로 저장한다 (2026-12-21 사용자 결정). 분석 버킷은 기존처럼
    bot이라 분석 대상은 바뀌지 않는다.

    ``trusted_official``은 앱이 CDP로 직접 받은 파일일 때만 True다.
    수동 가져오기/다운로드 폴더 감시 파일은 위조 Link로 기존 대국을
    지울 수 없게 False로 둔다.
    """
    from core import pipeline

    totals = {"games": 0, "new_games": 0, "problems": 0, "errors": 0,
              "skipped_variant": 0, "bot_games": 0, "human_games": 0, "coach_games": 0,
              "unknown_games": 0, "files": 0}

    def _ingest(text: str, label: str) -> None:
        _record_header_sample(text)
        tab_kind = {"live": "human", "daily": "human", "bot": "bot",
                    "coach": "coach", "human": "human"}.get(opponent_type)
        tab = tab_kind is not None
        stats = pipeline.ingest_pgn_text(
            text, "bot" if tab_kind in ("bot", "coach") else tab_kind if tab_kind == "human" else "human", cfg,
            file_id="chesscom-history-download:" + label,
            on_progress=on_progress, is_cancelled=is_cancelled,
            purge_variants=False,
            opponent_type=tab_kind if tab else opponent_type,
            classification_source=(
                f"chesscom-official-history-download:{opponent_type}-tab"
                if tab else
                "chesscom-official-history-download:link"),
            classification_confidence=0.99,
            trusted_official=trusted_official)
        for key in totals:
            if key != "files":
                totals[key] += int(stats.get(key) or 0)

    suffix = path.suffix.lower()
    try:
        if suffix == ".zip":
            with zipfile.ZipFile(path) as zf:
                for info in limits.pgn_zip_entries(zf):
                    _ingest(limits.read_zip_entry_text(zf, info),
                            f"{path.name}!{info.filename}")
                    totals["files"] += 1
        elif suffix == ".pgn":
            _ingest(limits.read_file_text_capped(path, label="PGN 파일"),
                    path.name)
            totals["files"] = 1
        else:
            raise HistoryDownloadError(f"지원하지 않는 다운로드 파일: {path.name}")
    except limits.InputTooLargeError as exc:
        raise HistoryDownloadError(str(exc)) from exc
    return totals


# ---------------------------------------------------------------------------
# 페이지 자동화 루프 (드라이버 추상화 — 테스트에서 가짜 드라이버 사용)
# ---------------------------------------------------------------------------

def run_download_loop(driver, cfg: Dict[str, Any], *, ingest_file=None,
                      on_progress=None, is_cancelled=None,
                      max_pages: int = MAX_PAGES,
                      force_bot_tab: bool = True,
                      count_first: bool = False,
                      db_counts=None,
                      preimported_new_games: int = 0) -> Dict[str, Any]:
    """페이지 단위 전체 선택+다운로드를 끝까지 반복한다. 체크포인트 재개.

    완료 기록이 있어도 이 함수를 직접 실행하면 처음부터 다시 받는다.
    모두 탭 뒤 봇 탭 확인(force_bot_tab)까지 끝나야 complete다.

    ``count_first``는 자동 동기화 전용이다. 이전 완료 기록·DB 확보/
    분류 수·지금 읽은 전체 총판수가 모두 일치하면 탭 패스를 생략하고,
    총판수만 늘었으면 각 탭에서 이미 아는 대국이 섞인 페이지까지만
    받아 새 대국만 확인한다(최신순 목록 전제, 최종 개수가 늘어난
    만큼과 맞지 않으면 완료로 만들지 않는다). 수동 실행은 기본값
    False라 언제나 강제 재실행이다.
    """
    username = (cfg_mod.get(cfg, "chesscom.username", "") or "").strip()
    result: Dict[str, Any] = {
        "ok": False, "complete": False, "needs_login": False, "error": "",
        "pages_done": 0, "games": 0, "new_games": 0, "problems": 0,
        "bot_games": 0, "human_games": 0, "coach_games": 0, "unknown_games": 0,
        "skipped_variant": 0, "errors": 0, "downloaded_files": 0,
        "expected_total": None, "downloaded_games": 0,
        "cumulative_downloaded_games": 0, "total_pages": None,
        "page_cap_reached": False, "all_tab_verified": False,
        "filter_verified": False, "reconciled": False,
        "bot_tab_status": "not_run", "bot_tab_games": 0,
        "bot_tab_pages": 0, "bot_tab_error": "",
        "bot_tab_new_games": 0,
        "tab_counts": {}, "tab_statuses": {},
        "live_tab_games": 0, "daily_tab_games": 0,
        "coach_tab_games": 0, "tabbed_download": False,
        "count_first_skipped": False, "incremental": False,
    }
    if not username:
        result["error"] = "설정에서 chess.com 아이디를 먼저 입력하세요."
        return result
    if ingest_file is None:
        def ingest_file(path):  # noqa: ANN001
            return import_download_file(
                Path(path), cfg, on_progress=on_progress,
                is_cancelled=is_cancelled, trusted_official=True)

    state = load_state()
    prev_state = state if isinstance(state, dict) else {}
    incremental_delta = None
    if state.get("username") != username or state.get("status") == "complete":
        state = {"username": username, "status": "running", "next_page": 1,
                 "pages_done": 0, "file_hashes": [],
                 "cumulative_downloaded_games": 0, "expected_total": None,
                 "bot_tab_status": "not_run", "bot_tab_games": 0,
                 "bot_tab_pages": 0, "bot_tab_error": "",
                 "bot_tab_new_games": 0,
                 "tab_statuses": {}}
    start_page = max(1, int(state.get("next_page") or 1))
    result["pages_done"] = int(state.get("pages_done") or 0)
    result["cumulative_downloaded_games"] = int(
        state.get("cumulative_downloaded_games") or 0)
    if state.get("expected_total") is not None:
        result["expected_total"] = int(state["expected_total"])
    if result["pages_done"] == 0 and result["cumulative_downloaded_games"] == 0:
        # 진행이 없으면 저장된 총판수를 믿지 않는다. 빈/엉뚱한
        # 페이지에서 잡은 숫자(실기기에서 22)가 상태에 남았던 적이
        # 있어, 이번 실행에서 제대로 된 화면으로 다시 읽는다.
        result["expected_total"] = None
    hashes = set(state.get("file_hashes") or [])
    tab_statuses = state.get("tab_statuses")
    if not isinstance(tab_statuses, dict):
        tab_statuses = {}
    result["tab_statuses"] = tab_statuses

    def _note(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    def _checkpoint(status: str, next_page: int, error: str = "") -> None:
        state.update(status=status, next_page=next_page,
                     pages_done=result["pages_done"],
                     cumulative_downloaded_games=(
                         result["cumulative_downloaded_games"]),
                     expected_total=result.get("expected_total"),
                     file_hashes=sorted(hashes), error=error,
                     bot_tab_status=result.get("bot_tab_status", "not_run"),
                     bot_tab_games=int(result.get("bot_tab_games") or 0),
                     bot_tab_pages=int(result.get("bot_tab_pages") or 0),
                     bot_tab_error=result.get("bot_tab_error", ""),
                     bot_tab_new_games=int(
                         result.get("bot_tab_new_games") or 0),
                     tab_statuses=result.get("tab_statuses") or {},
                     tab_counts=result.get("tab_counts") or {},
                     updated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        save_state(state)

    def _diagnose(reason: str) -> str:
        paths = diagnostic_paths()
        try:
            driver.screenshot(paths["screenshot"])
        except Exception:
            pass
        try:
            snap = driver.snapshot()
            paths["log"].write_text(json.dumps(
                {"reason": reason, "url": snap.get("url", ""),
                 "checkbox_count": snap.get("checkbox_count"),
                 "checked_count": snap.get("checked_count"),
                 "download_available": snap.get("download_available"),
                 "next_available": snap.get("next_available"),
                 "login_required": snap.get("login_required"),
                 "all_tab_selected": snap.get("all_tab_selected"),
                 "filter_active": snap.get("filter_active"),
                 "total_count": snap.get("total_count"),
                 "total_pages": snap.get("total_pages"),
                 "row_checkbox_count": snap.get("row_checkbox_count"),
                 "row_checked_count": snap.get("row_checked_count"),
                 "bot_tab_selected": snap.get("bot_tab_selected"),
                 "bot_tab_status": result.get("bot_tab_status"),
                 "bot_tab_games": result.get("bot_tab_games"),
                 "bot_tab_error": result.get("bot_tab_error"),
                 "live_tab_selected": snap.get("live_tab_selected"),
                 "daily_tab_selected": snap.get("daily_tab_selected"),
                 "coach_tab_selected": snap.get("coach_tab_selected"),
                 "tab_counts": result.get("tab_counts"),
                 "tab_statuses": result.get("tab_statuses")},
                ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        # 전체 경로를 헤더에 노출하면 길어 겹치고 개인 경로도 드러난다.
        return (f"{reason} 진단 파일이 data 폴더에 저장됐습니다 "
                f"({paths['screenshot'].name}, {paths['log'].name}).")

    def _on_games_page(snap: Dict[str, Any]) -> bool:
        url = str(snap.get("url") or "")
        if not url:
            return True  # url 없는 가짜/구 드라이버는 기존 동작 유지
        return "chess.com/member/" in url and "/games" in url

    def _record_snapshot(snap: Dict[str, Any]) -> None:
        # 총판수는 All 탭·필터 없음이 확인된 Game History 화면에서만
        # 기록한다. 빈 페이지나 다른 탭에서 잡은 숫자로 상태를
        # 오염시키지 않는다.
        trusted = (_on_games_page(snap)
                   and snap.get("all_tab_selected") is not False
                   and snap.get("filter_active") is not True)
        if trusted and snap.get("total_count") is not None:
            try:
                result["expected_total"] = max(0, int(snap["total_count"]))
            except (TypeError, ValueError):
                pass
        if trusted and snap.get("total_pages") is not None:
            try:
                result["total_pages"] = max(0, int(snap["total_pages"]))
            except (TypeError, ValueError):
                pass
        # 필드가 아예 없는 가짜/구 드라이버는 미확인으로 남긴다.
        # 실제 CDP 드라이버는 항상 bool을 돌려준다.
        result["all_tab_verified"] = snap.get("all_tab_selected") is True
        result["filter_verified"] = snap.get("filter_active") is False

    def _view_error(snap: Dict[str, Any]) -> str:
        if not _on_games_page(snap):
            return ("Game History 페이지가 아니라 빈 페이지"
                    f"({snap.get('url') or 'about:blank'})에 있습니다. "
                    "브라우저를 닫고 버튼을 다시 눌러주세요.")
        if snap.get("all_tab_selected") is False:
            return ("Game History의 All 탭이 선택됐는지 확인하지 못했습니다. "
                    "일부 대국만 받을 수 있어 완료로 처리하지 않습니다.")
        if snap.get("filter_active") is True:
            return ("Game History 필터가 적용된 상태입니다. "
                    "일부 대국만 받을 수 있어 완료로 처리하지 않습니다.")
        return ""

    def _ensure_view(snap: Dict[str, Any]) -> Dict[str, Any]:
        _record_snapshot(snap)
        ensure = getattr(driver, "ensure_all_games_view", None)
        if callable(ensure) and _view_error(snap):
            try:
                ensured = ensure()
            except Exception:
                ensured = None
            if isinstance(ensured, dict) and ensured:
                snap = ensured
            else:
                snap = driver.wait_ready()
            _record_snapshot(snap)
        return snap

    def _bot_tab_pass(ensure_bot) -> str:
        """봇 탭을 페이지 단위로 받아 봇으로 확정한다. 오류 문자열 반환."""
        result["bot_tab_status"] = "running"
        result["bot_tab_error"] = ""
        result["bot_tab_games"] = 0
        result["bot_tab_pages"] = 0
        result["bot_tab_new_games"] = 0
        _checkpoint("running", 1)
        try:
            snap = ensure_bot()
        except Exception as exc:
            return f"봇 탭으로 이동하지 못했습니다: {exc}"
        if not isinstance(snap, dict) or snap.get("bot_tab_selected") is not True:
            return "봇 탭이 선택됐는지 확인하지 못했습니다."
        bot_hashes = set()

        def _download_bot_page(page: int):
            """(path, digest, error) — 선택부터 다운로드 파일까지."""
            snap = driver.snapshot()
            if snap.get("bot_tab_selected") is False:
                return None, "", f"봇 탭 {page}페이지에서 봇 탭 선택이 풀렸습니다."
            if not (snap.get("checkbox_count")
                    or snap.get("select_all_available")):
                return None, "", ""
            _note(f"봇 탭 {page}페이지 전체 선택 중…")
            if not driver.select_all():
                return None, "", f"봇 탭 {page}페이지 전체 선택에 실패했습니다."
            before = driver.download_snapshot()
            if not driver.click_download():
                return None, "", f"봇 탭 {page}페이지 Download 버튼을 찾지 못했습니다."
            downloaded = driver.wait_download(before)
            if not downloaded:
                return None, "", f"봇 탭 {page}페이지 다운로드 파일이 도착하지 않았습니다."
            path = Path(downloaded)
            return path, _file_sha256_capped(path), ""

        for page in range(1, max_pages + 1):
            if is_cancelled and is_cancelled():
                return "취소됨 — 봇 탭 확인이 끝나지 않았습니다."
            snap = driver.snapshot()
            if not (snap.get("checkbox_count")
                    or snap.get("select_all_available")):
                if page == 1 and not snap.get("next_available"):
                    result["bot_tab_status"] = "complete"
                    return ""  # 봇 대국 없음도 확인 완료다.
                return f"봇 탭 {page}페이지에서 대국 목록을 찾지 못했습니다."
            path, digest, error = _download_bot_page(page)
            if error:
                return error
            if path is None:
                return f"봇 탭 {page}페이지에서 대국 목록을 찾지 못했습니다."
            if digest in bot_hashes:
                # SPA 다음 버튼 이동은 이전 페이지 선택이 남을 수 있다
                # (모두 탭 2페이지 실기기 문제와 같은 구조). 페이지 URL로
                # 새로 로드한 뒤 봇 탭을 다시 선택해 한 번만 재시도한다.
                goto = getattr(driver, "goto_page", None)
                if callable(goto) and goto(page):
                    _note(f"봇 탭 {page}페이지 파일이 이전과 같아 "
                          "새로고침 후 다시 받습니다.")
                    driver.wait_ready()
                    try:
                        snap = ensure_bot()
                    except Exception as exc:
                        return f"봇 탭으로 다시 이동하지 못했습니다: {exc}"
                    if (not isinstance(snap, dict)
                            or snap.get("bot_tab_selected") is not True):
                        return "봇 탭이 선택됐는지 확인하지 못했습니다."
                    path, digest, error = _download_bot_page(page)
                    if error:
                        return error
            if path is None or digest in bot_hashes:
                return f"봇 탭 {page}페이지 파일이 이전 페이지와 같습니다."
            bot_hashes.add(digest)
            stats = import_download_file(
                path, cfg, on_progress=on_progress,
                is_cancelled=is_cancelled, opponent_type="bot",
                trusted_official=True)
            if int(stats.get("errors") or 0):
                return (f"봇 탭 {page}페이지 PGN "
                        f"{int(stats.get('errors') or 0)}개를 읽지 못했습니다.")
            # bot_games는 모두 탭에서 분류된 수다. 봇 탭에서 같은
            # 대국을 다시 세면 이중 계산이라 bot_tab_*로 따로 센다.
            result["bot_tab_new_games"] += int(stats.get("new_games") or 0)
            result["new_games"] += int(stats.get("new_games") or 0)
            result["problems"] += int(stats.get("problems") or 0)
            result["bot_tab_games"] += int(stats.get("games") or 0)
            result["bot_tab_pages"] += 1
            _archive_download(path)
            _checkpoint("running", 1)
            snap = driver.snapshot()
            if not snap.get("next_available"):
                result["bot_tab_status"] = "complete"
                _note(f"봇 탭 확인 완료 · {result['bot_tab_pages']}페이지 · "
                      f"봇 대국 {result['bot_tab_games']}판")
                return ""
            if not driver.click_next():
                return f"봇 탭 {page}페이지에서 다음으로 이동하지 못했습니다."
            driver.wait_ready(previous_signature=snap.get("signature"))
        return "봇 탭 페이지 상한에 닿았습니다."

    # 탭별 다운로드: 실시간=사람, 일일=사람, 봇=봇, 코치=코치.
    # 모두 탭 파일은 헤더만으로 분류가 안 돼(봇 0 실기기) 탭 출처로
    # 확정한다. 실기기 확인: 실시간+봇=449, 전체 450, 차이 1=일일.
    _TAB_SPECS = (("live", "실시간"), ("daily", "일일"),
                  ("bot", "봇"), ("coach", "코치"))

    def _sync_tab_result() -> None:
        counts = {}
        for key, _label in _TAB_SPECS:
            entry = tab_statuses.get(key) or {}
            counts[key] = int(entry.get("games") or 0)
        result["tab_counts"] = counts
        result["live_tab_games"] = counts["live"]
        result["daily_tab_games"] = counts["daily"]
        result["coach_tab_games"] = counts["coach"]
        bot_entry = tab_statuses.get("bot") or {}
        result["bot_tab_games"] = counts["bot"]
        result["bot_tab_pages"] = int(bot_entry.get("pages") or 0)
        if bot_entry.get("status"):
            result["bot_tab_status"] = str(bot_entry["status"])
        if bot_entry.get("error"):
            result["bot_tab_error"] = str(bot_entry["error"])

    def _tab_pass(key: str, label: str) -> str:
        """탭 하나를 페이지 단위로 받는다. 오류 문자열 반환."""
        entry = tab_statuses.setdefault(key, {})
        if entry.get("status") == "complete":
            _sync_tab_result()
            return ""
        entry.setdefault("status", "pending")
        entry.setdefault("next_page", 1)
        entry.setdefault("games", 0)
        entry.setdefault("pages", 0)
        entry.setdefault("hashes", [])
        entry.setdefault("new_games", 0)
        entry["error"] = ""
        tab_hashes = set(entry.get("hashes") or [])
        start = max(1, int(entry.get("next_page") or 1))
        ensure_tab = driver.ensure_tab_view

        def _ensure(page: int):
            try:
                return ensure_tab(key, page)
            except TypeError:
                return ensure_tab(key)

        def _download_page(page: int):
            snap = driver.snapshot()
            if snap.get("login_required"):
                return None, "", "login"
            if snap.get(f"{key}_tab_selected") is False:
                return None, "", f"{label} 탭 {page}페이지에서 탭 선택이 풀렸습니다."
            if snap.get("filter_active") is True:
                return None, "", f"{label} 탭에 필터가 적용돼 일부만 받을 수 있습니다."
            if not (snap.get("checkbox_count")
                    or snap.get("select_all_available")):
                return None, "", ""
            _note(f"{label} 탭 {page}페이지 전체 선택 중…")
            if not driver.select_all():
                return None, "", f"{label} 탭 {page}페이지 전체 선택에 실패했습니다."
            selected = driver.snapshot()
            row_count = int(selected.get("row_checkbox_count") or 0)
            row_checked = int(selected.get("row_checked_count") or 0)
            if row_count > 0 and row_checked < row_count:
                return None, "", (
                    f"{label} 탭 {page}페이지 전체 선택이 완전하지 "
                    f"않습니다 ({row_checked}/{row_count}행 선택).")
            if row_count <= 0 and not selected.get("download_available"):
                return None, "", (
                    f"{label} 탭 {page}페이지 전체 선택 후에도 다운로드 "
                    "버튼이 활성화되지 않았습니다.")
            before = driver.download_snapshot()
            if not driver.click_download():
                return None, "", f"{label} 탭 {page}페이지 Download 버튼을 찾지 못했습니다."
            downloaded = driver.wait_download(before)
            if not downloaded:
                return None, "", f"{label} 탭 {page}페이지 다운로드 파일이 도착하지 않았습니다."
            path = Path(downloaded)
            return path, _file_sha256_capped(path), ""

        try:
            snap = _ensure(start)
        except Exception as exc:
            entry["status"] = "failed"
            entry["error"] = f"{label} 탭으로 이동하지 못했습니다: {exc}"
            _sync_tab_result()
            return entry["error"]
        if isinstance(snap, dict) and snap.get("login_required"):
            return "login"
        if (not isinstance(snap, dict)
                or snap.get(f"{key}_tab_selected") is not True):
            entry["status"] = "failed"
            entry["error"] = f"{label} 탭이 선택됐는지 확인하지 못했습니다."
            _sync_tab_result()
            return entry["error"]
        entry["status"] = "running"
        _sync_tab_result()
        _checkpoint("running", 1)

        for page in range(start, max_pages + 1):
            if is_cancelled and is_cancelled():
                entry["status"] = "pending"
                entry["next_page"] = page
                _sync_tab_result()
                return "cancelled"
            snap = driver.snapshot()
            if snap.get("login_required"):
                entry["next_page"] = page
                _sync_tab_result()
                return "login"
            if snap.get("empty_state") and page == start \
                    and int(entry.get("games") or 0) == 0 \
                    and not snap.get("next_available"):
                entry["status"] = "complete"
                entry["next_page"] = page
                _sync_tab_result()
                _checkpoint("running", 1)
                _note(f"{label} 탭 확인 완료 · 0판")
                return ""
            if not (snap.get("checkbox_count")
                    or snap.get("select_all_available")):
                if page == start and int(entry.get("games") or 0) == 0 \
                        and not snap.get("next_available"):
                    entry["status"] = "complete"
                    entry["next_page"] = page
                    _sync_tab_result()
                    _checkpoint("running", 1)
                    _note(f"{label} 탭 확인 완료 · 0판")
                    return ""
                entry["status"] = "failed"
                entry["error"] = (
                    f"{label} 탭 {page}페이지에서 대국 목록을 찾지 못했습니다.")
                _sync_tab_result()
                return entry["error"]
            path, digest, error = _download_page(page)
            if error == "login":
                entry["next_page"] = page
                _sync_tab_result()
                return "login"
            if error:
                snap = driver.snapshot()
                if page == start and int(entry.get("games") or 0) == 0 \
                        and not snap.get("next_available") \
                        and not int(snap.get("row_checkbox_count") or 0) \
                        and (snap.get("empty_state")
                             or "전체 선택" in error):
                    # 대국이 없는 빈 탭(예: 코치 0판)은 선택할 행이
                    # 없어 전체 선택이 실패한다. 실패가 아니라 0판 완료다.
                    entry["status"] = "complete"
                    entry["next_page"] = page
                    _sync_tab_result()
                    _checkpoint("running", 1)
                    _note(f"{label} 탭 확인 완료 · 0판")
                    return ""
                entry["status"] = "failed"
                entry["error"] = error
                _sync_tab_result()
                return error
            if path is None:
                entry["status"] = "failed"
                entry["error"] = (
                    f"{label} 탭 {page}페이지에서 대국 목록을 찾지 못했습니다.")
                _sync_tab_result()
                return entry["error"]
            if digest in tab_hashes:
                # 선택 상태가 남아 같은 파일이 왔을 수 있다.
                # activeTab+page URL로 새로 로드해 한 번만 재시도한다.
                goto_tab = getattr(driver, "goto_tab", None)
                retried = False
                if callable(goto_tab) and goto_tab(key, page):
                    retried = True
                elif callable(getattr(driver, "goto_page", None)) \
                        and driver.goto_page(page):
                    retried = True
                    try:
                        _ensure(page)
                    except Exception:
                        retried = False
                if retried:
                    _note(f"{label} 탭 {page}페이지 파일이 이전과 같아 "
                          "새로고침 후 다시 받습니다.")
                    driver.wait_ready()
                    path, digest, error = _download_page(page)
                    if error == "login":
                        entry["next_page"] = page
                        _sync_tab_result()
                        return "login"
                    if error:
                        entry["status"] = "failed"
                        entry["error"] = error
                        _sync_tab_result()
                        return error
            if path is None or digest in tab_hashes:
                entry["status"] = "failed"
                entry["error"] = (
                    f"{label} 탭 {page}페이지 파일이 이전 페이지와 같습니다.")
                _sync_tab_result()
                return entry["error"]
            tab_hashes.add(digest)
            stats = import_download_file(
                path, cfg, on_progress=on_progress,
                is_cancelled=is_cancelled, opponent_type=key,
                trusted_official=True)
            page_games = int(stats.get("games") or 0)
            if int(stats.get("errors") or 0):
                entry["status"] = "failed"
                entry["error"] = (
                    f"{label} 탭 {page}페이지 PGN "
                    f"{int(stats.get('errors') or 0)}개를 읽지 못했습니다.")
                _sync_tab_result()
                return entry["error"]
            for field in ("games", "new_games", "problems", "bot_games",
                          "human_games", "coach_games", "unknown_games",
                          "skipped_variant", "errors"):
                result[field] += int(stats.get(field) or 0)
            if key == "bot":
                result["bot_tab_new_games"] += int(
                    stats.get("new_games") or 0)
            page_new = int(stats.get("new_games") or 0)
            entry["new_games"] = int(entry.get("new_games") or 0) + page_new
            result["downloaded_games"] += page_games
            # 증분 확인에서는 entry["games"]가 이전 탭 총수에서 시작하므로
            # 누적도 새로 들어온 만큼만 늘린다. 실제 받은 파일 판수는
            # downloaded_games에 그대로 남는다.
            if "incremental_base" in entry:
                result["cumulative_downloaded_games"] += page_new
            else:
                result["cumulative_downloaded_games"] += page_games
            result["downloaded_files"] += 1
            result["pages_done"] += 1
            if "incremental_base" in entry:
                entry["games"] = int(entry.get("games") or 0) + page_new
            else:
                entry["games"] = int(entry.get("games") or 0) + page_games
            entry["pages"] = int(entry.get("pages") or 0) + 1
            entry["next_page"] = page + 1
            entry["hashes"] = sorted(tab_hashes)
            _archive_download(path)
            _sync_tab_result()
            _checkpoint("running", 1)
            _note(f"{label} 탭 {page}페이지 완료 · 누적 "
                  f"{result['cumulative_downloaded_games']}판 "
                  f"(실시간 {result['tab_counts'].get('live', 0)} · "
                  f"일일 {result['tab_counts'].get('daily', 0)} · "
                  f"봇 {result['tab_counts'].get('bot', 0)} · "
                  f"코치 {result['tab_counts'].get('coach', 0)})")
            if (incremental_delta is not None and page_games > 0
                    and page_new < page_games):
                # 최신순 목록에서 이미 아는 대국이 섞인 페이지를 만났다.
                # 그보다 오래된 페이지는 이전 완료 기록으로 이미 확보·
                # 분류가 끝난 구간이라 더 받지 않는다. 새 대국 총합이
                # 늘어난 총판수와 맞는지는 _run_tabbed_download가
                # 마지막에 대조하므로, 삭제+추가 같은 어긋남은 여기서
                # 완료로 굳지 않는다.
                entry["status"] = "complete"
                _sync_tab_result()
                _checkpoint("running", 1)
                _note(f"{label} 탭 증분 확인 완료 · 새 대국 "
                      f"{entry['new_games']}판 · 탭 총 {entry['games']}판")
                return ""
            snap = driver.snapshot()
            if not snap.get("next_available"):
                entry["status"] = "complete"
                _sync_tab_result()
                _checkpoint("running", 1)
                _note(f"{label} 탭 확인 완료 · {entry['pages']}페이지 · "
                      f"{entry['games']}판")
                return ""
            goto_tab = getattr(driver, "goto_tab", None)
            if callable(goto_tab):
                if not goto_tab(key, page + 1):
                    entry["status"] = "failed"
                    entry["error"] = (
                        f"{label} 탭 {page}페이지에서 다음 페이지로 "
                        "이동하지 못했습니다.")
                    _sync_tab_result()
                    return entry["error"]
            elif not driver.click_next():
                entry["status"] = "failed"
                entry["error"] = (
                    f"{label} 탭 {page}페이지에서 다음으로 이동하지 못했습니다.")
                _sync_tab_result()
                return entry["error"]
            driver.wait_ready(previous_signature=snap.get("signature"))
            # URL 이동 뒤에도 탭 선택이 유지됐는지 다음 페이지
            # 다운로드 전에 _download_page가 다시 확인한다.
        entry["status"] = "failed"
        entry["error"] = f"{label} 탭 페이지 상한에 닿았습니다."
        _sync_tab_result()
        return entry["error"]

    def _run_tabbed_download(saved_expected):
        """탭별 다운로드 전체. (완료 여부, 오류) 반환."""
        result["tabbed_download"] = True
        # 옛 모두-탭 체크포인트와 섞이면 누적이 이중 계산된다.
        if not tab_statuses and result["cumulative_downloaded_games"]:
            _note("탭별 다운로드로 바꿔 처음부터 다시 확인합니다. "
                  "이미 받은 대국은 중복으로 늘지 않습니다.")
            result["cumulative_downloaded_games"] = 0
            result["pages_done"] = 0
            hashes.clear()
        if tab_statuses:
            # 누적은 탭 합계로 다시 맞춘다 (상태 파일 오염 방지).
            result["cumulative_downloaded_games"] = sum(
                int((tab_statuses.get(k) or {}).get("games") or 0)
                for k, _ in _TAB_SPECS)
            result["pages_done"] = sum(
                int((tab_statuses.get(k) or {}).get("pages") or 0)
                for k, _ in _TAB_SPECS)
        if (saved_expected is not None
                and result.get("expected_total") is not None
                and int(saved_expected) != int(result["expected_total"])
                and result["cumulative_downloaded_games"]):
            _note("총 대국 수가 바뀌어 탭별 다운로드를 처음부터 다시 확인합니다.")
            tab_statuses.clear()
            result["cumulative_downloaded_games"] = 0
            result["pages_done"] = 0
            result["bot_tab_new_games"] = 0
        _sync_tab_result()
        _checkpoint("running", 1)
        for key, label in _TAB_SPECS:
            error = _tab_pass(key, label)
            if error:
                return False, error
        _sync_tab_result()
        expected = result.get("expected_total")
        total = result["cumulative_downloaded_games"]
        counts = result["tab_counts"]
        breakdown = (f"실시간 {counts.get('live', 0)} + "
                     f"일일 {counts.get('daily', 0)} + "
                     f"봇 {counts.get('bot', 0)} + "
                     f"코치 {counts.get('coach', 0)} = {total}판")
        if expected is None:
            return False, (
                "모두 탭에서 전체 총판수를 읽지 못해 탭 합계와 "
                f"대조할 수 없습니다. 탭 합계: {breakdown}")
        result["reconciled"] = total == int(expected) and not result["errors"]
        if total == 0 and int(expected) > 0:
            # 전체가 있는데 모든 탭이 0이면 빈 탭으로 오인한 것이다.
            # 완료로 캐시된 0판 탭을 남기면 재실행해도 다시 읽지
            # 않으므로, 탭 상태를 비워 다음 실행에서 처음부터 확인한다.
            tab_statuses.clear()
            result["tab_statuses"] = tab_statuses
            _sync_tab_result()
            return False, (
                f"탭별 대국을 하나도 읽지 못했습니다. {breakdown}, "
                f"전체 {expected}판. 페이지가 비어 보였거나 목록을 "
                "읽지 못한 상태라 완료로 처리하지 않습니다. 공식 전체 "
                "다운로드를 다시 실행하세요.")
        if not result["reconciled"]:
            if incremental_delta is not None:
                # 증분 확인으로 설명되지 않는 변화(삭제+추가, 변종 등)다.
                # 증분 탭 상태를 남기면 다음 실행이 그 구간을 건너뛰므로
                # 비워서 다음에는 전체 탭 패스로 확인하게 한다.
                tab_statuses.clear()
                result["tab_statuses"] = tab_statuses
                _sync_tab_result()
            return False, (
                f"탭 합계가 전체 총판수와 맞지 않습니다. {breakdown}, "
                f"전체 {expected}판. 일부 탭이 겹치거나 빠졌을 수 있어 "
                "완료로 처리하지 않습니다.")
        _note(f"탭 합계 대조 완료 · {breakdown} · 전체 {expected}판")
        return True, ""


    def _count_first_skip():
        """개수 일치 시 완료 결과, 증분이면 None(탭 패스 준비), 아니면 None.

        이전 완료 기록·DB 확보/분류·지금 총판수가 모두 맞아야만
        생략/증분으로 간다. 하나라도 어긋나면 기존 전체 탭 패스다.
        """
        nonlocal incremental_delta
        prev = prev_state
        if prev.get("status") != "complete":
            return None
        if prev.get("username") != username:
            return None
        if prev.get("bot_tab_status") != "complete":
            return None
        prev_statuses = prev.get("tab_statuses")
        if not isinstance(prev_statuses, dict):
            return None
        for key, _label in _TAB_SPECS:
            if (prev_statuses.get(key) or {}).get("status") != "complete":
                return None
        prev_counts = prev.get("tab_counts")
        if not isinstance(prev_counts, dict):
            return None
        try:
            counts = {key: int(prev_counts[key]) for key, _ in _TAB_SPECS}
            prev_total = int(prev["expected_total"])
            current_total = int(result["expected_total"])
        except (KeyError, TypeError, ValueError):
            return None
        if sum(counts.values()) != prev_total:
            return None
        if not isinstance(db_counts, dict):
            return None
        try:
            db_total = int(db_counts["total"])
            db_human = int(db_counts["human"])
            db_bot = int(db_counts["bot"])
            db_coach = int(db_counts["coach"])
            db_unknown = int(db_counts["unknown"])
        except (KeyError, TypeError, ValueError):
            return None
        # 자동 동기화는 사람 아카이브 대조가 먼저 돌아 새 사람 대국이
        # 이미 DB에 들어와 있을 수 있다. 그만큼은 DB가 이전 완료
        # 기록보다 많은 게 정상이라 따로 셈에 넣는다.
        preimported = max(0, int(preimported_new_games or 0))
        if db_total != prev_total + preimported or db_unknown != 0:
            return None
        if db_human != counts["live"] + counts["daily"] + preimported:
            return None
        if db_bot != counts["bot"] or db_coach != counts["coach"]:
            return None
        delta = current_total - prev_total
        if delta < preimported:
            return None
        if delta > preimported:
            # 새 대국만 늘어난 경우: 탭 총수를 이전 값에서 시작해
            # 경계 페이지까지만 받는 증분 패스로 준비한다.
            incremental_delta = delta - preimported
            result["incremental"] = True
            tab_statuses.clear()
            for key, _label in _TAB_SPECS:
                tab_statuses[key] = {
                    "status": "pending", "next_page": 1,
                    "games": counts[key], "pages": 0, "hashes": [],
                    "new_games": 0, "incremental_base": counts[key],
                    "error": "",
                }
            if preimported:
                # 아카이브로 먼저 들어온 새 사람 대국은 실시간 탭 몫으로
                # 셈한다(일일이어도 사람 합계는 같다).
                tab_statuses["live"]["games"] += preimported
                tab_statuses["live"]["incremental_base"] += preimported
            result["tab_statuses"] = tab_statuses
            result["cumulative_downloaded_games"] = prev_total + preimported
            result["pages_done"] = 0
            _sync_tab_result()
            _note(f"새 대국 {delta}판 중 {incremental_delta}판만 "
                  f"탭별 첫 구간에서 확인합니다 "
                  f"(전체 {prev_total}→{current_total}판).")
            return None
        if preimported:
            counts = dict(counts)
            counts["live"] += preimported
        result["ok"] = True
        result["complete"] = True
        result["reconciled"] = True
        result["count_first_skipped"] = True
        result["tabbed_download"] = True
        result["tab_counts"] = counts
        result["tab_statuses"] = prev_statuses
        result["bot_tab_status"] = "complete"
        result["bot_tab_games"] = counts["bot"]
        result["bot_tab_pages"] = int(prev.get("bot_tab_pages") or 0)
        result["live_tab_games"] = counts["live"]
        result["daily_tab_games"] = counts["daily"]
        result["coach_tab_games"] = counts["coach"]
        result["cumulative_downloaded_games"] = current_total
        result["pages_done"] = int(prev.get("pages_done") or 0)
        # _checkpoint가 result의 탭 상태를 쓰므로 state 쪽 참조도 맞춘다.
        state["tab_statuses"] = prev_statuses
        _checkpoint("complete", 1)
        _note(f"대국 수가 그대로라 전체 다운로드를 생략합니다 · "
              f"전체 {current_total}판 · 실시간 {counts['live']} · "
              f"일일 {counts['daily']} · 봇 {counts['bot']} · "
              f"코치 {counts['coach']}")
        return result

    keep_open = False
    try:
        driver.open(HISTORY_URL.format(
            username=urllib.parse.quote(username)))
        snap = driver.wait_ready()
        if snap.get("login_required"):
            result["needs_login"] = True
            result["error"] = (
                "열린 브라우저에서 Chess.com에 직접 로그인한 뒤, "
                "이 버튼을 다시 눌러주세요. 비밀번호는 앱이 저장하지 않습니다. "
                "보안을 위해 이 브라우저는 15분 뒤 자동으로 닫히며, "
                "로그인 상태는 유지됩니다.")
            _checkpoint("needs_login", start_page, result["error"])
            keep_open = True
            return result

        snap = _ensure_view(snap)
        view_error = _view_error(snap)
        if view_error:
            result["error"] = _diagnose(view_error)
            _checkpoint("partial", start_page, result["error"])
            return result
        # 탭별 다운로드가 주 경로다. 모두 탭에서는 전체 총판수만
        # 읽고, 실시간/일일/봇/코치 탭을 각각 받아 탭 출처로
        # 분류를 확정한다. 탭 합계가 전체와 맞아야 완료다.
        if callable(getattr(driver, "ensure_tab_view", None)):
            if count_first:
                skipped = _count_first_skip()
                if skipped is not None:
                    return skipped
            done, error = _run_tabbed_download(state.get("expected_total"))
            if error == "login":
                result["needs_login"] = True
                result["error"] = (
                    "로그인이 풀렸습니다. 열린 브라우저에서 다시 로그인한 뒤 "
                    "버튼을 다시 눌러주세요. 보안을 위해 이 브라우저는 "
                    "15분 뒤 자동으로 닫히며, 로그인 상태는 유지됩니다.")
                _checkpoint("needs_login", 1, result["error"])
                keep_open = True
                return result
            if error == "cancelled":
                result["error"] = "취소됨 — 다음 실행에서 이어서 받습니다."
                _checkpoint("cancelled", 1, result["error"])
                return result
            if not done:
                if result.get("bot_tab_status") == "failed":
                    result["bot_tab_error"] = error
                result["error"] = _diagnose(error)
                _checkpoint("partial", 1, result["error"])
                return result
            result["ok"] = True
            result["complete"] = True
            _checkpoint("complete", 1)
            counts = result["tab_counts"]
            _note(f"공식 전체 다운로드 완료 · 실시간 {counts.get('live', 0)} · "
                  f"일일 {counts.get('daily', 0)} · 봇 {counts.get('bot', 0)} · "
                  f"코치 {counts.get('coach', 0)} · "
                  f"전체 {result.get('expected_total')}판 대조 완료")
            return result
        # 재개 사이에 새 대국이 생겨 총판수가 바뀌면 페이지 경계가
        # 밀려 일부를 건너뛸 수 있다. 중복은 가져오기에서 걸러지므로
        # 처음부터 다시 훑는 쪽이 안전하다 (#243).
        saved_expected = state.get("expected_total")
        if (start_page > 1 and result["pages_done"] > 0
                and result["cumulative_downloaded_games"] == 0):
            # 누적 다운로드 수를 기록하기 전 체크포인트는 총판수 대조를
            # 할 수 없다. 처음부터 다시 훑어 확정한다.
            _note("이전 체크포인트에 누적 건수가 없어 처음부터 다시 확인합니다.")
            start_page = 1
            result["pages_done"] = 0
            hashes.clear()
            state.update(next_page=1, pages_done=0, file_hashes=[])
            _checkpoint("running", 1)
        if (start_page > 1 and saved_expected is not None
                and result.get("expected_total") is not None
                and int(saved_expected) != int(result["expected_total"])):
            _note("총 대국 수가 바뀌어 공식 다운로드를 처음부터 다시 확인합니다.")
            start_page = 1
            result["pages_done"] = 0
            result["cumulative_downloaded_games"] = 0
            hashes.clear()
            state.update(next_page=1, pages_done=0,
                         cumulative_downloaded_games=0, file_hashes=[])
            _checkpoint("running", 1)

        def _goto_page(page: int, prev_snap, current_page: int = 1) -> bool:
            # SPA 다음 버튼 이동은 이전 페이지 선택 상태가 남아 있어
            # 같은 파일이 다시 다운로드됐다 (2026-12-21 실기기: 2페이지
            # 파일이 1페이지와 동일, 다운로드 버튼이 이미 활성화).
            # 페이지 URL로 직접 이동해 새로 로드하면 선택이 초기화된다.
            goto = getattr(driver, "goto_page", None)
            if callable(goto):
                if not goto(page):
                    return False
            elif page > 1:
                # goto가 없는 가짜/구 드라이버는 다음 버튼으로 이동한다.
                for _ in range(page - current_page):
                    if not driver.click_next():
                        return False
            return True

        # 체크포인트 재개: 이미 끝낸 페이지는 건너뛰고 바로 이동한다.
        if start_page > 1:
            if is_cancelled and is_cancelled():
                raise InterruptedError("취소됨")
            if not _goto_page(start_page, snap, current_page=1):
                result["error"] = _diagnose(
                    f"재개 지점({start_page}페이지)으로 이동하지 못했습니다.")
                _checkpoint("partial", start_page, result["error"])
                return result
            snap = driver.wait_ready(previous_signature=snap.get("signature"))

        for page in range(start_page, max_pages + 1):
            if is_cancelled and is_cancelled():
                _checkpoint("cancelled", page)
                result["error"] = "취소됨 — 다음 실행에서 이어서 받습니다."
                return result
            snap = driver.snapshot()
            if snap.get("login_required"):
                result["needs_login"] = True
                result["error"] = (
                    "로그인이 풀렸습니다. 열린 브라우저에서 다시 로그인한 뒤 "
                    "버튼을 다시 눌러주세요. 보안을 위해 이 브라우저는 "
                    "15분 뒤 자동으로 닫히며, 로그인 상태는 유지됩니다.")
                _checkpoint("needs_login", page, result["error"])
                keep_open = True
                return result
            snap = _ensure_view(snap)
            view_error = _view_error(snap)
            if view_error:
                result["error"] = _diagnose(view_error)
                _checkpoint("partial", page, result["error"])
                return result
            if not (snap.get("checkbox_count")
                    or snap.get("select_all_available")):
                # 빈 페이지는 끝이라는 증거가 아니다. 총판수 0이거나
                # 이미 총판수만큼 받았을 때만 끝으로 인정한다 (#243).
                expected = result.get("expected_total")
                if expected == 0 and result["pages_done"] == 0:
                    break
                if (expected is not None
                        and result["cumulative_downloaded_games"] >= expected
                        and not result["errors"]):
                    break
                result["error"] = _diagnose(
                    f"{page}페이지에서 대국 목록 체크박스를 찾지 못했습니다. "
                    "빈 페이지를 마지막 페이지로 단정하지 않습니다.")
                _checkpoint("partial", page, result["error"])
                return result
            _note(f"공식 다운로드 {page}페이지 전체 선택 중…")
            if not driver.select_all():
                result["error"] = _diagnose(
                    f"{page}페이지 전체 선택에 실패했습니다.")
                _checkpoint("partial", page, result["error"])
                return result
            selected_snap = driver.snapshot()
            _record_snapshot(selected_snap)
            row_count = selected_snap.get("row_checkbox_count")
            row_checked = selected_snap.get("row_checked_count")
            if row_count is None:
                row_count = selected_snap.get("checkbox_count")
                row_checked = selected_snap.get("checked_count")
            try:
                row_count = int(row_count or 0)
                row_checked = int(row_checked or 0)
            except (TypeError, ValueError):
                row_count, row_checked = 0, 0
            if row_count > 0 and row_checked < row_count:
                result["error"] = _diagnose(
                    f"{page}페이지 전체 선택이 완전하지 않습니다 "
                    f"({row_checked}/{row_count}행 선택).")
                _checkpoint("partial", page, result["error"])
                return result
            if row_count <= 0 and not selected_snap.get(
                    "download_available"):
                # 모두 선택 버튼 방식에서는 선택 후 다운로드 활성화가
                # 유일한 확인 신호다. 없으면 성공으로 처리하지 않는다.
                result["error"] = _diagnose(
                    f"{page}페이지 전체 선택 후에도 다운로드 버튼이 "
                    "활성화되지 않았습니다.")
                _checkpoint("partial", page, result["error"])
                return result
            before = driver.download_snapshot()
            if not driver.click_download():
                result["error"] = _diagnose(
                    f"{page}페이지 Download 버튼을 찾지 못했습니다.")
                _checkpoint("partial", page, result["error"])
                return result
            downloaded = driver.wait_download(before)
            if not downloaded:
                result["error"] = _diagnose(
                    f"{page}페이지 다운로드 파일이 도착하지 않았습니다.")
                _checkpoint("partial", page, result["error"])
                return result
            path = Path(downloaded)
            digest = _file_sha256_capped(path)
            if digest in hashes and callable(getattr(driver, "goto_page", None)):
                # 선택 상태가 남아 같은 파일이 왔을 수 있다. 페이지 URL로
                # 새로 로드해 선택을 초기화한 뒤 한 번만 다시 받는다.
                _note(f"{page}페이지 파일이 이전과 같아 새로고침 후 다시 받습니다.")
                if _goto_page(page, snap, current_page=page):
                    driver.wait_ready()
                    if driver.select_all():
                        before = driver.download_snapshot()
                        if driver.click_download():
                            retry = driver.wait_download(before)
                            if retry:
                                path = Path(retry)
                                digest = _file_sha256_capped(path)
            if digest in hashes:
                # 다른 페이지에서 같은 파일이 오면 페이지 이동 실패나
                # 경계 밀림일 수 있다. 건너뛰고 완료로 만들지 않는다.
                result["error"] = _diagnose(
                    f"{page}페이지 다운로드 파일이 이전 페이지와 같습니다. "
                    "페이지 이동이 실제로 됐는지 확인이 필요합니다.")
                _checkpoint("partial", page, result["error"])
                return result
            stats = ingest_file(path)
            page_games = int(stats.get("games") or 0)
            page_errors = int(stats.get("errors") or 0)
            for key in ("games", "new_games", "problems", "bot_games",
                        "human_games", "coach_games", "unknown_games", "skipped_variant",
                        "errors"):
                result[key] += int(stats.get(key) or 0)
            result["downloaded_games"] += page_games
            result["cumulative_downloaded_games"] += page_games
            result["downloaded_files"] += 1
            if page_errors:
                result["error"] = _diagnose(
                    f"{page}페이지 PGN {page_errors}개를 읽지 못했습니다. "
                    "같은 페이지를 다시 받아야 합니다.")
                _checkpoint("partial", page, result["error"])
                return result
            if row_count and page_games != row_count:
                result["error"] = _diagnose(
                    f"{page}페이지 선택 {row_count}행과 다운로드 PGN "
                    f"{page_games}판이 어긋납니다.")
                _checkpoint("partial", page, result["error"])
                return result
            hashes.add(digest)
            _archive_download(path)
            result["pages_done"] += 1
            _checkpoint("running", page + 1)
            _note(f"공식 다운로드 {page}페이지 완료 · 누적 새 대국 "
                  f"{result['new_games']}판 (봇 {result['bot_games']} · "
                  f"사람 {result['human_games']} · 모름 {result['unknown_games']})")
            snap = driver.snapshot()
            _record_snapshot(snap)
            if not snap.get("next_available"):
                expected = result.get("expected_total")
                total_pages = result.get("total_pages")
                reconciled = (
                    expected is not None
                    and result["cumulative_downloaded_games"] >= expected)
                result["reconciled"] = bool(reconciled)
                if total_pages is not None and page < total_pages:
                    result["error"] = _diagnose(
                        f"전체 {total_pages}페이지 중 {page}페이지에서 "
                        "다음 버튼이 사라졌습니다.")
                    _checkpoint("partial", page + 1, result["error"])
                    return result
                if page >= HISTORY_PAGE_CAP and not reconciled:
                    # 날짜 범위 분할은 실제 필터 UI 검증 전에는 흉내 내지
                    # 않는다. 대신 미완료로 명시해 거짓 완료를 막는다.
                    result["page_cap_reached"] = True
                    result["error"] = _diagnose(
                        "Game History 100페이지 표시 상한에 닿았을 수 있어 "
                        "전체 확보를 확정할 수 없습니다. 날짜 범위를 나눠 "
                        "받는 처리가 필요합니다.")
                    _checkpoint("partial", page + 1, result["error"])
                    return result
                if expected is not None and not reconciled:
                    result["error"] = _diagnose(
                        f"Chess.com 총 {expected}판 중 다운로드 PGN은 "
                        f"{result['cumulative_downloaded_games']}판이라 "
                        "전체 확보를 확정할 수 없습니다.")
                    _checkpoint("partial", page + 1, result["error"])
                    return result
                break
            if not _goto_page(page + 1, snap, current_page=page):
                result["error"] = _diagnose(
                    f"{page}페이지에서 다음 페이지로 이동하지 못했습니다.")
                _checkpoint("partial", page + 1, result["error"])
                return result
            snap = driver.wait_ready(previous_signature=snap.get("signature"))
        else:
            result["error"] = f"페이지 상한({max_pages})에 닿아 멈췄습니다."
            _checkpoint("partial", max_pages + 1, result["error"])
            return result

        if result.get("expected_total") is not None:
            result["reconciled"] = bool(
                result["cumulative_downloaded_games"]
                >= result["expected_total"] and not result["errors"])
            if not result["reconciled"]:
                result["error"] = _diagnose(
                    "총판수 대조가 맞지 않아 전체 확보를 확정할 수 없습니다.")
                _checkpoint("partial", start_page, result["error"])
                return result
        # 봇 탭 패스: 아카이브 PGN 헤더만으로는 봇/사람을 구분할 수
        # 없어(실기기 봇 0) 봇 탭에서 따로 받아 탭 출처로 확정한다.
        # 이 확인이 끝나지 않으면 완료로 만들지 않는다. 예전에는
        # ensure_bot_view가 없으면 조용히 건너뛰고 complete가 됐다.
        if force_bot_tab:
            ensure_bot = getattr(driver, "ensure_bot_view", None)
            if not callable(ensure_bot):
                result["bot_tab_status"] = "failed"
                result["bot_tab_error"] = (
                    "봇 탭 확인 기능을 사용할 수 없어 봇 분류를 "
                    "확정하지 못했습니다.")
                result["error"] = _diagnose(result["bot_tab_error"])
                _checkpoint("partial", 1, result["error"])
                return result
            bot_error = _bot_tab_pass(ensure_bot)
            if bot_error:
                result["bot_tab_status"] = "failed"
                result["bot_tab_error"] = bot_error
                result["error"] = _diagnose(bot_error)
                _checkpoint("partial", 1, result["error"])
                return result
        result["ok"] = True
        result["complete"] = True
        _checkpoint("complete", 1)
        _note(f"공식 전체 다운로드 완료 · {result['pages_done']}페이지 · "
              f"새 대국 {result['new_games']}판 · "
              f"봇 탭 {result['bot_tab_games']}판 확인")
        return result
    except InterruptedError:
        _checkpoint("cancelled", start_page)
        result["error"] = "취소됨 — 다음 실행에서 이어서 받습니다."
        return result
    except HistoryDownloadError as exc:
        result["error"] = _diagnose(str(exc))
        _checkpoint("failed", start_page, result["error"])
        return result
    finally:
        try:
            driver.close(keep_open=keep_open)
        except Exception:
            pass


def _archive_download(path: Path) -> None:
    """가져온 파일은 imported/로 옮겨 다운로드 폴더를 비운다(삭제 아님)."""
    try:
        dest_dir = downloads_dir() / "imported"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / path.name
        if dest.exists():
            dest = dest_dir / f"{path.stem}-{int(time.time())}{path.suffix}"
        shutil.move(str(path), str(dest))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# CDP 클라이언트 (표준 라이브러리만으로 WebSocket 구현)
# ---------------------------------------------------------------------------

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _validate_cdp_ws_url(url: str, expected_port: Optional[int] = None) -> str:
    """CDP 웹소켓 URL이 루프백의 우리 브라우저인지 검증한다.

    DevToolsActivePort/대상 목록은 로컬 파일·응답이라, 다른 프로세스가
    끼워 넣은 원격 URL로 앱이 접속해 조종당하는 일을 막는다.
    """
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme != "ws":
        raise HistoryDownloadError("브라우저 DevTools 주소가 올바르지 않습니다.")
    if (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
        raise HistoryDownloadError(
            "브라우저 DevTools 주소가 이 컴퓨터가 아닙니다.")
    if not parsed.port or not (0 < parsed.port < 65536):
        raise HistoryDownloadError("브라우저 DevTools 포트가 올바르지 않습니다.")
    if expected_port is not None and parsed.port != expected_port:
        raise HistoryDownloadError(
            "브라우저 DevTools 포트가 실행 중인 브라우저와 다릅니다.")
    if parsed.username or parsed.password:
        raise HistoryDownloadError("브라우저 DevTools 주소가 올바르지 않습니다.")
    if not parsed.path.startswith("/devtools/"):
        raise HistoryDownloadError("브라우저 DevTools 경로가 올바르지 않습니다.")
    return url


class _WebSocket:
    def __init__(self, url: str, timeout: float = 30.0):
        _validate_cdp_ws_url(url)
        parsed = urllib.parse.urlparse(url)
        self.sock = socket.create_connection(
            (parsed.hostname, parsed.port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {parsed.hostname}:{parsed.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise HistoryDownloadError("브라우저 연결이 끊겼습니다.")
            response += chunk
            if len(response) > 65536:
                raise HistoryDownloadError("브라우저 응답이 비정상적으로 큽니다.")
        if b" 101 " not in response.split(b"\r\n", 1)[0]:
            raise HistoryDownloadError("브라우저 DevTools 연결에 실패했습니다.")
        self._buffer = response.split(b"\r\n\r\n", 1)[1]

    def _read_exact(self, n: int) -> bytes:
        while len(self._buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise HistoryDownloadError("브라우저 연결이 끊겼습니다.")
            self._buffer += chunk
        out, self._buffer = self._buffer[:n], self._buffer[n:]
        return out

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(payload))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(payload))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        header = bytes([0x80 | opcode, 0x80 | len(payload)])
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv_text(self) -> str:
        chunks: List[bytes] = []
        while True:
            first, second = self._read_exact(2)
            fin, opcode = first & 0x80, first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if length > limits.MAX_CDP_BYTES:
                raise HistoryDownloadError("브라우저 메시지가 비정상적으로 큽니다.")
            if second & 0x80:
                mask = self._read_exact(4)
                payload = bytes(b ^ mask[i % 4]
                                for i, b in enumerate(self._read_exact(length)))
            else:
                payload = self._read_exact(length)
            if opcode == 0x9:      # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x8:
                raise HistoryDownloadError("브라우저가 연결을 닫았습니다.")
            chunks.append(payload)
            if sum(len(c) for c in chunks) > limits.MAX_CDP_BYTES:
                raise HistoryDownloadError("브라우저 메시지가 비정상적으로 큽니다.")
            if fin:
                return b"".join(chunks).decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self._send_frame(0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class _Cdp:
    def __init__(self, ws_url: str):
        self.ws = _WebSocket(ws_url)
        self._id = 0

    def call(self, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: float = 60.0) -> Dict[str, Any]:
        self._id += 1
        call_id = self._id
        self.ws.sock.settimeout(timeout)
        self.ws.send_text(json.dumps(
            {"id": call_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.ws.recv_text())
            if message.get("id") != call_id:
                continue  # 이벤트는 버린다
            if "error" in message:
                raise HistoryDownloadError(
                    f"브라우저 명령 실패({method}): "
                    f"{message['error'].get('message', '')}")
            return message.get("result") or {}

    def evaluate(self, script: str) -> Any:
        result = self.call("Runtime.evaluate", {
            "expression": script, "returnByValue": True, "awaitPromise": True})
        if result.get("exceptionDetails"):
            raise HistoryDownloadError("페이지 스크립트 실행에 실패했습니다.")
        return (result.get("result") or {}).get("value")


_JS_HELPERS = r"""
const __cbText = el => ((el.getAttribute && (el.getAttribute('aria-label') ||
  el.getAttribute('title'))) || el.innerText || el.textContent || el.value || '')
  .trim().replace(/\s+/g, ' ');
const __cbVisible = el => { const r = el.getBoundingClientRect();
  const s = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' &&
    s.display !== 'none'; };
const __cbBoxes = () => {
  // 로그인 후 실제 구조는 Windows 미검증이다. input이 아닌 커스텀
  // 체크박스(클래스/테스트 id에 checkbox가 들어간 요소)도 후보로 보되,
  // 래퍼와 내부 요소가 겹치면 가장 안쪽만 세어 행 수를 부풀리지 않는다.
  const candidates = Array.from(document.querySelectorAll(
    'input[type="checkbox"], [role="checkbox"], ' +
    '[class*="checkbox" i], [data-testid*="checkbox" i]'))
    // 한국어 실기기 화면에서 유일한 checkbox input은 사이드바
    // 토글(id=sidebar-toggle)이라 대국 선택과 무관하다.
    .filter(el => el.id !== 'sidebar-toggle')
    .filter(__cbVisible);
  return candidates.filter(el =>
    !candidates.some(other => other !== el && el.contains(other)));
};
const __cbChecked = el => el.checked === true ||
  el.getAttribute('aria-checked') === 'true' ||
  el.getAttribute('data-checked') === 'true' ||
  /(^|[-_\s])(checked|is-checked)([-_\s]|$)/i
    .test(String(el.className || ''));
const __cbIsSelectAll = el => /select all|모두 선택|전체 선택/i.test(__cbText(el)) ||
  !!el.closest('thead');
const __cbRowBoxes = () => {
  const rows = __cbBoxes().filter(el => !__cbIsSelectAll(el));
  return rows.length ? rows : __cbBoxes();
};
const __cbButtons = () => Array.from(document.querySelectorAll(
  'button, a, [role="button"], [role="tab"], input[type="button"], ' +
  'input[type="submit"]'))
  .filter(el => __cbVisible(el) && !el.disabled &&
    el.getAttribute('aria-disabled') !== 'true');
const __cbLoginRequired = () => {
  if (document.querySelector('input[type="password"]') ||
      /\/login(\/|$|\?)/.test(location.pathname)) return true;
  // 로그아웃 공개 프로필 페이지는 비밀번호 칸도 /login 경로도 없이
  // 상단 헤더에 Sign Up / Log In 버튼만 보인다 (2026-12-20 실기기
  // 진단 스크린샷). 헤더 영역에서 두 버튼이 함께 보일 때만 로그인
  // 필요로 판단해, 로그인 후 메뉴/푸터 텍스트로 오탐하지 않는다.
  // 숨은 요소는 __cbButtons의 가시성 검사에서 이미 걸러진다.
  const controls = __cbButtons().filter(el => {
    const r = el.getBoundingClientRect();
    return !!el.closest('header, nav, [class*="header" i], ' +
      '[class*="nav" i]') || r.top < 160;
  });
  const kind = el => {
    let path = '';
    try {
      path = new URL(el.href || el.getAttribute('href') || '',
        location.href).pathname;
    } catch (e) { path = ''; }
    const text = __cbText(el);
    if (/^\/login(\/|$)/.test(path) ||
        /^(log in|로그인)$/i.test(text)) return 'login';
    if (/^\/(register|signup|sign-up)(\/|$)/.test(path) ||
        /^(sign up|회원가입)$/i.test(text)) return 'signup';
    return '';
  };
  const kinds = new Set(controls.map(kind));
  return kinds.has('login') && kinds.has('signup');
};
const __cbDownload = () => __cbButtons().find(el =>
  /^(download|다운로드)$/i.test(__cbText(el))) ||
  __cbButtons().find(el => /download|다운로드/i.test(__cbText(el)));
const __cbNext = () => __cbButtons().find(el =>
  /^(next|다음|›|»|>)$/i.test(__cbText(el))) ||
  __cbButtons().find(el =>
    /(next page|다음 페이지)/i.test(__cbText(el)));
const __cbSelectAllButton = () => __cbButtons().find(el =>
  /^(select all|모두 선택|전체 선택)$/i.test(__cbText(el)));
const __cbAllTab = () => {
  // 실기기 DOM: <button id="tab-all" aria-selected="true">모두</button>
  // id가 언어와 무관하므로 먼저 보고, 라벨은 보조로만 쓴다.
  const byId = document.getElementById('tab-all');
  if (byId && __cbVisible(byId)) return byId;
  return __cbButtons().find(el =>
    /^(all|모두|전체|모든 대국)$/i.test(__cbText(el)));
};
const __cbTab = key => {
  // 실기기 DOM id: tab-all 모두, tab-live 실시간, tab-daily 일일,
  // tab-vsbot 봇, tab-coach 코치. id가 언어와 무관해 먼저 본다.
  const ids = {all: 'tab-all', live: 'tab-live', daily: 'tab-daily',
               bot: 'tab-vsbot', coach: 'tab-coach'};
  const labels = {all: /^(all|모두|전체|모든 대국)$/i,
                  live: /^(live|실시간)$/i,
                  daily: /^(daily|일일)$/i,
                  bot: /^(bot|봇)$/i,
                  coach: /^(coach|코치)$/i};
  const byId = document.getElementById(ids[key] || '');
  if (byId && __cbVisible(byId)) return byId;
  return __cbButtons().find(el => (labels[key] || /$^/).test(__cbText(el)));
};
const __cbBotTab = () => __cbTab('bot');
const __cbSelected = el => !!el && (
  el.getAttribute('aria-selected') === 'true' ||
  el.getAttribute('aria-current') === 'true' ||
  el.getAttribute('aria-current') === 'page' ||
  /(^|[-_\s])(active|selected|current)([-_\s]|$)/i.test(
    String(el.className || '')));
const __cbFilterControls = () => Array.from(document.querySelectorAll(
  'select, input[type="search"], input[type="date"], input[type="text"]'))
  .filter(el => __cbVisible(el) && /filter|search|date|opponent|type|result|time|필터|검색|날짜|상대|종류|결과|시간/i.test(
    [el.name, el.id, el.getAttribute('aria-label'), el.placeholder]
      .filter(Boolean).join(' ')));
const __cbFilterActive = () => __cbFilterControls().some(el => {
  const value = String(el.value || '').trim().toLowerCase();
  return value && !['all', 'any', 'default', '전체'].includes(value);
});
const __cbNumber = text => {
  const n = parseInt(String(text).replace(/[^0-9]/g, ''), 10);
  return Number.isFinite(n) ? n : null;
};
const __cbTotalCount = () => {
  const text = (document.body && document.body.innerText || '')
    .replace(/\s+/g, ' ');
  // 실기기 라벨 "모든 게임 (450)" / "All Games (450)"을 최우선으로
  // 읽는다. 본문 첫 숫자 패턴을 먼저 잡으면 날짜 등 엉뚱한 숫자를
  // 총판수로 오독한다 (실기기에서 22로 오독).
  const patterns = [
    /(?:모든 게임|all games?)\s*\(\s*([0-9][0-9,]*)\s*\)/i,
    /총\s*([0-9][0-9,]*)\s*(?:판|대국)/i,
    /([0-9][0-9,]*)\s*(?:games?|대국|판)\b/i,
  ];
  for (const pattern of patterns) {
    const match = text.match(pattern);
    if (match) return __cbNumber(match[1]);
  }
  return null;
};
const __cbTotalPages = () => {
  const text = (document.body && document.body.innerText || '')
    .replace(/\s+/g, ' ');
  const match = text.match(/(?:page|페이지)\s*[0-9,]+\s*(?:of|\/)\s*([0-9,]+)/i);
  if (match) return __cbNumber(match[1]);
  // 페이지 버튼 숫자(2,3,4 페이지...)의 최대값은 보이는 범위일 뿐
  // 전체 페이지 수가 아니다. 모르면 null로 두고 다음 버튼 유무와
  // 총판수 대조로 판단한다.
  return null;
};
"""

_JS_SNAPSHOT = "(() => {" + _JS_HELPERS + r"""
  const boxes = __cbBoxes();
  const rowBoxes = __cbRowBoxes();
  const rows = Array.from(document.querySelectorAll(
    'tr, [class*="game"], [class*="archive"]')).slice(0, 5)
    .map(el => (el.innerText || '').slice(0, 120)).join('|');
  const allTab = __cbAllTab();
  return {
    url: location.href,
    login_required: __cbLoginRequired(),
    checkbox_count: boxes.length,
    checked_count: boxes.filter(__cbChecked).length,
    row_checkbox_count: rowBoxes.length,
    row_checked_count: rowBoxes.filter(__cbChecked).length,
    download_available: !!__cbDownload(),
    next_available: !!__cbNext(),
    select_all_available: !!__cbSelectAllButton(),
    empty_state: /(no games|no results|대국이 없|게임이 없|표시할.*없|기록이 없)/i.test(
      document.body && document.body.innerText || ''),
    selection_available: boxes.length > 0 || !!__cbSelectAllButton(),
    // All 탭 자체를 못 찾으면 false로 두어 완료를 확정하지 않는다.
    all_tab_selected: __cbSelected(allTab),
    bot_tab_selected: __cbSelected(__cbTab('bot')),
    live_tab_selected: __cbSelected(__cbTab('live')),
    daily_tab_selected: __cbSelected(__cbTab('daily')),
    coach_tab_selected: __cbSelected(__cbTab('coach')),
    filter_active: __cbFilterActive(),
    total_count: __cbTotalCount(),
    total_pages: __cbTotalPages(),
    signature: location.href + '#' + rows,
  };
})()"""

_JS_ENSURE_ALL = "(() => {" + _JS_HELPERS + r"""
  let changed = false;
  const allTab = __cbAllTab();
  if (allTab && !__cbSelected(allTab)) { allTab.click(); changed = true; }
  const clear = __cbButtons().find(el =>
    /^(clear|reset|clear filters?|reset filters?|필터 초기화|초기화)$/i
      .test(__cbText(el)));
  if (clear && __cbFilterActive()) { clear.click(); changed = true; }
  __cbFilterControls().forEach(el => {
    if (el.tagName === 'SELECT') {
      const option = Array.from(el.options).find(o =>
        /^(all|any|전체)$/i.test(String(o.textContent || '').trim()) ||
        ['', 'all', 'any'].includes(String(o.value || '').toLowerCase()));
      if (option && el.value !== option.value) {
        el.value = option.value; changed = true;
      }
    } else if (el.value) {
      el.value = ''; changed = true;
    }
    if (changed) {
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    }
  });
  return changed;
})()"""

def _js_ensure_tab(key: str) -> str:
    # key는 내부 화이트리스트에서만 온다 (live/daily/bot/coach/all).
    assert key in ("all", "live", "daily", "bot", "coach")
    body = (
        "  const tab = __cbTab('" + key + "');\n"
        "  if (tab && !__cbSelected(tab)) { tab.click(); return true; }\n"
        "  return !!tab;\n"
        "})()"
    )
    return "(() => {" + _JS_HELPERS + body


_JS_ENSURE_BOT = _js_ensure_tab("bot")

_JS_SELECT_ALL = "(() => {" + _JS_HELPERS + r"""
  // 실기기 구조: 행 체크박스 input이 없고 "모두 선택" 버튼이
  // 전체 선택을 담당한다. 선택 전에는 다운로드 버튼이 비활성이라
  // (__cbButtons가 disabled를 거른다) 선택 후 다운로드 활성화가
  // 확인 가능한 신호다. 행 체크박스가 있는 화면에서는 행 검증도 한다.
  const button = __cbSelectAllButton();
  if (button) button.click();
  const boxes = __cbBoxes();
  const all = boxes.find(el =>
    /select all|모두 선택|전체 선택/i.test(__cbText(el)));
  if (all && !__cbChecked(all)) all.click();
  __cbRowBoxes().forEach(el => { if (!__cbChecked(el)) el.click(); });
  const rows = __cbRowBoxes();
  if (rows.length) return rows.every(__cbChecked);
  // 다운로드 활성화는 비동기일 수 있어 드라이버가 폴링으로 확인한다.
  return !!button;
})()"""

_JS_CLICK_DOWNLOAD = "(() => {" + _JS_HELPERS + r"""
  const el = __cbDownload();
  if (!el) return false;
  el.scrollIntoView({block: 'center'});
  el.click();
  return true;
})()"""

_JS_CLICK_NEXT = "(() => {" + _JS_HELPERS + r"""
  const el = __cbNext();
  if (!el) return false;
  el.scrollIntoView({block: 'center'});
  el.click();
  return true;
})()"""


def _disable_session_restore(profile: Path) -> None:
    """앱 전용 프로필이 이전 탭을 복원하지 않게 한다.

    작업용 브라우저라 항상 탭 하나로 시작해야 한다. 로그인 쿠키는
    건드리지 않으므로 세션은 유지되고, 프로필도 지우지 않는다.
    Chromium Preferences의 session.restore_on_startup=5(새 탭 페이지)
    로 두고, 비정상 종료 복원 안내도 끈다.
    """
    prefs_path = profile / "Default" / "Preferences"
    try:
        prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(prefs, dict):
            prefs = {}
    except (OSError, ValueError):
        prefs = {}
    session = prefs.get("session")
    if not isinstance(session, dict):
        session = {}
    session["restore_on_startup"] = 5
    session.pop("startup_urls", None)
    prefs["session"] = session
    profile_section = prefs.get("profile")
    if not isinstance(profile_section, dict):
        profile_section = {}
    profile_section["exit_type"] = "Normal"
    profile_section["exited_cleanly"] = True
    prefs["profile"] = profile_section
    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        prefs_path.write_text(
            json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _parse_devtools_port(text: str) -> Optional[int]:
    """DevToolsActivePort 첫 줄(포트 번호)을 읽는다."""
    try:
        port = int(text.splitlines()[0].strip())
    except (IndexError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _choose_page_target(targets: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """CDP 대상 중 조종할 페이지를 고른다.

    이미 열린 브라우저를 재사용하면 about:blank 탭과 Game History 탭이
    함께 있을 수 있다. chess.com 탭을 먼저, 그다음 빈 탭이 아닌
    탭을 고른다.
    """
    pages = []
    for t in targets:
        if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
            continue
        try:
            _validate_cdp_ws_url(t["webSocketDebuggerUrl"])
        except HistoryDownloadError:
            continue
        pages.append(t)
    for target in pages:
        if "chess.com" in str(target.get("url") or ""):
            return target
    for target in pages:
        if str(target.get("url") or "") not in ("", "about:blank"):
            return target
    return pages[0] if pages else None


# 로그인 대기로 열어 둔 브라우저의 자동 종료 타이머. 새 실행이
# 브라우저를 재사용하면 취소한다(작업 중 닫히면 안 된다).
_login_wait_timer: Optional[threading.Timer] = None
_login_wait_lock = threading.Lock()


def _cancel_login_wait_timer() -> None:
    global _login_wait_timer
    with _login_wait_lock:
        timer, _login_wait_timer = _login_wait_timer, None
    if timer is not None:
        timer.cancel()


def _schedule_login_wait_close(ws_url: str, proc) -> None:
    """로그인 대기 브라우저를 일정 시간 뒤 닫는다.

    CDP 포트는 인증이 없어, 로그인 쿠키가 있는 브라우저를 무기한
    열어 두면 같은 컴퓨터의 다른 프로세스가 조종할 수 있다. 닫아도
    쿠키는 프로필에 남으므로 다음 실행에서 로그인 상태로 다시 열린다.
    """
    global _login_wait_timer
    _cancel_login_wait_timer()

    def _close() -> None:
        global _login_wait_timer
        with _login_wait_lock:
            if _login_wait_timer is not timer:
                return  # 새 실행이 재사용해 취소/교체한 경우
            _login_wait_timer = None
        try:
            cdp = _Cdp(_validate_cdp_ws_url(ws_url))
            try:
                cdp.call("Browser.close", timeout=5)
            finally:
                cdp.ws.close()
        except Exception:
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass

    timer = threading.Timer(LOGIN_WAIT_TIMEOUT_SECONDS, _close)
    timer.daemon = True
    with _login_wait_lock:
        _login_wait_timer = timer
    timer.start()


class CdpHistoryDriver:
    """설치된 Chromium 계열 브라우저 + 앱 전용 프로필로 Game History를 조종한다."""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None
        self.cdp: Optional[_Cdp] = None
        self.url = ""
        self.ws_url = ""
        self.reused = False

    def open(self, url: str) -> None:
        # 이전 로그인 대기의 자동 종료가 이번 작업을 닫지 않게 한다.
        _cancel_login_wait_timer()
        self.url = url
        browser = find_browser(self.cfg)
        if not browser:
            raise HistoryDownloadError(no_browser_message(self.cfg))
        profile = profile_dir()
        port_file = profile / "DevToolsActivePort"
        # 로그인 대기 때 열어 둔 브라우저가 살아 있으면 그 창을 재사용한다.
        # 같은 프로필로 새 프로세스를 띄우면 Chromium 단일 인스턴스 정책
        # 때문에 기존 창에 about:blank 탭만 열리고 새 프로세스는 종료돼,
        # 버튼을 누를 때마다 빈 탭이 생긴다 (2026-12-20 실기기 보고).
        existing = self._existing_page_ws_url(port_file)
        if existing:
            self.reused = True
            self._connect(existing, url)
            return
        try:
            port_file.unlink()
        except OSError:
            pass
        _disable_session_restore(profile)
        args = [
            browser,
            f"--user-data-dir={profile}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--hide-crash-restore-bubble",
            url,
        ]
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(args, **kwargs)
        port = self._wait_port(port_file)
        ws_url = self._page_ws_url(port)
        self._connect(ws_url, url)

    def _connect(self, ws_url: str, url: str) -> None:
        self.ws_url = _validate_cdp_ws_url(ws_url)
        self.cdp = _Cdp(self.ws_url)
        for method, params in (
            ("Page.enable", {}),
            ("Runtime.enable", {}),
            ("Page.setDownloadBehavior",
             {"behavior": "allow", "downloadPath": str(downloads_dir())}),
        ):
            try:
                self.cdp.call(method, params)
            except HistoryDownloadError:
                pass  # 다운로드 동작 설정은 브라우저 버전에 따라 다를 수 있다
        self.cdp.call("Page.navigate", {"url": url})

    def _existing_page_ws_url(self, port_file: Path) -> Optional[str]:
        """이미 실행 중인 앱 전용 브라우저가 있으면 그 페이지 WS URL."""
        try:
            port = _parse_devtools_port(
                port_file.read_text(encoding="utf-8"))
        except OSError:
            return None
        if not port:
            return None
        # 잠깐 응답이 늦을 수 있어 몇 번 확인한 뒤에야 죽은 파일로 본다.
        for _ in range(3):
            targets = self._list_targets(port)
            target = _choose_page_target(targets) if targets else None
            if target:
                self._close_blank_tabs(port, targets, keep=target)
                try:
                    return _validate_cdp_ws_url(
                        target["webSocketDebuggerUrl"], expected_port=port)
                except HistoryDownloadError:
                    return None
            time.sleep(0.5)
        return None

    def _list_targets(self, port: int) -> List[Dict[str, Any]]:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                targets = json.loads(limits.read_stream_capped(
                    resp, limits.MAX_CDP_BYTES, "브라우저 대상 목록"
                ).decode("utf-8"))
        except Exception:
            return []
        return targets if isinstance(targets, list) else []

    def _close_blank_tabs(self, port: int,
                          targets: List[Dict[str, Any]],
                          keep: Dict[str, Any]) -> None:
        """작업 탭 하나만 남기고 나머지 페이지 탭을 정리한다.

        앱 전용 작업 브라우저라 이전 세션에서 복원된 탭이나 버튼을
        누를 때마다 쌓인 탭이 남아 있으면 안 된다. 평소 브라우저가
        아니므로 다른 탭을 보존할 이유가 없다.
        """
        for target in targets:
            if target is keep or target.get("id") == keep.get("id"):
                continue
            if target.get("type") != "page":
                continue
            target_id = target.get("id")
            if not target_id:
                continue
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/json/close/"
                        f"{urllib.parse.quote(str(target_id), safe='')}",
                        timeout=2):
                    pass
            except Exception:
                pass

    def _probe_page_target(self, port: int) -> Optional[Dict[str, Any]]:
        targets = self._list_targets(port)
        target = _choose_page_target(targets)
        if target:
            # 새로 띄운 경우에도 복원된 중복 탭이 있으면 정리한다.
            self._close_blank_tabs(port, targets, keep=target)
        return target

    def _wait_port(self, port_file: Path) -> int:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        exited_at: Optional[float] = None
        while time.monotonic() < deadline:
            try:
                port = _parse_devtools_port(
                    port_file.read_text(encoding="utf-8"))
            except OSError:
                port = None
            if port:
                return port
            if self.proc and self.proc.poll() is not None:
                # 기존 인스턴스가 URL을 받아 새 탭만 열고 이 프로세스가
                # 종료된 경우다. 포트 파일이 뒤늦게 나타나는지 잠깐 본다.
                if exited_at is None:
                    exited_at = time.monotonic()
                elif time.monotonic() - exited_at > 5:
                    raise HistoryDownloadError(
                        "이미 열린 앱 전용 브라우저가 있어 그 창에 "
                        "페이지만 열렸습니다. 그 브라우저를 닫고 다시 "
                        "눌러주세요. 로그인 상태는 유지됩니다.")
            time.sleep(0.25)
        raise HistoryDownloadError("브라우저 시작을 기다리다 시간 초과했습니다.")

    def _page_ws_url(self, port: int) -> str:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            target = self._probe_page_target(port)
            if target:
                return _validate_cdp_ws_url(
                    target["webSocketDebuggerUrl"], expected_port=port)
            time.sleep(0.25)
        raise HistoryDownloadError("브라우저 페이지를 찾지 못했습니다.")

    def snapshot(self) -> Dict[str, Any]:
        assert self.cdp is not None
        value = self.cdp.evaluate(_JS_SNAPSHOT)
        return value if isinstance(value, dict) else {}

    def wait_ready(self, previous_signature: Optional[str] = None) -> Dict[str, Any]:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        snap: Dict[str, Any] = {}
        last_navigate = 0.0
        while time.monotonic() < deadline:
            try:
                snap = self.snapshot()
            except Exception:
                time.sleep(0.5)
                continue
            # 빈 탭(about:blank)에 붙었으면 Game History로 다시 이동한다.
            # 빈 페이지를 로그인 필요/체크박스 없음으로 오판하지 않는다.
            if (self.url and previous_signature is None
                    and str(snap.get("url") or "") in ("", "about:blank")
                    and time.monotonic() - last_navigate > 3):
                last_navigate = time.monotonic()
                try:
                    assert self.cdp is not None
                    self.cdp.call("Page.navigate", {"url": self.url})
                except Exception:
                    pass
            ready = (snap.get("login_required")
                     or snap.get("checkbox_count")
                     or snap.get("select_all_available"))
            changed = (previous_signature is None
                       or snap.get("signature") != previous_signature)
            if ready and changed:
                return snap
            time.sleep(0.5)
        return snap

    def ensure_all_games_view(self) -> Dict[str, Any]:
        """All 탭 선택과 필터 해제를 시도하고 결과를 다시 읽는다."""
        assert self.cdp is not None
        self.cdp.evaluate(_JS_ENSURE_ALL)
        deadline = time.monotonic() + 10
        snap = self.snapshot()
        while time.monotonic() < deadline:
            if (snap.get("all_tab_selected") is True
                    and snap.get("filter_active") is False):
                return snap
            time.sleep(0.3)
            snap = self.snapshot()
        return snap

    # 실기기 확인 URL: /games?activeTab=live|daily|vsbot|coach
    _ACTIVE_TAB = {"live": "live", "daily": "daily",
                   "bot": "vsbot", "coach": "coach", "all": "all"}

    def goto_tab(self, key: str, page: int = 1) -> bool:
        """activeTab 쿼리로 탭 페이지에 직접 이동한다 (새로 로드).

        탭 버튼 클릭보다 확실하고, page까지 함께 지정하면 이전
        페이지 선택 상태도 초기화된다.
        """
        assert self.cdp is not None
        active = self._ACTIVE_TAB.get(key)
        if active is None:
            return False
        base = self.url.split("?")[0]
        url = f"{base}?activeTab={active}"
        if page > 1:
            url += f"&page={page}"
        try:
            self.cdp.call("Page.navigate", {"url": url})
        except HistoryDownloadError:
            return False
        return True

    def ensure_tab_view(self, key: str, page: int = 1) -> Dict[str, Any]:
        """탭(live/daily/bot/coach)으로 이동하고 목록 로딩까지 기다린다."""
        assert self.cdp is not None
        if not self.goto_tab(key, page):
            # URL 이동이 막히면 탭 버튼 클릭으로 폴백한다.
            self.cdp.evaluate(_js_ensure_tab(key))
        field = f"{key}_tab_selected"
        deadline = time.monotonic() + 10
        snap = self.snapshot()
        selected_at = None
        while time.monotonic() < deadline:
            if snap.get(field) is True:
                if selected_at is None:
                    selected_at = time.monotonic()
                # 목록이 비어 있는 탭(코치 0판 등)은 선택 신호가
                # 영원히 안 뜬다. 선택 후 3초까지만 목록을 기다린다.
                if (snap.get("checkbox_count")
                        or snap.get("select_all_available")
                        or snap.get("next_available")
                        or time.monotonic() - selected_at > 3):
                    return snap
            time.sleep(0.3)
            snap = self.snapshot()
        return snap

    def ensure_bot_view(self) -> Dict[str, Any]:
        """봇 탭을 선택하고 결과를 다시 읽는다."""
        return self.ensure_tab_view("bot")

    def select_all(self) -> bool:
        assert self.cdp is not None
        if not self.cdp.evaluate(_JS_SELECT_ALL):
            return False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            snap = self.snapshot()
            row_count = int(snap.get("row_checkbox_count") or 0)
            row_checked = int(snap.get("row_checked_count") or 0)
            if row_count > 0 and row_checked >= row_count:
                return True
            # 행 체크박스가 없는 실제 화면(모두 선택 버튼 방식)은
            # 선택 후 다운로드 버튼 활성화로 확인한다.
            if row_count == 0 and snap.get("download_available"):
                return True
            time.sleep(0.3)
        return False

    def click_download(self) -> bool:
        assert self.cdp is not None
        return bool(self.cdp.evaluate(_JS_CLICK_DOWNLOAD))

    def click_next(self) -> bool:
        assert self.cdp is not None
        return bool(self.cdp.evaluate(_JS_CLICK_NEXT))

    def goto_page(self, page: int) -> bool:
        """페이지 URL로 직접 이동해 새로 로드한다 (선택 상태 초기화)."""
        assert self.cdp is not None
        base = self.url.split("?")[0]
        url = base if page <= 1 else f"{base}?page={page}"
        try:
            self.cdp.call("Page.navigate", {"url": url})
        except HistoryDownloadError:
            return False
        return True

    def download_snapshot(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for path in downloads_dir().iterdir():
            if path.is_file():
                try:
                    out[path.name] = path.stat().st_mtime
                except OSError:
                    pass
        return out

    def wait_download(self, before: Dict[str, float]) -> Optional[Path]:
        deadline = time.monotonic() + DOWNLOAD_TIMEOUT_SECONDS
        stable: Dict[str, int] = {}
        while time.monotonic() < deadline:
            for path in sorted(downloads_dir().iterdir()):
                if not path.is_file() or path.suffix.lower() not in (".pgn", ".zip"):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if before.get(path.name) == stat.st_mtime:
                    continue
                if stable.get(path.name) == stat.st_size and stat.st_size > 0:
                    return path
                stable[path.name] = stat.st_size
            time.sleep(0.5)
        return None

    def screenshot(self, path: Path) -> None:
        assert self.cdp is not None
        result = self.cdp.call("Page.captureScreenshot", {"format": "png"})
        data = result.get("data") or ""
        if data:
            path.write_bytes(base64.b64decode(data))

    def close(self, keep_open: bool = False) -> None:
        if self.cdp is not None:
            if not keep_open:
                try:
                    self.cdp.call("Browser.close", timeout=5)
                except Exception:
                    pass
            self.cdp.ws.close()
            self.cdp = None
        if keep_open:
            _schedule_login_wait_close(self.ws_url, self.proc)
        if self.proc is not None and not keep_open:
            try:
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
            self.proc = None


def download_all_history(cfg: Dict[str, Any], on_progress=None,
                         is_cancelled=None, driver=None,
                         force_bot_tab: bool = True,
                         count_first: bool = False,
                         db_counts=None,
                         preimported_new_games: int = 0) -> Dict[str, Any]:
    """공식 전체 다운로드 진입점. 드라이버 주입은 테스트용이다.

    완료 기록이 있어도 직접 실행하면 탭별 다운로드와 봇 탭 확인까지
    다시 돈다. 자동 동기화의 최근 완료 건너뛰기는 호출자(pipeline)가
    탭 확인 완료 여부를 보고 판단한다.
    """
    driver = driver or CdpHistoryDriver(cfg)
    return run_download_loop(driver, cfg, on_progress=on_progress,
                             is_cancelled=is_cancelled,
                             force_bot_tab=force_bot_tab,
                             count_first=count_first, db_counts=db_counts,
                             preimported_new_games=preimported_new_games)
