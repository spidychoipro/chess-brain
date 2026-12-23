"""노테이션 배우기 - 하나도 모르는 사람 기준 4단계.

    1단계  기물 ↔ 글자      K Q R B N, 폰은 글자 없음
    2단계  칸 이름          a1 ~ h8 (난이도: 모서리 → 가장자리 → 전체)
    3단계  수 읽기          "Nf3", "exd5", "Nbd2", "axb8=Q", "exd6"(앙파상)
    4단계  머릿속 보드      기보만 보고 어느 칸→어느 칸인지 짚기

이전 버전은 문제가 고정 몇 개뿐이고 점수가 매번 리셋되는 '퀴즈 쇼'였다.
이번엔 학습 시스템 쪽으로 손을 봤다.

  * 단계별 통과 기준(정답 수 + 정답률)을 두고 진행을 파일로 저장한다.
  * 틀린 항목을 더 자주 낸다(가중 선택 + 같은 판에서 재출제).
  * 3단계 문제 풀을 오프닝 라인 + 특수 개념으로 크게 늘렸다.
  * 3단계는 '읽는 법'을 풀기 전에도 볼 수 있다(기본 켜짐). 답을 본 뒤에만
    알려주던 순서를 뒤집었다.
"""
from __future__ import annotations

import random
from typing import Any, Dict, List, Optional

import chess
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.board import ChessBoard
from ui.notation_pool import (
    CONCEPT_KR,
    concept_tip,
    item_id,
    line_steps,
    stage2_targets,
    stage3_pool,
    stage4_lines,
)
from ui.notation_progress import Record

_GLYPH = {
    chess.KING: "\u265a",
    chess.QUEEN: "\u265b",
    chess.ROOK: "\u265c",
    chess.BISHOP: "\u265d",
    chess.KNIGHT: "\u265e",
    chess.PAWN: "\u265f",
}
_PIECE_KR = {
    chess.KING: "킹",
    chess.QUEEN: "퀸",
    chess.ROOK: "룩",
    chess.BISHOP: "비숍",
    chess.KNIGHT: "나이트",
    chess.PAWN: "폰",
}
_LETTER = {
    chess.KING: "K",
    chess.QUEEN: "Q",
    chess.ROOK: "R",
    chess.BISHOP: "B",
    chess.KNIGHT: "N",
}
_LETTER_PIECE = {
    "K": chess.KING,
    "Q": chess.QUEEN,
    "R": chess.ROOK,
    "B": chess.BISHOP,
    "N": chess.KNIGHT,
}
_ANSWER_LETTERS = ["K", "Q", "R", "B", "N"]


def glyph_label(piece_type: int, size: int = 56) -> QLabel:
    lbl = QLabel(_GLYPH[piece_type])
    lbl.setAlignment(Qt.AlignCenter)
    # 주의: 테마의 `QWidget { font-size: 13px }` 가 위젯 setFont() 를 덮어쓴다.
    # (show 될 때 polish 되면서 13px 로 리셋됨) 그래서 QSS 로 지정해야 먹는다.
    lbl.setStyleSheet(
        f'color: #f2f4f8; font-family: "Segoe UI Symbol"; font-size: {size}px;'
    )
    lbl.setMinimumWidth(size + 20)
    lbl.setMinimumHeight(size + 20)
    return lbl


def big_text_label(text: str, size: int = 72) -> QLabel:
    """글자 하나를 크게 보여주는 라벨(letter→기물 문제용)."""
    lbl = QLabel(text)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setStyleSheet(f"color: #f2f4f8; font-weight: 700; font-size: {size}px;")
    lbl.setMinimumHeight(size + 20)
    return lbl


def describe_san(san: str) -> str:
    """'Nf3' 같은 수를 초보자용 설명으로 푼다."""
    if not san:
        return ""
    if san.startswith("O-O-O") or san.startswith("0-0-0"):
        return "O-O-O = 퀸사이드 캐슬링 (킹과 룩이 한 번에 움직임)"
    if san.startswith("O-O") or san.startswith("0-0"):
        return "O-O = 킹사이드 캐슬링 (킹과 룩이 한 번에 움직임)"

    body = san.rstrip("+#")
    parts: List[str] = []
    first = body[0]
    if first in _LETTER_PIECE:
        parts.append(f"{first} = {_PIECE_KR[_LETTER_PIECE[first]]}")
        rest = body[1:]
    else:
        parts.append("글자 없음 = 폰")
        rest = body

    promo = None
    if "=" in rest:
        rest, promo = rest.split("=", 1)

    square = rest[-2:]
    head = rest[:-2]
    if "x" in head:
        # exd5 처럼 폰이 잡을 때는 출발 파일 글자가 붙는다.
        file_hint = head.replace("x", "")
        if file_hint and file_hint[0].isalpha() and file_hint[0] not in _LETTER_PIECE:
            parts.append(f"'{file_hint}' 파일의 폰이")
        parts.append("x = 잡기")
    elif head:
        # Nbd2 처럼 같은 기물이 둘 다 갈 수 있어 붙는 출발 힌트
        parts.append(f"'{head}' = 어느 기물인지 구분하는 표시")
    parts.append(f"목적지 칸 = {square}")
    if promo:
        parts.append(f"= {_PIECE_KR.get(_LETTER_PIECE.get(promo), promo)}으로 승격")
    if san.endswith("#"):
        parts.append("# = 체크메이트")
    elif san.endswith("+"):
        parts.append("+ = 체크")
    return "   ·   ".join(parts)


def _steps_from_sans(sans: List[str]) -> List[Dict[str, Any]]:
    return line_steps(sans)


def _step_from_fen(fen: str, san: str) -> Dict[str, Any]:
    b = chess.Board(fen)
    mv = b.parse_san(san)
    return {
        "fen": fen,
        "san": b.san(mv),
        "from": mv.from_square,
        "to": mv.to_square,
        "piece": b.piece_at(mv.from_square).piece_type,
    }


def read_ladder() -> List[Dict[str, Any]]:
    """3단계 문제 풀(쉬운 것부터). 이제 고정 9개가 아니라 넓은 풀이다."""
    return stage3_pool()


def _two_col(board: QWidget, side: QVBoxLayout) -> QHBoxLayout:
    # 스크롤 없이 한눈에: 옆칸을 넓혀 설명이 덜 접히게 하고, 보드가 줄어든다.
    body = QHBoxLayout()
    body.setSpacing(14)
    board.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    body.addWidget(board, 3)
    wrap = QWidget()
    wrap.setLayout(side)
    wrap.setMinimumWidth(400)
    body.addWidget(wrap, 2)
    return body


def chev(sq: int) -> str:
    return chess.square_name(sq)


