"""앱 내장 Chess.com 봇 대국 동기화 (#227).

외부 도구/브라우저/로그인 없이:
1) 프로필 HTML에서 player uuid를 얻고
2) 아카이브 RPC로 봇 대국 목록을 페이지 단위로 받아
3) 이미 아는 ID는 건너뛰고 새 ID만 callback JSON을 순차 조회해
4) ``moveList``(TCN, 한 수당 2자)를 자체 디코더로 풀어 PGN을 만든다.

401/403/429/525는 우회하지 않고 즉시 멈춰 호출자가 쿨다운으로 넘긴다(#223).
요청은 병렬로 쏘지 않으며 최소 간격을 지킨다.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional

import chess

from core import config as cfg_mod, limits

ARCHIVE_RPC_URL = (
    "https://www.chess.com/service/player-game-archive-v2/"
    "HydrateGamesByCriteria"
)
CALLBACK_URL = "https://www.chess.com/computer/callback/game/{id}"
MEMBER_URL = "https://www.chess.com/member/{username}"
USER_AGENT = ("Mozilla/5.0 (compatible; chess-brain; "
              "+https://github.com/spidychoipro/chess-brain)")
MIN_INTERVAL_SECONDS = 0.25
PAGE_SIZE = 100
RECENT_MAX_PAGES = 50       # 최근 모드 stall 상한(목록만 5000판)
FULL_MAX_PAGES = 10000      # 대규모 계정도 상한 2000판에 묶지 않는다
BLOCKED_STATUSES = (401, 403, 429, 525)
RETRY_STATUSES = (500, 502, 503, 504)

# TCN: 칸 하나를 한 글자로 적는다. 64칸 뒤의 글자는 프로모션 기물+파일을
# 함께 인코딩한다(도착 칸이 보드 밖으로 나가는 방식으로).
TCN_ALPHABET = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!?{~}(^)[_]@#$"
)
_TCN_INDEX = {ch: i for i, ch in enumerate(TCN_ALPHABET)}
_PROMO_PIECES = "qnrb"


class BotSyncError(RuntimeError):
    """봇 동기화 실패. ``status``가 있으면 HTTP 상태 코드다."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class BotSyncBlocked(BotSyncError):
    """401/403/429/525 — 우회하지 않고 쿨다운으로 넘겨야 한다."""


def decode_tcn(move_list: str, initial_fen: Optional[str] = None) -> List[chess.Move]:
    """TCN 문자열을 합법 수 목록으로 디코딩한다.

    캐슬링/앙파상은 보통 수와 같은 from/to 인코딩이라 python-chess
    합법성 검사가 그대로 통과시킨다. 어긋난 인코딩은 ValueError.
    """
    if not isinstance(move_list, str) or len(move_list) % 2:
        raise ValueError("moveList 길이가 짝수가 아닙니다")
    board = chess.Board(initial_fen) if initial_fen else chess.Board()
    moves: List[chess.Move] = []
    for i in range(0, len(move_list), 2):
        try:
            a = _TCN_INDEX[move_list[i]]
            b = _TCN_INDEX[move_list[i + 1]]
        except KeyError as exc:
            raise ValueError(f"moveList에 알 수 없는 문자: {exc.args[0]!r}") from exc
        promotion = None
        if b > 63:
            promo_index, file_delta = divmod(b - 64, 3)
            if promo_index >= len(_PROMO_PIECES):
                raise ValueError("지원하지 않는 프로모션 인코딩입니다")
            promotion = chess.Piece.from_symbol(_PROMO_PIECES[promo_index]).piece_type
            # 프로모션 도착 칸: 출발 칸에서 한 랭크 전진 + 파일 이동(-1/0/+1).
            b = a + (-8 if a < 16 else 8) + file_delta - 1
        if not (0 <= a < 64 and 0 <= b < 64):
            raise ValueError("moveList 칸이 보드 밖입니다")
        move = chess.Move(a, b, promotion=promotion)
        if move not in board.legal_moves:
            raise ValueError(
                f"{len(moves) + 1}번째 수 {move.uci()}가 현재 국면에서 불법입니다")
        board.push(move)
        moves.append(move)
    return moves


