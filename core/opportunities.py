"""Decision-level tactical opportunity detectors (pure board math).

A "decision" is one move at one position. These helpers answer whether the
side to move had a hanging-piece or fork opportunity available there, using
only the FEN and the move that was actually played. No engine is re-run, so
this works offline and on old decisions cheaply.

The result can be turned into labels for the ``decision_labels`` table via
:func:`opportunity_labels`.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import chess
from functools import lru_cache

PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def _real_attacks(board: chess.Board, sq: chess.Square, side: chess.Color):
    """핀된 기물의 유사합법 공격을 제외한 실제 위협 칸 (#190).

    절대 핀된 슬라이딩 기물은 핀 라인 위 칸만 실제로 노릴 수 있고,
    핀된 나이트 등은 라인 밖 칸을 잡을 수 없다.
    """
    attacks = board.attacks(sq)
    if board.is_pinned(side, sq):
        attacks = attacks & board.pin(side, sq)
    return attacks


def hanging_piece_opportunities(board: chess.Board, side: chess.Color, moves=None) -> List[chess.Square]:
    """합법 캡처로 공짜로 잡을 수 있는 상대 논폰 기물 칸 (#190).

    유사합법 공격이 아니라 합법 수 기준이다: 핀된 공격자의 캡처,
    체크를 해소하지 못하는 캡처는 기회로 세지 않고, 방어자도 합법
    재캡처가 있을 때만 방어로 인정한다(핀된 방어자는 방어 아님).
    차례가 ``side``가 아니면 합법 수를 만들 수 없으므로 빈 목록.
    """
    if board.turn != side:
        return []
    enemy = not side
    # 합법 캡처를 도착 칸별로 한 번만 모은다. 예전에는 대상 기물마다
    # legal_moves 전체를 다시 생성했다 (#203).
    captures_by_target: Dict[chess.Square, List[chess.Move]] = {}
    for move in (moves if moves is not None else board.legal_moves):
        if board.is_capture(move):
            captures_by_target.setdefault(move.to_square, []).append(move)
    out: List[chess.Square] = []
    for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        for sq in board.pieces(piece_type, enemy):
            for move in captures_by_target.get(sq, ()):
                board.push(move)
                try:
                    recapturable = any(
                        m.to_square == sq and board.is_capture(m)
                        for m in board.legal_moves
                    )
                finally:
                    board.pop()
                if not recapturable:
                    out.append(sq)
                    break
    return out


def pin_opportunities(board: chess.Board, side: chess.Color) -> List[chess.Square]:
    """킹에 절대 핀된 상대 논폰 기물 칸 — 핀을 활용할 기회 (#190)."""
    enemy = not side
    return sorted(
        sq
        for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
        for sq in board.pieces(piece_type, enemy)
        if board.is_pinned(enemy, sq)
    )


def _is_fork_square(board: chess.Board, sq: chess.Square, side: chess.Color) -> bool:
    """``sq``의 기물이 왕+중기물 또는 중기물 2개를 동시에 노리는지."""
    enemy = not side
    king = False
    valuable = 0
    for target_sq in _real_attacks(board, sq, side):
        target = board.piece_at(target_sq)
        if not target or target.color != enemy:
            continue
        if target.piece_type == chess.KING:
            king = True
        elif PIECE_VALUE[target.piece_type] >= 3:
            valuable += 1
    return (king and valuable >= 1) or valuable >= 2


def fork_opportunities(board: chess.Board, side: chess.Color, moves=None) -> List[chess.Square]:
    """``side``의 합법 수를 둔 뒤 도착 칸이 포크가 되는 칸 목록."""
    out = set()
    for move in (moves if moves is not None else board.legal_moves):
        # 수마다 보드를 복사하지 않고 push/pop으로 되돌린다 (#203).
        board.push(move)
        try:
            piece = board.piece_at(move.to_square)
            if piece and piece.color == side and _is_fork_square(board, move.to_square, side):
                out.add(move.to_square)
        finally:
            board.pop()
    return sorted(out)


def capture_opportunities(board: chess.Board, side: chess.Color, moves=None) -> List[Dict[str, Any]]:
    """``side``가 지금 둘 수 있는 합법 캡처 중 기물 이득(gain>0)이 있는 수들.

    값은 잡힌 기물 가치에서 잡는 기물 가치를 뺀 것. 엔진 없이 보드만으로
    계산하므로 이후 recapture 같은 2수 전술은 반영하지 않는다.
    """
    out: List[Dict[str, Any]] = []
    for move in (moves if moves is not None else board.legal_moves):
        if not board.is_capture(move):
            continue
        attacker = board.piece_at(move.from_square)
        if not attacker:
            continue
        if board.is_en_passant(move):
            victim_type = chess.PAWN
            victim_sq = chess.square(
                chess.square_file(move.to_square),
                chess.square_rank(move.to_square) + (1 if side == chess.WHITE else -1),
            )
        else:
            victim = board.piece_at(move.to_square)
            if not victim:
                continue
            victim_type = victim.piece_type
            victim_sq = move.to_square
        gain = PIECE_VALUE[victim_type] - PIECE_VALUE[attacker.piece_type]
        if gain <= 0:
            continue
        out.append({
            "uci": move.uci(),
            "from": chess.square_name(move.from_square),
            "to": chess.square_name(victim_sq),
            "captured": _piece_name(victim_type),
            "gain": gain,
        })
    return out


def _piece_name(piece_type: chess.PieceType) -> str:
    return {
        chess.PAWN: "pawn",
        chess.KNIGHT: "knight",
        chess.BISHOP: "bishop",
        chess.ROOK: "rook",
        chess.QUEEN: "queen",
        chess.KING: "king",
    }.get(piece_type, "piece")


def detect(fen: str, played_uci: str = "") -> Dict[str, Any]:
    """한 의사결정의 기회 유무와, 실제 수가 기회를 잡았는지 판정."""
    return _detect_board(chess.Board(fen), played_uci)


def _detect_board(board: chess.Board, played_uci: str = "") -> Dict[str, Any]:
    side = board.turn
    # 합법 수 목록을 한 번만 만들어 탐지기들이 공유한다 (#203).
    moves = list(board.legal_moves)
    hanging = hanging_piece_opportunities(board, side, moves)
    forks = fork_opportunities(board, side, moves)
    captures = capture_opportunities(board, side, moves)
    pins = pin_opportunities(board, side)

    took_hanging = False
    took_fork = False
    took_capture = False
    took_pin = False
    if played_uci:
        try:
            move = chess.Move.from_uci(played_uci)
        except ValueError:
            move = None
        if move is not None and move in moves:
            took_hanging = move.to_square in hanging
            took_fork = move.to_square in forks
            took_capture = any(c["uci"] == played_uci for c in captures)
            took_pin = move.to_square in pins

    return {
        "hanging": bool(hanging),
        "hanging_squares": [chess.square_name(s) for s in hanging],
        "fork": bool(forks),
        "fork_squares": [chess.square_name(s) for s in forks],
        "capture": bool(captures),
        "captures": captures,
        "took_capture": took_capture,
        "missed_capture": bool(captures) and not took_capture,
        "took_hanging": took_hanging,
        "took_fork": took_fork,
        "pin": bool(pins),
        "pin_squares": [chess.square_name(s) for s in pins],
        "took_pin": took_pin,
    }


def back_rank_risk(board: chess.Board, side: chess.Color) -> bool:
    """왕이 끝 랭크에 있고 앞 폰 방어가 없는데 상대 중기물이 있는지."""
    ksq = board.king(side)
    if ksq is None or chess.square_rank(ksq) not in (0, 7):
        return False
    enemy = not side
    if not (board.pieces(chess.ROOK, enemy) or board.pieces(chess.QUEEN, enemy)):
        return False
    rank = chess.square_rank(ksq)
    step = 1 if rank == 0 else -1
    f = chess.square_file(ksq)
    for ff in (f - 1, f, f + 1):
        if 0 <= ff < 8:
            piece = board.piece_at(chess.square(ff, rank + step))
            if piece and piece.color == side and piece.piece_type == chess.PAWN:
                return False
    return True


def _mate_in_one(board: chess.Board, side: chess.Color) -> bool:
    """``side``가 (지금 차례라면) 한 수로 메이트를 줄 수 있는지."""
    # 차례가 이미 side면 복사 없이 push/pop으로 검사한다 (#203).
    test = board if board.turn == side else board.copy(stack=False)
    test.turn = side
    for move in list(test.legal_moves):
        # 메이트는 체크인 수만 가능하다 (#213: 전수 is_checkmate 회피).
        if not test.gives_check(move):
            continue
        test.push(move)
        mate = test.is_checkmate()
        test.pop()
        if mate:
            return True
    return False


def king_threats(board: chess.Board, side: chess.Color) -> frozenset:
    """``side`` 관점에서 국면에 있는 킹 안전 위협/기회 키 집합.

    ``back_rank``/``in_check``는 side가 받는 위협, ``mate_in_one``은 side가
    가진 기회다. 턴을 바꿔도 같은 side 기준으로 비교할 수 있게 한다.
    """
    out = set()
    if back_rank_risk(board, side):
        out.add("back_rank")
    if board.is_check() and board.turn == side:
        out.add("in_check")
    if _mate_in_one(board, side):
        out.add("mate_in_one")
    return frozenset(out)


def new_king_threats(fen_before: str, played_uci: str = "") -> Dict[str, Any]:
    """``played_uci``로 새로 생긴 위협만 골라낸다. 원래 있던 건 제외."""
    return _new_king_threats_board(chess.Board(fen_before), played_uci)


def _new_king_threats_board(before: chess.Board, played_uci: str = "") -> Dict[str, Any]:
    side = before.turn
    before_set = _king_threats_cached(before.fen(), side)
    after = before.copy(stack=False)
    if played_uci:
        try:
            move = chess.Move.from_uci(played_uci)
        except ValueError:
            move = None
        if move is not None and after.is_legal(move):
            after.push(move)

    after_set = _king_threats_cached(after.fen(), side)
    new = after_set - before_set
    return {
        "before": sorted(before_set),
        "after": sorted(after_set),
        "new": sorted(new),
        "back_rank_new": "back_rank" in new,
        "in_check_new": "in_check" in new,
        "mate_in_one_new": "mate_in_one" in new,
    }


def opportunity_labels(fen: str, played_uci: str = "") -> List[Dict[str, Any]]:
    """decision_labels 테이블에 넣을 수 있는 라벨 목록으로 변환."""
    return _opportunity_labels_board(chess.Board(fen), played_uci)


@lru_cache(maxsize=8192)
def _detect_cached(fen: str, played_uci: str):
    # 오프닝 국면은 대국마다 반복된다 (#213).
    return _detect_board(chess.Board(fen), played_uci)


@lru_cache(maxsize=8192)
def _king_threats_cached(fen: str, side: bool):
    return king_threats(chess.Board(fen), side)


def _opportunity_labels_board(board: chess.Board, played_uci: str = "") -> List[Dict[str, Any]]:
    # FEN 파싱을 탐지/위협 판정마다 반복하지 않는다 (#203).
    result = dict(_detect_cached(board.fen(), played_uci))
    labels: List[Dict[str, Any]] = []
    if result["hanging"]:
        labels.append({
            "label_type": "opportunity",
            "label_key": "hanging_piece",
            "confidence": 1.0 if result["took_hanging"] else 0.8,
            "source": "board",
        })
    if result["fork"]:
        labels.append({
            "label_type": "opportunity",
            "label_key": "fork",
            "confidence": 1.0 if result["took_fork"] else 0.8,
            "source": "board",
        })
    if result["capture"]:
        labels.append({"label_type": "opportunity", "label_key": "capture", "confidence": 1.0, "source": "board"})
    if result["pin"]:
        labels.append({
            "label_type": "opportunity",
            "label_key": "pin",
            "confidence": 1.0 if result["took_pin"] else 0.8,
            "source": "board",
        })
    # 킹 위협(back_rank/in_check)은 착수 전후 차이로만 판정한다 (#190):
    # 원래 있던 위협을 이번 수 탓으로 세지 않는다. mate_in_one은 착수 전
    # 국면에 있던 '기회'이므로 착수 전 존재로 라벨링한다.
    threats = _new_king_threats_board(board, played_uci)
    for key in threats["new"]:
        if key in ("back_rank", "in_check"):
            labels.append({"label_type": "opportunity", "label_key": key, "confidence": 1.0, "source": "board"})
    if "mate_in_one" in threats["before"] or "mate_in_one" in threats["new"]:
        labels.append({"label_type": "opportunity", "label_key": "mate_in_one", "confidence": 1.0, "source": "board"})
    if result["missed_capture"]:
        labels.append({
            "label_type": "outcome",
            "label_key": "missed_capture",
            "confidence": 1.0,
            "source": "board",
        })
    return labels


def backfill_decision_labels(game_id: Optional[str] = None, limit: Optional[int] = None) -> int:
    """Persist board opportunities once, including old/already analysed games."""
    from core import db
    conn = db.connect()
    try:
        # #213: 시작 시에는 최근 것부터 제한해 처리한다. 나머지는 다음
        # 시작/가져오기에서 이어서 채워지며 앱 시작을 막지 않는다.
        sql = "SELECT * FROM decisions WHERE opportunity_scanned=0"
        params = []
        if game_id is not None:
            sql += " AND game_id=?"; params.append(game_id)
        sql += " ORDER BY created_at DESC, id DESC"
        if limit:
            sql += " LIMIT ?"; params.append(int(limit))
        rows = conn.execute(sql, params).fetchall()
        count = 0
        for row in rows:
            try:
                board = chess.Board(row["fen_before"])
                move = board.parse_san(row["move_san"])
                labels = _opportunity_labels_board(board, move.uci())
                phase = "opening" if row["ply"] <= 20 else (
                    "endgame" if sum(len(board.pieces(pt, color)) * value
                        for pt, value in PIECE_VALUE.items() if pt not in (chess.KING, chess.PAWN)
                        for color in (chess.WHITE, chess.BLACK)) <= 13 else "middlegame")
                labels.append({"label_type": "context", "label_key": phase, "confidence": 1.0})
                if board.is_check():
                    labels.append({"label_type": "process", "label_key": "check_response", "confidence": 1.0})
            except ValueError:
                labels = []
            for label in labels:
                conn.execute("""INSERT OR IGNORE INTO decision_labels
                    (decision_id, label_type, label_key, confidence, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (row["id"], label["label_type"], label["label_key"], label["confidence"], "board", row["created_at"]))
            conn.execute("UPDATE decisions SET opportunity_scanned=1 WHERE id=?", (row["id"],))
            count += 1
        conn.commit()
        return count
    finally:
        conn.close()


def analyze_capture_decision(game_id: str, ply: int) -> Optional[int]:
    """의사결정 하나의 캡처 기회를 라벨로 저장하고 decision_id를 돌려준다.

    decisions 테이블의 ``fen_before``/``move_san``만으로 판정하므로 엔진을
    다시 돌리지 않는다. 손실 정보(mistakes.loss)와 같은 decision_id로
    묶을 수 있게 id를 반환한다. 의사결정이 없으면 None.
    """
    from core import db

    decision = db.get_decision(game_id, ply)
    if not decision:
        return None

    fen = decision.get("fen_before") or ""
    played_uci = ""
    try:
        board = chess.Board(fen)
        played_uci = board.parse_san(decision.get("move_san") or "").uci()
    except (ValueError, AssertionError, KeyError):
        played_uci = ""

    result = detect(fen, played_uci)
    decision_id = int(decision["id"])
    if result["capture"]:
        db.add_decision_label(decision_id, "opportunity", "capture", 1.0, "board")
    if result["missed_capture"]:
        db.add_decision_label(decision_id, "outcome", "missed_capture", 1.0, "board")
    return decision_id
