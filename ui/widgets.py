"""Board review, deliberate feedback and engine variation playback."""
from __future__ import annotations

import json
import re
import time
from typing import Optional
import chess
from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget, QWidgetItem
from core import coach, db, learning, sr as sr_mod
from core import config as cfg_mod, engine as engine_mod
from core.explore_compare import compare_moves
from core.exploration import ExploreState, save_exploration_record, save_exploration_as_problem
from core.rules_explain import PIECE_NAMES
from ui import theme
from ui.board import ChessBoard


def _uci_of(fen: str, san: str) -> Optional[str]:
    try:
        return chess.Board(fen).parse_san(san).uci() if san else None
    except ValueError:
        return None


def _move_path(fen: str, san: str) -> str:
    """SAN만으로는 어느 칸에서 어느 칸으로 갔는지 모른다.

    기보를 아직 못 읽는 사람도 카드에서 바로 볼 수 있게
    'g1→f3'처럼 출발·도착 칸을 붙인다.
    """
    uci = _uci_of(fen, san)
    return f"{uci[:2]}→{uci[2:4]}" if uci else ""


def _san_with_path(fen: str, san: str) -> str:
    path = _move_path(fen, san)
    return f"{san} ({path})" if san and path else (san or "")


def _last_context_san(context_sans: str) -> str:
    """이전 기보 문자열에서 상대가 방금 둔 수만 꺼낸다.

    국면만 던지면 왜 여기까지 왔는지 이야기가 없다. 마지막 수 하나면
    복습 화면에서 맥락이 잡힌다. 형식이 어긋나면 빈 문자열.
    """
    tokens = (context_sans or "").split()
    if not tokens:
        return ""
    last = tokens[-1].rsplit(".", 1)[-1]
    if last in ("1-0", "0-1", "1/2-1/2", "*"):
        return ""
    if not last or not (last[0].isalpha() or last.startswith("O-O")):
        return ""
    return last


def _time_control_label(time_control) -> str:
    """'60'/'180+2'/'600' 같은 시간 제어를 '1분'/'3분+2초'로.

    복습 카드는 며칠 뒤 다시 만나므로, 1분 대국인지 10분 대국인지
    화면에 없으면 그때 왜 그랬는지 판단할 근거가 없다.
    """
    text = str(time_control or "").strip()
    if not text or text == "-":
        return ""
    if "/" in text:  # 일일 대국: '1/86400' = 하루에 한 수
        try:
            days = int(text.split("/", 1)[1]) // 86400
        except ValueError:
            return ""
        return f"{days}일" if days >= 1 else ""
    m = re.match(r"(\d+(?:\.\d+)?)(?:\+(\d+(?:\.\d+)?))?$", text)
    if not m:
        return ""
    base = float(m.group(1))
    if base < 60:
        label = f"{base:g}초"
    elif base % 60 == 0:
        label = f"{int(base // 60)}분"
    else:
        label = f"{int(base // 60)}분 {int(base % 60)}초"
    if m.group(2):
        label += f"+{float(m.group(2)):g}초"
    return label


class FlowLayout(QLayout):
    """너비가 모자라면 다음 줄로 넘기는 버튼 행 레이아웃.

    QHBoxLayout 한 줄에 버튼을 다 넣으면 좁은 창에서 버튼이 잘리거나
    창 최소 너비를 밀어 올린다. 이 레이아웃은 들어가는 만큼만 한 줄에
    놓고 나머지를 아래 줄로 내린다(Qt 공식 Flow Layout 예제 방식).
    """

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self._items = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802 - Qt name
        self._items.append(item)

    # addWidget를 덮어쓰면 안 된다. 기본 QLayout.addWidget가 위젯을
    # 레이아웃 부모로 reparent하고 QWidgetItem을 만들어 addItem을
    # 부르는데, 직접 QWidgetItem만 만들면 부모 없는 위젯이 남아
    # 레이아웃을 붙이는 순간 segfault로 앱이 닫힌다 (2026-12-22).

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802 - Qt name
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):  # noqa: N802 - Qt name
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802 - Qt name
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802 - Qt name
        return True

    def heightForWidth(self, width):  # noqa: N802 - Qt name
        return self._layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):  # noqa: N802 - Qt name
        super().setGeometry(rect)
        self._layout(rect, test_only=False)

    def sizeHint(self):  # noqa: N802 - Qt name
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802 - Qt name
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(),
                      margins.top() + margins.bottom())
        return size

    def _layout(self, rect, test_only):
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(),
                                  -margins.right(), -margins.bottom())
        x, y = effective.x(), effective.y()
        line_height = 0
        spacing = self.spacing()
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + spacing
            if next_x - spacing > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + spacing
                next_x = x + hint.width() + spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


def collapsible_help(text: str) -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    head, _, rest = text.partition("\n")
    summary = theme.label(head, role="muted")
    summary.setWordWrap(True)
    lay.addWidget(summary)
    if rest.strip():
        detail = theme.label(rest.strip(), role="small")
        detail.setWordWrap(True)
        detail.hide()
        btn = QPushButton("자세히 ▾")
        btn.setCheckable(True)
        btn.setMaximumWidth(110)
        btn.toggled.connect(lambda on: (detail.setVisible(on), btn.setText("접기 ▴" if on else "자세히 ▾")))
        lay.addWidget(detail)
        lay.addWidget(btn, 0, Qt.AlignLeft)
    return box


def _fit_dialog(dialog, preferred_w: int, preferred_h: int) -> None:
    """선호 크기로 열되 화면보다 크지 않게, 작은 창에서도 줄일 수 있게 (#194)."""
    dialog.setMinimumSize(560, 420)
    width, height = preferred_w, preferred_h
    screen = QApplication.primaryScreen()
    if screen is not None:
        avail = screen.availableGeometry()
        width = min(width, max(560, int(avail.width() * 0.95)))
        height = min(height, max(420, int(avail.height() * 0.95)))
    dialog.resize(width, height)


COMPARE_BASIS_TEXT = (
    "숫자가 클수록 처음 차례였던 쪽에 유리해요. "
    "1이면 폰 1개쯤 앞선다는 뜻이에요."
)


def _eval_words(value) -> str:
    if value >= 0.5:
        return "유리해요"
    if value <= -0.5:
        return "불리해요"
    return "비슷해요"


def compare_summary_line(result) -> str:
    """숫자 앞에 붙는 쉬운 한 줄 결론."""
    result = result or {}
    best = result.get("best")
    if not best:
        return ""
    others = []
    if result.get("original"):
        others.append(("실전에서 둔 수", result["original"]))
    others += [("내가 둬본 수", item) for item in result.get("alternatives") or []]
    others = [(label, item) for label, item in others
              if item.get("uci") != best.get("uci")]
    if not others:
        return f"엔진이 고른 가장 좋은 수는 {best['san']}예요."
    label, item = max(others, key=lambda pair: pair[1].get("eval", 0))
    diff = float(best["eval"]) - float(item["eval"])
    if diff <= 0.25:
        return (f"{label} {item['san']}도 가장 좋은 수 {best['san']}와 "
                f"거의 비슷해요. 그대로 둬도 돼요.")
    return (f"가장 좋은 수 {best['san']}가 {label} {item['san']}보다 "
            f"폰 {diff:.1f}개쯤 좋아요.")


def format_compare_lines(result) -> list:
    """실전 수/가장 좋은 수/내가 둬본 수를 쉬운 말로 비교한다."""
    result = result or {}
    lines = [COMPARE_BASIS_TEXT]
    summary = compare_summary_line(result)
    if summary:
        lines.append(summary)

    def line(label, item):
        parts = [f"{label} {item['san']} — {item['eval']:+.2f} ({_eval_words(item['eval'])})"]
        if item.get("reply_san"):
            parts.append(f"상대는 보통 {item['reply_san']}로 응수해요")
        delta = item.get("material_delta", 0)
        if delta:
            parts.append(f"기물을 {abs(delta)}점 {'얻어요' if delta > 0 else '잃어요'}")
        if item.get("gives_check"):
            parts.append("체크예요")
        return ", ".join(parts)

    for label, key in (("실전에서 둔 수", "original"),
                       ("가장 좋은 수", "best")):
        item = result.get(key)
        if item:
            lines.append(line(label, item))
    for item in result.get("alternatives") or []:
        lines.append(line("내가 둬본 수", item))
    if len(lines) == 1:
        return []
    return lines


