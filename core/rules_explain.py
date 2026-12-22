"""Explain illegal moves using board facts; never infer an engine verdict."""
from __future__ import annotations

import chess


UNKNOWN_REASON = "[규칙] 이 수는 규칙상 둘 수 없습니다."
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


def _attackers(board: chess.Board, square: int, occupied=None, *, color=None) -> str:
    attacker_color = not board.turn if color is None else color
    return ", ".join(_piece_name(board, s) for s in board.attackers(attacker_color, square, occupied))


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
        rook_sq = chess.square(7 if kingside else 0, rank)
        if board.piece_at(rook_sq) != chess.Piece(chess.ROOK, board.turn):
            return (f"{chess.square_name(rook_sq)}에 캐슬링할 룩이 없고 {side} 캐슬링 권리도 없습니다. "
                    "룩이 잡혔거나 이미 움직였을 수 있어 원인은 단정할 수 없습니다.")
        return (f"{side} 캐슬링 권리가 없습니다. 예전에 킹이나 해당 룩이 움직였을 수 있으며, "
                "한 번 잃은 권리는 되살아나지 않습니다.")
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


def explain_king_safety(board: chess.Board, move: chess.Move) -> str | None:
    """Only simulate geometrically valid moves, so an invented move is no proof."""
    if move in board.legal_moves or not board.is_pseudo_legal(move):
        return None
    color = board.turn
    after = board.copy(stack=False)
    after.push(move)
    king = after.king(color)
    if king is None:
        return None
    attackers = _attackers(after, king, color=not color)
    if not attackers:
        return None
    square = chess.square_name(king)
    if (board.is_pinned(color, move.from_square)
            and move.to_square not in board.pin(color, move.from_square)):
        piece = _piece_name(board, move.from_square)
        return (f"{piece}은 뒤의 킹 {square}을 가리는 핀에 걸려 있습니다. 움직이면 {attackers}의 체크에 노출됩니다. "
                "킹이 체크 상태로 남는 수는 규칙상 둘 수 없어요. 공격선을 막은 채로만 움직일 수 있어요.")
    if board.piece_type_at(move.from_square) == chess.KING:
        return (f"킹이 이동할 {square} 칸은 {attackers}에게 공격받고 있습니다. 킹을 체크에 놓을 수 없습니다. "
                "그대로 두면 상대가 다음 수에 킹을 잡을 수 있는 자리라서, 그런 이동 자체가 금지예요. 공격받지 않는 칸으로 피해야 해요.")
    if board.is_check():
        return (f"이 수는 체크를 해소하지 못합니다. 킹 {square}이 {attackers}에게 공격받습니다. "
                "체크를 받았으면 킹을 옮기거나, 공격을 막거나, 공격 기물을 잡아서 체크부터 없애야 해요.")
    return (f"이 수를 두면 킹 {square}이 {attackers}의 체크에 노출됩니다. "
                "킹이 체크 상태로 남는 수는 규칙상 둘 수 없어요.")


def explain_en_passant(board: chess.Board, move: chess.Move) -> str | None:
    piece = board.piece_at(move.from_square)
    if piece != chess.Piece(chess.PAWN, board.turn):
        return None
    start_rank = 4 if board.turn == chess.WHITE else 3
    direction = 1 if board.turn == chess.WHITE else -1
    if (chess.square_rank(move.from_square) != start_rank
            or chess.square_rank(move.to_square) != start_rank + direction
            or abs(chess.square_file(move.to_square) - chess.square_file(move.from_square)) != 1
            or board.piece_at(move.to_square)):
        return None
    adjacent = chess.square(chess.square_file(move.to_square), start_rank)
    if board.piece_at(adjacent) != chess.Piece(chess.PAWN, not board.turn):
        return None
    if board.ep_square != move.to_square:
        return f"지금은 {chess.square_name(move.to_square)} 칸으로 앙파상할 권리가 없습니다. 상대 폰이 두 칸 전진한 바로 다음 수에만 가능합니다."
    reason = explain_king_safety(board, move)
    if reason:
        return "앙파상할 수 없습니다. " + reason
    return None


