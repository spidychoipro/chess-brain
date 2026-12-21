"""What-if 탐색용 순수 보드 분기 상태 모델.

UI와 분리되어 테스트하기 쉽게 유지한다. 원래 구면(start_fen)에서 시작해
수 목록을 쌓고, undo/redo로 되돌아가며, 언제든 원래 구면으로 복귀할 수 있다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import chess

PREDICTIONS = ("good", "bad", "unsure")
PREDICTION_LABELS = {
    "good": "좋음",
    "bad": "나쁨",
    "unsure": "모르겠음",
}
_PREDICTION_ALIASES = {
    "good": "good", "좋음": "good",
    "bad": "bad", "나쁨": "bad",
    "unsure": "unsure", "모르겠음": "unsure", "모름": "unsure",
}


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

    def san_moves(self) -> List[str]:
        """둔 수들을 시작 국면부터 SAN으로 (수순 표시용, #286 UX-17)."""
        b = chess.Board(self.start_fen)
        sans = []
        for u in self.moves:
            move = chess.Move.from_uci(u)
            sans.append(b.san(move))
            b.push(move)
        return sans

    def move_sequence_text(self) -> str:
        """'1. e4 e5 2. Nf3' 형태. 흑 차례에서 시작하면 '1... e5'."""
        sans = self.san_moves()
        if not sans:
            return ""
        start = chess.Board(self.start_fen)
        number = start.fullmove_number
        parts = []
        idx = 0
        if start.turn == chess.BLACK:
            parts.append(f"{number}... {sans[0]}")
            idx = 1
            number += 1
        while idx < len(sans):
            pair = sans[idx:idx + 2]
            parts.append(f"{number}. " + " ".join(pair))
            idx += 2
            number += 1
        return " ".join(parts)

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


def normalize_prediction(value: Optional[str]) -> str:
    if value is None:
        return "unsure"
    v = str(value).strip().lower()
    return _PREDICTION_ALIASES.get(v, "unsure")


def build_result_summary(compare: Optional[Dict[str, Any]] = None) -> str:
    # 탐색 종료 시 비교 결과를 사람이 읽을 짧은 요약으로 남긴다.
    if not compare:
        return "비교 결과 없음"
    parts: List[str] = []
    best = compare.get("best")
    original = compare.get("original")
    alts = compare.get("alternatives") or []
    if best:
        parts.append(f"최선 {best.get('san') or best.get('uci')}")
    if original:
        parts.append(f"원래 수 {original.get('san') or original.get('uci')}")
        if best and original.get("uci") != best.get("uci"):
            parts.append("원래 수는 최선과 다름")
    if alts:
        alt = alts[0]
        parts.append(f"대안 {alt.get('san') or alt.get('uci')}")
        if best and alt.get("eval") is not None and best.get("eval") is not None:
            diff = float(best["eval"]) - float(alt["eval"])
            parts.append(f"최선 대비 {diff:+.2f}")
    return " · ".join(parts) if parts else "비교 결과 없음"


def save_exploration_record(
    state: "ExploreState",
    *,
    prediction: Optional[str] = None,
    question: str = "",
    compare: Optional[Dict[str, Any]] = None,
    game_id: Optional[str] = None,
    decision_id: Optional[int] = None,
) -> int:
    # 예측과 결과 요약을 붙여 explorations 테이블에 저장한다.
    from core import db

    return db.save_exploration(
        game_id=game_id,
        decision_id=decision_id,
        start_fen=state.start_fen,
        moves=list(state.moves),
        prediction=normalize_prediction(prediction),
        question=(question or "").strip(),
        result_summary=build_result_summary(compare),
    )


def save_exploration_as_problem(
    *,
    fen: str,
    context_sans: str = "",
    target_san: str,
    source: str = "human",
    source_game_id: str = "",
    ply: int = 0,
    origin: str = "line",
    mistake_id: Optional[int] = None,
    exploration_id: Optional[int] = None,
) -> int:
    # 탐색 국면을 훈련 문제로 저장한다. 출처(origin/source/mistake_id)를 남긴다.
    from core import db

    board = chess.Board(fen)
    move = board.parse_san(target_san)
    if move not in board.legal_moves:
        raise ValueError("정답은 현재 국면에서 가능한 수여야 합니다.")
    target_san = board.san(move)
    if exploration_id is None:
        exploration_id = save_exploration_record(
            ExploreState(start_fen=fen), game_id=source_game_id or None,
        )
    safe_origin = origin if origin in ("mistake", "line") else "line"
    safe_source = source if source in ("bot", "human") else "human"
    return db.add_problem(
        fen=fen,
        context_sans=context_sans,
        target_san=target_san,
        source_game_id=source_game_id or "",
        source=safe_source,
        ply=int(ply or 0),
        origin=safe_origin,
        mistake_id=mistake_id,
        exploration_id=exploration_id,
    )
