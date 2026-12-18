"""공식 Game History 전체 다운로드 자동화 (#227 fallback).

봇 목록 RPC가 401/403 등으로 막힐 때 쓰는 경로다. 앱 전용 브라우저
프로필에서 사용자가 처음 한 번 직접 로그인하면, 이후에는 설치된
Edge/Chrome을 CDP(DevTools Protocol)로 조종해 Game History의
페이지 단위 전체 선택 → Download → 다음 페이지를 반복한다.
한 판씩 열지 않으므로 병목은 판 수가 아니라 페이지 수다.

- 비밀번호를 받지/저장하지 않는다. 로그인 쿠키는 앱 전용 프로필에만 남는다.
- 쿠키 추출, CAPTCHA 우회, 헤더 위장은 하지 않는다. 로그인/CAPTCHA가
  필요하면 브라우저를 열어 둔 채 사용자에게 직접 하라고 안내한다.
- Playwright를 번들하지 않는다(드라이버 크기). Windows 기본 Edge를
  우선 쓰고, 없으면 Chrome을 찾는다. 새 의존성 없음 = 평생 무료 유지.
- 받은 PGN은 Link(game/computer=봇, game/live·daily=사람)로 분류해
  기존 가져오기 파이프라인에 넣는다. 중복/변종 필터는 기존 경로 그대로다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core import config as cfg_mod
from core import utils

HISTORY_URL = "https://www.chess.com/member/{username}/games"
MAX_PAGES = 10000
DOWNLOAD_TIMEOUT_SECONDS = 90
PAGE_TIMEOUT_SECONDS = 30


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


def find_browser(cfg: Optional[Dict[str, Any]] = None) -> str:
    """설치된 Edge/Chrome 실행 파일. 설정 경로가 있으면 그걸 우선한다."""
    configured = ""
    if cfg:
        configured = (cfg_mod.get(cfg, "chesscom.browser_path", "") or "").strip()
    candidates: List[str] = []
    if configured:
        candidates.append(os.path.expandvars(os.path.expanduser(configured)))
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base = os.environ.get(env, "")
        if not base:
            continue
        candidates += [
            str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ]
    for name in ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return ""


def import_download_file(path: Path, cfg: Dict[str, Any], on_progress=None,
                         is_cancelled=None) -> Dict[str, int]:
    """다운로드 파일(.pgn/.zip) 하나를 Link 분류로 가져온다."""
    from core import pipeline

    totals = {"games": 0, "new_games": 0, "problems": 0, "errors": 0,
              "skipped_variant": 0, "bot_games": 0, "human_games": 0,
              "unknown_games": 0, "files": 0}

    def _ingest(text: str, label: str) -> None:
        stats = pipeline.ingest_pgn_text(
            text, "unknown", cfg,
            file_id="chesscom-history-download:" + label,
            on_progress=on_progress, is_cancelled=is_cancelled,
            purge_variants=False,
            opponent_type="auto_link",
            classification_source="chesscom-official-history-download:link",
            classification_confidence=0.99)
        for key in totals:
            if key != "files":
                totals[key] += int(stats.get(key) or 0)

    suffix = path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.lower().endswith(".pgn"):
                    _ingest(zf.read(name).decode("utf-8", errors="replace"),
                            f"{path.name}!{name}")
                    totals["files"] += 1
    elif suffix == ".pgn":
        _ingest(path.read_text(encoding="utf-8", errors="replace"), path.name)
        totals["files"] = 1
    else:
        raise HistoryDownloadError(f"지원하지 않는 다운로드 파일: {path.name}")
    return totals


# ---------------------------------------------------------------------------
# 페이지 자동화 루프 (드라이버 추상화 — 테스트에서 가짜 드라이버 사용)
# ---------------------------------------------------------------------------

def run_download_loop(driver, cfg: Dict[str, Any], *, ingest_file=None,
                      on_progress=None, is_cancelled=None,
                      max_pages: int = MAX_PAGES) -> Dict[str, Any]:
    """페이지 단위 전체 선택+다운로드를 끝까지 반복한다. 체크포인트 재개."""
    username = (cfg_mod.get(cfg, "chesscom.username", "") or "").strip()
    result: Dict[str, Any] = {
        "ok": False, "complete": False, "needs_login": False, "error": "",
        "pages_done": 0, "games": 0, "new_games": 0, "problems": 0,
        "bot_games": 0, "human_games": 0, "unknown_games": 0,
        "skipped_variant": 0, "errors": 0, "downloaded_files": 0,
    }
    if not username:
        result["error"] = "설정에서 chess.com 아이디를 먼저 입력하세요."
        return result
    if ingest_file is None:
        def ingest_file(path):  # noqa: ANN001
            return import_download_file(
                Path(path), cfg, on_progress=on_progress,
                is_cancelled=is_cancelled)

    state = load_state()
    if state.get("username") != username or state.get("status") == "complete":
        state = {"username": username, "status": "running", "next_page": 1,
                 "pages_done": 0, "file_hashes": []}
    start_page = max(1, int(state.get("next_page") or 1))
    result["pages_done"] = int(state.get("pages_done") or 0)
    hashes = set(state.get("file_hashes") or [])

    def _note(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    def _checkpoint(status: str, next_page: int, error: str = "") -> None:
        state.update(status=status, next_page=next_page,
                     pages_done=result["pages_done"],
                     file_hashes=sorted(hashes), error=error,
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
                 "login_required": snap.get("login_required")},
                ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        return (f"{reason} 진단 화면: {paths['screenshot']} · "
                f"진단 로그: {paths['log']} — 이 두 파일을 보여주세요.")

    keep_open = False
    try:
        driver.open(HISTORY_URL.format(
            username=urllib.parse.quote(username)))
        snap = driver.wait_ready()
        if snap.get("login_required"):
            result["needs_login"] = True
            result["error"] = (
                "열린 브라우저에서 Chess.com에 직접 로그인한 뒤, "
                "이 버튼을 다시 눌러주세요. 비밀번호는 앱이 저장하지 않습니다.")
            _checkpoint("needs_login", start_page, result["error"])
            keep_open = True
            return result

        # 체크포인트 재개: 이미 끝낸 페이지는 다음 버튼으로 건너뛴다.
        for _ in range(start_page - 1):
            if is_cancelled and is_cancelled():
                raise InterruptedError("취소됨")
            if not driver.click_next():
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
                    "버튼을 다시 눌러주세요.")
                _checkpoint("needs_login", page, result["error"])
                keep_open = True
                return result
            if not snap.get("checkbox_count"):
                if page == 1 and result["pages_done"] == 0:
                    result["error"] = _diagnose(
                        "대국 목록 체크박스를 찾지 못했습니다. "
                        "Game History 화면이 맞는지 확인이 필요합니다.")
                    _checkpoint("failed", page, result["error"])
                    return result
                break  # 빈 페이지 = 끝
            _note(f"공식 다운로드 {page}페이지 전체 선택 중…")
            if not driver.select_all():
                result["error"] = _diagnose(
                    f"{page}페이지 전체 선택에 실패했습니다.")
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
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in hashes:
                _note(f"{page}페이지 파일은 이미 가져온 파일이라 건너뜁니다.")
            else:
                stats = ingest_file(path)
                hashes.add(digest)
                for key in ("games", "new_games", "problems", "bot_games",
                            "human_games", "unknown_games", "skipped_variant",
                            "errors"):
                    result[key] += int(stats.get(key) or 0)
                result["downloaded_files"] += 1
                _archive_download(path)
            result["pages_done"] += 1
            _checkpoint("running", page + 1)
            _note(f"공식 다운로드 {page}페이지 완료 · 누적 새 대국 "
                  f"{result['new_games']}판 (봇 {result['bot_games']} · "
                  f"사람 {result['human_games']} · 모름 {result['unknown_games']})")
            snap = driver.snapshot()
            if not snap.get("next_available"):
                break
            if not driver.click_next():
                result["error"] = _diagnose(
                    f"{page}페이지에서 다음 페이지로 이동하지 못했습니다.")
                _checkpoint("partial", page + 1, result["error"])
                return result
            snap = driver.wait_ready(previous_signature=snap.get("signature"))
        else:
            result["error"] = f"페이지 상한({max_pages})에 닿아 멈췄습니다."
            _checkpoint("partial", max_pages + 1, result["error"])
            return result

        result["ok"] = True
        result["complete"] = True
        _checkpoint("complete", 1)
        _note(f"공식 전체 다운로드 완료 · {result['pages_done']}페이지 · "
              f"새 대국 {result['new_games']}판")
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

class _WebSocket:
    def __init__(self, url: str, timeout: float = 30.0):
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
  .trim();
const __cbVisible = el => { const r = el.getBoundingClientRect();
  const s = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' &&
    s.display !== 'none'; };
const __cbBoxes = () => Array.from(document.querySelectorAll(
  'input[type="checkbox"], [role="checkbox"]')).filter(__cbVisible);
const __cbChecked = el => el.checked === true ||
  el.getAttribute('aria-checked') === 'true';
const __cbButtons = () => Array.from(document.querySelectorAll(
  'button, a, [role="button"], input[type="button"], input[type="submit"]'))
  .filter(el => __cbVisible(el) && !el.disabled &&
    el.getAttribute('aria-disabled') !== 'true');
const __cbDownload = () => __cbButtons().find(el =>
  /^(download|다운로드)$/i.test(__cbText(el))) ||
  __cbButtons().find(el => /download|다운로드/i.test(__cbText(el)));
const __cbNext = () => __cbButtons().find(el =>
  /^(next|다음|›|»|>)$/i.test(__cbText(el))) ||
  __cbButtons().find(el =>
    /(next page|다음 페이지)/i.test(__cbText(el)));
"""

