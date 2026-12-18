"""Stockfish 기준으로 원래 수/최선수/대안 수를 비교하는 순수 로직."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import chess

PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def _material(board: chess.Board, side: chess.Color) -> int:
    return sum(len(board.pieces(pt, side)) * val for pt, val in PIECE_VALUE.items())


def _material_delta(board: chess.Board, side: chess.Color) -> int:
    return _material(board, side) - _material(board, not side)


def _threats(board: chess.Board, side: chess.Color) -> int:
    """side가 공격 중인 상대 논폰 기물 수(간단 위협 지표)."""
    enemy = not side
    n = 0
    for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        for sq in board.pieces(pt, enemy):
            if board.is_attacked_by(side, sq):
                n += 1
    return n


def king_safety(board: chess.Board, side: chess.Color) -> Dict[str, Any]:
    """킹 안전 지표 (#185): 킹 주변 공격받는 칸 수와 폰 방패 수.

    수를 둔 직후 자기 킹은 체크일 수 없으므로, 체크 여부가 아니라 킹 주변
    칸이 상대에게 얼마나 공격받는지와 인접한 자기 폰 수를 센다.
    """
    king = board.king(side)
    if king is None:
        return {"king_square": None, "zone_attacked": 0, "pawn_shield": 0, "in_check": False}
    kf, kr = chess.square_file(king), chess.square_rank(king)
    zone_attacked = 0
    pawn_shield = 0
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            f, r = kf + df, kr + dr
            if not (0 <= f <= 7 and 0 <= r <= 7):
                continue
            sq = chess.square(f, r)
            if board.is_attacked_by(not side, sq):
                zone_attacked += 1
            piece = board.piece_at(sq)
            if piece is not None and piece.color == side and piece.piece_type == chess.PAWN:
                pawn_shield += 1
    return {
        "king_square": chess.square_name(king),
        "zone_attacked": zone_attacked,
        "pawn_shield": pawn_shield,
        "in_check": board.is_check() and board.turn == side,
    }


def _score_for_turn(info: Dict[str, Any], turn: chess.Color) -> float:
    # engine.candidates() returns pawns_white
    pawns_white = float(info.get("pawns_white") or 0.0)
    return pawns_white if turn == chess.WHITE else -pawns_white


def _best_reply(engine: Any, board_after: chess.Board) -> Dict[str, Any]:
    if board_after.is_game_over():
        return {"uci": None, "san": None, "score_after_reply": None}
    info = engine.best_move(board_after) or {}
    best = info.get("best")
    san = info.get("best_san") or (board_after.san(best) if best else None)
    uci = best.uci() if best else None
    reply_board = board_after.copy()
    score_after_reply = None
    if best is not None:
        reply_board.push(best)
        if reply_board.is_checkmate():
            # reply gave mate -> bad for mover
            score_after_reply = -100.0
        elif reply_board.is_game_over():
            score_after_reply = 0.0
        else:
            nxt = engine.best_move(reply_board) or {}
            if nxt:
                score_after_reply = _score_for_turn(nxt, reply_board.turn)
    return {"uci": uci, "san": san, "score_after_reply": score_after_reply}


def _line_for_move(engine: Any, board: chess.Board, move: chess.Move) -> Dict[str, Any]:
    side = board.turn
    after = board.copy()
    san = board.san(move)
    after.push(move)
    reply = _best_reply(engine, after)
    # immediate score approximation from engine on resulting position
    if after.is_game_over():
        if after.is_checkmate():
            eval_after = 100.0
        else:
            eval_after = 0.0
    else:
        nxt = engine.best_move(after)
        eval_after = _score_for_turn(nxt, after.turn)
        # eval_after is for side-to-move in 'after' (opponent), convert to mover perspective
        eval_after = -float(eval_after)
    safety_before = king_safety(board, side)
    safety_after = king_safety(after, side)
    return {
        "uci": move.uci(),
        "san": san,
        "eval": round(float(eval_after), 3),
        "reply_uci": reply["uci"],
        "reply_san": reply["san"],
        "material_delta": _material_delta(after, side),
        "threats": _threats(after, side),
        "opponent_threats": _threats(after, not side),
        "gives_check": after.is_check(),
        "king_safety": safety_after,
        "king_zone_attacked_delta": safety_after["zone_attacked"] - safety_before["zone_attacked"],
        "pawn_shield_delta": safety_after["pawn_shield"] - safety_before["pawn_shield"],
    }


def compare_moves(
    engine: Any,
    fen: str,
    *,
    original_uci: Optional[str] = None,
    alternative_ucis: Optional[List[str]] = None,
    is_cancelled=None,
) -> Dict[str, Any]:
    """원래 수/엔진 최선수/대안 수를 같은 기준으로 비교.

    ``is_cancelled``가 주어지면 각 수 평가 사이에 확인해 취소 시
    InterruptedError를 던진다 (#185 비동기 취소).
    """
    def _check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise InterruptedError("비교가 취소되었습니다.")

    _check_cancelled()
    board = chess.Board(fen)
    side = board.turn
    candidates = engine.candidates(board)
    best = None
    if candidates:
        best_info = candidates[0]
        pv = (best_info.get("info") or {}).get("pv") or []
        if pv:
            best = pv[0]
    # fallback
    if best is None:
        bm = engine.best_move(board)
        best = bm.get("best")

    result: Dict[str, Any] = {
        "fen": fen,
        "turn": "white" if side == chess.WHITE else "black",
        "best": None,
        "original": None,
        "alternatives": [],
    }
    if best is not None:
        _check_cancelled()
        result["best"] = _line_for_move(engine, board, best)

    def _find_move(uci: str) -> Optional[chess.Move]:
        try:
            m = chess.Move.from_uci(uci)
        except ValueError:
            return None
        return m if m in board.legal_moves else None

    if original_uci:
        m = _find_move(original_uci)
        if m is not None:
            _check_cancelled()
            result["original"] = _line_for_move(engine, board, m)

    seen = set()
    for uci in (alternative_ucis or []):
        if uci in seen:
            continue
        seen.add(uci)
        m = _find_move(uci)
        if m is None:
            continue
        _check_cancelled()
        result["alternatives"].append(_line_for_move(engine, board, m))
    _check_cancelled()
    return result