class MasteryBar(QWidget):
    """단계 통과 진행을 보여준다. 이전엔 이게 없어서 그냥 넘어갈 수 있었다."""

    def __init__(self, rec: Record, parent=None):
        super().__init__(parent)
        self.rec = rec
        self.lbl = theme.label("", role="caption")
        self.lbl.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, max(1, rec.goal))
        self.bar.setFormat("%v / %m")
        self.bar.setFixedHeight(18)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.lbl)
        lay.addWidget(self.bar)
        self.refresh()

    def refresh(self) -> None:
        rec = self.rec
        acc = rec.accuracy() * 100
        if rec.passed:
            self.lbl.setText(
                f"통과 ✓   정답 {rec.correct} · 정답률 {acc:.0f}%"
            )
        else:
            self.lbl.setText(
                f"통과 기준 정답 {rec.goal}개 · {int(rec.accuracy_goal * 100)}% 이상 "
                f"(지금 {rec.correct}개 · {acc:.0f}%)"
            )
        self.bar.setValue(min(rec.correct, rec.goal))
        if rec.key == "stage1" and not rec.passed:
            required = [f"{kind}:{pt}" for kind in ("letter2glyph", "glyph2letter") for pt in chess.PIECE_TYPES]
            covered = sum(rec.state["items"].get(key, {}).get("r", 0) > 0 for key in required)
            self.lbl.setText(self.lbl.text() + f"\n기물별 양방향 학습 {covered}/12 완료 필요")


