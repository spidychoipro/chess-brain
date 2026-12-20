"""PGN parsing.

Only the mainline matters here. From each game we pull the moves *I* played
and turn every one of them into a candidate training problem:

    show me the line so far, I type the next move

Because bot games and human games live in different Drive subfolders, every
line carries a ``source`` of ``bot`` or ``human``.
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from typing import Iterator, List, Optional

import chess
import chess.pgn


@dataclass
class UserLine:
    ply: int              # 1-based ply of my move
    fen_before: str       # position right before my move
    san: str              # the move I actually played
    context_sans: str     # readable line leading up to my move
    source: str           # 'bot' | 'human'
    source_game_id: str
    clock_seconds: Optional[float] = None
    phase: str = ""


STANDARD_VARIANTS = {
    "", "standard", "normal", "chess", "classical", "standard chess",
    "normal chess", "regular chess", "orthodox chess", "international chess",
    "from position",
}

# Chess.com API ``rules`` 값과 PGN Variant 표기를 같은 기준으로 본다.
# Event 헤더는 "Live Chess - Chess960"처럼 변종이 섞여 오므로 알려진
# 변종 이름이 들어 있으면 표준 표기가 있어도 변종으로 판정한다.
KNOWN_VARIANTS = {
    "960", "atomic", "bughouse", "chess960", "crazyhouse", "duck",
    "duck chess", "fischer random", "fischer random chess", "giveaway",
    "horde", "king of the hill", "kingofthehill", "no castling",
    "racing kings", "spell chess", "three check", "threecheck",
    "3 check", "3check", "trap door", "trapdoor", "antichess",
    "capture anything", "chaturanga", "fog of war", "sideways pawns",
    "solo chess", "torpedo", "blindfold",
}
_VARIANT_HEADER_KEYS = ("variant", "rules", "gametype", "game type", "variantfamily")


def _normalise_variant(value: object) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[_\-]+", " ", text)
    text = re.sub(r"[^0-9a-z ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _header_items(headers) -> list[tuple[str, str]]:
    try:
        items = headers.items()
    except AttributeError:
        return []
    return [(str(k).strip().lower(), str(v or "").strip()) for k, v in items]


def _nonstandard_header_value(headers) -> str:
    """Variant/Rules/GameType 중 하나라도 비표준이면 그 값을 돌려준다.

    예전 구현은 첫 번째로 찾은 값만 봐서 ``Variant "Standard"`` 뒤에
    ``Rules "atomic"``이 있어도 통과했다 (#188).
    """
    for key, value in _header_items(headers):
        if key not in _VARIANT_HEADER_KEYS or not value:
            continue
        # "Standard, Atomic" 같은 복합 표기도 조각별로 검사한다.
        parts = [part for part in re.split(r"[,;/|]+", value) if part.strip()]
        for part in parts or [value]:
            if _normalise_variant(part) not in STANDARD_VARIANTS:
                return value
    # Chess960 전용 불리언 헤더처럼 키 자체가 변종을 뜻하는 경우.
    for key, value in _header_items(headers):
        if _normalise_variant(key) in KNOWN_VARIANTS and _normalise_variant(value) not in {
            "", "0", "false", "no", "off",
        }:
            return key
    return ""


def _event_variant_value(headers) -> str:
    for key, value in _header_items(headers):
        if key != "event" or not value:
            continue
        normalised = _normalise_variant(value)
        compact = normalised.replace(" ", "")
        for variant in KNOWN_VARIANTS:
            if variant in normalised or variant.replace(" ", "") in compact:
                return value
    return ""


def variant_name(game: chess.pgn.Game) -> str:
    """변종으로 판정된 헤더 값. 표준이면 대표 표기, 없으면 빈 문자열."""
    bad = _nonstandard_header_value(game.headers) or _event_variant_value(game.headers)
    if bad:
        return bad
    for key, value in _header_items(game.headers):
        if key in _VARIANT_HEADER_KEYS and value:
            return value
    return ""


def is_standard_headers(headers) -> bool:
    """헤더 dict만으로 일반 체스인지 판정한다 (기존 DB 정리용)."""
    if _nonstandard_header_value(headers) or _event_variant_value(headers):
        return False
    values = dict(_header_items(headers))
    fen = (values.get("fen") or "").strip()
    setup = _normalise_variant(values.get("setup"))
    if setup in {"1", "true", "yes", "on"} and not fen:
        return False
    if fen:
        try:
            board = chess.Board(fen)
        except Exception:
            return False
        # 기물 배치만 같고 차례/캐슬링/앙파상/수순이 다르면 표준 시작이 아니다.
        # Board.fen()은 잡을 수 없는 앙파상 칸을 지우므로 원본 필드도 본다.
        fields = fen.split()
        if len(fields) >= 6 and fields[:6] != chess.STARTING_FEN.split():
            return False
        if board.fen() != chess.STARTING_FEN or board.ep_square is not None:
            return False
    return True


def is_standard_game(game: chess.pgn.Game) -> bool:
    """일반 체스만 True. 변종/사용자 시작 배치는 분석에서 제외한다."""
    if not is_standard_headers(game.headers):
        return False
    # FEN 헤더가 없어도 파서가 만든 시작 국면이 표준과 다르면 제외한다.
    try:
        return game.board().fen() == chess.STARTING_FEN
    except Exception:
        return False


def legacy_game_id(game: chess.pgn.Game) -> str:
    """Stable id so re-scans don't duplicate games."""
    h = game.headers
    link = h.get("Link", "") or h.get("Site", "")
    key = "|".join(
        [
            link,
            h.get("Date", ""),
            h.get("Round", ""),
            h.get("White", ""),
            h.get("Black", ""),
            h.get("Result", ""),
        ]
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def chesscom_id_from_headers(headers) -> str:
    """Link/Site의 Chess.com 숫자 대국 ID (종류 무관, 없으면 '')."""
    h = dict(headers)
    m = re.search(r"chess\.com/game/[a-z]+/(\d+)",
                  str(h.get("Link") or h.get("Site") or "").lower())
    return m.group(1) if m else ""


def game_id(game: chess.pgn.Game) -> str:
    # Keep existing chess.com IDs; generic Site headers do not identify a game.
    link = game.headers.get("Link", "")
    site = game.headers.get("Site", "")
    if link or "/game/" in site.lower():
        return legacy_game_id(game)
    content = "|".join((legacy_game_id(game), game.board().fen(),
                        " ".join(m.uci() for m in game.mainline_moves())))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]


def game_id_from_headers(headers) -> Optional[str]:
    """헤더만으로 game_id를 확정할 수 있으면 돌려준다 (#209 빠른 건너뛰기).

    Chess.com Link가 있으면 game_id가 헤더만으로 정해진다. 없으면 본문
    내용까지 봐야 하므로 None을 돌려 전체 파싱으로 넘긴다. 전체 파싱 시
    채워지는 기본 헤더(Date/Round/Result 등)를 똑같이 적용해야 같은 ID가 된다.
    """
    h = dict(headers)
    link = h.get("Link", "") or ""
    site = h.get("Site", "") or ""
    if not link and "/game/" not in site.lower():
        return None
    key = "|".join([
        link or site,
        h.get("Date", "????.??.??"),
        h.get("Round", "?"),
        h.get("White", "?"),
        h.get("Black", "?"),
        h.get("Result", "*"),
    ])
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def user_color(
    game: chess.pgn.Game,
    username: str = "",
    fallback: str = "white",
) -> chess.Color:
    """Figure out which side I was playing."""
    if username:
        name = username.strip().lower()
        white = (game.headers.get("White") or "").strip().lower()
        black = (game.headers.get("Black") or "").strip().lower()
        if name and name == white:
            return chess.WHITE
        if name and name == black:
            return chess.BLACK
        raise ValueError(f"PGN에 설정한 아이디 '{username.strip()}'가 없습니다. 내 계정을 확인하세요.")
    return chess.WHITE if fallback.lower().startswith("w") else chess.BLACK


def san_line(sans: List[str], start_ply: int = 1) -> str:
    """Render a list of SAN tokens as ``1. e4 e5 2. Nf3`` style text."""
    parts: List[str] = []
    ply = start_ply
    for san in sans:
        if ply % 2 == 1:
            parts.append(f"{(ply + 1) // 2}. {san}")
        else:
            if ply == start_ply:
                parts.append(f"{ply // 2}... {san}")
            else:
                parts.append(san)
        ply += 1
    return " ".join(parts)


def iter_games(pgn_text: str) -> Iterator[chess.pgn.Game]:
    stream = io.StringIO(pgn_text)
    while True:
        game = chess.pgn.read_game(stream)
        if game is None:
            return
        if game.errors and is_standard_game(game):
            raise ValueError(f"잘못된 PGN: {game.errors[0]}")
        yield game


def _clock_seconds(comment: str):
    m = re.search(r"\[%clk\s+(\d+):(\d{2}):(\d{2}(?:\.\d+)?)\]", comment or "")
    return int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3)) if m else None