_JS_SNAPSHOT = "(() => {" + _JS_HELPERS + r"""
  const boxes = __cbBoxes();
  const rows = Array.from(document.querySelectorAll(
    'tr, [class*="game"], [class*="archive"]')).slice(0, 5)
    .map(el => (el.innerText || '').slice(0, 120)).join('|');
  return {
    url: location.href,
    login_required: !!document.querySelector('input[type="password"]') ||
      /\/login(\/|$|\?)/.test(location.pathname),
    checkbox_count: boxes.length,
    checked_count: boxes.filter(__cbChecked).length,
    download_available: !!__cbDownload(),
    next_available: !!__cbNext(),
    signature: location.href + '#' + rows,
  };
})()"""

_JS_SELECT_ALL = "(() => {" + _JS_HELPERS + r"""
  const boxes = __cbBoxes();
  if (!boxes.length) return false;
  const all = boxes.find(el =>
    /select all|모두 선택|전체 선택/i.test(__cbText(el)));
  if (all) {
    if (!__cbChecked(all)) all.click();
  } else {
    // 전체선택 체크박스가 없으면 이 페이지 행들을 모두 체크한다.
    // (한 판씩 여는 게 아니라 페이지 단위 다운로드 준비다.)
    boxes.forEach(el => { if (!__cbChecked(el)) el.click(); });
  }
  return __cbBoxes().some(__cbChecked);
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


class CdpHistoryDriver:
    """설치된 Edge/Chrome + 앱 전용 프로필로 Game History를 조종한다."""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None
        self.cdp: Optional[_Cdp] = None

    def open(self, url: str) -> None:
        browser = find_browser(self.cfg)
        if not browser:
            raise HistoryDownloadError(
                "Edge/Chrome을 찾지 못했습니다. 설정에서 브라우저 경로를 "
                "지정하거나 Edge를 설치하세요.")
        profile = profile_dir()
        port_file = profile / "DevToolsActivePort"
        try:
            port_file.unlink()
        except OSError:
            pass
        args = [
            browser,
            f"--user-data-dir={profile}",
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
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
        self.cdp = _Cdp(ws_url)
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

    def _wait_port(self, port_file: Path) -> int:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self.proc and self.proc.poll() is not None:
                raise HistoryDownloadError(
                    "브라우저가 바로 종료됐습니다. 이미 같은 프로필로 "
                    "열려 있으면 닫고 다시 시도하세요.")
            try:
                lines = port_file.read_text(encoding="utf-8").splitlines()
                if lines:
                    return int(lines[0].strip())
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
        raise HistoryDownloadError("브라우저 시작을 기다리다 시간 초과했습니다.")

    def _page_ws_url(self, port: int) -> str:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/json/list", timeout=5) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for target in targets:
                    if target.get("type") == "page" and \
                            target.get("webSocketDebuggerUrl"):
                        return target["webSocketDebuggerUrl"]
            except Exception:
                pass
            time.sleep(0.25)
        raise HistoryDownloadError("브라우저 페이지를 찾지 못했습니다.")

    def snapshot(self) -> Dict[str, Any]:
        assert self.cdp is not None
        value = self.cdp.evaluate(_JS_SNAPSHOT)
        return value if isinstance(value, dict) else {}

    def wait_ready(self, previous_signature: Optional[str] = None) -> Dict[str, Any]:
        deadline = time.monotonic() + PAGE_TIMEOUT_SECONDS
        snap: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                snap = self.snapshot()
            except Exception:
                time.sleep(0.5)
                continue
            ready = snap.get("login_required") or snap.get("checkbox_count")
            changed = (previous_signature is None
                       or snap.get("signature") != previous_signature)
            if ready and changed:
                return snap
            time.sleep(0.5)
        return snap

    def select_all(self) -> bool:
        assert self.cdp is not None
        if not self.cdp.evaluate(_JS_SELECT_ALL):
            return False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.snapshot().get("checked_count"):
                return True
            time.sleep(0.3)
        return False

    def click_download(self) -> bool:
        assert self.cdp is not None
        return bool(self.cdp.evaluate(_JS_CLICK_DOWNLOAD))

    def click_next(self) -> bool:
        assert self.cdp is not None
        return bool(self.cdp.evaluate(_JS_CLICK_NEXT))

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
                         is_cancelled=None, driver=None) -> Dict[str, Any]:
    """공식 전체 다운로드 진입점. 드라이버 주입은 테스트용이다."""
    driver = driver or CdpHistoryDriver(cfg)
    return run_download_loop(driver, cfg, on_progress=on_progress,
                             is_cancelled=is_cancelled)