def _header_value(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


def callback_to_pgn(payload: Dict[str, Any], game_id: str) -> str:
    """callback JSON 하나를 표준 PGN 텍스트로 바꾼다."""
    game = payload.get("game") if isinstance(payload, dict) else None
    if not isinstance(game, dict):
        raise ValueError("callback 응답에 game이 없습니다")
    if game.get("isVsComputer") is False or game.get("isVsCoach"):
        raise ValueError("봇 대국이 아닙니다")
    headers = dict(game.get("pgnHeaders") or {})
    move_list = game.get("moveList") or ""
    ply_count = game.get("plyCount")
    if ply_count is not None and int(ply_count) * 2 != len(move_list):
        raise ValueError(
            f"plyCount({ply_count})와 moveList 길이({len(move_list)})가 어긋납니다")
    initial_fen = None
    if str(headers.get("SetUp") or "") == "1" and headers.get("FEN"):
        initial_fen = str(headers["FEN"])
    elif isinstance(game.get("initialSetup"), str) and "/" in game["initialSetup"]:
        initial_fen = game["initialSetup"]
        if initial_fen != chess.STARTING_FEN:
            headers.setdefault("SetUp", "1")
            headers.setdefault("FEN", initial_fen)
    board = chess.Board(initial_fen) if initial_fen else chess.Board()
    sans = []
    for move in decode_tcn(move_list, initial_fen):
        sans.append(board.san(move))
        board.push(move)
    result = str(headers.get("Result") or "*")
    headers["Link"] = f"https://www.chess.com/game/computer/{game_id}"
    ordered = ["Event", "Site", "Date", "Round", "White", "Black", "Result",
               "WhiteElo", "BlackElo", "ECO", "TimeControl", "Termination",
               "SetUp", "FEN", "Link"]
    lines = [f'[{key} "{_header_value(headers[key])}"]'
             for key in ordered if headers.get(key) not in (None, "")]
    lines += [f'[{key} "{_header_value(value)}"]'
              for key, value in headers.items()
              if key not in ordered and value not in (None, "")]
    tokens: List[str] = []
    # 시작 국면 기준 수 번호/차례.
    start = chess.Board(initial_fen) if initial_fen else chess.Board()
    move_no = start.fullmove_number
    white_to_move = start.turn == chess.WHITE
    for idx, san in enumerate(sans):
        if white_to_move:
            tokens.append(f"{move_no}.")
        elif idx == 0:
            tokens.append(f"{move_no}...")
        tokens.append(san)
        if not white_to_move:
            move_no += 1
        white_to_move = not white_to_move
    tokens.append(result)
    return "\n".join(lines) + "\n\n" + " ".join(tokens) + "\n"


class HttpClient:
    """순차 요청 + 최소 간격 + 제한적 백오프. 차단 상태는 즉시 중단."""

    def __init__(self, opener=None, sleep=time.sleep, now=time.monotonic):
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._now = now
        self._last_at = 0.0

    def request(self, method: str, url: str, payload: Any = None,
                stage: str = "봇 대국 조회") -> bytes:
        body = None
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers.update({
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "Origin": "https://www.chess.com",
            })
        delay = 1.0
        for attempt in range(3):
            wait = MIN_INTERVAL_SECONDS - (self._now() - self._last_at)
            if wait > 0:
                self._sleep(wait)
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                self._last_at = self._now()
                with self._opener(req, timeout=20) as resp:
                    return limits.read_stream_capped(
                        resp, limits.MAX_HTTP_BYTES, "Chess.com 응답")
            except urllib.error.HTTPError as exc:
                if exc.code in BLOCKED_STATUSES:
                    raise BotSyncBlocked(
                        f"{stage} HTTP {exc.code}", status=exc.code) from exc
                if exc.code not in RETRY_STATUSES or attempt == 2:
                    raise BotSyncError(
                        f"{stage} HTTP {exc.code}", status=exc.code) from exc
            except urllib.error.URLError as exc:
                if attempt == 2:
                    raise BotSyncError(f"{stage} 연결 실패: {exc.reason}") from exc
            self._sleep(delay)
            delay *= 2
        raise BotSyncError(f"{stage} 실패")  # pragma: no cover

    def get_json(self, url: str, stage: str = "봇 대국 조회") -> Dict[str, Any]:
        return json.loads(self.request("GET", url, stage=stage).decode("utf-8"))

    def post_json(self, url: str, payload: Any,
                  stage: str = "봇 대국 조회") -> Dict[str, Any]:
        return json.loads(
            self.request("POST", url, payload, stage=stage).decode("utf-8"))


def fetch_player_uuid(username: str, client: HttpClient) -> str:
    url = MEMBER_URL.format(username=urllib.parse.quote(username.lower()))
    html = client.request("GET", url, stage="프로필 조회").decode(
        "utf-8", errors="replace")
    match = re.search(r'data-user-uuid="([^"]+)"', html)
    if not match:
        raise BotSyncError("프로필에서 player uuid를 찾지 못했습니다")
    return match.group(1)


def _game_id(entry: Any) -> str:
    """아카이브 항목에서 숫자 컴퓨터 대국 ID를 뽑는다(형태 변화에 방어적)."""
    if not isinstance(entry, dict):
        return ""
    game = entry.get("game") if isinstance(entry.get("game"), dict) else entry
    for key in ("legacyId", "id", "gameId"):
        value = str(game.get(key) or "")
        if value.isdigit():
            return value
    match = re.search(r"/game/computer/(\d+)", json.dumps(entry))
    return match.group(1) if match else ""


def fetch_bot_page(username: str, player_id: str, page: int,
                   client: HttpClient, page_size: int = PAGE_SIZE) -> List[str]:
    payload = {
        "criteria": {
            "playerId": player_id,
            "isVsComputer": True,
            "isVsCoach": False,
            "page": page,
            "pageSize": page_size,
        },
        "fieldMask": "game,botMetadata",
    }
    data = client.post_json(ARCHIVE_RPC_URL, payload, stage="봇 목록 조회")
    entries = (data.get("hydratedGames") or data.get("games")
               or data.get("items") or [])
    return [gid for gid in (_game_id(e) for e in entries) if gid]


def sync_bot_games(
    cfg: Dict[str, Any],
    known_ids: Iterable[str],
    ingest: Callable[[str, str], Dict[str, Any]],
    *,
    full: bool = False,
    on_progress=None,
    is_cancelled=None,
    client: Optional[HttpClient] = None,
    load_state: Optional[Callable[[], Dict[str, Any]]] = None,
    update_state: Optional[Callable[..., Any]] = None,
    page_size: int = PAGE_SIZE,
) -> Dict[str, Any]:
    """새 봇 대국만 받아 ``ingest(pgn_text, game_id)``로 저장한다.

    전체 모드는 페이지 체크포인트를 남겨 취소/실패 뒤 이어서 하고,
    최근 모드는 이미 아는 대국만 있는 페이지에서 멈춘다.
    """
    result: Dict[str, Any] = {
        "ran": False, "ok": False, "new_games": 0, "games_seen": 0,
        "callbacks": 0, "errors": 0, "pages": 0, "error": "",
        "bot_cooldown": False, "cancelled": False, "complete": False,
        "listed": 0, "known_games": 0, "failed": 0,
    }
    username = (cfg_mod.get(cfg, "chesscom.username", "") or "").strip()
    if not username or not cfg_mod.get(cfg, "chesscom.auto_fetch", False):
        result["error"] = "username/auto_fetch 없음"
        return result
    client = client or HttpClient()
    known = {str(i) for i in (known_ids or set())}
    state = (load_state() or {}) if load_state else {}
    if state.get("username") == username:
        known.update(str(i) for i in state.get("skipped_ids") or [])
    skipped = sorted(set(state.get("skipped_ids") or [])) \
        if state.get("username") == username else []

    def _save(**fields):
        if update_state:
            update_state("bot_sync", username=username,
                         skipped_ids=skipped[-5000:], **fields)

    start_page = 1
    if full and state.get("username") == username and state.get("status") in (
            "running", "cancelled", "failed", "partial"):
        start_page = max(1, int(state.get("next_page") or 1))
    max_pages = FULL_MAX_PAGES if full else RECENT_MAX_PAGES
    page = start_page
    try:
        player_id = fetch_player_uuid(username, client)
        result["ran"] = True
        if full:
            _save(status="running", next_page=page, error="")
        while page - start_page < max_pages:
            if is_cancelled and is_cancelled():
                raise InterruptedError("작업이 중단되었습니다.")
            ids = fetch_bot_page(username, player_id, page, client, page_size)
            result["pages"] += 1
            new_ids = [gid for gid in ids if gid not in known]
            result["games_seen"] += len(ids); result["listed"] += len(ids)
            result["known_games"] += len(ids) - len(new_ids)
            if on_progress:
                on_progress(
                    f"봇 대국 확인 중 · {page}페이지 · 새 대국 {len(new_ids)}판")
            for gid in new_ids:
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                result["callbacks"] += 1
                try:
                    pgn = callback_to_pgn(
                        client.get_json(CALLBACK_URL.format(id=gid),
                                        stage="봇 대국 정보 조회"), gid)
                    stats = ingest(pgn, gid) or {}
                except BotSyncBlocked:
                    raise
                except Exception as exc:  # 한 판 실패가 전체를 막지 않는다
                    result["errors"] += 1; result["failed"] += 1
                    result["error"] = f"봇 대국 {gid} 처리 실패: {exc}"
                    continue
                if int(stats.get("errors") or 0):
                    result["errors"] += 1; result["failed"] += 1
                    continue
                known.add(gid)
                if int(stats.get("skipped_variant") or 0):
                    skipped.append(gid)  # 변종은 다시 받지 않는다
                result["new_games"] += int(stats.get("new_games") or 0)
            page += 1
            if full:
                _save(status="running", next_page=page, error="")
            if len(ids) < page_size:
                result["complete"] = True
                break
            if not full and not new_ids:
                result["complete"] = True  # 최근 구간은 이미 다 안다
                break
        else:
            result["error"] = "봇 대국 확인 페이지 상한에 닿아 다음에 이어서 합니다"
        result["ok"] = result["complete"] and not result["errors"]
        _save(status="complete" if result["complete"] else "partial",
              next_page=1 if result["complete"] else page,
              error=result["error"])
        if on_progress:
            on_progress(f"봇 대국 확인 완료 · 목록 {result['listed']}판 · "
                            f"이미 있음 {result['known_games']}판 · "
                            f"새 대국 {result['new_games']}판 · 실패 {result['failed']}판")
    except BotSyncBlocked as exc:
        result["ran"] = True
        result["bot_cooldown"] = True
        result["error"] = f"{exc}. 봇 대국은 나중에 다시 시도합니다."
        _save(status="partial", next_page=page, error=result["error"])
    except InterruptedError:
        result["cancelled"] = True
        _save(status="cancelled", next_page=page, error="취소됨")
        raise
    except Exception as exc:
        result["error"] = f"봇 대국 동기화 실패: {exc}"
        _save(status="failed", next_page=page, error=result["error"])
    return result
