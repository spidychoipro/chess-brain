"""Decision-level tactical opportunity detectors (pure board math).

A "decision" is one move at one position. These helpers answer whether the
side to move had a hanging-piece or fork opportunity available there, using
only the FEN and the move that was actually played. No engine is re-run, so
this works offline and on old decisions cheaply.

The result can be turned into labels for the ``decision_labels`` table via
:func:`opportunity_labels`.
"""
from __future__ import annotations

from typing import Any, Dict, List

import chess

PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def hanging_piece_opportunities(board: chess.Board, side: chess.Color) -> List[chess.Square]:
    """상대의 방어 안 된 논폰 기물 중 ``side``가 지금 공격 중인 칸."""
    enemy = not side
    out: List[chess.Square] = []
    for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        for sq in board.pieces(piece_type, enemy):
            if board.is_attacked_by(side, sq) and not board.is_attacked_by(enemy, sq):
                out.append(sq)
    return out


def _is_fork_square(board: chess.Board, sq: chess.Square, side: chess.Color) -> bool:
    """``sq``의 기물이 왕+중기물 또는 중기물 2개를 동시에 노리는지."""
    enemy = not side
    king = False
    valuable = 0
    for target_sq in board.attacks(sq):
        target = board.piece_at(target_sq)
        if not target or target.color != enemy:
            continue
        if target.piece_type == chess.KING:
            king = True
        elif PIECE_VALUE[target.piece_type] >= 3:
            valuable += 1
    return (king and valuable >= 1) or valuable >= 2


def fork_opportunities(board: chess.Board, side: chess.Color) -> List[chess.Square]:
    """``side``의 합법 수를 둔 뒤 도착 칸이 포크가 되는 칸 목록."""
    out = set()
    for move in board.legal_moves:
        nxt = board.copy()
        nxt.push(move)
        piece = nxt.piece_at(move.to_square)
        if not piece or piece.color != side:
            continue
        if _is_fork_square(nxt, move.to_square, side):
            out.add(move.to_square)
    return sorted(out)


def detect(fen: str, played_uci: str = "") -> Dict[str, Any]:
    """한 의사결정의 기회 유무와, 실제 수가 기회를 잡았는지 판정."""
    board = chess.Board(fen)
    side = board.turn
    hanging = hanging_piece_opportunities(board, side)
    forks = fork_opportunities(board, side)

    took_hanging = False
    took_fork = False
    if played_uci:
        try:
            move = chess.Move.from_uci(played_uci)
        except ValueError:
            move = None
        if move is not None and move in board.legal_moves:
            took_hanging = move.to_square in hanging
            took_fork = move.to_square in forks

    return {
        "hanging": bool(hanging),
        "hanging_squares": [chess.square_name(s) for s in hanging],
        "fork": bool(forks),
        "fork_squares": [chess.square_name(s) for s in forks],
        "took_hanging": took_hanging,
        "took_fork": took_fork,
    }


def opportunity_labels(fen: str, played_uci: str = "") -> List[Dict[str, Any]]:
    """decision_labels 테이블에 넣을 수 있는 라벨 목록으로 변환."""
    result = detect(fen, played_uci)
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
    return labels
