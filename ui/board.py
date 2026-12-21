"""Interactive chess board (click-to-move).

The review drill used to make you *type* SAN, which is useless if you never
learned notation. This draws a real board and lets you move a piece with the
mouse, and it draws the correct move as an arrow so a wrong answer is still
something you can *see* rather than read.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

import chess
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QMenu, QToolTip, QWidget

from core.rules_explain import PIECE_NAMES, explain_illegal_move, explain_relative_pin

# 채워진 글리프(U+265A..)를 흑/백 모두에 쓰고 색만 바꾼다. 윤곽선 글리프보다
# 굵게 보여서 작은 보드에서도 구분이 잘 된다.
_GLYPH = {
    chess.KING: "\u265a",
    chess.QUEEN: "\u265b",
    chess.ROOK: "\u265c",
    chess.BISHOP: "\u265d",
    chess.KNIGHT: "\u265e",
    chess.PAWN: "\u265f",
}

LIGHT = QColor("#ebecd0")
DARK = QColor("#779556")
SELECTED = QColor(255, 236, 120, 170)
LEGAL = QColor(20, 20, 20, 55)
LEGAL_CAP = QColor(20, 20, 20, 80)
HINT = QColor(80, 200, 120, 120)
WRONG = QColor(230, 90, 90, 120)
GLOW = QColor(91, 140, 255, 165)
WHITE_FILL = QColor("#fbfbfb")
WHITE_LINE = QColor("#2f2f2f")
BLACK_FILL = QColor("#2a2a2a")
BLACK_LINE = QColor("#ededed")


class ChessBoard(QWidget):
    """Click a piece, then click a destination. Emits SAN."""

    moveMade = Signal(str)       # 정답 판정용: canonical SAN
    movePlayedUci = Signal(str)  # 표시용: UCI (예: e2e4e5? promotion 포함)
    illegalMove = Signal(str)   # 규칙상 둘 수 없는 수의 설명 (답안 오답과 구분)
    moveWarning = Signal(str)   # 합법이지만 상대 핀 등으로 주의가 필요한 수
    squarePicked = Signal(int)   # 칸 하나 고르기 모드(칸 이름 퀴즈)
    picked = Signal(int, int)    # 칸 두 개 고르기 모드(머릿속 보드)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.board = chess.Board()
        self.flipped = False
        self._interactive = True
        self._selected: Optional[int] = None
        self._legal_targets: List[int] = []
        self._hint: Optional[Tuple[int, int]] = None
        self._wrong: Optional[Tuple[int, int]] = None
        # 노테이션 훈련용: 규칙 없이 칸만 고르는 모드, 기물 숨기기, 칸 강조.
        self._pick_mode = False
        self._hide_pieces = False
        self._picks: List[int] = []
        self._glow: Optional[int] = None
        self._last_move: Optional[Tuple[int,int]] = None
        self._cursor: Optional[int] = None
        # 너무 크게 잡으면 작은 창/노트북에서 스크롤이 있어도 레이아웃이 밀린다.
        self.setMinimumSize(240, 240)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("체스 보드")
        self.setAccessibleDescription("방향키로 칸을 이동하고 Enter 또는 Space로 기물을 선택하거나 이동합니다.")

    # -- api ---------------------------------------------------------------

    def set_position(self, fen: str, flipped: Optional[bool] = None,
                     last_move_uci: Optional[str] = None) -> None:
        QToolTip.hideText()
        self.board = chess.Board(fen)
        # 내가 둘 차례이므로 그 진영을 아래에 둔다.
        self.flipped = (self.board.turn == chess.BLACK) if flipped is None else flipped
        self._selected = None
        self._legal_targets = []
        self._hint = None
        self._wrong = None
        self._glow = None; self._last_move = None
        self._cursor = self.board.king(self.board.turn); self._picks = []
        if last_move_uci:
            try:
                m = chess.Move.from_uci(last_move_uci)
                self._last_move = (m.from_square, m.to_square)
            except ValueError:
                pass
        self._sync_accessible(); self.update()

    def set_flipped(self, flipped: bool) -> None:
        """국면·표시는 그대로 두고 보드 방향만 바꾼다 (#286 UX-01)."""
        self.flipped = bool(flipped)
        self._sync_accessible()
        self.update()

    def set_interactive(self, on: bool) -> None:
        self._interactive = on
        if not on:
            self._selected = None
            self._legal_targets = []
        self.update()

    def is_interactive(self) -> bool:
        return self._interactive

    def show_last_move(self, uci: str) -> None:
        try: m = chess.Move.from_uci(uci)
        except ValueError: return
        self._last_move = (m.from_square, m.to_square); self._sync_accessible(); self.update()
    def hanging_squares(self):
        """공격받는데 방어되지 않은, 차례인 쪽 기물 칸 (#194).

        폰도 포함하고 킹은 제외한다(체크 표시가 따로 있다). 방어 기물이
        있으면 표시하지 않으므로 '위협'보다 좁은, 이름 그대로의 기준이다.
        """
        side = self.board.turn
        out = []
        for sq, piece in self.board.piece_map().items():
            if piece.color != side or piece.piece_type == chess.KING:
                continue
            if not self.board.is_attacked_by(not side, sq):
                continue
            if self.board.attackers(side, sq):
                continue  # defended: not simply hanging
            out.append(sq)
        return out

    def threat_squares(self):
        # 옛 이름 유지: 실제 기준은 hanging_squares와 같다.
        return self.hanging_squares()
    def _sync_accessible(self):
        turn = "백" if self.board.turn == chess.WHITE else "흑"
        state = " 체크 상태입니다." if self.board.is_check() else ""
        last = f" 마지막 수는 {chess.square_name(self._last_move[0])}에서 {chess.square_name(self._last_move[1])}입니다." if self._last_move else ""
        cursor = ""
        if self._cursor is not None:
            piece = self.board.piece_at(self._cursor)
            if piece is not None:
                color = "백" if piece.color == chess.WHITE else "흑"
                cursor = f" 현재 칸은 {chess.square_name(self._cursor)}, {color} {PIECE_NAMES[piece.piece_type]}입니다."
            else:
                cursor = f" 현재 칸은 {chess.square_name(self._cursor)}, 빈 칸입니다."
            self.setAccessibleName(f"체스 보드, 현재 칸 {chess.square_name(self._cursor)}")
        hanging = self.hanging_squares()
        threat = (" 방어되지 않은 채 공격받는 기물: "
                  + ", ".join(chess.square_name(sq) for sq in hanging) + ".") if hanging else ""
        self.setAccessibleDescription(
            f"{turn} 차례입니다.{state}{last}{cursor}{threat} "
            "방향키로 칸을 이동하고 Enter 또는 Space로 선택합니다.")
    def show_hint(self, uci: str) -> None:
        try:
            m = chess.Move.from_uci(uci)
        except ValueError:
            return
        self._hint = (m.from_square, m.to_square)
        self.update()

    def show_wrong(self, uci: str) -> None:
        try:
            m = chess.Move.from_uci(uci)
        except ValueError:
            return
        self._wrong = (m.from_square, m.to_square)
        self.update()

    def clear_marks(self, *, clear_last_move: bool = False) -> None:
        self._hint = None
        self._wrong = None
        if clear_last_move:
            self._last_move = None
            self._sync_accessible()
        self.update()

    # -- 노테이션 훈련용 api -------------------------------------------------

    def set_pick_mode(self, on: bool) -> None:
        """체스 규칙 없이 칸만 고른다. 칸 이름 퀴즈, 머릿속 보드에 쓴다."""
        self._pick_mode = on
        self._picks = []
        self._selected = None
        self._legal_targets = []
        self.update()

    def set_hide_pieces(self, on: bool) -> None:
        """기물을 숨긴다. 머릿속 보드(기보만 보고 칸 짚기)용."""
        self._hide_pieces = on
        self.update()

    def glow_square(self, sq: Optional[int]) -> None:
        """칸 하나를 파랗게 강조한다."""
        self._glow = sq
        self.update()

    def show_moves(self, sq: int) -> None:
        """해당 칸 기물이 갈 수 있는 칸을 점으로 표시한다(학습용).

        기물 숨기기와 같이 쓰면 '움직임만' 보고 어떤 기물인지 맞히는 문제가 된다.
        """
        self._selected = sq
        self._legal_targets = [
            m.to_square for m in self.board.legal_moves if m.from_square == sq
        ]
        self.update()

    def clear_picks(self) -> None:
        self._picks = []
        self.update()

    # -- geometry ----------------------------------------------------------

    def _square_size(self) -> float:
        return min(self.width(), self.height()) / 8.0

    def _origin(self) -> Tuple[float, float]:
        s = self._square_size()
        return (self.width() - s * 8) / 2.0, (self.height() - s * 8) / 2.0

    def _sq_rect(self, sq: int) -> QRectF:
        s = self._square_size()
        ox, oy = self._origin()
        f = chess.square_file(sq)
        r = chess.square_rank(sq)
        col = 7 - f if self.flipped else f
        row = r if self.flipped else 7 - r
        return QRectF(ox + col * s, oy + row * s, s, s)

    def _point_square(self, p: QPointF) -> Optional[int]:
        s = self._square_size()
        ox, oy = self._origin()
        col = int((p.x() - ox) // s)
        row = int((p.y() - oy) // s)
        if not (0 <= col <= 7 and 0 <= row <= 7):
            return None
        f = 7 - col if self.flipped else col
        r = row if self.flipped else 7 - row
        return chess.square(f, r)

    # -- paint -------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt name
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        s = self._square_size()
        ox, oy = self._origin()

        for row in range(8):
            for col in range(8):
                rect = QRectF(ox + col * s, oy + row * s, s, s)
                p.fillRect(rect, LIGHT if (row + col) % 2 == 0 else DARK)

        if self._glow is not None:
            p.fillRect(self._sq_rect(self._glow), GLOW)
        for sq in self._picks:
            p.fillRect(self._sq_rect(sq), SELECTED)

        if self._selected is not None:
            p.fillRect(self._sq_rect(self._selected), SELECTED)
        for t in self._legal_targets:
            rect = self._sq_rect(t)
            if self.board.piece_at(t) is not None:
                pen = QPen(LEGAL_CAP)
                pen.setWidthF(max(3.0, s * 0.08))
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(rect.adjusted(s * 0.05, s * 0.05, -s * 0.05, -s * 0.05))
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(LEGAL)
                p.drawEllipse(rect.center(), s * 0.14, s * 0.14)

        for mark, color in ((self._hint, HINT), (self._wrong, WRONG)):
            if mark:
                for sq in mark:
                    p.fillRect(self._sq_rect(sq), color)

        if self._last_move:
            pen=QPen(QColor(40,90,200)); pen.setWidthF(max(2.0,s*0.05)); p.setPen(pen); p.setBrush(Qt.NoBrush)
            for sq in self._last_move: p.drawRect(self._sq_rect(sq).adjusted(2,2,-2,-2))
        if self.board.is_check():
            ksq=self.board.king(self.board.turn)
            if ksq is not None:
                pen=QPen(QColor(200,40,40)); pen.setWidthF(max(3.0,s*0.07)); p.setPen(pen); p.setBrush(Qt.NoBrush)
                p.drawEllipse(self._sq_rect(ksq).adjusted(s*0.04,s*0.04,-s*0.04,-s*0.04))
                p.setFont(QFont("Segoe UI",max(10,int(s*0.28)))); p.drawText(self._sq_rect(ksq),Qt.AlignRight|Qt.AlignTop,"!")
        p.setPen(QPen(QColor(160,40,40))); p.setFont(QFont("Segoe UI",max(10,int(s*0.30))))
        for sq in self.threat_squares(): p.drawText(self._sq_rect(sq),Qt.AlignLeft|Qt.AlignTop,"×")
        if self._cursor is not None and self.hasFocus():
            pen=QPen(QColor(20,20,20)); pen.setStyle(Qt.DashLine); pen.setWidthF(max(2.0,s*0.05)); p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawRect(self._sq_rect(self._cursor).adjusted(3,3,-3,-3))
        self._draw_coords(p, s, ox, oy)

        if self._hint:
            self._draw_arrow(p, self._hint[0], self._hint[1], QColor(46, 160, 90))
        if self._wrong:
            self._draw_arrow(p, self._wrong[0], self._wrong[1], QColor(200, 60, 60))

        self._draw_pieces(p, s)

    def _draw_coords(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        p.setFont(QFont("Segoe UI", max(7, int(s * 0.17))))
        for col in range(8):
            f = 7 - col if self.flipped else col
            rect = QRectF(ox + col * s, oy + 7 * s, s, s)
            p.setPen(QPen(DARK if (7 + col) % 2 == 0 else LIGHT))
            p.drawText(
                rect.adjusted(0, 0, -s * 0.08, -s * 0.02),
                Qt.AlignRight | Qt.AlignBottom,
                chr(ord("a") + f),
            )
        for row in range(8):
            r = row if self.flipped else 7 - row
            rect = QRectF(ox, oy + row * s, s, s)
            p.setPen(QPen(DARK if row % 2 == 0 else LIGHT))
            p.drawText(
                rect.adjusted(s * 0.06, s * 0.02, 0, 0),
                Qt.AlignLeft | Qt.AlignTop,
                str(r + 1),
            )

    def _draw_pieces(self, p: QPainter, s: float) -> None:
        if self._hide_pieces:
            return
        # 주의: Segoe UI Symbol 같은 'symbol' 폰트는 QPainterPath.addText 로는
        # 글리프가 안 나온다(빈 path). 그래서 일반 텍스트 경로(drawText)로 그린다.
        font = QFont("Segoe UI Symbol")
        font.setPixelSize(max(10, int(s * 0.78)))
        p.setFont(font)
        w = max(1.0, s * 0.035)
        offsets = [
            (-w, 0), (w, 0), (0, -w), (0, w),
            (-w, -w), (w, w), (-w, w), (w, -w),
        ]
        for sq in chess.SQUARES:
            piece = self.board.piece_at(sq)
            if piece is None:
                continue
            rect = self._sq_rect(sq)
            ch = _GLYPH[piece.piece_type]
            if piece.color == chess.WHITE:
                fill, line = WHITE_FILL, WHITE_LINE
            else:
                fill, line = BLACK_FILL, BLACK_LINE
            p.setPen(QPen(line))
            for dx, dy in offsets:
                p.drawText(rect.translated(dx, dy), Qt.AlignCenter, ch)
            p.setPen(QPen(fill))
            p.drawText(rect, Qt.AlignCenter, ch)

    def _draw_arrow(self, p: QPainter, frm: int, to: int, color: QColor) -> None:
        s = self._square_size()
        p1 = self._sq_rect(frm).center()
        p2 = self._sq_rect(to).center()
        vx, vy = p2.x() - p1.x(), p2.y() - p1.y()
        length = math.hypot(vx, vy) or 1.0
        ux, uy = vx / length, vy / length

        start = QPointF(p1.x() + ux * s * 0.30, p1.y() + uy * s * 0.30)
        tip = QPointF(p2.x() - ux * s * 0.16, p2.y() - uy * s * 0.16)
        pen = QPen(color)
        pen.setWidthF(max(3.0, s * 0.11))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawLine(start, tip)

        head = s * 0.30
        wide = s * 0.22
        hx, hy = -uy, ux
        base = QPointF(tip.x() - ux * head, tip.y() - uy * head)
        poly = QPolygonF(
            [
                tip,
                QPointF(base.x() + hx * wide, base.y() + hy * wide),
                QPointF(base.x() - hx * wide, base.y() - hy * wide),
            ]
        )
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(poly)

    # -- input -------------------------------------------------------------

    def keyPressEvent(self, event) -> None:
        if not self._interactive: return super().keyPressEvent(event)
        if self._cursor is None: self._cursor = self.board.king(self.board.turn) or chess.E4
        f,r=chess.square_file(self._cursor),chess.square_rank(self._cursor); step=-1 if self.flipped else 1
        moves={Qt.Key_Left:(-step,0),Qt.Key_Right:(step,0),Qt.Key_Up:(0,step),Qt.Key_Down:(0,-step)}
        if event.key() in moves:
            df,dr=moves[event.key()]; self._cursor=chess.square(max(0,min(7,f+df)),max(0,min(7,r+dr))); self._sync_accessible(); self.update(); event.accept(); return
        if event.key() in (Qt.Key_Return,Qt.Key_Enter,Qt.Key_Space):
            self._activate_square(self._cursor); event.accept(); return
        return super().keyPressEvent(event)
    def mousePressEvent(self, event) -> None:
        if not self._interactive or event.button() != Qt.LeftButton: return
        sq=self._point_square(event.position())
        if sq is None: return
        self.setFocus(); self._cursor=sq; self._sync_accessible(); self._activate_square(sq)
    def _activate_square(self, sq: int) -> None:
        if self._pick_mode:
            self._on_pick(sq)
            return
        piece = self.board.piece_at(sq)
        if self._selected is not None:
            if sq == self._selected:
                self._selected = None
                self._legal_targets = []
                self.update()
                return
            selected_piece = self.board.piece_at(self._selected)
            castling_attempt = (selected_piece is not None and selected_piece.piece_type == chess.KING
                and chess.square_rank(self._selected) == chess.square_rank(sq)
                and abs(chess.square_file(self._selected) - chess.square_file(sq)) == 2)
            if piece is None or piece.color != self.board.turn or castling_attempt:
                self._try_move(self._selected, sq)
                return
            if self._move_shape_fits(self._selected, sq):
                # 자기 기물이 있는 칸으로의 그럴듯한 이동 시도: 재선택으로
                # 삼키지 않고 자기 기물 설명을 보여준다 (#186).
                self._try_move(self._selected, sq)
                return
        if piece is not None and piece.color == self.board.turn:
            self._selected = sq
            self._legal_targets = [
                m.to_square for m in self.board.legal_moves if m.from_square == sq
            ]
        else:
            self._selected = None
            self._legal_targets = []
        self.update()

    def _move_shape_fits(self, frm: int, to: int) -> bool:
        """선택 기물의 이동 모양에 맞는 목적지인지 (자기 기물 설명 도달용)."""
        piece = self.board.piece_at(frm)
        if piece is None:
            return False
        dx = chess.square_file(to) - chess.square_file(frm)
        dy = chess.square_rank(to) - chess.square_rank(frm)
        if dx == 0 and dy == 0:
            return False
        pt = piece.piece_type
        if pt == chess.KNIGHT:
            return sorted((abs(dx), abs(dy))) == [1, 2]
        if pt == chess.BISHOP:
            return abs(dx) == abs(dy)
        if pt == chess.ROOK:
            return dx == 0 or dy == 0
        if pt == chess.QUEEN:
            return dx == 0 or dy == 0 or abs(dx) == abs(dy)
        if pt == chess.KING:
            return max(abs(dx), abs(dy)) == 1
        if pt == chess.PAWN:
            direction = 1 if piece.color == chess.WHITE else -1
            return dy == direction and abs(dx) <= 1
        return False

    def _try_move(self, frm: int, to: int) -> None:
        moves = [
            m
            for m in self.board.legal_moves
            if m.from_square == frm and m.to_square == to
        ]
        if not moves:
            reason = explain_illegal_move(self.board, chess.Move(frm, to))
            if reason:
                QToolTip.showText(self.mapToGlobal(self._sq_rect(to).bottomLeft().toPoint()), reason, self)
                self.illegalMove.emit(reason)
            return
        if len(moves) > 1:  # 승격: 어떤 기물로 바꿀지 물어본다
            promo = self._ask_promotion(to)
            if promo is None:
                return
            moves = [m for m in moves if m.promotion == promo]
        if not moves:
            return
        move = moves[0]
        QToolTip.hideText()
        self.illegalMove.emit("")
        warning = explain_relative_pin(self.board, move)
        if warning:
            self.moveWarning.emit(warning)
        san = self.board.san(move)
        self._selected = None
        self._legal_targets = []
        self.update()
        self.movePlayedUci.emit(move.uci())
        self.moveMade.emit(san)

    def _on_pick(self, sq: int) -> None:
        # 칸 하나 고르기(칸 이름 퀴즈)에는 매 클릭을 알려준다.
        self.squarePicked.emit(sq)
        # 칸 두 개 고르기(머릿속 보드): 첫 칸 → 둘째 칸.
        if not self._picks:
            self._picks = [sq]
        elif sq == self._picks[0]:
            self._picks = []
        else:
            frm, to = self._picks[0], sq
            self._picks = []
            self.update()
            self.picked.emit(frm, to)
            return
        self.update()

    def _ask_promotion(self, to: int) -> Optional[int]:
        rect = self._sq_rect(to)
        menu = QMenu(self)
        options = [
            ("퀸", chess.QUEEN),
            ("룩", chess.ROOK),
            ("비숍", chess.BISHOP),
            ("나이트", chess.KNIGHT),
        ]
        chosen: List[int] = []
        for label, piece_type in options:
            act = menu.addAction(label)
            act.triggered.connect(lambda _=False, pt=piece_type: chosen.append(pt))
        menu.exec(self.mapToGlobal(rect.bottomLeft().toPoint()))
        return chosen[0] if chosen else None
