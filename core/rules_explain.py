"""Explain illegal moves using board facts; never infer an engine verdict."""
from __future__ import annotations

import chess


UNKNOWN_REASON = "이 수는 규칙상 둘 수 없습니다."
PIECE_NAMES = {
    chess.PAWN: "폰", chess.KNIGHT: "나이트", chess.BISHOP: "비숍",
    chess.ROOK: "룩", chess.QUEEN: "퀸", chess.KING: "킹",
}


def _piece_name(board: chess.Board, square: int) -> str:
    piece = board.piece_at(square)
    if piece is None:
        return chess.square_name(square)
    color = "백" if piece.color == chess.WHITE else "흑"
    return f"{color} {PIECE_NAMES[piece.piece_type]} {chess.square_name(square)}"


def _attackers(board: chess.Board, square: int, occupied=None) -> str:
    return ", ".join(_piece_name(board, s) for s in board.attackers(not board.turn, square, occupied))


def explain_castling(board: chess.Board, move: chess.Move) -> str | None:
    """Return a proven reason for standard castling, or None for other/legal moves.

    Chess960 is deliberately left to python-chess's legality check. Removing the
    king from occupancy is necessary when testing attacks along its travel path.
    The caller's board, including history and castling rights, is never changed.
    """
    if board.chess960 or move in board.legal_moves:
        return None
    rank = 0 if board.turn == chess.WHITE else 7
    king = chess.square(4, rank)
    if (move.from_square != king or move.promotion or move.drop
            or move.to_square not in (chess.square(2, rank), chess.square(6, rank))
            or board.piece_at(king) != chess.Piece(chess.KING, board.turn)):
        return None
    kingside = chess.square_file(move.to_square) == 6
    has_right = board.has_kingside_castling_rights if kingside else board.has_queenside_castling_rights
    side = "킹사이드" if kingside else "퀸사이드"
    if not has_right(board.turn):
        return f"{side} 캐슬링 권리가 없습니다. 킹이나 해당 룩이 움직인 뒤에는 되살아나지 않습니다."
    checking = _attackers(board, king)
    if checking:
        return f"{chess.square_name(king)}의 킹이 {checking}에게 체크 중이므로 캐슬링할 수 없습니다."
    path = (5, 6) if kingside else (1, 2, 3)
    blocked = [chess.square(f, rank) for f in path if board.piece_at(chess.square(f, rank))]
    if blocked:
        pieces = ", ".join(_piece_name(board, square) for square in blocked)
        return f"캐슬링 경로가 {pieces} 때문에 막혀 있습니다. 킹과 룩 사이의 칸을 비워야 합니다."
    occupied = board.occupied & ~chess.BB_SQUARES[king]
    transit = chess.square(5 if kingside else 3, rank)
    for square, label in ((transit, "통과"), (move.to_square, "도착")):
        attackers = _attackers(board, square, occupied)
        if attackers:
            return f"{label} 칸 {chess.square_name(square)}이 {attackers}에게 공격받고 있어 캐슬링할 수 없습니다."
    return None


def explain_illegal_move(board: chess.Board, move: chess.Move) -> str:
    """Legal moves have no error; unhandled reasons use an honest fallback."""
    if move in board.legal_moves:
        return ""
    return explain_castling(board, move) or UNKNOWN_REASON
