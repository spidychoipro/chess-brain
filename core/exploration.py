"""What-if 탐색용 순수 보드 분기 상태 모델.

UI와 분리되어 테스트하기 쉽게 유지한다. 원래 구면(start_fen)에서 시작해
수 목록을 쌓고, undo/redo로 되돌아가며, 언제든 원래 구면으로 복귀할 수 있다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import chess


def _starting_fen() -> str:
    return chess.STARTING_FEN


@dataclass
class ExploreState:
    start_fen: str = field(default_factory=_starting_fen)
    moves: List[str] = field(default_factory=list)  # UCI
    _redo: List[str] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        # start_fen 유효성 확인
        chess.Board(self.start_fen)

    @property
    def ply(self) -> int:
        return len(self.moves)

    def board(self) -> chess.Board:
        b = chess.Board(self.start_fen)
        for u in self.moves:
            b.push_uci(u)
        return b

    def fen(self) -> str:
        return self.board().fen()

    def legal_moves(self) -> List[str]:
        return [m.uci() for m in self.board().legal_moves]

    def can_undo(self) -> bool:
        return bool(self.moves)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def push_uci(self, uci: str) -> chess.Move:
        """합법 수만 추가. 성공하면 redo 스택을 비운다."""
        b = self.board()
        move = chess.Move.from_uci(uci)
        if move not in b.legal_moves:
            raise ValueError(f"illegal move: {uci}")
        self.moves.append(move.uci())
        self._redo.clear()
        return move

    def push_san(self, san: str) -> str:
        b = self.board()
        move = b.parse_san(san)
        self.push_uci(move.uci())
        return move.uci()

    def undo(self) -> Optional[str]:
        if not self.moves:
            return None
        u = self.moves.pop()
        self._redo.append(u)
        return u

    def redo(self) -> Optional[str]:
        if not self._redo:
            return None
        u = self._redo.pop()
        # redo는 이전에 합법이었던 수만 쌓이므로 그대로 적용
        self.moves.append(u)
        return u

    def reset(self, start_fen: Optional[str] = None) -> None:
        if start_fen is not None:
            chess.Board(start_fen)
            self.start_fen = start_fen
        self.moves.clear()
        self._redo.clear()

    def to_record(self) -> dict:
        return {
            "start_fen": self.start_fen,
            "moves": list(self.moves),
        }

    @classmethod
    def from_record(cls, start_fen: str, moves: Optional[List[str]] = None) -> "ExploreState":
        st = cls(start_fen=start_fen)
        for u in (moves or []):
            st.push_uci(u)
        return st