def explain_blocked_move(board: chess.Board, move: chess.Move) -> str | None:
    if not move or move.drop or move.from_square == move.to_square:
        return None
    piece = board.piece_at(move.from_square)
    if piece is None:
        return f"{chess.square_name(move.from_square)} 칸에는 움직일 기물이 없습니다."
    if piece.color != board.turn:
        color = "백" if board.turn == chess.WHITE else "흑"
        return f"지금은 {color} 차례입니다. 상대 기물을 움직일 수 없습니다."
    target = board.piece_at(move.to_square)
    if target is not None and target.color == piece.color:
        return f"도착 칸 {chess.square_name(move.to_square)}에 자기 기물({_piece_name(board, move.to_square)})이 있습니다."
    dx = chess.square_file(move.to_square) - chess.square_file(move.from_square)
    dy = chess.square_rank(move.to_square) - chess.square_rank(move.from_square)
    sliding = ((piece.piece_type in (chess.ROOK, chess.QUEEN) and (dx == 0 or dy == 0))
        or (piece.piece_type in (chess.BISHOP, chess.QUEEN) and abs(dx) == abs(dy)))
    pawn_forward = piece.piece_type == chess.PAWN and dx == 0 and dy in (
        (1, 2) if piece.color == chess.WHITE else (-1, -2))
    if sliding or pawn_forward:
        blockers = chess.SquareSet(chess.between(move.from_square, move.to_square) & board.occupied)
        if blockers:
            square = min(blockers, key=lambda s: chess.square_distance(move.from_square, s))
            return f"이동 경로가 {_piece_name(board, square)} 때문에 막혀 있습니다. 기물을 뛰어넘을 수 없습니다."
    if pawn_forward and target:
        return f"폰의 전진 칸 {chess.square_name(move.to_square)}에 {_piece_name(board, move.to_square)}이 있습니다. 폰은 앞으로 기물을 잡을 수 없습니다."
    return None


def explain_move_geometry(board: chess.Board, move: chess.Move) -> str | None:
    """Explain a move whose shape itself breaks the piece's movement rule (#186)."""
    if not move or move.drop:
        return None
    piece = board.piece_at(move.from_square)
    if piece is None or piece.color != board.turn:
        return None  # explain_blocked_move covers empty/opponent squares
    name = _piece_name(board, move.from_square)
    dest = chess.square_name(move.to_square)
    dx = chess.square_file(move.to_square) - chess.square_file(move.from_square)
    dy = chess.square_rank(move.to_square) - chess.square_rank(move.from_square)
    if dx == 0 and dy == 0:
        return f"{name}을 제자리({dest})에 둘 수는 없습니다. 다른 칸을 골라야 합니다."
    # Promotion shape errors are movement-rule errors too.
    last_rank = 7 if piece.color == chess.WHITE else 0
    if move.promotion:
        if piece.piece_type != chess.PAWN:
            return f"{name}은 승격할 수 없습니다. 승격은 폰이 마지막 줄에 닿을 때만 가능합니다."
        if chess.square_rank(move.to_square) != last_rank:
            return f"폰 승격은 마지막 줄에서만 가능합니다. {dest} 칸에서는 승격할 수 없습니다."
        if move.promotion not in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT):
            return "폰은 퀸·룩·비숍·나이트 중 하나로만 승격할 수 있습니다."
    elif piece.piece_type == chess.PAWN and chess.square_rank(move.to_square) == last_rank and abs(dx) <= 1:
        direction = 1 if piece.color == chess.WHITE else -1
        if dy == direction:
            return f"폰이 마지막 줄({dest})에 닿으면 퀸·룩·비숍·나이트 중 하나로 승격해야 합니다."
    pt = piece.piece_type
    if pt == chess.KNIGHT:
        if sorted((abs(dx), abs(dy))) != [1, 2]:
            return f"{name}은 L자(한 방향 2칸, 직각 방향 1칸)로만 움직입니다. {dest} 칸은 그 모양이 아닙니다."
    elif pt == chess.BISHOP:
        if abs(dx) != abs(dy):
            return f"{name}은 대각선으로만 움직입니다. {dest} 칸은 대각선 방향이 아닙니다."
    elif pt == chess.ROOK:
        if dx != 0 and dy != 0:
            return f"{name}은 가로·세로로만 움직입니다. {dest} 칸은 직선 방향이 아닙니다."
    elif pt == chess.QUEEN:
        if dx != 0 and dy != 0 and abs(dx) != abs(dy):
            return f"{name}은 가로·세로·대각선으로만 움직입니다. {dest} 칸은 그 어느 방향도 아닙니다."
    elif pt == chess.KING:
        if max(abs(dx), abs(dy)) > 1:
            return (f"{name}은 한 칸씩만 움직입니다. {dest} 칸은 너무 멉니다. "
                    "캐슬링은 킹이 룩 쪽으로 두 칸 이동하는 특별한 수입니다.")
    elif pt == chess.PAWN:
        direction = 1 if piece.color == chess.WHITE else -1
        forward = "위쪽" if piece.color == chess.WHITE else "아래쪽"
        start_rank = 1 if piece.color == chess.WHITE else 6
        target = board.piece_at(move.to_square)
        if dy == 0:
            return f"{name}은 옆으로 움직일 수 없습니다. 폰은 {forward}으로만 전진합니다."
        if dy * direction < 0:
            return f"{name}은 뒤로 움직일 수 없습니다. 폰은 {forward}으로만 전진합니다."
        if dx == 0:
            if abs(dy) > 2:
                return f"{name}은 한 번에 최대 두 칸까지만 전진할 수 있습니다. {dest} 칸은 너무 멉니다."
            if abs(dy) == 2 and chess.square_rank(move.from_square) != start_rank:
                return f"{name}은 이미 출발 칸을 떠나 한 칸씩만 전진할 수 있습니다. 두 칸 전진은 첫 수에만 가능합니다."
        elif abs(dx) == 1 and dy == direction:
            if target is None:
                return (f"{name}은 대각선으로는 상대 기물을 잡을 때만 움직입니다. "
                        f"{dest} 칸에는 잡을 기물이 없습니다.")
        else:
            return (f"{name}은 앞으로 한 칸(첫 수에는 두 칸) 전진하거나, "
                    f"대각선 앞 한 칸의 상대 기물을 잡을 때만 움직입니다. {dest} 칸으로는 갈 수 없습니다.")
    return None