def _phase(board: chess.Board) -> str:
    pieces = sum(len(board.pieces(pt, c)) for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT) for c in (chess.WHITE, chess.BLACK))
    queens = sum(len(board.pieces(chess.QUEEN, c)) for c in (chess.WHITE, chess.BLACK))
    if pieces <= 6 or queens == 0 and pieces <= 10:
        return "endgame"
    return "opening" if board.fullmove_number <= 10 else "middlegame"


def extract_user_lines(
    game: chess.pgn.Game,
    source: str,
    username: str = "",
    fallback_color: str = "white",
    max_context_ply: int = 12,
    min_ply: int = 1,
    game_id_value: Optional[str] = None,
) -> List[UserLine]:
    """Every move I made, with the readable line leading up to it."""
    colour = user_color(game, username, fallback_color)
    # 호출자가 이미 계산한 ID를 재사용한다 (#203). game_id()는 링크 없는
    # 게임에서 전체 메인라인을 다시 순회하므로 게임당 한 번이면 충분하다.
    gid = game_id_value if game_id_value is not None else game_id(game)

    board = game.board()
    sans: List[str] = []
    out: List[UserLine] = []
    ply = 0

    for node in game.mainline():
        move = node.move
        ply += 1
        i_am_to_move = board.turn == colour
        san = board.san(move)
        sans.append(san)

        if i_am_to_move and ply >= min_ply:
            # FEN은 내 수에서만 필요하다. 상대 수마다 만들지 않는다 (#203).
            fen_before = board.fen()
            start = max(1, ply - max_context_ply)
            context = san_line(sans[start - 1 : ply - 1], start_ply=start)
            out.append(
                UserLine(
                    ply=ply,
                    fen_before=fen_before,
                    san=san,
                    context_sans=context,
                    source=source,
                    source_game_id=gid,
                    clock_seconds=_clock_seconds(node.comment),
                    phase=_phase(board),
                )
            )

        board.push(move)

    return out


def parse_pgn(
    pgn_text: str,
    source: str,
    username: str = "",
    fallback_color: str = "white",
    sync_game_ids: bool = True,
    on_game=None,
) -> List[UserLine]:
    """Parse a whole PGN file into user lines.

    ``on_game(game)`` is called for each game so callers can record it in the
    games table for dedupe.
    """
    lines: List[UserLine] = []
    for game in iter_games(pgn_text):
        if not is_standard_game(game):
            continue
        if not game.headers.get("Result"):
            game.headers["Result"] = "*"
        if on_game is not None:
            on_game(game)
        lines.extend(
            extract_user_lines(
                game,
                source=source,
                username=username,
                fallback_color=fallback_color,
            )
        )
    return lines