class ExploreDialog(QDialog):
    """실수/복습 국면에서 다른 수를 두어보는 간단 탐색 창."""

    def __init__(self, fen: str, *, game_id: str = "", decision_id=None, source: str = "human", ply: int = 0, mistake_id=None, context_sans: str = "", original_san: str = "", engine_factory=None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("다른 수 둬보기")
        _fit_dialog(self, 980, 680)
        self.source = source if source in ("bot", "human") else "human"
        self.game_id = game_id or ""
        self.decision_id = decision_id
        self.mistake_id = mistake_id
        self.context_sans = context_sans or ""
        self.ply = int(ply or 0)
        self.state = ExploreState(start_fen=fen)
        self._prediction = None  # 의식적으로 고르기 전에는 없음 (#185)
        self.start_fen = fen
        self.original_san = original_san or ""
        self.engine_factory = engine_factory
        self.compare_result = None
        self._prediction_locked = False
        self._tried_first_moves = []  # 탐색해 본 첫 수들 (대안 비교용)
        self._compare_generation = 0
        self._compare_worker = None

        # 보드 방향은 시작 국면 차례 쪽으로 고정한다. 매 수 뒤집히면
        # 공간 추적이 깨지므로, 전환은 버튼으로만 한다 (#286 UX-01).
        self._flipped = chess.Board(fen).turn == chess.BLACK
        self.board = ChessBoard()
        self.board.set_position(fen, flipped=self._flipped)
        self.board.set_interactive(True)
        self.board.moveMade.connect(self._on_move)
        self.board.illegalMove.connect(self._on_illegal)
        self.board.moveWarning.connect(self._on_warning)

        self.lbl_info = theme.label("엔진 답을 보기 전에 내 생각을 먼저 정하면 더 잘 남아요.", role="muted")
        self.lbl_info.setWordWrap(True)
        self.lbl_status = theme.label("", role="small")
        self.lbl_status.setWordWrap(True)
        self.lbl_illegal = theme.label("", role="small")
        self.lbl_illegal.setWordWrap(True)

        self.prediction = QComboBox()
        self.prediction.addItem("예측 고르기", None)
        self.prediction.addItem("좋을 것 같아요", "good")
        self.prediction.addItem("나쁠 것 같아요", "bad")
        self.prediction.addItem("모르겠어요", "unsure")

        self.input_question = QLineEdit()
        self.input_question.setPlaceholderText("예: 이 수를 두면 퀸이 잡히나? (안 써도 돼요)")

        self.btn_flip = QPushButton("보드 뒤집기")
        self.btn_flip.setProperty("variant", "ghost")
        self.btn_flip.setToolTip("보드를 반대쪽에서 봅니다. 수를 둘 때는 방향이 저절로 바뀌지 않아요.")
        self.btn_flip.clicked.connect(self._flip_board)
        self.btn_fen = QPushButton("국면 코드(FEN) 보기 ▾")
        self.btn_fen.setProperty("variant", "ghost")
        self.btn_fen.setCheckable(True)
        self.btn_fen.setToolTip(
            "지금 국면을 다른 프로그램에 붙여넣어 열 수 있는 코드입니다.")
        self.lbl_fen = theme.label("", role="small")
        self.lbl_fen.setWordWrap(True)
        self.lbl_fen.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_fen.hide()
        self.btn_fen.toggled.connect(self._toggle_fen)
        self.btn_undo = QPushButton("되돌리기")
        self.btn_redo = QPushButton("다시 두기")
        self.btn_reset = QPushButton("처음으로")
        self.btn_compare = QPushButton("엔진 비교 보기")
        self.btn_compare.setProperty("variant", "primary")
        self.btn_compare.clicked.connect(self._run_compare)
        self.btn_cancel_compare = QPushButton("비교 취소")
        self.btn_cancel_compare.clicked.connect(self._cancel_compare)
        self.btn_cancel_compare.hide()
        self.lbl_compare = theme.label("수를 둔 뒤 눌러보세요. 실전 수와 내가 둔 수를 비교해 줘요.", role="small")
        self.lbl_compare.setWordWrap(True)
        self.btn_save_record = QPushButton("탐색 기록 저장")
        self.btn_save_record.setProperty("variant", "ghost")
        self.lbl_problem = theme.label("지금 국면을 나중에 풀 문제로 저장", role="small")
        self.input_target = QLineEdit()
        self.input_target.setPlaceholderText("정답 수 예: Nf3")
        self.btn_save_problem = QPushButton("문제로 저장")

        self.btn_undo.clicked.connect(self._undo)
        self.btn_redo.clicked.connect(self._redo)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_save_record.clicked.connect(self._save_record)
        self.btn_save_problem.clicked.connect(self._save_problem)

        for widget in (self.prediction, self.input_question,
                       self.input_target, self.btn_compare,
                       self.btn_save_record, self.btn_save_problem):
            widget.setMinimumWidth(0)
        for widget in (self.prediction, self.input_question,
                       self.input_target):
            widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        side = QWidget()
        side_l = QVBoxLayout(side)
        side_l.setContentsMargins(8, 0, 8, 0)
        side_l.setSpacing(10)
        side_l.addWidget(theme.label("다른 수 둬보기", role="h2"))
        side_l.addWidget(theme.label("궁금한 수를 보드에서 직접 둬보세요.", role="muted"))
        side_l.addWidget(theme.label("1 · 먼저 예측해 보세요", role="h3"))
        side_l.addWidget(self.lbl_info)
        side_l.addWidget(self.prediction)
        side_l.addWidget(theme.label("2 · 보드에서 수를 둬보세요", role="h3"))
        side_l.addWidget(self.lbl_status)
        side_l.addWidget(self.lbl_illegal)
        btns = QHBoxLayout()
        btns.addWidget(self.btn_undo)
        btns.addWidget(self.btn_redo)
        btns.addWidget(self.btn_reset)
        side_l.addLayout(btns)
        side_l.addWidget(theme.label("3 · 엔진은 뭐라 하는지 보세요", role="h3"))
        side_l.addWidget(self.btn_compare)
        side_l.addWidget(self.btn_cancel_compare)
        side_l.addWidget(self.lbl_compare)
        # 처음 보는 사람이 헤매지 않게, 나머지는 접어 둔다.
        self.btn_more = QPushButton("더보기 ▾")
        self.btn_more.setProperty("variant", "ghost")
        self.btn_more.setCheckable(True)
        side_l.addWidget(self.btn_more, 0, Qt.AlignLeft)
        self.more_widget = QWidget()
        more_l = QVBoxLayout(self.more_widget)
        more_l.setContentsMargins(0, 0, 0, 0)
        more_l.setSpacing(10)
        more_l.addWidget(QLabel("메모 (선택)"))
        more_l.addWidget(self.input_question)
        more_l.addWidget(self.btn_flip, 0, Qt.AlignLeft)
        more_l.addWidget(self.btn_fen, 0, Qt.AlignLeft)
        more_l.addWidget(self.lbl_fen)
        more_l.addWidget(self.btn_save_record)
        more_l.addSpacing(8)
        more_l.addWidget(self.lbl_problem)
        more_l.addWidget(self.input_target)
        more_l.addWidget(self.btn_save_problem)
        self.more_widget.hide()
        self.btn_more.toggled.connect(self._toggle_more)
        side_l.addWidget(self.more_widget)
        side_l.addStretch(1)
        # 작은 창에서는 사이드 패널이 스크롤돼 겹치지 않는다 (#194).
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setMinimumWidth(0)
        scroll.setWidget(side)

        body = QHBoxLayout(self)
        body.addWidget(self.board, 3)
        body.addWidget(scroll, 2)
        self._sync()

    # -- 상태 동기화 -------------------------------------------------------
    def _sync(self):
        b = self.state.board()
        turn = "백" if b.turn == chess.WHITE else "흑"
        sequence = self.state.move_sequence_text()
        # FEN은 상시 표시하지 않고 접어 둔다. 대신 둔 수순을 보여준다 (#286 UX-17).
        self.lbl_status.setText(
            f"수순: {sequence} · {turn} 차례" if sequence
            else f"아직 둔 수 없음 · {turn} 차례")
        self.lbl_fen.setText(f"국면 코드: {self.state.fen()}")
        self.btn_undo.setEnabled(self.state.can_undo())
        self.btn_redo.setEnabled(self.state.can_redo())

    def _toggle_more(self, on):
        self.more_widget.setVisible(bool(on))
        self.btn_more.setText("더보기 접기 ▴" if on else "더보기 ▾")

    def _toggle_fen(self, on):
        self.lbl_fen.setVisible(bool(on))
        self.btn_fen.setText("국면 코드(FEN) 접기 ▴" if on else "국면 코드(FEN) 보기 ▾")

    def _flip_board(self):
        self._flipped = not self._flipped
        self.board.set_flipped(self._flipped)

    def _show_state_board(self):
        last = self.state.moves[-1] if self.state.moves else None
        # 방향은 고정된 값을 그대로 쓴다. 차례가 바뀌어도 뒤집지 않는다 (#286 UX-01).
        self.board.set_position(self.state.fen(), flipped=self._flipped,
                                last_move_uci=last)
        self._sync()

    def _invalidate_compare(self):
        """상태가 바뀌면 이전 비교는 stale이므로 버린다 (#185)."""
        self._compare_generation += 1
        self.compare_result = None
        self.lbl_compare.setText("수가 바뀌어서 이전 결과를 버렸어요. 다시 눌러보세요.")

    def _on_illegal(self, reason: str):
        self.lbl_illegal.setText(reason)

    def _on_warning(self, warning: str):
        self.lbl_illegal.setText(warning)

    # -- 예측 --------------------------------------------------------------
    def _chosen_prediction(self):
        if self._prediction_locked:
            return self._prediction
        return self.prediction.currentData()

    def _require_prediction(self) -> bool:
        if self._chosen_prediction():
            return True
        self.lbl_info.setText("먼저 위에서 예측을 골라주세요. 그다음 수를 둘 수 있어요.")
        self.prediction.setFocus()
        return False

    def _lock_prediction(self) -> bool:
        if self._prediction_locked:
            return True
        chosen = self.prediction.currentData()
        if not chosen:
            return False
        self._prediction = chosen
        self._prediction_locked = True
        self.prediction.setEnabled(False)
        return True

    # -- 수 두기 -----------------------------------------------------------
    def _on_move(self, san: str):
        if not self._require_prediction():
            self._show_state_board()
            return
        try:
            uci = self.state.push_san(san)
        except Exception:
            self._show_state_board()
            return
        if len(self.state.moves) == 1 and uci not in self._tried_first_moves:
            self._tried_first_moves.append(uci)
        self._lock_prediction()
        self._invalidate_compare()
        self._show_state_board()

    def _undo(self):
        if self.state.undo() is not None:
            self._invalidate_compare()
        self._show_state_board()

    def _redo(self):
        if self.state.redo() is not None:
            self._invalidate_compare()
        self._show_state_board()

    def _reset(self):
        self.state.reset()
        self._invalidate_compare()
        self._show_state_board()

    # -- 엔진 비교 (비동기·취소 가능) --------------------------------------
    def _compare_alternatives(self):
        alts = list(self._tried_first_moves)
        if self.state.moves and self.state.moves[0] not in alts:
            alts.append(self.state.moves[0])
        return alts

    def _run_compare(self):
        if not self._require_prediction():
            return
        self._lock_prediction()
        if self._compare_worker is not None and self._compare_worker.isRunning():
            return
        alt = self._compare_alternatives()
        original = _uci_of(self.start_fen, self.original_san)
        generation = self._compare_generation
        engine_factory = self.engine_factory
        start_fen = self.start_fen

        def work(on_progress=None, is_cancelled=None):
            if engine_factory is not None:
                eng = engine_factory()
                ctx = eng.__enter__() if hasattr(eng, "__enter__") else eng
                try:
                    return compare_moves(ctx, start_fen, original_uci=original,
                                         alternative_ucis=alt, is_cancelled=is_cancelled)
                finally:
                    if hasattr(eng, "__exit__"):
                        eng.__exit__(None, None, None)
            cfg = cfg_mod.load_config()
            path = engine_mod.resolve_engine_path(cfg_mod.get(cfg, "stockfish.path", ""))
            depth = max(4, min(16, int(cfg_mod.get(cfg, "stockfish.depth", 12) or 12)))
            with engine_mod.Stockfish(path, depth, hash_mb=64) as eng:
                return compare_moves(eng, start_fen, original_uci=original,
                                     alternative_ucis=alt, is_cancelled=is_cancelled)

        from ui.worker import PipelineWorker

        worker = PipelineWorker(work)
        self._compare_worker = worker
        worker.done.connect(lambda result, g=generation: self._on_compare_done(result, g))
        worker.failed.connect(lambda msg, g=generation: self._on_compare_failed(msg, g))
        worker.ended.connect(lambda _state, g=generation: self._on_compare_ended(g))
        self.btn_compare.setEnabled(False)
        self.btn_cancel_compare.show()
        self.lbl_compare.setText("엔진이 보는 중이에요…")
        worker.start()

    def _cancel_compare(self):
        self._compare_generation += 1
        if self._compare_worker is not None and self._compare_worker.isRunning():
            self._compare_worker.requestInterruption()
        self.lbl_compare.setText("비교를 취소했어요.")
        # 워커가 끝날 때까지 비교 버튼은 비활성으로 둔다(ended에서 복원).
        if self._compare_worker is None or not self._compare_worker.isRunning():
            self.btn_compare.setEnabled(True)
        self.btn_cancel_compare.hide()

    def _on_compare_done(self, result, generation):
        if generation != self._compare_generation:
            return  # stale: 그 사이 국면이 바뀌었거나 취소됨
        self.compare_result = result
        lines = format_compare_lines(result)
        self.lbl_compare.setText("\n".join(lines) if lines else "먼저 보드에서 수를 하나 둬보세요.")

    def _on_compare_failed(self, message, generation):
        if generation != self._compare_generation:
            return
        self.lbl_compare.setText(f"엔진 비교를 못 했어요: {message}")

    def _on_compare_ended(self, generation):
        self.btn_compare.setEnabled(True)
        self.btn_cancel_compare.hide()

    def closeEvent(self, event):  # noqa: N802 - Qt name
        if self._compare_worker is not None and self._compare_worker.isRunning():
            self._compare_worker.requestInterruption()
        super().closeEvent(event)

    # -- 저장 --------------------------------------------------------------
    def _resolved_decision_id(self):
        if self.decision_id is not None:
            return self.decision_id
        if self.game_id:
            try:
                decision = db.get_decision(self.game_id, self.ply)
            except Exception:
                decision = None
            if decision:
                self.decision_id = decision["id"]
        return self.decision_id

    def _save_record(self):
        if not self._require_prediction():
            return
        self._lock_prediction()
        save_exploration_record(
            self.state,
            prediction=self._prediction,
            question=self.input_question.text(),
            compare=self.compare_result,
            game_id=self.game_id or None,
            decision_id=self._resolved_decision_id(),
        )
        prediction_label = {"good": "좋음", "bad": "나쁨",
                            "unsure": "모르겠음"}.get(self._prediction, "선택 안 함")
        QMessageBox.information(
            self, "저장됨",
            f"탐색 기록을 저장했어요. 내 예측은 '{prediction_label}'으로 남겼습니다.")

    def _save_problem(self):
        if not self._require_prediction():
            return
        target = (self.input_target.text() or "").strip()
        fen = self.state.fen()
        if not target:
            QMessageBox.warning(self, "입력 필요", "정답 수(SAN)를 입력하세요. 예: Nf3")
            return
        try:
            board = chess.Board(fen)
            move = board.parse_san(target)
            if move not in board.legal_moves:
                raise ValueError("illegal move")
            target = board.san(move)
        except ValueError:
            QMessageBox.warning(self, "잘못된 수", "현재 국면에서 가능한 SAN 수를 입력하세요.")
            return
        self._lock_prediction()
        exploration_id = save_exploration_record(
            self.state, prediction=self._prediction, question=self.input_question.text(),
            compare=self.compare_result,
            game_id=self.game_id or None, decision_id=self._resolved_decision_id(),
        )
        origin = "mistake" if self.mistake_id else "line"
        save_exploration_as_problem(
            fen=fen,
            context_sans=self.context_sans,
            target_san=target,
            source=self.source,
            source_game_id=self.game_id,
            ply=self.ply + self.state.ply,
            origin=origin,
            mistake_id=self.mistake_id,
            exploration_id=exploration_id,
        )
        origin_label = ("실수 국면에서 만든 문제" if origin == "mistake"
                        else "탐색 국면에서 만든 문제")
        QMessageBox.information(
            self, "저장됨",
            f"훈련 문제로 저장했어요. ({origin_label}로 복습에 나옵니다.)")


class ReviewPanel(QWidget):
    finished = Signal(dict)

    def __init__(self, items, item_type, wrong_due_seconds=600, title="복습", parent=None, practice=False):
        super().__init__(parent)
        self.queue = [dict(item) for item in items]
        self.total = len(self.queue)
        self.item_type = item_type
        self.wrong_due_seconds = wrong_due_seconds
        self.practice = practice
        self.done = self.correct_first_try = self.revealed = 0
        self.session_results = []
        self.attempted = set()
        self._attempt_counts = {}
        self._exposed = set()
        self._last_uci = None
        self._feedback = False
        self._replay_moves = []
        self._replay_index = 0
        # #184 시도 기록: 힌트 단계·후보 수·소요 시간·자신감
        self._hint_level = 0
        self._candidates = []
        self._item_started_at = None
        self._save_error = ""
        self._move_warning = ""
        # #236 훈련 흐름: 위협 -> 안전한 수 -> 최선수 비교
        self._pending = None
        self._move_grade = ""
        self._chosen_san = ""
        # 소거법 방지: 소모한 오답 수와 이미 둔 오답 목록
        self._wrong_sans = []
        self._wrong_count = 0
        self._free_unknown_used = False
        # 두 번 틀리면 바로 답을 주지도, 영영 숨기지도 않는다.
        # 힌트를 주고 마지막 한 번을 더 준 뒤에야 공개한다.
        self._hint_round = False
        self._empty = False
        # 1단계 판정(맞아요/아쉬워요)은 확인용이라 잠깐만 남긴다.
        self._threat_verdict = ""
        self._verdict_timer = QTimer(self)
        self._verdict_timer.setSingleShot(True)
        self._verdict_timer.timeout.connect(self._expire_threat_verdict)
        # 창 제목과 같은 제목을 본문에 또 쓰지 않는다. 점수만 남긴다.
        header = QHBoxLayout()
        self.lbl_score = theme.label("", role="small")
        header.addWidget(self.lbl_score, 1, Qt.AlignRight)
        self.progress = QProgressBar()
        self.progress.setFormat("")
        self.progress.setFixedHeight(4)
        self.progress.setObjectName("ReviewProgress")
        self.board = ChessBoard()
        self.board.movePlayedUci.connect(self._remember_uci)
        self.board.moveMade.connect(self._on_move)
        self.lbl_step = theme.label("", role="caption")
        self.lbl_section = theme.label("", role="caption")
        self.lbl_turn = theme.label("", role="small")
        self.lbl_turn.setWordWrap(True)
        self.lbl_prompt = theme.label("", role="h2")
        self.lbl_context = theme.label("", role="muted")
        self.lbl_context.setObjectName("ReviewNotation")
        self.lbl_feedback = theme.label("", role="h2")
        self.lbl_reason = theme.label("", role="muted")
        self.board.illegalMove.connect(self._set_reason)
        self.board.moveWarning.connect(self._remember_warning)
        for label in (self.lbl_section, self.lbl_prompt, self.lbl_context, self.lbl_feedback, self.lbl_reason):
            label.setWordWrap(True)
        self.btn_reveal = QPushButton("정답 보기")
        self.btn_reveal.setProperty("variant", "quiet")
        self.btn_reveal.clicked.connect(self._reveal)
        self.btn_next = QPushButton("다음 문제")
        self.btn_next.setProperty("variant", "primary")
        self.btn_next.clicked.connect(self._after_feedback)
        self.btn_retry = QPushButton("다시 풀어보기")
        self.btn_retry.setProperty("variant", "ghost")
        self.btn_retry.clicked.connect(self._show_current)
        self.btn_explore = QPushButton("다른 수 둬보기")
        self.btn_explore.setProperty("variant", "quiet")
        # 피드백 전에 열면 엔진 비교로 정답을 보고도 기록이 남지 않는다.
        # 피드백(정답 확인·포기·정답) 뒤에만 연다 (#286 UX-02).
        self.btn_explore.setEnabled(False)
        self.btn_explore.setToolTip(
            "먼저 답하거나 정답을 확인한 뒤에 열립니다. "
            "피드백 전에 엔진 비교로 정답을 보는 길을 막기 위해서예요.")
        self.btn_explore.clicked.connect(self._open_explore)
        self.btn_hint = QPushButton("힌트 보기")
        self.btn_hint.setProperty("variant", "primary")
        self.btn_hint.clicked.connect(self._show_hint)
        # 2단계에서 수를 못 찾아도 막히지 않게, 정답으로 가는
        # 버튼을 대놓고 둔다. 안내문만으로는 멈추는 사례가 반복됐다.
        self.btn_skip_move = QPushButton("못 찾겠어요")
        self.btn_skip_move.setProperty("variant", "ghost")
        self.btn_skip_move.clicked.connect(self._reveal)
        self.btn_skip_move.hide()
        self.lbl_hint = theme.label("", role="small")
        self.lbl_hint.setWordWrap(True)
        self.lbl_threat_help = theme.label(
            "고르면 맞았는지 바로 알려드려요.", role="small")
        self.lbl_threat_help.setWordWrap(True)
        self.lbl_confidence_help = theme.label(
            "통과와는 상관없어요.", role="small")
        self.btn_confidence = QPushButton("자신감 기록")
        self.btn_confidence.setProperty("variant", "quiet")
        self.btn_confidence.setCheckable(True)
        self.btn_confidence.toggled.connect(self._toggle_confidence)
        self.btn_context = QPushButton("이전 기보")
        self.btn_context.setProperty("variant", "quiet")
        self.btn_context.setCheckable(True)
        self.btn_context.toggled.connect(self._toggle_context)
        self.lbl_confidence_help.setWordWrap(True)
        self.confidence = QComboBox()
        self.confidence.addItem("기록 안 함", None)
        self.confidence.addItem("잘 모르겠어요", 0.25)
        self.confidence.addItem("반반이에요", 0.5)
        self.confidence.addItem("확신해요", 0.9)
        self.confidence.currentIndexChanged.connect(self._on_confidence_chosen)
        self.btn_give_up = QPushButton("나중에 풀기")
        self.btn_give_up.setProperty("variant", "quiet")
        self.btn_give_up.clicked.connect(self._give_up)
        self.threat = QComboBox()
        for value, label in learning.THREAT_OPTIONS:
            self.threat.addItem(label, value)
        self.threat.currentIndexChanged.connect(self._on_threat_chosen)
        # #239: 나머지 후보는 답한 뒤에만, 기본 접힘으로 펼친다.
        self.btn_candidates = QPushButton("다른 후보 보기")
        self.btn_candidates.setProperty("variant", "quiet")
        self.btn_candidates.setCheckable(True)
        self.btn_candidates.toggled.connect(self._toggle_candidates)
        self.lbl_candidates = theme.label("", role="small")
        self.lbl_candidates.setWordWrap(True)
        self.lbl_candidates.hide()
        self.btn_candidates.hide()

        self.replay = QWidget()
        replay_layout = QVBoxLayout(self.replay)
        replay_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_my_line = QPushButton("실전 수순 보기")
        self.btn_my_line.setProperty("variant", "quiet")
        self.btn_best_line = QPushButton("배울 수순 보기")
        self.btn_best_line.setProperty("variant", "quiet")
        self.btn_my_line.clicked.connect(lambda: self._start_replay(False))
        self.btn_best_line.clicked.connect(lambda: self._start_replay(True))
        replay_layout.addWidget(self.btn_my_line)
        replay_layout.addWidget(self.btn_best_line)
        self.lbl_replay = theme.label("", role="small")
        self.lbl_replay.setWordWrap(True)
        replay_layout.addWidget(self.lbl_replay)
        navigation = QHBoxLayout()
        self.btn_previous = QPushButton("← 이전 수")
        self.btn_previous.setProperty("variant", "quiet")
        self.btn_step = QPushButton("다음 수 →")
        self.btn_step.setProperty("variant", "quiet")
        self.btn_previous.clicked.connect(lambda: self._step_replay(-1))
        self.btn_step.clicked.connect(lambda: self._step_replay(1))
        navigation.addWidget(self.btn_previous)
        navigation.addWidget(self.btn_step)
        replay_layout.addLayout(navigation)

        for widget in (self.threat, self.confidence,
                       self.btn_hint, self.btn_next, self.btn_retry,
                       self.btn_explore, self.btn_context, self.btn_reveal,
                       self.btn_confidence, self.btn_give_up):
            widget.setMinimumWidth(0)
        for widget in (self.threat, self.confidence):
            widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        side = QWidget()
        side.setObjectName("ReviewSide")
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(16, 2, 12, 0)
        side_layout.setSpacing(8)
        # 맨 위 한 줄: 어느 대국 몇 수째인지와 지금 단계만.
        meta = QHBoxLayout()
        meta.addWidget(self.lbl_section)
        meta.addStretch(1)
        meta.addWidget(self.lbl_step)
        side_layout.addLayout(meta)
        for widget in (self.lbl_prompt, self.lbl_turn,
                       self.lbl_threat_help, self.threat,
                       self.lbl_feedback,
                       self.btn_hint, self.btn_skip_move, self.lbl_hint, self.lbl_reason,
                       self.btn_candidates, self.lbl_candidates, self.replay,
                       self.btn_retry, self.btn_explore, self.btn_next):
            side_layout.addWidget(widget)
        # 보조 행동은 글자 링크로. 한 줄로 늘어놓으면 패널보다 넓어져
        # 마지막 링크가 잘리므로 두 칸씩 접는다.
        links = QGridLayout()
        links.setHorizontalSpacing(14)
        links.setVerticalSpacing(2)
        for index, widget in enumerate((self.btn_context, self.btn_reveal,
                                        self.btn_confidence, self.btn_give_up)):
            links.addWidget(widget, index // 2, index % 2, Qt.AlignLeft)
        links.setColumnStretch(2, 1)
        side_layout.addLayout(links)
        for widget in (self.lbl_context, self.lbl_confidence_help,
                       self.confidence):
            side_layout.addWidget(widget)
        side_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setMinimumWidth(0)
        scroll.setWidget(side)
        body = QHBoxLayout()
        body.addWidget(self.board, 3)
        body.addWidget(scroll, 2)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.addLayout(header)
        root.addWidget(self.progress)
        root.addLayout(body, 1)
        self._show_current()

    # 빈 라벨이 자리를 차지해 간격이 벌어지지 않게, 글자가 있을 때만 보인다.
    def _set_feedback(self, text):
        self.lbl_feedback.setText(text)
        self.lbl_feedback.setVisible(bool(text))

    def _set_reason(self, text):
        self.lbl_reason.setText(text)
        self.lbl_reason.setVisible(bool(text))

    def _set_hint(self, text):
        self.lbl_hint.setText(text)
        self.lbl_hint.setVisible(bool(text))

    def _show_current(self):
        if not self.queue:
            if self.total == 0:
                self._show_empty()
            else:
                self._finish()
            return
        item = self.queue[0]
        self._feedback = False
        self._feedback_hides_answer = False
        self._last_uci = None
        self._hint_level = 0
        self._candidates = []
        self._save_error = ""
        self._move_warning = ""
        self._pending = None
        self._move_grade = ""
        self._chosen_san = ""
        # 소거법 방지: 소모한 오답 수와 이미 둔 오답 목록
        self._wrong_sans = []
        self._wrong_count = 0
        self._free_unknown_used = False
        self._hint_round = False
        self._threat_verdict = ""
        self._verdict_timer.stop()
        self._item_started_at = time.monotonic()
        self.progress.setRange(0, max(1, self.total))
        self.progress.setValue(self.done)
        self.lbl_score.setText(f"{self.done + 1}번째 문제 / 전체 {self.total}개")
        self.board.set_position(item["fen"])
        self.board.set_interactive(True)
        position = chess.Board(item["fen"])
        source = {"human": "사람전", "bot": "봇전"}.get(item.get("source"), "")
        mode = "연습" if self._is_practice(item) else ""
        white_turn = bool(position.turn == chess.WHITE)
        turn_text = "백 차례예요." if white_turn else "흑 차례예요."
        last_san = _last_context_san(item.get("context_sans") or "")
        if last_san:
            turn_text += f" 상대는 방금 {last_san}를 뒀어요."
        if item["id"] not in self._exposed:
            turn_text += " 기회는 두 번, 그다음엔 힌트 보고 한 번 더예요."
        self.lbl_turn.setText(turn_text)
        self.lbl_turn.show()
        self.lbl_prompt.show()
        tc_label = _time_control_label(item.get("time_control"))
        self.lbl_section.setText(
            " ".join(x for x in (tc_label, source,
                                 f"{position.fullmove_number}수째") if x)
            + (" (연습)" if mode else ""))
        self.lbl_context.setText("이전 기보\n" + (item.get("context_sans") or "시작 국면"))
        if item.get("session_reason"):
            self.lbl_context.setText(self.lbl_context.text() + "\n오늘 세션: " + str(item["session_reason"]))
        if self._is_learning_item(item) and item.get("forced"):
            self.lbl_prompt.setText("상대가 뭘 노릴까요?")
        elif self._is_learning_item(item):
            self.lbl_prompt.setText("상대가 뭘 노릴까요?")
        else:
            self.lbl_prompt.setText("더 좋은 수를 두세요")
        if self._type(item) == "problem" and item.get("exploration_id"):
            self.lbl_prompt.setText("탐색에서 저장한 수를 다시 찾아보세요")
            self.lbl_context.setText(self.lbl_context.text() + "\n직접 지정한 해법입니다. 엔진 최선수로 검증된 수는 아닙니다.")
        elif self._type(item) == "problem" and item.get("origin") == "line":
            self.lbl_prompt.setText("실제 대국에서 둔 수를 재현하세요")
            self.lbl_context.setText(self.lbl_context.text() + "\n좋은 수를 찾는 게 아니라 기보를 외우는 연습입니다.")
        if item["id"] in self._exposed:
            self.lbl_prompt.setText("방금 본 수를 보드에서 연습하세요")
            self.lbl_context.setText("정답을 본 뒤의 연습입니다. 복습 성공으로 다시 기록하지 않습니다.")
        self._set_feedback("")
        theme.set_state(self.lbl_feedback, "muted")
        self.lbl_threat_help.setText(
            "고르면 맞았는지 바로 알려드려요.")
        self._set_reason("")
        self._set_hint("")
        self.lbl_candidates.clear()
        self.lbl_candidates.hide()
        self.btn_candidates.hide()
        self.btn_candidates.setChecked(False)
        self.btn_candidates.setText("다른 후보 보기")
        self.confidence.setCurrentIndex(0)
        self.threat.setCurrentIndex(0)
        exposed = item["id"] in self._exposed
        # 이미 정답을 본 뒤의 연습에서는 탐색을 허용한다. 그 외에는
        # 피드백이 나올 때까지 잠근다 (#286 UX-02).
        self.btn_explore.setEnabled(exposed)
        self.btn_explore.setVisible(exposed)
        # #236: 실수 카드는 위협을 고르기 전에는 보드를 잠근다.
        threat_gate = self._is_learning_item(item) and not exposed
        self.lbl_threat_help.setVisible(threat_gate)
        self.threat.setVisible(threat_gate)
        self.threat.setEnabled(threat_gate)
        self.lbl_step.setText("1/2단계" if threat_gate else "")
        self.lbl_context.hide()
        self.btn_context.setChecked(False)
        self.btn_context.setText("이전 기보")
        self.btn_context.show()
        self.confidence.hide()
        self.lbl_confidence_help.hide()
        self.btn_confidence.setChecked(False)
        # 자신감은 단계 진행과 무관한데 1·2단계에 보이면 골라도
        # 다음으로 안 넘어가는 막다른 길로 읽힌다. 학습 흐름에서는 숨긴다.
        self.btn_confidence.setVisible(not exposed and not threat_gate)
        self.btn_skip_move.hide()
        if threat_gate:
            self.board.set_interactive(False)
        self.lbl_confidence_help.setVisible(False)
        self.confidence.setVisible(False)
        self.btn_hint.setVisible(not exposed)
        self.btn_hint.setEnabled(True)
        self.btn_hint.setText("힌트 보기")
        self.btn_give_up.setVisible(not exposed)
        self.btn_give_up.setEnabled(True)
        self.btn_reveal.show()
        self.btn_reveal.setEnabled(True)
        self.btn_retry.hide()
        self.btn_next.hide()
        self.replay.hide()
        if not _uci_of(item["fen"], self._target(item)):
            self._show_feedback("풀이 정보가 없어 건너뜁니다",
                                "이 문제는 기록을 변경하지 않습니다.",
                                state="muted")

    def _show_empty(self):
        """빈 복습 큐는 오류가 아니라 이유를 설명한다 (#290 UX-20)."""
        self._empty = True
        self._feedback = True
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.lbl_score.setText("복습할 문제 0개")
        self.board.set_position(chess.STARTING_FEN)
        self.board.set_interactive(False)
        self.lbl_section.setText("")
        self.lbl_step.setText("")
        self.lbl_turn.setText("")
        self.lbl_turn.hide()
        self.lbl_prompt.setText("지금 복습할 문제가 없어요")
        self.lbl_prompt.show()
        theme.set_state(self.lbl_feedback, "muted")
        self._set_feedback("")
        self.lbl_context.setText(
            "복습 시간이 된 실수가 없거나, 아직 분석한 대국이 없어요. "
            "대국을 가져와 분석하면 놓친 수가 복습 문제로 쌓입니다.")
        self._set_reason("")
        self._set_hint("")
        self.lbl_context.show()
        for widget in (self.lbl_threat_help, self.threat, self.btn_context, self.btn_skip_move,
                       self.lbl_confidence_help, self.confidence, self.btn_hint,
                       self.btn_reveal, self.btn_give_up,
                       self.btn_candidates, self.lbl_candidates,
                       self.replay, self.btn_retry, self.btn_explore):
            widget.hide()
        self.btn_next.setText("닫기")
        self.btn_next.show()
        self.btn_next.setFocus()

    def _is_practice(self, item):
        return self.practice or item.get("practice", False)

    def _type(self, item):
        return item.get("item_type") or self.item_type

    def _target(self, item):
        return item.get("best_san", "") if self._type(item) == "mistake" else item.get("target_san", "")

    def _engine_candidates(self, item):
        return learning.parse_candidates(item.get("candidates_json"))

    def _is_learning_item(self, item):
        # 실수 카드와, 후보가 연결된 실수 파생 문제는 같은 훈련 흐름을 쓴다.
        return self._type(item) == "mistake" or (
            item.get("origin") == "mistake"
            and bool(self._engine_candidates(item)))

    def _learn_san(self, item):
        if not self._is_learning_item(item):
            return self._target(item)
        if item.get("learn_san"):
            return item["learn_san"]
        candidates = self._engine_candidates(item)
        if candidates:
            chosen = learning.choose_learn_move(
                item["fen"], candidates, item.get("eval_before"),
                item.get("time_control") or "")
            if chosen.get("san"):
                return chosen["san"]
        return self._target(item)

    def _grade_for(self, item, san):
        candidates = self._engine_candidates(item)
        if candidates:
            return learning.grade_move(
                candidates, san, item.get("eval_before"),
                item.get("time_control") or "")
        # 옛 카드: 후보 평가가 없어 저장된 인정 수만으로 등급을 매긴다.
        if san and san == self._target(item):
            grade = "best"
        elif san in self._accepted(item):
            grade = "good"
        else:
            grade = "unsafe"
        return {"grade": grade, "diff": None, "allowance": None,
                "rank": None, "san": san}

    def _toggle_context(self, on):
        self.lbl_context.setVisible(bool(on))
        self.btn_context.setText("기보 접기" if on else "이전 기보")

    def _toggle_confidence(self, on):
        self.confidence.setVisible(bool(on))
        self.lbl_confidence_help.setVisible(bool(on))

    def _on_threat_chosen(self, _index=0):
        if self._feedback or self._pending or not self.queue:
            return
        chosen = self.threat.currentData()
        if not chosen:
            return
        item = self.queue[0]
        actual = learning.detect_threat(item["fen"], item.get("reply_san") or "")
        actual_label = learning.THREAT_LABELS.get(actual, "기타")
        # 고른 즉시 맞았는지 알려준다. 정답을 본 뒤 바꿀 수 없게 잠근다.
        self.threat.setEnabled(False)
        self.threat.hide()
        self.lbl_threat_help.hide()
        self.board.set_interactive(True)
        self.board.setFocus()
        self.lbl_step.setText("2/2단계")
        self.lbl_prompt.setText("안전한 수를 두세요")
        # 다음 버튼이 있는 단계가 아니다. 보드에서 직접 두면 바로
        # 넘어간다는 것을 여기서 분명히 말한다 (안내가 없어 멈춘 사례).
        self.lbl_turn.setText(
            "보드에서 기물을 눌러 두세요. 못 찾으면 아래 버튼을 누르세요. 기회는 두 번, 그다음엔 힌트 보고 한 번 더예요.")
        self.btn_skip_move.show()
        if chosen == actual:
            verdict, state = f"✓ 맞아요! {actual_label}", "success"
        elif chosen == "unsure":
            verdict, state = f"괜찮아요. 실제 위협은 '{actual_label}'예요.", "accent"
        else:
            verdict, state = f"✗ 아쉬워요. 실제 위협은 '{actual_label}'예요.", "danger"
        self._set_feedback(verdict)
        theme.set_state(self.lbl_feedback, state)
        self._set_reason("")
        # 정답 판정이 2단계 내내 유지되면 지금 할 일과 섞인다.
        # 확인한 뒤에는 넘기고, 안전한 수 찾기에 집중하게 한다.
        self._threat_verdict = verdict
        self._verdict_timer.start(3500)

    def _expire_threat_verdict(self):
        verdict, self._threat_verdict = self._threat_verdict, ""
        # 그 사이 오답 피드백 등 다른 문구가 왔으면 그쪽을 지우지 않는다.
        if self._feedback or self._pending:
            return
        if verdict and self.lbl_feedback.text() == verdict:
            self._set_feedback("")

    def _on_confidence_chosen(self, _index=0):
        if self._feedback or self._pending or not self.queue:
            return
        if self.confidence.currentData() is not None:
            self.lbl_confidence_help.setText("기록했어요.")
        else:
            self.lbl_confidence_help.setText(
                "통과와는 상관없어요.")

    def _toggle_candidates(self, on):
        self.lbl_candidates.setVisible(bool(on))
        self.btn_candidates.setText("후보 접기" if on else "다른 후보 보기")

    def _remember_uci(self, uci):
        self._last_uci = uci

    def _remember_warning(self, warning):
        self._move_warning = warning

    def _show_hint(self):
        if not self.queue or self._feedback or self._pending:
            return
        item = self.queue[0]
        # #236: 힌트는 위협 -> 후보 좁히기 -> 배울 수 순서다.
        # 엔진 최선수의 출발/도착 칸을 바로 알려주지 않는다.
        learn_san = self._learn_san(item)
        uci = _uci_of(item["fen"], learn_san)
        if not uci:
            return
        self._hint_level = min(3, self._hint_level + 1)
        move = chess.Move.from_uci(uci)
        board = chess.Board(item["fen"])
        piece = board.piece_at(move.from_square)
        from core.rules_explain import PIECE_NAMES
        piece_name = PIECE_NAMES[piece.piece_type] if piece else "기물"
        if self._hint_level == 1:
            self._set_hint(
                learning.threat_hint(item["fen"], item.get("reply_san") or ""))
        elif self._hint_level == 2:
            self.board.glow_square(move.from_square)
            self._set_hint(
                f"힌트: {chess.square_name(move.from_square)}의 "
                f"{piece_name}을 움직이는 수부터 보세요.")
        else:
            self.board.show_hint(uci)
            self._set_hint("힌트: 화살표 방향으로 두는 수예요.")
            self.btn_hint.setEnabled(False)
        if self._hint_level < 3:
            self.btn_hint.setText("힌트 더 보기")

    def _give_up(self):
        if not self.queue or self._feedback or self._pending:
            return
        item = self.queue[0]
        if item["id"] in self._exposed:
            return
        self._finalize_give_up(item)

    def _finalize_give_up(self, item):
        key = item["id"]
        self.attempted.add(key)
        if not self._is_practice(item):
            self._apply_attempt(item, correct=False,
                                attempts=max(1, self._attempt_counts.get(key, 0)),
                                candidate_san=self._candidates[-1] if self._candidates else "")
        note = ("연습 모드라 일정은 변경하지 않습니다." if self._is_practice(item)
                else f"실패로 기록했어요. {max(1, self.wrong_due_seconds // 60)}분 뒤 다시 복습합니다.")
        self._show_feedback("포기했어요",
                            note + " 정답은 공개하지 않았습니다. 다음에 다시 만나요.",
                            state="accent", hide_answer=True)

    def _accepted(self, item):
        if self._is_learning_item(item):
            candidates = self._engine_candidates(item)
            if candidates:
                accepted = learning.accepted_sans(
                    candidates, item.get("eval_before"),
                    item.get("time_control") or "")
                if accepted:
                    return accepted
        targets = [self._target(item)]
        if self._type(item) == "mistake":
            try:
                targets += json.loads(item.get("accepted_sans") or "[]")
            except (ValueError, TypeError):
                pass
        return list(dict.fromkeys(t for t in targets if t))

    def _why_move_is_problem(self, item, san):
        """오답인 이유를 보드 사실로 말한다.

        엔진 등급(위험/폰 차이)만으로는 왜 문제인지 알 수 없다.
        상대가 바로 메이트하거나 기물을 그냥 잡을 수 있으면
        그 응수를 그대로 말하고, 단정할 수 없으면 빈 문자열을
        돌려 호출 쪽의 일반 안내로 떨어진다.
        """
        try:
            board = chess.Board(item["fen"])
            move = board.parse_san(san)
        except (ValueError, KeyError):
            return ""
        side = board.turn
        board.push(move)
        for reply in board.legal_moves:
            if not board.gives_check(reply):
                continue
            reply_san = board.san(reply)
            board.push(reply)
            mate = board.is_checkmate()
            board.pop()
            if mate:
                return f"이 수를 두면 상대가 {reply_san}로 바로 메이트할 수 있어요."
        values = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
                  chess.ROOK: 5, chess.QUEEN: 9}
        particles = {chess.PAWN: "이", chess.KNIGHT: "가", chess.BISHOP: "이",
                     chess.ROOK: "이", chess.QUEEN: "이"}
        losses = []
        for sq, piece in board.piece_map().items():
            if piece.color != side or piece.piece_type == chess.KING:
                continue
            captures = [m for m in board.legal_moves if m.to_square == sq]
            if not captures:
                continue
            attacker_move = min(
                captures,
                key=lambda m: values.get(board.piece_type_at(m.from_square), 9))
            attacker = board.piece_at(attacker_move.from_square)
            defended = bool(board.attackers(side, sq))
            loss = values[piece.piece_type] - (
                values.get(attacker.piece_type, 9) if defended else 0)
            if loss <= 0:
                continue
            losses.append((loss, sq, piece, attacker_move.from_square, attacker, defended))
        if not losses:
            return ""
        _loss, sq, piece, from_sq, attacker, defended = max(losses, key=lambda x: x[0])
        color = "백" if attacker.color == chess.WHITE else "흑"
        name = PIECE_NAMES[piece.piece_type]
        if defended:
            return (f"이 수를 두면 {chess.square_name(sq)} {name}{particles[piece.piece_type]} "
                    f"{color} {PIECE_NAMES[attacker.piece_type]} "
                    f"{chess.square_name(from_sq)}에게 잡혀요. 되잡아도 더 비싼 기물을 잃어요.")
        return (f"이 수를 두면 {chess.square_name(sq)} {name}{particles[piece.piece_type]} "
                f"{color} {PIECE_NAMES[attacker.piece_type]} "
                f"{chess.square_name(from_sq)}에게 그대로 잡혀요. 위협이 남아 있어요.")

    def _on_move(self, san):
        if not self.queue or self._feedback or self._pending:
            return
        item = self.queue[0]
        graded = self._grade_for(item, san)
        if san not in self._accepted(item):
            if self._last_uci:
                self.board.show_wrong(self._last_uci)
            why = self._why_move_is_problem(item, san)
            if item["id"] in self._exposed:
                # 정답을 본 뒤의 연습은 채점이 아니므로 기회를 세지 않는다.
                self._set_feedback("연습 중이에요. 배울 수를 다시 두어보세요.")
                theme.set_state(self.lbl_feedback, "accent")
                self._set_reason(why)
                return
            outcome = learning.register_wrong_attempt(
                tried=self._wrong_sans, counted=self._wrong_count,
                free_unknown_used=self._free_unknown_used,
                san=san, grade=graded.get("grade"))
            self._wrong_sans = outcome["tried"]
            self._wrong_count = outcome["counted"]
            self._free_unknown_used = outcome["free_unknown_used"]
            if outcome["duplicate"]:
                self._set_feedback("이미 둔 수예요. 다른 수를 찾아보세요.")
                theme.set_state(self.lbl_feedback, "accent")
                self._set_reason(
                    f"같은 수는 기회를 쓰지 않아요. 기회가 {outcome['remaining']}번 남았어요.")
                return
            self._candidates.append(san)
            self.attempted.add(item["id"])
            self._attempt_counts[item["id"]] = self._attempt_counts.get(item["id"], 0) + 1
            if outcome["exhausted"] and not self._hint_round:
                # 두 번 틀렸다고 바로 답을 주면 눌러보고 답 받는 흐름이
                # 되고, 영영 숨기면 뭘 배워야 할지 모른 채 끝난다.
                # 힌트(움직일 기물)를 주고 마지막 한 번을 더 준다.
                self._enter_hint_round(item, why)
                return
            if outcome["exhausted"]:
                # 힌트 뒤에도 못 찾으면 그때는 답을 공개한다.
                # 모른 채 카드만 반복하면 발전이 없다.
                self._finalize_reveal(item, why=why, after_hint=True)
                return
            if outcome["free_unknown"]:
                # 후보(상위 수)에 없는 수는 위험으로 단정하지 않는다.
                # 미측정이라 첫 번은 기회로 세지 않는다.
                self._set_feedback("후보에 없는 수예요. 이건 기회로 세지 않을게요.")
                theme.set_state(self.lbl_feedback, "accent")
                self._set_reason(
                    why or "힌트를 보거나, 모르겠으면 정답 보기를 눌러도 돼요.")
                return
            if graded.get("grade") == "unknown":
                self._set_feedback("후보에 없는 수예요. 기회가 한 번 남았어요.")
                theme.set_state(self.lbl_feedback, "accent")
                self._set_reason(
                    why or "힌트를 보거나, 모르겠으면 정답 보기를 눌러도 돼요.")
                return
            self._set_feedback("아직 위험해요. 기회가 한 번 남았어요.")
            theme.set_state(self.lbl_feedback, "danger")
            diff = graded.get("diff")
            detail = (f" 최선수와 차이 {diff:.2f}폰이라 위험 등급입니다."
                      if diff is not None else "")
            self._set_reason(
                ((why + " 위협을 막거나 그 기물을 지키는 수를 찾아보세요.")
                 if why else "위협을 막는 안전한 후보를 다시 찾아보세요.")
                + detail)
            return
        self._candidates.append(san)
        first_try = item["id"] not in self.attempted
        self.attempted.add(item["id"])
        self._attempt_counts[item["id"]] = self._attempt_counts.get(item["id"], 0) + 1
        self._move_grade = graded["grade"]
        self._chosen_san = san
        pending = {"kind": "move", "san": san, "first_try": first_try,
                   "uci": self._last_uci}
        self._finalize_move(item, pending)

    def _finalize_move(self, item, pending):
        san = pending["san"]
        exposed = item["id"] in self._exposed
        if not exposed and not self._is_practice(item):
            self._apply_attempt(item, correct=True, attempts=self._attempt_counts.get(item["id"], 1), candidate_san=san)
        if pending.get("first_try") and not exposed and self._hint_level == 0:
            self.correct_first_try += 1
        if pending.get("uci"):
            self._show_played_move(item, pending["uci"])
        grade = learning.GRADE_LABELS.get(self._move_grade, '기타')
        message = ("연습을 마쳤어요. 일정은 그대로예요" if exposed
                   else f"좋아요! {_san_with_path(item['fen'], san)} · {grade}")
        self._show_feedback(message, self._reason_text(item))

    def _show_played_move(self, item, uci):
        b = chess.Board(item["fen"])
        b.push_uci(uci)
        self.board.set_position(b.fen(), flipped=chess.Board(item["fen"]).turn == chess.BLACK,
                                last_move_uci=uci)
        self.board.show_hint(uci)

    def _reveal(self):
        if not self.queue or self._feedback or self._pending:
            return
        item = self.queue[0]
        self._finalize_reveal(item)

    def _enter_hint_round(self, item, why=""):
        self._hint_round = True
        learn_san = self._learn_san(item)
        uci = _uci_of(item["fen"], learn_san)
        hint = ""
        if uci:
            move = chess.Move.from_uci(uci)
            piece = chess.Board(item["fen"]).piece_at(move.from_square)
            piece_name = PIECE_NAMES[piece.piece_type] if piece else "기물"
            # 도착 칸은 아직 숨긴다. 출발 기물만 알려줘 스스로 찾게 한다.
            self.board.glow_square(move.from_square)
            hint = (f"힌트: {chess.square_name(move.from_square)}의 "
                    f"{piece_name}을 움직이는 수부터 보세요.")
            self._hint_level = max(self._hint_level, 2)
            self.btn_hint.setEnabled(True)
            self.btn_hint.setText("힌트 더 보기")
        self._set_hint(hint)
        self._set_feedback("두 번 틀렸어요. 힌트 보고 마지막 한 번 더 해보세요.")
        theme.set_state(self.lbl_feedback, "accent")
        self._set_reason(
            "\n".join(x for x in (why,
                                  "그래도 못 찾으면 그때 정답을 공개할게요.") if x))

    def _finalize_reveal(self, item, why="", after_hint=False):
        # 정답 공개는 사용자가 정답 보기를 직접 눌렀을 때, 또는
        # 힌트 뒤 마지막 기회까지 틀렸을 때만 한다.
        key = item["id"]
        if key not in self._exposed:
            self.revealed += 1
            if not self._is_practice(item):
                self._apply_attempt(item, correct=False, attempts=max(1, self._attempt_counts.get(key, 1)),
                                    revealed=True,
                                    candidate_san=self._candidates[-1] if self._candidates else "")
        self._exposed.add(key)
        self.attempted.add(key)
        learn_san = self._learn_san(item)
        uci = _uci_of(item["fen"], learn_san)
        if uci:
            self._show_played_move(item, uci)
        note = "" if self._is_practice(item) else f"{max(1, self.wrong_due_seconds // 60)}분 뒤에 다시 나와요."
        lead = ("힌트 뒤에도 못 찾아서 정답을 공개해요." if after_hint else "")
        self._show_feedback(f"배울 수: {_san_with_path(item['fen'], learn_san)}",
                            "\n".join(x for x in (why, lead, self._reason_text(item), note) if x),
                            state="accent")
        self.btn_retry.setVisible(bool(uci))

    def _show_feedback(self, title, reason, state="success", hide_answer=False):
        self._feedback = True
        self._feedback_hides_answer = hide_answer
        self.board.set_interactive(False)
        self.btn_reveal.hide()
        self.btn_hint.hide()
        self.btn_skip_move.hide()
        self.btn_give_up.hide()
        self.confidence.hide()
        self.lbl_confidence_help.hide()
        self.btn_confidence.hide()
        self.btn_context.hide()
        self.lbl_context.hide()
        self.lbl_threat_help.hide()
        self.threat.hide()
        self.lbl_step.setText("")
        self.lbl_prompt.clear()
        self.lbl_prompt.hide()
        # #239: 후보는 피드백 뒤에만, 접힌 상태로 연다. 정답을 숨기는
        # 피드백(포기·기회 소진)에서는 후보 목록 자체가 답이라 열지 않는다.
        item = self.queue[0] if self.queue else {}
        candidates = [] if hide_answer else (self._engine_candidates(item) if item else [])
        if candidates:
            self.lbl_candidates.setText("\n".join(learning.candidate_lines(
                item["fen"], candidates, self._learn_san(item),
                item.get("eval_before"), item.get("time_control") or "")))
            self.btn_candidates.show()
        else:
            self.btn_candidates.hide()
            self.lbl_candidates.hide()
        self._set_feedback(title)
        # 상태별 색상: 성공=success, 포기·정답공개=accent, 오답=danger,
        # 그 외 안내=muted. theme에 있는 상태만 쓴다 (#290 UX-14).
        theme.set_state(self.lbl_feedback, state)
        extras = [x for x in (self._move_warning, self._save_error) if x]
        if extras:
            reason = reason + chr(10) + chr(10).join(extras)
        self._set_reason(reason)
        self.btn_next.setText("세션 결과 보기" if len(self.queue) == 1 else "다음 문제")
        self.btn_next.show()
        # 키보드만으로도 이어서 풀 수 있게 포커스를 다음 문제로 옮긴다.
        self.btn_next.setFocus()
        # 피드백이 나온 뒤에야 탐색(엔진 비교)을 연다 (#286 UX-02).
        # 정답을 숨기는 피드백에서는 탐색·재생도 답을 보여주므로 닫는다.
        self.btn_explore.setEnabled(not hide_answer)
        self.btn_explore.setVisible(not hide_answer)
        self.btn_explore.setToolTip("이 국면에서 다른 수를 두어보고 엔진과 비교합니다.")
        self.replay.setVisible(not hide_answer
                               and self._type(self.queue[0]) == "mistake"
                               and bool(self._target(self.queue[0])))
        self.btn_previous.setEnabled(False)
        self.btn_step.setEnabled(False)
        self.lbl_replay.setText("")
        self.btn_previous.hide()
        self.btn_step.hide()

    def _reason_text(self, item):
        # 피드백은 세 가지만: 실전에서 뭘 뒀고, 상대가 어떻게 응수했고,
        # 다음에 뭘 먼저 볼지. 엔진 수치·테마·후보 목록은 여기서 빼고
        # 궁금한 사람만 "다른 후보 보기"에서 본다.
        if self._type(item) == "problem" and item.get("exploration_id"):
            return "탐색에서 직접 지정한 해법입니다. 엔진 최선수로 검증된 수는 아닙니다."
        if not self._is_learning_item(item):
            return "실제 기보의 지정 수를 재현하는 연습입니다." if item.get("origin") == "line" else "실수 분석에서 찾은 추천 수입니다."
        lines = []
        my_san = item.get("my_san")
        reply = item.get("reply_san")
        if my_san:
            line = f"실전에서는 {_san_with_path(item['fen'], my_san)}를 뒀어요."
            if reply and reply != "-":
                after_my = chess.Board(item["fen"])
                my_uci = _uci_of(item["fen"], my_san)
                if my_uci:
                    after_my.push_uci(my_uci)
                line += f" 상대 응수는 {_san_with_path(after_my.fen(), reply)}였어요."
            lines.append(line)
        learn_san = self._learn_san(item)
        best_san = item.get("best_san")
        if learn_san and best_san and learn_san != best_san and not self._chosen_san:
            lines.append(f"배울 수는 {_san_with_path(item['fen'], learn_san)}예요. 엔진 최선 {_san_with_path(item['fen'], best_san)}가 아니어도 안전해요.")
        threat = learning.detect_threat(item["fen"], reply or "")
        tip = {
            "capture": "다음에는 두기 전에 잡힐 기물이 있는지 먼저 보세요.",
            "check": "다음에는 체크부터 벗어나는 수를 먼저 보세요.",
            "mate": "다음에는 상대의 메이트 위협부터 막으세요.",
        }.get(threat)
        if tip:
            lines.append(tip)
        return "\n".join(lines)

    def _open_explore(self):
        if not self.queue:
            return
        item = self.queue[0]
        if getattr(self, "_feedback_hides_answer", False):
            # 포기·기회 소진 피드백에서는 탐색이 곧 정답 공개다.
            self._set_reason("정답을 공개하지 않은 문제예요. 다음에 다시 만나요.")
            return
        if not self._feedback and item["id"] not in self._exposed:
            # 버튼이 잠겨 있어도 다른 경로로 불릴 수 있으니 여기서도 막는다.
            self._set_reason(
                "다른 수 둬보기는 피드백 뒤에 열립니다. 먼저 답하거나 정답을 확인하세요.")
            return
        dlg = ExploreDialog(
            item.get("fen") or chess.STARTING_FEN,
            game_id=item.get("source_game_id") or "",
            decision_id=item.get("decision_id"),
            source=item.get("source") or "human",
            ply=int(item.get("ply") or 0),
            mistake_id=item.get("id") if self._type(item) == "mistake" else item.get("mistake_id"),
            context_sans=item.get("context_sans") or "",
            original_san=item.get("my_san") or "",
            parent=self,
        )
        dlg.exec()

    def _start_replay(self, best):
        item = self.queue[0]
        try:
            moves = json.loads(item.get("best_line" if best else "reply_line") or "[]")
        except (ValueError, TypeError):
            moves = []
        if not moves:
            b = chess.Board(item["fen"])
            for san in ([item.get("best_san")] if best else [item.get("my_san"), item.get("reply_san")]):
                try:
                    move = b.parse_san(san or "")
                except ValueError:
                    break
                moves.append(move.uci())
                b.push(move)
        b = chess.Board(item["fen"])
        self._replay_moves = []
        for uci in moves:
            try:
                b.push_uci(uci)
            except ValueError:
                break
            self._replay_moves.append(uci)
        self._replay_index = 0
        self.btn_previous.show()
        self.btn_step.show()
        self._render_replay()

    def _step_replay(self, direction):
        self._replay_index = max(0, min(len(self._replay_moves), self._replay_index + direction))
        self._render_replay()

    def _render_replay(self):
        item = self.queue[0]
        b = chess.Board(item["fen"])
        sans = []
        for uci in self._replay_moves[:self._replay_index]:
            move = chess.Move.from_uci(uci)
            sans.append(f"{b.san(move)} ({chess.square_name(move.from_square)}→{chess.square_name(move.to_square)})")
            b.push(move)
        last = self._replay_moves[self._replay_index - 1] if self._replay_index else None
        self.board.set_position(b.fen(), flipped=chess.Board(item["fen"]).turn == chess.BLACK,
                                last_move_uci=last)
        if last:
            self.board.show_hint(last)
        self.lbl_replay.setText(f"{self._replay_index}/{len(self._replay_moves)}수 · " + (" → ".join(sans) or "원래 국면"))
        self.btn_previous.setEnabled(self._replay_index > 0)
        self.btn_step.setEnabled(self._replay_index < len(self._replay_moves))

    def _after_feedback(self):
        if not self._feedback:
            return
        if self._empty:
            self._finish()
            return
        self.done += 1
        self.queue.pop(0)
        self._show_current()

    def _apply_attempt(self, item, *, correct, attempts=1, hint_used=False, revealed=False, candidate_san=""):
        hint_level = max(self._hint_level, 1 if hint_used else 0)
        hint_used = hint_used or hint_level > 0
        grade_name = sr_mod.attempt_grade(correct=correct, attempts=attempts, hint_used=hint_used, revealed=revealed)
        state = sr_mod.review_state_for_attempt(db.row_to_sr(item), correct=correct, attempts=attempts,
                                                hint_used=hint_used, revealed=revealed,
                                                wrong_due_seconds=self.wrong_due_seconds)
        time_ms = None
        if self._item_started_at is not None:
            time_ms = max(0, int((time.monotonic() - self._item_started_at) * 1000))
        candidates = list(self._candidates)
        if candidate_san and (not candidates or candidates[-1] != candidate_san):
            candidates.append(candidate_san)
        # 시도 기록을 먼저 저장한다. 실패하면 한 번 재시도하고, 그래도 안 되면
        # SR 일정을 갱신하지 않은 채 사용자에게 알린다 (#184).
        saved = False
        last_exc = None
        for _ in range(2):
            try:
                db.save_training_attempt(
                    item_type=self._type(item), item_id=item["id"], attempts=attempts,
                    hint_used=hint_used, hint_level=hint_level, revealed=revealed,
                    time_ms=time_ms, confidence=self.confidence.currentData(),
                    candidate_san=candidate_san, candidates=candidates, grade=grade_name,
                    move_grade=self._move_grade,
                    threat_choice=self.threat.currentData() or "",
                    learn_san=self._learn_san(item))
                saved = True
                break
            except Exception as exc:  # 재시도 후에도 실패하면 아래에서 표시
                last_exc = exc
        if not saved:
            self._save_error = (f"시도 기록 저장에 실패했어요 ({last_exc}). "
                                "복습 일정은 갱신하지 않았습니다. 다음에 다시 만나면 다시 기록됩니다.")
            self.session_results.append({"theme": item.get("theme") or "tactic", "grade": grade_name, "revealed": revealed, "move_grade": self._move_grade})
            return
        update = db.update_mistake_sr if self._type(item) == "mistake" else db.update_problem_sr
        try:
            update(item["id"], state, first_try=(grade_name == "first_try"))
        except Exception as exc:
            self._save_error = f"시도 기록은 저장됐지만 복습 일정 갱신에 실패했어요 ({exc})."
            self.session_results.append({"theme": item.get("theme") or "tactic", "grade": grade_name, "revealed": revealed, "move_grade": self._move_grade})
            return
        item.update(vars(state))
        self.session_results.append({"theme": item.get("theme") or "tactic", "grade": grade_name, "revealed": revealed, "move_grade": self._move_grade})

    def _apply(self, item, grade, first_try=False):
        state = sr_mod.review_state(db.row_to_sr(item), grade, self.wrong_due_seconds)
        update = db.update_mistake_sr if self._type(item) == "mistake" else db.update_problem_sr
        update(item["id"], state, first_try=first_try)
        item.update(vars(state))

    def _finish(self):
        self.finished.emit({"total": self.total, "done": self.done,
                            "correct_first_try": self.correct_first_try, "revealed": self.revealed,
                            "feedback": coach.session_feedback(self.session_results)})


class ReviewDialog(QDialog):
    def __init__(self, items, item_type, wrong_due_seconds=600, title="복습", parent=None, practice=False):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(title)
        _fit_dialog(self, 980, 640)
        self.result_stats = {}
        self.panel = ReviewPanel(items, item_type, wrong_due_seconds, title, practice=practice)
        self.panel.finished.connect(self._on_finished)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel)

    def done(self, result):
        super().done(result)
        parent = self.parentWidget()
        window = parent.window() if parent is not None else None
        refresh = getattr(window, "_refresh_all", None)
        if refresh is not None:
            refresh()

    def _on_finished(self, stats):
        if getattr(self, "_finished_shown", False):
            return
        self._finished_shown = True
        self.result_stats = stats
        self.panel.hide()

        # 완료 화면은 복습 패널과 달리 여백 있는 가운데 정렬 카드로 보여준다.
        # (예전에는 여백 0인 레이아웃에 큰 제목·설명을 그대로 붙여 글자가
        # 왼쪽에서 잘리고 가운데가 텅 비어 보였다.)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 32, 40, 32)
        layout.setSpacing(14)
        layout.addStretch(1)

        if not stats.get("total"):
            summary = theme.label("지금 복습할 문제가 없어요", role="h1")
        else:
            summary = theme.label(f"{stats['done']}문제 완료했어요", role="h1")
        summary.setWordWrap(True)
        summary.setAlignment(Qt.AlignCenter)
        layout.addWidget(summary)

        if stats.get("total"):
            stats_line = theme.label(
                f"첫 시도 성공 {stats['correct_first_try']}개 · 정답 확인 {stats['revealed']}개",
                role="muted")
            stats_line.setAlignment(Qt.AlignCenter)
            layout.addWidget(stats_line)

        feedback = stats.get("feedback") or {}
        if not stats.get("total"):
            note_text = ("복습 시간이 된 실수가 없거나 아직 분석한 대국이 없어요. "
                         "대국을 가져와 분석하면 놓친 수가 복습 문제로 쌓입니다.")
        else:
            parts = []
            if feedback.get("summary"):
                parts.append(feedback["summary"])
            checklist = "\n".join(f"□ {x}" for x in feedback.get("checklist", []))
            if checklist:
                parts.append("다음 대국 체크리스트\n" + checklist)
            parts.append("연습 모드에서는 기존 복습 일정을 유지합니다." if self.panel.practice else
                         "정답을 확인한 문제는 재학습 시간이 되면 다시 만납니다.")
            note_text = "\n\n".join(parts)
        note = theme.label(note_text, role="muted")
        note.setWordWrap(True)
        note.setMaximumWidth(560)
        note_row = QHBoxLayout()
        note_row.addStretch(1)
        note_row.addWidget(note)
        note_row.addStretch(1)
        layout.addLayout(note_row)

        close = QPushButton("학습 마치기")
        close.setProperty("variant", "primary")
        close.setMinimumSize(200, 40)
        close.setDefault(True)
        close.clicked.connect(self.accept)
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_row.addWidget(close)
        close_row.addStretch(1)
        layout.addLayout(close_row)

        layout.addStretch(1)
        self.layout().addWidget(page)
        close.setFocus()