_PIECE_VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
                chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}


def explain_relative_pin(board: chess.Board, move: chess.Move) -> str | None:
    """Warn about a *legal* move that uncovers an attack on a valuable piece (#186).

    A relative pin (piece shielding a queen/rook from a slider) does not make
    the move illegal, so this is separate from explain_illegal_move: it states
    only the proven exposure, never that the piece will be lost (it may be
    defended or the trade may be fine).
    """
    if not move or move.drop or move not in board.legal_moves:
        return None
    piece = board.piece_at(move.from_square)
    if piece is None or piece.piece_type == chess.KING:
        return None
    color = piece.color
    f0, r0 = chess.square_file(move.from_square), chess.square_rank(move.from_square)
    for df, dr in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        diagonal = df != 0 and dr != 0
        # First piece beyond the moving piece: the shielded valuable piece.
        shielded = None
        f, r = f0 + df, r0 + dr
        while 0 <= f <= 7 and 0 <= r <= 7:
            sq = chess.square(f, r)
            occupant = board.piece_at(sq)
            if occupant is not None:
                if (occupant.color == color and occupant.piece_type in (chess.QUEEN, chess.ROOK)
                        and _PIECE_VALUE[occupant.piece_type] > _PIECE_VALUE[piece.piece_type]):
                    shielded = sq
                break
            f, r = f + df, r + dr
        if shielded is None:
            continue
        # First piece the other way: an enemy slider aiming along this line.
        attacker = None
        f, r = f0 - df, r0 - dr
        while 0 <= f <= 7 and 0 <= r <= 7:
            sq = chess.square(f, r)
            occupant = board.piece_at(sq)
            if occupant is not None:
                sliders = (chess.BISHOP, chess.QUEEN) if diagonal else (chess.ROOK, chess.QUEEN)
                if occupant.color != color and occupant.piece_type in sliders:
                    attacker = sq
                break
            f, r = f - df, r - dr
        if attacker is None or move.to_square == attacker:
            continue
        # Staying on the pin line (between attacker and shielded) keeps cover.
        if move.to_square in chess.SquareSet(chess.between(attacker, shielded)):
            continue
        return (f"[주의] {_piece_name(board, move.from_square)}은 뒤의 "
                f"{_piece_name(board, shielded)}을 {_piece_name(board, attacker)}의 공격으로부터 가리는 "
                "상대 핀에 걸려 있습니다. 규칙상 둘 수는 있지만, 움직이면 그 기물이 공격에 노출됩니다.")
    return None


def explain_illegal_move(board: chess.Board, move: chess.Move) -> str:
    """Legal moves have no error; unhandled reasons use an honest fallback."""
    if move in board.legal_moves:
        return ""
    reason = (explain_castling(board, move) or explain_en_passant(board, move)
              or explain_blocked_move(board, move) or explain_move_geometry(board, move)
              or explain_king_safety(board, move))
    return f"[규칙] {reason}" if reason else UNKNOWN_REASON