class _FittingStack(QStackedWidget):
    """현재 페이지만큼만 크기를 요구한다.

    기본 QStackedWidget은 모든 페이지의 최대 sizeHint를 써서
    작은 창에서 스크롤이 안 생기고 창을 늘려야 보이는 문제가 생긴다.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._sync)

    def _sync(self, *_):
        self.updateGeometry()
        self.adjustSize()

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w is not None else super().sizeHint()

    def minimumSizeHint(self):
        # 스크롤 영역이 창 크기보다 작은 뷰포트에서도 스크롤바를 낼 수 있게
        # 최소 높이를 과하게 요구하지 않는다.
        from PySide6.QtCore import QSize

        w = self.currentWidget()
        if w is not None:
            mh = w.minimumSizeHint()
            return QSize(mh.width(), min(mh.height(), 240))
        return QSize(0, 0)


class _Stage(QWidget):
    """단계 공통 뼈대."""

    key = ""
    goal = 15
    accuracy = 0.8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.prog = Record(self.key, goal=self.goal, accuracy=self.accuracy) if self.key else None

    def _record(self, ok: bool, item_id_: str) -> None:
        if self.prog is None:
            return
        self.prog.note(item_id_, ok)
        if self.key == "stage1":
            self._check_mastery()
        self.prog.flush()
        bar = getattr(self, "mastery", None)
        if bar is not None:
            bar.refresh()

    def _lesson_card(self, heading: str, lines: List[str]) -> QWidget:
        card = theme.card(flat=True)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(3)
        lay.addWidget(theme.label(heading, role="caption"))
        for line in lines:
            lbl = theme.label(line, role="small")
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        return card

    # 개발 편의: 화면 구성 없이 시작만 되는지 보는 테스트도 있어서 기본 제공.
    def start(self) -> None:  # pragma: no cover - 각 단계가 덮어쓴다
        pass


# ---------------------------------------------------------------------------
# 1단계: 기물 ↔ 글자 (+ 움직임)
# ---------------------------------------------------------------------------

# 글자 이유(암기 포인트)와 움직임 설명. 틀렸을 때 반복해서 각인시킨다.
_LETTER_REASON = {
    chess.KING: "King 이라 K. 나이트(Knight)랑 헷갈리지 마.",
    chess.QUEEN: "Queen 이라 Q.",
    chess.ROOK: "Rook 이라 R.",
    chess.BISHOP: "Bishop 이라 B.",
    chess.KNIGHT: "Knight 라서 K 가 아니라 N. K 는 킹이야.",
    chess.PAWN: "폰은 글자가 없어. 목적지 칸만 쓴다(예: e4).",
}
_MOVE_KR = {
    chess.KING: "킹은 어느 방향으로든 한 칸씩 움직인다.",
    chess.QUEEN: "퀸은 가로·세로·대각선 어디로든 움직인다.",
    chess.ROOK: "룩은 가로·세로 직선으로 움직인다.",
    chess.BISHOP: "비숍은 대각선으로만 움직인다.",
    chess.KNIGHT: "나이트는 L자(두 칸 + 한 칸)로 점프한다.",
    chess.PAWN: "폰은 앞으로 한 칸(첫 수는 두 칸), 잡을 땐 대각선.",
}


class Stage1Pieces(_Stage):
    """기물 글자를 '보드 움직임'과 같이 익힌다.

    이전엔 글자만 크게 띄우고 기물을 고르는 플래시카드였다. 이제는 항상 보드를
    같이 보여주고, 그 기물이 갈 수 있는 칸을 점으로 그려서 '글자 ↔ 움직임'이
    같이 붙게 한다. 난이도는 레벨로 올라간다(먼저 K Q R B N, 나중에 폰).
    """

    key = "stage1"
    goal = 30
    accuracy = 0.8

    def __init__(self, parent=None):
        super().__init__(parent)
        self._check_mastery()

        self.board = ChessBoard()
        self.board.set_interactive(False)
        self.board.set_pick_mode(False)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.mastery = MasteryBar(self.prog)
        self.lbl_level = theme.label("", role="caption")
        self.lbl_q = theme.label("", role="h2")
        self.lbl_q.setWordWrap(True)
        self.prompt = QVBoxLayout()
        self.prompt.setAlignment(Qt.AlignCenter)
        self.lbl_pick = theme.label("고르세요:", role="muted")
        self.answers = QGridLayout()
        self.answers.setAlignment(Qt.AlignCenter)
        self.lbl_fb = theme.label("", role="small")
        self.lbl_fb.setWordWrap(True)
        self.btn_next = QPushButton("다음 ▶")
        self.btn_next.setProperty("variant", "ghost")
        self.btn_next.clicked.connect(self._new_question)
        self.btn_next.setEnabled(False)

        side.addWidget(self.mastery)
        side.addWidget(self.lbl_level)
        side.addWidget(self.lbl_q)
        side.addLayout(self.prompt, 1)
        side.addWidget(self.lbl_pick)
        side.addLayout(self.answers)
        side.addWidget(self.lbl_fb)
        side.addWidget(self.btn_next, 0, Qt.AlignLeft)

        self.lbl_board = theme.label("", role="caption")
        self.lbl_board.setWordWrap(True)
        board_col = QVBoxLayout()
        board_col.setSpacing(6)
        board_col.addWidget(self.board, 1)
        board_col.addWidget(self.lbl_board)

        left = QWidget()
        left.setLayout(board_col)
        body = QHBoxLayout()
        body.setSpacing(14)
        body.addWidget(left, 3)
        right = QWidget()
        right.setLayout(side)
        right.setMinimumWidth(400)
        body.addWidget(right, 2)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)
        root.addWidget(self._goal_card())
        root.addLayout(body, 1)

        self._piece: Optional[int] = None
        self._kind = "letter2glyph"
        self._answered = False
        self._last_id = ""
        self._queue: List[str] = []
        self._show_idx: Optional[int] = None
        self._show_done = False
        self._advance_timer = QTimer(self)
        self._advance_timer.setSingleShot(True)
        self._advance_timer.timeout.connect(self._new_question)
        # 한 번도 푼 적 없으면 퀴즈부터 내지 않는다. 기물 모양·이름·글자·
        # 움직임을 하나씩 보여준 뒤에 문제로 넘어간다.
        if self.prog and not self.prog.total:
            self._start_show()
        else:
            self._new_question()

    def _check_mastery(self):
        required = [f"{kind}:{pt}" for kind in ("letter2glyph", "glyph2letter")
                    for pt in chess.PIECE_TYPES]
        covered = all(self.prog.state["items"].get(key, {}).get("r", 0) > 0 for key in required)
        self.prog.state["passed"] = (covered and self.prog.correct >= self.goal
                                     and self.prog.accuracy() >= self.accuracy)

    # -- 목표 -------------------------------------------------------------
    # 기물 글자 범례는 넣지 않는다. 문제 중엔 답이 새고, 숨겨 자리를 잡으면
    # 빈 띠가 남고, 정답 뒤에 띄우면 보드가 밀린다. 설명은 피드백 문장이 한다.
    def _goal_card(self) -> QWidget:
        card = theme.card(flat=True)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)
        goal = theme.label(
            "이 단계 목표: 기보 글자만 보고 어떤 기물인지 바로 떠오르게 하기.",
            role="small",
        )
        goal.setWordWrap(True)
        lay.addWidget(goal, 1)
        btn_show = QPushButton("기물 다시 보기")
        btn_show.setProperty("variant", "ghost")
        btn_show.clicked.connect(self._start_show)
        lay.addWidget(btn_show)

        return card

    # -- 보여주기 (퀴즈 전) -------------------------------------------------
    _SHOW_ORDER = [chess.KING, chess.QUEEN, chess.ROOK,
                   chess.BISHOP, chess.KNIGHT, chess.PAWN]

    def _start_show(self) -> None:
        self._advance_timer.stop()
        self._show_idx = 0
        self._show_piece()

    def _show_piece(self) -> None:
        idx = self._show_idx or 0
        pt = self._SHOW_ORDER[idx]
        self._piece = pt
        self._answered = True  # 보여주는 동안엔 채점 없음
        self._clear(self.prompt)
        self._clear(self.answers)
        self.btn_next.setEnabled(False)
        self.lbl_level.setText(f"먼저 기물부터 봐요 · {idx + 1} / {len(self._SHOW_ORDER)}")
        letter = "글자 없음" if pt == chess.PAWN else f"= {_LETTER[pt]}"
        self.lbl_q.setText(f"{_PIECE_KR[pt]}  {letter}")
        self.prompt.addWidget(glyph_label(pt, 72))
        self._setup_board()
        self.board.set_hide_pieces(False)
        self.lbl_board.setText("점 = 이 기물이 갈 수 있는 칸이에요.")
        self.lbl_pick.setText("")
        self.lbl_fb.setText(f"{_LETTER_REASON[pt]} {_MOVE_KR[pt]}")
        theme.set_state(self.lbl_fb, "muted")
        last = idx == len(self._SHOW_ORDER) - 1
        btn = QPushButton("문제 시작하기" if last else "다음 기물 ▶")
        btn.setProperty("variant", "primary")
        btn.setMinimumWidth(160)
        btn.clicked.connect(self._show_next)
        self.answers.addWidget(btn, 0, 0)
        if not last:
            skip = QPushButton("건너뛰기")
            skip.setProperty("variant", "ghost")
            skip.clicked.connect(self._show_finish)
            self.answers.addWidget(skip, 1, 0)
        btn.setFocus()

    def _show_next(self) -> None:
        if self._show_idx is None:
            return
        if self._show_idx >= len(self._SHOW_ORDER) - 1:
            self._show_finish()
        else:
            self._show_idx += 1
            self._show_piece()

    def _show_finish(self) -> None:
        self._show_idx = None
        self._show_done = True
        self.lbl_pick.setText("고르세요:")
        self._new_question()

    # -- 레벨 --------------------------------------------------------------
    def _level(self) -> int:
        c = self.prog.correct if self.prog else 0
        if c < 8:
            return 0
        if c < 18:
            return 1
        return 2

    def _pieces(self) -> List[int]:
        base = [chess.KING, chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT]
        return base + [chess.PAWN] if self._level() >= 2 else base

    def _kinds(self) -> List[str]:
        # 레벨 1은 글자→기물부터. 익숙해지면 기물→글자도 섞는다.
        return ["letter2glyph"] if self._level() == 0 else ["letter2glyph", "glyph2letter"]

    def _level_text(self) -> str:
        lvl = self._level()
        if lvl == 0:
            return "레벨 1 · K Q R B N 익히기 (글자 → 기물)"
        if lvl == 1:
            return "레벨 2 · 글자 ↔ 기물 양방향"
        return "레벨 3 · 폰(글자 없음)까지"

    # -- 문제 선택 ---------------------------------------------------------
    def _ids(self) -> List[str]:
        return [f"{k}:{p}" for k in self._kinds() for p in self._pieces()]

    def _next_id(self) -> str:
        if not self._queue:
            pool = self._ids()
            chosen: List[str] = []
            guard = 0
            while len(chosen) < min(8, len(pool)) and guard < 80:
                guard += 1
                pick = self.prog.pick(pool) if self.prog else random.choice(pool)
                if pick in chosen:
                    continue
                chosen.append(pick)
            self._queue.extend(chosen)
        return self._queue.pop(0)

    # -- 화면 --------------------------------------------------------------
    def _clear(self, layout) -> None:
        # deleteLater() 만 부르면 위젯이 바로 숨겨지지 않는다. 게다가 레이아웃이
        # 한 번도 돌지 않은 위젯은 기본 크기(640x480) 그대로 남아서, 그 안에 든
        # 글자가 화면 가운데에 찍힌다. (1단계에서 큰 글자 옆에 나이트가 떠 보이던 원인)
        # 그래서 숨기고 부모에서 떼어낸 뒤 지운다.
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            else:
                sub = item.layout()
                if sub is not None:
                    self._clear(sub)

    def _setup_board(self) -> None:
        """빈 보드에 목표 기물 하나만 두고, 갈 수 있는 칸을 점으로 보여준다."""
        sq = chess.parse_square("d2" if self._piece == chess.PAWN else "d4")
        self._piece_sq = sq
        b = chess.Board(None)  # 빈 보드
        b.set_piece_at(sq, chess.Piece(self._piece, chess.WHITE))
        b.turn = chess.WHITE
        self.board.set_position(b.fen())
        self.board.show_moves(sq)

    def _new_question(self) -> None:
        self._advance_timer.stop()
        self._clear(self.prompt)
        self._clear(self.answers)
        self._answered = False
        self.btn_next.setEnabled(False)
        self.lbl_fb.setText("")
        theme.set_state(self.lbl_fb, "muted")
        self.lbl_level.setText(self._level_text())

        self._last_id = self._next_id()
        self._kind, str_piece = self._last_id.split(":", 1)
        self._piece = int(str_piece)
        self._setup_board()

        if self._kind == "letter2glyph":
            letter = "(없음)" if self._piece == chess.PAWN else _LETTER[self._piece]
            self.lbl_q.setText(f"'{letter}' 는 어느 기물? 보드의 점(움직임)을 보고 고르세요.")
            self.prompt.addWidget(big_text_label(letter, 44))
            # 정답 전에는 기물을 숨겨서 '움직임만' 보고 고르게 한다.
            self.board.set_hide_pieces(True)
            self.lbl_board.setText(
                "노란 칸 = 기물이 있는 자리, 점 = 이 기물이 갈 수 있는 칸."
            )
            for i, pt in enumerate(self._pieces()):
                # 모양만으로는 어느 기물인지 모를 수 있어 이름을 같이 쓴다.
                # 묻는 건 글자라서 이름이 있어도 답이 새지 않는다.
                btn = QPushButton(f"{_GLYPH[pt]}\n{_PIECE_KR[pt]}")
                btn.setStyleSheet('font-family: "Segoe UI Symbol"; font-size: 20px;')
                btn.setMinimumWidth(64)
                btn.clicked.connect(lambda _=False, p=pt: self._answer_piece(p))
                self.answers.addWidget(btn, i // 3, i % 3)
        else:
            self.lbl_q.setText("보드에서 이 기물의 글자는?")
            self.board.set_hide_pieces(False)
            # 이동 점도 답을 알려주므로 정답 뒤에만 보여준다.
            self.board.clear_moves()
            self.lbl_board.setText("기물을 보고 글자를 떠올려봐.")
            opts = list(_ANSWER_LETTERS)
            if self._level() >= 2:
                opts.append("(없음)")
            for i, opt in enumerate(opts):
                btn = QPushButton(opt)
                btn.setMinimumWidth(56)
                btn.clicked.connect(lambda _=False, o=opt: self._answer_letter(o))
                self.answers.addWidget(btn, i // 3, i % 3)

    # -- 채점 --------------------------------------------------------------
    def _explain(self, ok: bool) -> str:
        piece = self._piece
        name = _PIECE_KR[piece]
        letter = "(없음)" if piece == chess.PAWN else _LETTER[piece]
        head = "정답! " if ok else "아니야. "
        if piece == chess.PAWN:
            who = f"폰은 글자가 없어(정답 표시: {letter})"
        else:
            who = f"{letter} = {name}"
        return f"{head}{who}. {_LETTER_REASON[piece]} {_MOVE_KR[piece]}"

    def _answer_piece(self, pt: int) -> None:
        if self._answered:
            return
        ok = pt == self._piece
        self.board.set_hide_pieces(False)  # 정답 공개: 기물 + 움직임을 같이 본다
        self._finish(ok, self._explain(ok))

    def _answer_letter(self, opt: str) -> None:
        if self._answered:
            return
        expect = "(없음)" if self._piece == chess.PAWN else _LETTER[self._piece]
        ok = opt == expect
        self._finish(ok, self._explain(ok))

    def _finish(self, ok: bool, msg: str) -> None:
        self._answered = True
        self.board.show_moves(self._piece_sq)
        self._record(ok, self._last_id)
        if not ok:
            # 틀린 건 잠깐 뒤에 다시 나오게 큐에 되돌린다.
            self._queue.insert(min(2, len(self._queue)), self._last_id)
        self.lbl_fb.setText(msg)
        theme.set_state(self.lbl_fb, "success" if ok else "danger")
        self.btn_next.setEnabled(True)
        if ok:
            self.btn_next.setFocus()
        # 답을 고르면 피드백만 잠깐 보여주고 자동으로 다음 문제로 넘어간다.
        # 틀렸을 땐 설명 읽을 시간을 더 준다. '다음' 버튼으로 바로 넘길 수도 있다.
        self._advance_timer.start(1200 if ok else 3000)

    def start(self) -> None:
        self._advance_timer.stop()
        self._queue = []
        if self.prog and not self.prog.total and not self._show_done:
            self._start_show()
        else:
            self._show_idx = None
            self.lbl_pick.setText("고르세요:")
            self._new_question()


# ---------------------------------------------------------------------------
# 2단계: 칸 이름 (난이도: 모서리 → 가장자리 → 전체)
# ---------------------------------------------------------------------------

class Stage2Squares(_Stage):
    key = "stage2"
    goal = 20
    accuracy = 0.8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.board = ChessBoard()
        self.board.set_pick_mode(True)
        self.board.squarePicked.connect(self._on_pick)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.lesson = self._lesson_card(
            "칸 이름 읽는 법",
            [
                "세로줄(파일)은 왼쪽부터 a b c d e f g h.",
                "가로줄(랭크)은 아래부터 1 2 3 4 5 6 7 8.",
                "그래서 왼쪽 아래 모서리는 a1, 오른쪽 위는 h8.",
                "이름은 항상 '파일 → 랭크' 순서. 예: e4.",
                "처음엔 모서리·중앙만 나오고, 맞히면 가장자리 → 전체로 넓어진다.",
            ],
        )
        self.mastery = MasteryBar(self.prog)
        self.lbl_q = theme.label("", role="h2")
        self.lbl_q.setWordWrap(True)
        self.answers = QVBoxLayout()
        self.lbl_fb = theme.label("", role="small")
        self.lbl_fb.setWordWrap(True)
        self.hint = theme.label("", role="muted")
        self.hint.setWordWrap(True)
        self.btn_hint = QPushButton("힌트 (하나씩)")
        self.btn_hint.setProperty("variant", "ghost")
        self.btn_hint.clicked.connect(self._hint)
        self.btn_next = QPushButton("다음 ▶")
        self.btn_next.setProperty("variant", "ghost")
        self.btn_next.clicked.connect(self._new_question)
        self.btn_next.setEnabled(False)

        side.addWidget(self.lesson)
        side.addWidget(self.mastery)
        side.addWidget(self.lbl_q)
        side.addLayout(self.answers)
        side.addWidget(self.hint)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self.btn_hint)
        btn_row.addWidget(self.btn_next)
        side.addLayout(btn_row)
        side.addWidget(self.lbl_fb)
        side.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addLayout(_two_col(self.board, side), 1)

        self._kind = "name"
        self._target = 0
        self._answered = False
        self._hint_i = 0
        self._last_id = ""
        self._advance_timer = QTimer(self)
        self._advance_timer.setSingleShot(True)
        self._advance_timer.timeout.connect(self._new_question)
        self._new_question()

    def _clear(self, layout) -> None:
        # deleteLater() 만 부르면 위젯이 바로 숨겨지지 않는다. 게다가 레이아웃이
        # 한 번도 돌지 않은 위젯은 기본 크기(640x480) 그대로 남아서, 그 안에 든
        # 글자가 화면 가운데에 찍힌다. (1단계에서 큰 글자 옆에 나이트가 떠 보이던 원인)
        # 그래서 숨기고 부모에서 떼어낸 뒤 지운다.
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            else:
                sub = item.layout()
                if sub is not None:
                    self._clear(sub)

    def _name(self, sq: int) -> str:
        return chess.square_name(sq)

    def _level(self) -> int:
        c = self.prog.correct if self.prog else 0
        if c < 8:
            return 0
        if c < 18:
            return 1
        return 2

    def _new_question(self) -> None:
        self._advance_timer.stop()
        self._clear(self.answers)
        self._answered = False
        self._hint_i = 0
        self.btn_next.setEnabled(False)
        self.lbl_fb.setText("")
        theme.set_state(self.lbl_fb, "muted")
        self.hint.setText("")
        self.board.clear_picks()
        self.board.clear_marks()
        # 기물이 있으면 산만하다는 지적이 있어서 빈 보드로 칸만 본다.
        self.board.set_position("8/8/8/8/8/8/8/8 w - - 0 1")
        self.board.set_pick_mode(True)
        self.board.set_show_coords(False)  # 좌표가 곧 답이다

        names = stage2_targets(self._level())
        self._target = chess.parse_square(random.choice(names))
        self._kind = random.choice(["name", "place"])
        self._last_id = f"{self._kind}:{self._name(self._target)}"
        if self._kind == "name":
            self.board.glow_square(self._target)
            self.lbl_q.setText("파랗게 칠한 칸의 이름은?")
            opts = {self._target}
            for _ in range(24):
                if len(opts) >= 4:
                    break
                f = chess.square_file(self._target)
                r = chess.square_rank(self._target)
                pick = random.choice(
                    [
                        chess.square(f, random.randrange(8)),
                        chess.square(random.randrange(8), r),
                        chess.square(
                            min(7, max(0, f + random.choice([-1, 1]))),
                            min(7, max(0, r + random.choice([-1, 1]))),
                        ),
                    ]
                )
                opts.add(pick)
            opts_names = sorted(self._name(s) for s in opts)
            random.shuffle(opts_names)
            for nm in opts_names:
                btn = QPushButton(nm)
                btn.clicked.connect(lambda _=False, n=nm: self._answer_name(n))
                self.answers.addWidget(btn)
        else:
            self.board.glow_square(None)
            nm = self._name(self._target)
            self.lbl_q.setText(f"보드에서 {nm} 칸을 클릭하세요.")

    def _answer_name(self, name: str) -> None:
        if self._answered:
            return
        ok = name == self._name(self._target)
        self._finish(ok, "정답!" if ok else f"정답: {self._name(self._target)}")

    def _on_pick(self, sq: int) -> None:
        if self._answered or self._kind != "place":
            return
        ok = sq == self._target
        self._finish(ok, "정답!" if ok else f"정답: {self._name(self._target)} 이 칸이야.")

    def _hint(self) -> None:
        self._hint_i += 1
        nm = self._name(self._target)
        file_ch = nm[0]
        rank_ch = nm[1]
        if self._hint_i == 1:
            self.hint.setText(f"세로줄 글자는 '{file_ch}'. (왼쪽부터 a b c …)")
        elif self._hint_i == 2:
            self.hint.setText(f"가로줄 숫자는 '{rank_ch}'. (아래부터 1 2 3 …)")
        else:
            self.hint.setText(f"파일 먼저, 랭크 다음 → {nm}")

    def _finish(self, ok: bool, msg: str) -> None:
        self._answered = True
        self.board.set_show_coords(True)
        self._record(ok and self._hint_i == 0, self._last_id)
        if ok and self._hint_i:
            msg += " · 힌트 사용: 통과 점수에는 포함하지 않아요"
        self.board.glow_square(self._target)
        self.lbl_fb.setText(msg)
        theme.set_state(self.lbl_fb, "success" if ok else "danger")
        self.btn_next.setEnabled(True)
        if ok:
            self.btn_next.setFocus()
        # 답을 고르면 피드백만 잠깐 보여주고 자동으로 다음 문제로 넘어간다.
        # 틀렸을 땐 설명 읽을 시간을 더 준다. '다음' 버튼으로 바로 넘길 수도 있다.
        self._advance_timer.start(1200 if ok else 3000)

    def start(self) -> None:
        self._advance_timer.stop()
        self._new_question()


# ---------------------------------------------------------------------------
# 3단계: 수 읽기 (SAN -> 보드)
# ---------------------------------------------------------------------------

class Stage3Read(_Stage):
    key = "stage3"
    goal = 24
    accuracy = 0.8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: List[Dict[str, Any]] = read_ladder()
        self._by_id = {item_id(it): it for it in self.items}
        self.cur: Optional[Dict[str, Any]] = None
        self._last_uci: Optional[str] = None
        self._locked = False
        self._wrong_streak = 0
        self._queue: List[str] = []

        self.board = ChessBoard()
        self.board.moveMade.connect(self._on_move)
        self.board.movePlayedUci.connect(self._on_uci)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.lesson = self._lesson_card(
            "수 읽는 법",
            [
                "기물 글자 + 목적지 칸. 예: Nf3 = 나이트(N)가 f3 칸으로.",
                "폰은 글자가 없다. 예: e4 = 폰이 e4 로.",
                "x = 잡기. Bxc6 = 비숍이 c6 을 잡음. 폰이 잡으면 파일 글자: exd5.",
                "+ = 체크,  # = 체크메이트.",
                "O-O = 킹사이드 캐슬링, O-O-O = 퀸사이드 캐슬링.",
                "=Q = 퀸으로 승격. 잡으면서 하면 axb8=Q.",
                "같은 기물이 둘 다 갈 수 있으면 구분 표시: Nbd2(파일) / R1a3(랭크).",
                "앙파상은 폰이 잡는 것처럼 파일 글자로: exd6.",
            ],
        )
        self.mastery = MasteryBar(self.prog)
        self.cb_explain = QCheckBox("읽는 법 보면서 하기 (끄면 스스로 풀기)")
        self.cb_explain.setChecked(True)
        self.cb_explain.stateChanged.connect(self._toggle_explain)
        self.lbl_q = theme.label("", role="h2")
        self.lbl_q.setWordWrap(True)
        self.lbl_decode = theme.label("", role="small")
        self.lbl_decode.setWordWrap(True)
        self.lbl_tip = theme.label("", role="muted")
        self.lbl_tip.setWordWrap(True)
        self.btn_reveal = QPushButton("모르겠음 (정답 보기)")
        self.btn_reveal.setProperty("variant", "ghost")
        self.btn_reveal.clicked.connect(self._reveal)
        self.btn_next = QPushButton("확인했어요 · 다음 문제 →")
        self.btn_next.setProperty("variant", "primary")
        self.btn_next.clicked.connect(self._advance)
        self.btn_next.hide()
        self.lbl_fb = theme.label("", role="small")
        self.lbl_fb.setWordWrap(True)

        side.addWidget(self.lesson)
        side.addWidget(self.mastery)
        side.addWidget(self.cb_explain)
        side.addWidget(self.lbl_q)
        side.addWidget(self.lbl_decode)
        side.addWidget(self.lbl_tip)
        side.addWidget(self.btn_reveal)
        side.addWidget(self.lbl_fb)
        side.addWidget(self.btn_next)
        side.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addLayout(_two_col(self.board, side), 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)

    def start(self) -> None:
        self._timer.stop()
        self._queue = []
        self._next()

    # -- 문제 선택 ----------------------------------------------------------
    def _fill_queue(self) -> None:
        pool = list(self._by_id.keys())
        chosen: List[str] = []
        guard = 0
        while len(chosen) < 6 and guard < 60:
            guard += 1
            pick = self.prog.pick(pool) if self.prog else random.choice(pool)
            if pick in chosen:
                continue
            chosen.append(pick)
        self._queue.extend(chosen)

    def _next_id(self) -> str:
        if not self._queue:
            self._fill_queue()
        return self._queue.pop(0)

    def _cur(self) -> Optional[Dict[str, Any]]:
        return self.cur

    def _next(self) -> None:
        self.cur = self._by_id[self._next_id()]
        self._show()

    def _advance(self) -> None:
        self._next()

    # -- 화면 --------------------------------------------------------------
    def _lock(self, on: bool) -> None:
        self._locked = on
        self.btn_reveal.setEnabled(not on)
        self.board.set_interactive(not on)

    def _toggle_explain(self) -> None:
        if self.cur is not None and not self._locked:
            self.lbl_decode.setText(
                describe_san(self.cur["san"]) if self.cb_explain.isChecked() else ""
            )

    def _show(self) -> None:
        self._timer.stop()
        self.btn_next.hide()
        item = self.cur
        self.board.clear_marks()
        self._wrong_streak = 0
        self._last_uci = None
        self.lbl_tip.setText("")
        self.lbl_fb.setText("")
        theme.set_state(self.lbl_fb, "muted")
        self._lock(False)
        self.board.set_position(item["fen"])
        self.lbl_q.setText(f"이 수를 보드에서 두세요:   {item['san']}")
        # 학습 단계라 '읽는 법'을 풀기 전에도 볼 수 있다(끄면 스스로 풀기).
        self.lbl_decode.setText(
            describe_san(item["san"]) if self.cb_explain.isChecked() else ""
        )

    def _on_uci(self, uci: str) -> None:
        self._last_uci = uci

    def _on_move(self, san: str) -> None:
        item = self.cur
        if item is None or self._locked:
            return
        if san == item["san"]:
            self._lock(True)
            if self._last_uci:
                self.board.show_hint(self._last_uci)
            self.lbl_decode.setText(describe_san(item["san"]))
            self.lbl_fb.setText(f"정답!   {item['san']}")
            theme.set_state(self.lbl_fb, "success")
            self._record(True, item_id(item))
            self.btn_next.show()
            self._timer.start(1400)  # 정답이면 자동으로 다음 문제
            return
        self._wrong_streak += 1
        if self._last_uci:
            self.board.show_wrong(self._last_uci)
        # 설명을 껐을 때만 개념 힌트를 준다(켰으면 이미 보이니까).
        if not self.cb_explain.isChecked():
            self.lbl_tip.setText(concept_tip(item.get("concept", "")))
        self.lbl_fb.setText("그 수가 아니야. 다시 해봐.  (정답을 보려면 '모르겠음')")
        theme.set_state(self.lbl_fb, "danger")

    def _reveal(self) -> None:
        if self._locked:
            return
        self._lock(True)
        item = self.cur
        if item is None:
            return
        from ui.widgets import _uci_of

        uci = _uci_of(item["fen"], item["san"])
        if uci:
            self.board.show_hint(uci)
        self.lbl_decode.setText(describe_san(item["san"]))
        self.lbl_tip.setText(
            f"{CONCEPT_KR.get(item.get('concept',''), '')}  {concept_tip(item.get('concept',''))}"
        )
        self.lbl_fb.setText(f"정답: 초록 화살표   {item['san']}")
        theme.set_state(self.lbl_fb, "danger")
        self._record(False, item_id(item))
        # 틀린 문제는 잠깐 뒤 다시 나오게 큐에 넣는다(바로 반복되지 않게 최소 2칸 뒤).
        if len(self._queue) < 2:
            self._fill_queue()
        self._queue.insert(min(2, len(self._queue)), item_id(item))
        self.btn_next.show()


# ---------------------------------------------------------------------------
# 4단계: 머릿속 보드 (기보만 보고 칸 짚기)
# ---------------------------------------------------------------------------

class Stage4Blind(_Stage):
    key = "stage4"
    goal = 16
    accuracy = 0.75

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines = stage4_lines()
        self._line_idx = 0
        self.steps = line_steps(self.lines[0][1])
        self.idx = 0
        self._picked: Optional[int] = None
        self._wrong_streak = 0

        self.board = ChessBoard()
        self.board.set_pick_mode(True)
        self.board.set_hide_pieces(True)
        self.board.picked.connect(self._on_picked)

        side = QVBoxLayout()
        side.setSpacing(8)
        self.lesson = self._lesson_card(
            "머릿속 보드",
            [
                "기보만 보고 머릿속으로 보드를 그려봐.",
                "수를 읽고, 어느 칸에서 어느 칸으로 가는지 두 칸을 차례로 클릭.",
                "예: e4 → e2 칸, 그다음 e4 칸.",
                "처음엔 어렵다. '기물 보이기'로 눈으로 익힌 뒤 가리고 해봐.",
            ],
        )
        self.mastery = MasteryBar(self.prog)
        self.cb_show = QCheckBox("기물 보이기 (연습용)")
        self.cb_show.setChecked(False)
        self.cb_show.stateChanged.connect(self._toggle_show)
        self.lbl_line = theme.label("", role="h2")
        self.lbl_moves = theme.label("", role="h2")
        self.lbl_moves.setWordWrap(True)
        self.lbl_q = theme.label("", role="h2")
        self.lbl_q.setWordWrap(True)
        self.btn_hint = QPushButton("힌트 (출발 칸 보기)")
        self.btn_hint.setProperty("variant", "ghost")
        self.btn_hint.clicked.connect(self._hint)
        self.btn_reveal = QPushButton("정답 칸 보기")
        self.btn_reveal.setProperty("variant", "ghost")
        self.btn_reveal.clicked.connect(self._reveal)
        self.btn_next = QPushButton("확인했어요 · 다음 문제 →")
        self.btn_next.setProperty("variant", "primary")
        self.btn_next.clicked.connect(self._advance)
        self.btn_next.hide()
        self.lbl_fb = theme.label("", role="small")
        self.lbl_fb.setWordWrap(True)

        side.addWidget(self.lesson)
        side.addWidget(self.mastery)
        side.addWidget(self.lbl_line)
        side.addWidget(self.lbl_moves)
        side.addWidget(self.lbl_q)
        side.addWidget(self.cb_show)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self.btn_hint)
        btn_row.addWidget(self.btn_reveal)
        side.addLayout(btn_row)
        side.addWidget(self.lbl_fb)
        side.addWidget(self.btn_next)
        side.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addLayout(_two_col(self.board, side), 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)

    def start(self) -> None:
        self._timer.stop()
        ids = [str(i) for i in range(len(self.lines))]
        if self.prog:
            self._line_idx = int(self.prog.pick(ids))
        else:
            self._line_idx = random.randrange(len(self.lines))
        self._load_line()

    def _load_line(self) -> None:
        name, sans = self.lines[self._line_idx]
        self.steps = line_steps(sans)
        self.board.glow_square(None)
        self.idx = 0
        self.lbl_line.setText(f"라인: {name}")
        self._show()

    def _cur(self) -> Optional[Dict[str, Any]]:
        if self.idx < len(self.steps):
            return self.steps[self.idx]
        return None

    def _notation(self) -> str:
        out = []
        for i, st in enumerate(self.steps):
            if i % 2 == 0:
                out.append(f"{i // 2 + 1}. {st['san']}")
            else:
                out.append(st["san"])
        return " ".join(out)

    def _item_id(self) -> str:
        return f"{self._line_idx}:{self.idx}"

    def _show(self) -> None:
        self._timer.stop()
        self.btn_next.hide()
        self._used_hint = False
        st = self._cur()
        self.board.clear_marks()
        self.board.clear_picks()
        self._picked = None
        self._wrong_streak = 0
        self._used_hint = False
        self.btn_next.hide()
        self.btn_reveal.setEnabled(True)
        self.btn_hint.setEnabled(True)
        self.lbl_moves.setText(self._notation())
        self.board.set_interactive(True)
        self.board.set_pick_mode(True)
        self.board.set_hide_pieces(not self.cb_show.isChecked())
        if st is None:
            self._finish_line()
            return
        self.board.set_position(st["fen"], flipped=False)
        self.board.set_show_coords(False)
        self.lbl_q.setText(
            f"{self.idx + 1}번째 수:   {st['san']}   → 어느 칸에서 어느 칸으로?"
        )
        self.lbl_fb.setText("")
        theme.set_state(self.lbl_fb, "muted")

    def _toggle_show(self) -> None:
        self.board.set_hide_pieces(not self.cb_show.isChecked())

    def _finish_line(self) -> None:
        self.board.set_show_coords(True)
        self.board.set_hide_pieces(False)
        b = chess.Board()
        for st in self.steps:
            b.push(b.parse_san(st["san"]))
        self.board.set_position(b.fen())
        self.board.set_pick_mode(False)
        self.board.set_interactive(False)
        self.lbl_q.setText("끝! 이게 지금까지 둔 수의 실제 보드 모습이야.")
        self.lbl_fb.setText("머릿속 그림이랑 얼마나 비슷했어? '다시' 로 다른 라인도 해봐.")
        theme.set_state(self.lbl_fb, "success")

    def _on_picked(self, frm: int, to: int) -> None:
        st = self._cur()
        if st is None:
            return
        if frm == st["from"] and to == st["to"]:
            self.board.clear_picks()
            self.board.set_show_coords(True)
            self.board.show_hint(chess.Move(frm, to).uci())
            self.lbl_fb.setText(f"정답!   {st['san']} = {chev(st['from'])} → {chev(st['to'])}")
            theme.set_state(self.lbl_fb, "success")
            self.board.set_pick_mode(False)
            self._record(not self._used_hint, self._item_id())
            self.btn_reveal.setEnabled(False)
            self.btn_hint.setEnabled(False)
            self.btn_next.show()
            self._timer.start(1400)  # 정답이면 자동으로 다음 수
            return
        self._wrong_streak += 1
        self.board.clear_picks()
        self.board.show_wrong(chess.Move(frm, to).uci())
        self.lbl_fb.setText("그 칸이 아니야. 다시 해봐. (힌트 버튼 있음)")
        theme.set_state(self.lbl_fb, "danger")

    def _hint(self) -> None:
        st = self._cur()
        if st is None:
            return
        self._used_hint = True
        self.board.glow_square(st["from"])
        self.lbl_fb.setText(f"출발 칸은 {chev(st['from'])} 이야. 도착 칸을 클릭해봐.")
        theme.set_state(self.lbl_fb, "muted")

    def _reveal(self) -> None:
        st = self._cur()
        if st is None:
            return
        from ui.widgets import _uci_of

        uci = _uci_of(st["fen"], st["san"])
        self.board.set_show_coords(True)
        if uci:
            self.board.show_hint(uci)
        self.board.set_pick_mode(False)
        self.lbl_fb.setText(
            f"정답: {st['san']} = {chev(st['from'])} → {chev(st['to'])} (초록 화살표)"
        )
        theme.set_state(self.lbl_fb, "danger")
        self._record(False, self._item_id())
        self.btn_reveal.setEnabled(False)
        self.btn_hint.setEnabled(False)
        self.btn_next.show()

    def _advance(self) -> None:
        self._wrong_streak = 0
        self.idx += 1
        self.board.clear_marks()
        self._show()


# ---------------------------------------------------------------------------
# 대화상자
# ---------------------------------------------------------------------------

_STAGES = [
    ("1단계 · 기물과 글자", Stage1Pieces),
    ("2단계 · 칸 이름", Stage2Squares),
    ("3단계 · 수 읽기", Stage3Read),
    ("4단계 · 머릿속 보드", Stage4Blind),
]


class _IntroPage(QWidget):
    """기보를 하나도 모르는 사람용 첫 소개. 예시 하나로만 보여준다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_start = None

        title = theme.label("기보는 수를 글자로 쓴 거예요", role="h1")
        title.setAlignment(Qt.AlignCenter)

        # 예시 하나를 크게: Nf3 를 두 조각으로 쪼개 보여준다.
        ex = QHBoxLayout()
        ex.setSpacing(24)
        ex.addStretch(1)
        for big, small in [("N", "나이트"), ("f3", "도착 칸")]:
            col = QVBoxLayout()
            col.setSpacing(2)
            b = theme.label(big, role="big")
            b.setAlignment(Qt.AlignCenter)
            sm = theme.label(small, role="caption")
            sm.setAlignment(Qt.AlignCenter)
            col.addWidget(b)
            col.addWidget(sm)
            ex.addLayout(col)
        ex.addStretch(1)

        meaning = theme.label("Nf3  =  나이트가 f3 칸으로 갔다", role="h2")
        meaning.setAlignment(Qt.AlignCenter)
        pawn = theme.label("폰만 글자가 없어요.  e4  =  폰이 e4 칸으로", role="muted")
        pawn.setAlignment(Qt.AlignCenter)

        # 기물 모양·이름·글자를 한 줄로만. 모양만 있으면 어느 기물인지 모른다.
        strip = "    ".join(
            f"{_GLYPH[pt]} {_PIECE_KR[pt]} {letter}"
            for pt, letter in [
                (chess.KING, "K"), (chess.QUEEN, "Q"), (chess.ROOK, "R"),
                (chess.BISHOP, "B"), (chess.KNIGHT, "N"),
                (chess.PAWN, "(없음)"),
            ]
        )
        pieces = theme.label(strip, role="h2")
        pieces.setAlignment(Qt.AlignCenter)
        note = theme.label("나머지는 문제 풀면서 하나씩 익히면 돼요.", role="muted")
        note.setAlignment(Qt.AlignCenter)

        self.btn_start = QPushButton("시작하기")
        self.btn_start.setProperty("variant", "primary")
        self.btn_start.clicked.connect(lambda: self.on_start and self.on_start())

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 24, 40, 24)
        root.setSpacing(18)
        root.addStretch(1)
        root.addWidget(title)
        root.addLayout(ex)
        root.addWidget(meaning)
        root.addWidget(pawn)
        root.addWidget(pieces)
        root.addWidget(note)
        root.addStretch(1)
        root.addWidget(self.btn_start)


class NotationDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("기보 읽기 배우기")
        self.setMinimumSize(880, 600)

        self.stack = _FittingStack()
        self.pages: List[_Stage] = []
        self.buttons: List[QPushButton] = []

        # 소개 페이지는 단계들 앞에 둔다(stack 0번, 단계는 1번부터).
        self.intro = _IntroPage()
        self.intro.on_start = lambda: self.goto(self._first_unpassed(), force=True)
        self.stack.addWidget(self.intro)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.btn_intro = QPushButton("처음 소개")
        self.btn_intro.setCheckable(True)
        self.btn_intro.clicked.connect(self.show_intro)
        nav.addWidget(self.btn_intro)
        for i, (name, cls) in enumerate(_STAGES):
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, n=i: self.goto(n))
            self.buttons.append(btn)
            nav.addWidget(btn)
            page = cls()
            self.pages.append(page)
            self.stack.addWidget(page)
        nav.addStretch(1)
        self.btn_restart = QPushButton("다시")
        self.btn_restart.setProperty("variant", "ghost")
        self.btn_restart.clicked.connect(self._restart_current)
        nav.addWidget(self.btn_restart)

        # 제목은 창 제목줄에 있으니 본문에 또 쓰지 않는다. 스크롤 없이
        # 단계 내용이 한눈에 들어오게 헤더는 단계 버튼 한 줄만 둔다.
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)
        root.addLayout(nav)
        root.addWidget(self.stack, 1)

        self.resize(1040, 760)
        self._refresh_buttons()
        # 한 번도 푼 적 없으면 소개부터, 아니면 하던 단계로 바로 간다.
        if all(not (page.prog and page.prog.total) for page in self.pages):
            self.show_intro()
        else:
            self.goto(self._first_unpassed(), force=True)

    def sizeHint(self):
        # 스크롤 없이 한 화면에 들어가는 크기.
        from PySide6.QtCore import QSize

        return QSize(1040, 760)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # 화면 작업영역에 맞춰 크기를 줄이고 화면 안으로 위치시킨다.
        scr = self.screen()
        if scr is None:
            return
        area = scr.availableGeometry()
        self.resize(
            min(self.width(), area.width() - 40),
            min(self.height(), area.height() - 60),
        )
        pos = area.center() - self.rect().center()
        pos.setX(max(area.left(), min(pos.x(), area.right() - self.width())))
        pos.setY(max(area.top(), min(pos.y(), area.bottom() - self.height())))
        self.move(pos)

    def _passed(self, idx: int) -> bool:
        page = self.pages[idx]
        return bool(page.prog and page.prog.passed)

    def _first_unpassed(self) -> int:
        for i in range(len(self.pages)):
            if not self._passed(i):
                return i
        return len(self.pages) - 1

    def _refresh_buttons(self) -> None:
        for i, btn in enumerate(self.buttons):
            locked = i > 0 and not self._passed(i - 1)
            name = _STAGES[i][0]
            btn.setText(("🔒 " if locked else "") + name)
            btn.setToolTip(
                "이전 단계를 통과해야 열린다." if locked else "바로 시작"
            )

    def goto(self, idx: int, force: bool = False) -> None:
        if not force and idx > 0 and not self._passed(idx - 1):
            ans = QMessageBox.question(
                self,
                "아직 이전 단계 통과 전",
                f"{_STAGES[idx-1][0]} 를 아직 통과하지 못했다.\n그래도 이 단계를 볼까?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self.stack.setCurrentIndex(idx + 1)  # 0번은 소개 페이지
        self.btn_intro.setChecked(False)
        self.btn_restart.setEnabled(True)
        for i, btn in enumerate(self.buttons):
            btn.setChecked(i == idx)
        self.pages[idx].start()
        self._refresh_buttons()

    def show_intro(self) -> None:
        self.stack.setCurrentIndex(0)
        self.btn_intro.setChecked(True)
        self.btn_restart.setEnabled(False)
        for btn in self.buttons:
            btn.setChecked(False)
        self._refresh_buttons()

    def _restart_current(self) -> None:
        idx = self.stack.currentIndex() - 1
        if 0 <= idx < len(self.pages):
            self.pages[idx].start()
