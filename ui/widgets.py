"""Board review, deliberate feedback and engine variation playback."""
from __future__ import annotations

import json
from typing import Optional
import chess
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget
from core import coach, db, sr as sr_mod
from core import config as cfg_mod, engine as engine_mod
from core.explore_compare import compare_moves
from core.exploration import ExploreState, save_exploration_record, save_exploration_as_problem
from core.utils import loss_label
from ui import theme
from ui.board import ChessBoard


def _uci_of(fen: str, san: str) -> Optional[str]:
    try:
        return chess.Board(fen).parse_san(san).uci() if san else None
    except ValueError:
        return None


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


class ExploreDialog(QDialog):
    """실수/복습 국면에서 다른 수를 두어보는 간단 탐색 창."""

    def __init__(self, fen: str, *, game_id: str = "", decision_id=None, source: str = "human", ply: int = 0, mistake_id=None, context_sans: str = "", original_san: str = "", engine_factory=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("다른 수 둬보기")
        self.resize(980, 680)
        self.source = source if source in ("bot", "human") else "human"
        self.game_id = game_id or ""
        self.decision_id = decision_id
        self.mistake_id = mistake_id
        self.context_sans = context_sans or ""
        self.ply = int(ply or 0)
        self.state = ExploreState(start_fen=fen)
        self._prediction = "unsure"
        self.start_fen = fen
        self.original_san = original_san or ""
        self.engine_factory = engine_factory
        self.compare_result = None
        self._prediction_locked = False

        self.board = ChessBoard()
        self.board.set_position(fen)
        self.board.set_interactive(True)
        self.board.moveMade.connect(self._on_move)

        self.lbl_info = theme.label("탐색 전에 이 수가 어떨지 먼저 골라보세요.", role="muted")
        self.lbl_info.setWordWrap(True)
        self.lbl_status = theme.label("", role="small")
        self.lbl_status.setWordWrap(True)

        self.prediction = QComboBox()
        self.prediction.addItem("모르겠음", "unsure")
        self.prediction.addItem("좋음", "good")
        self.prediction.addItem("나쁨", "bad")

        self.btn_undo = QPushButton("되돌리기")
        self.btn_reset = QPushButton("원래 국면")
        self.btn_compare = QPushButton("예측 고정하고 엔진 비교 보기")
        self.btn_compare.clicked.connect(self._run_compare)
        self.lbl_compare = theme.label("비교 결과는 예측을 고정한 뒤에만 보여줍니다.", role="small")
        self.lbl_compare.setWordWrap(True)
        self.btn_save_record = QPushButton("탐색 기록 저장")
        self.btn_save_record.setProperty("variant", "primary")
        self.lbl_problem = theme.label("현재 국면을 훈련 문제로 저장 (정답 수)", role="small")
        self.input_target = QLineEdit()
        self.input_target.setPlaceholderText("예: Nf3 (지금 둘 정답 수)")
        self.btn_save_problem = QPushButton("훈련 문제로 저장")

        self.btn_undo.clicked.connect(self._undo)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_save_record.clicked.connect(self._save_record)
        self.btn_save_problem.clicked.connect(self._save_problem)

        side = QWidget()
        side_l = QVBoxLayout(side)
        side_l.setContentsMargins(8, 0, 8, 0)
        side_l.setSpacing(10)
        side_l.addWidget(theme.label("탐색", role="h2"))
        side_l.addWidget(self.lbl_info)
        row = QHBoxLayout()
        row.addWidget(QLabel("내 예측"))
        row.addWidget(self.prediction, 1)
        side_l.addLayout(row)
        side_l.addWidget(self.lbl_status)
        btns = QHBoxLayout()
        btns.addWidget(self.btn_undo)
        btns.addWidget(self.btn_reset)
        side_l.addLayout(btns)
        side_l.addWidget(self.btn_compare)
        side_l.addWidget(self.lbl_compare)
        side_l.addWidget(self.btn_save_record)
        side_l.addSpacing(8)
        side_l.addWidget(self.lbl_problem)
        side_l.addWidget(self.input_target)
        side_l.addWidget(self.btn_save_problem)
        side_l.addStretch(1)

        body = QHBoxLayout(self)
        body.addWidget(self.board, 3)
        body.addWidget(side, 2)
        self._sync()

    def _sync(self):
        b = self.state.board()
        turn = "백" if b.turn == chess.WHITE else "흑"
        self.lbl_status.setText(f"수순 {self.state.ply}수 · {turn} 차례\nFEN: {self.state.fen()}")

    def _on_move(self, san: str):
        try:
            self.state.push_san(san)
        except Exception:
            self.board.set_position(self.state.fen())
            return
        self.board.set_position(self.state.fen())
        self._lock_prediction()
        self._sync()

    def _lock_prediction(self):
        if not self._prediction_locked:
            self._prediction = self.prediction.currentData() or "unsure"
            self._prediction_locked = True
            self.prediction.setEnabled(False)

    def _run_compare(self):
        self._lock_prediction()
        alt = list(self.state.moves[:1])
        original = _uci_of(self.start_fen, self.original_san)
        try:
            if self.engine_factory is not None:
                eng = self.engine_factory()
                ctx = eng.__enter__() if hasattr(eng, "__enter__") else eng
                try:
                    self.compare_result = compare_moves(ctx, self.start_fen, original_uci=original, alternative_ucis=alt)
                finally:
                    if hasattr(eng, "__exit__"):
                        eng.__exit__(None, None, None)
            else:
                cfg = cfg_mod.load_config()
                path = engine_mod.resolve_engine_path(cfg_mod.get(cfg, "stockfish.path", ""))
                depth = max(4, min(16, int(cfg_mod.get(cfg, "stockfish.depth", 12) or 12)))
                with engine_mod.Stockfish(path, depth) as eng:
                    self.compare_result = compare_moves(eng, self.start_fen, original_uci=original, alternative_ucis=alt)
        except Exception as exc:
            self.lbl_compare.setText(f"[엔진] 비교를 실행하지 못했습니다: {exc}")
            return
        lines = []
        for label, key in (("원래 수", "original"), ("최선수", "best")):
            item = (self.compare_result or {}).get(key)
            if item:
                lines.append(f"{label} {item['san']}: 평가 {item['eval']:+.2f}, 상대 응수 {item.get('reply_san') or '-'}")
        for item in (self.compare_result or {}).get("alternatives") or []:
            lines.append(f"대안 수 {item['san']}: 평가 {item['eval']:+.2f}, 상대 응수 {item.get('reply_san') or '-'}")
        self.lbl_compare.setText("[엔진] " + ("\n".join(lines) if lines else "비교할 수가 없습니다."))

    def _undo(self):
        self.state.undo()
        self.board.set_position(self.state.fen())
        self.board.clear_marks()
        self._sync()

    def _reset(self):
        self.state.reset()
        self.board.set_position(self.state.fen())
        self.board.clear_marks()
        self._sync()

    def _save_record(self):
        self._lock_prediction()
        pred = self._prediction
        row_id = save_exploration_record(
            self.state,
            prediction=pred,
            compare=self.compare_result,
            game_id=self.game_id or None,
            decision_id=self.decision_id,
        )
        QMessageBox.information(self, "저장됨", f"탐색 기록을 저장했어요. (id={row_id}, 예측={pred})")

    def _save_problem(self):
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
            self.state, prediction=self._prediction, compare=self.compare_result,
            game_id=self.game_id or None, decision_id=self.decision_id,
        )
        origin = "mistake" if self.mistake_id else "line"
        pid = save_exploration_as_problem(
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
        QMessageBox.information(self, "저장됨", f"훈련 문제로 저장했어요. (problem id={pid}, 출처={origin})")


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
        header = QHBoxLayout()
        header.addWidget(theme.label(title, role="h1"))
        self.lbl_score = theme.label("", role="small")
        header.addWidget(self.lbl_score, 1, Qt.AlignRight)
        self.progress = QProgressBar()
        self.progress.setFormat("%p%")
        self.progress.setFixedHeight(18)
        self.board = ChessBoard()
        self.board.movePlayedUci.connect(self._remember_uci)
        self.board.moveMade.connect(self._on_move)
        self.lbl_section = theme.label("", role="caption")
        self.lbl_turn = QLabel("")
        self.lbl_turn.setWordWrap(True)
        self.lbl_prompt = theme.label("", role="h1")
        self.lbl_context = theme.label("", role="muted")
        self.lbl_feedback = theme.label("", role="h2")
        self.lbl_reason = theme.label("", role="muted")
        self.board.illegalMove.connect(self.lbl_reason.setText)
        for label in (self.lbl_section, self.lbl_prompt, self.lbl_context, self.lbl_feedback, self.lbl_reason):
            label.setWordWrap(True)
        self.btn_reveal = QPushButton("모르겠어요 · 정답과 해설 보기")
        self.btn_reveal.clicked.connect(self._reveal)
        self.btn_next = QPushButton("다음 문제 →")
        self.btn_next.setProperty("variant", "primary")
        self.btn_next.clicked.connect(self._after_feedback)
        self.btn_retry = QPushButton("답을 가리고 연습하기")
        self.btn_retry.clicked.connect(self._show_current)
        self.btn_explore = QPushButton("다른 수 둬보기")
        self.btn_explore.setProperty("variant", "ghost")
        self.btn_explore.clicked.connect(self._open_explore)

        self.replay = QWidget()
        replay_layout = QVBoxLayout(self.replay)
        replay_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_my_line = QPushButton("내 수와 상대 응수")
        self.btn_best_line = QPushButton("추천 수 살펴보기")
        self.btn_my_line.clicked.connect(lambda: self._start_replay(False))
        self.btn_best_line.clicked.connect(lambda: self._start_replay(True))
        replay_layout.addWidget(self.btn_my_line)
        replay_layout.addWidget(self.btn_best_line)
        self.lbl_replay = theme.label("", role="small")
        self.lbl_replay.setWordWrap(True)
        replay_layout.addWidget(self.lbl_replay)
        navigation = QHBoxLayout()
        self.btn_previous = QPushButton("← 이전 수")
        self.btn_step = QPushButton("다음 수 →")
        self.btn_previous.clicked.connect(lambda: self._step_replay(-1))
        self.btn_step.clicked.connect(lambda: self._step_replay(1))
        navigation.addWidget(self.btn_previous)
        navigation.addWidget(self.btn_step)
        replay_layout.addLayout(navigation)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 0, 8, 0)
        side_layout.setSpacing(14)
        for widget in (self.lbl_section, self.lbl_turn, self.lbl_prompt, self.lbl_context, self.btn_reveal,
                       self.lbl_feedback, self.lbl_reason, self.replay, self.btn_retry, self.btn_explore, self.btn_next):
            side_layout.addWidget(widget)
        side_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(side)
        body = QHBoxLayout()
        body.addWidget(self.board, 3)
        body.addWidget(scroll, 2)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.addLayout(header)
        root.addWidget(self.progress)
        root.addLayout(body, 1)
        self._show_current()

    def _show_current(self):
        if not self.queue:
            self._finish()
            return
        item = self.queue[0]
        self._feedback = False
        self._last_uci = None
        self.progress.setRange(0, max(1, self.total))
        self.progress.setValue(self.done)
        self.lbl_score.setText(f"첫 시도 성공 {self.correct_first_try} · {self.done}/{self.total} 완료")
        self.board.set_position(item["fen"])
        self.board.set_interactive(True)
        position = chess.Board(item["fen"])
        source = {"human": "사람전", "bot": "봇전"}.get(item.get("source"), "")
        mode = "연습 · 복습 일정 유지" if self._is_practice(item) else "오늘의 복습"
        white_turn = bool(position.turn == chess.WHITE)
        turn_text = "백 차례" if white_turn else "흑 차례"
        turn_bg = "#f3f4f6" if white_turn else "#111827"
        turn_fg = "#111827" if white_turn else "#f9fafb"
        turn_border = "#9ca3af" if white_turn else "#374151"
        self.lbl_turn.setText(f"● {turn_text} · 내가 둘 차례")
        self.lbl_turn.setStyleSheet(
            f"QLabel {{ background:{turn_bg}; color:{turn_fg}; border:1px solid {turn_border};"
            " border-radius:10px; padding:10px 12px; font-size:16px; font-weight:700; }"
        )
        self.lbl_section.setText(f"{source} · {position.fullmove_number}수째 · {turn_text}\n{mode}")
        self.lbl_context.setText("이전 기보\n" + (item.get("context_sans") or "시작 국면"))
        if item.get("session_reason"):
            self.lbl_context.setText(self.lbl_context.text() + "\n오늘 세션: " + str(item["session_reason"]))
        self.lbl_prompt.setText("이 국면에서 더 좋은 수를 찾아보세요")
        if self._type(item) == "problem" and item.get("exploration_id"):
            self.lbl_prompt.setText("탐색에서 저장한 수를 다시 찾아보세요")
            self.lbl_context.setText(self.lbl_context.text() + "\n직접 지정한 해법입니다. 엔진 최선수로 검증된 수는 아닙니다.")
        elif self._type(item) == "problem" and item.get("origin") == "line":
            self.lbl_prompt.setText("실제 대국에서 둔 수를 재현하세요")
            self.lbl_context.setText(self.lbl_context.text() + "\n좋은 수를 찾는 게 아니라 기보를 외우는 연습입니다.")
        if item["id"] in self._exposed:
            self.lbl_prompt.setText("방금 본 수를 보드에서 연습하세요")
            self.lbl_context.setText("정답을 본 뒤의 연습입니다. 복습 성공으로 다시 기록하지 않습니다.")
        self.lbl_feedback.clear()
        self.lbl_reason.clear()
        self.btn_reveal.show()
        self.btn_reveal.setEnabled(True)
        self.btn_retry.hide()
        self.btn_next.hide()
        self.replay.hide()
        if not _uci_of(item["fen"], self._target(item)):
            self._show_feedback("풀이 정보가 없어 건너뜁니다", "이 문제는 기록을 변경하지 않습니다.")

    def _is_practice(self, item):
        return self.practice or item.get("practice", False)

    def _type(self, item):
        return item.get("item_type") or self.item_type

    def _target(self, item):
        return item.get("best_san", "") if self._type(item) == "mistake" else item.get("target_san", "")

    def _remember_uci(self, uci):
        self._last_uci = uci

    def _accepted(self, item):
        targets = [self._target(item)]
        if self._type(item) == "mistake":
            try:
                targets += json.loads(item.get("accepted_sans") or "[]")
            except (ValueError, TypeError):
                pass
        return list(dict.fromkeys(targets))

    def _on_move(self, san):
        if not self.queue or self._feedback:
            return
        item = self.queue[0]
        first_try = item["id"] not in self.attempted
        self.attempted.add(item["id"])
        self._attempt_counts[item["id"]] = self._attempt_counts.get(item["id"], 0) + 1
        if san not in self._accepted(item):
            if self._last_uci:
                self.board.show_wrong(self._last_uci)
            self.lbl_feedback.setText("저장된 해법과 달라요. 다시 생각해 보세요.")
            theme.set_state(self.lbl_feedback, "danger")
            self.lbl_reason.setText("다른 좋은 수가 있을 수도 있습니다. 정답과 변형을 보고 비교할 수 있어요.")
            return
        exposed = item["id"] in self._exposed
        if not exposed and not self._is_practice(item):
            self._apply_attempt(item, correct=True, attempts=self._attempt_counts.get(item["id"], 1), candidate_san=san)
        if first_try and not exposed:
            self.correct_first_try += 1
        if self._last_uci:
            self._show_played_move(item, self._last_uci)
        message = "연습 완료 · 재학습 일정은 유지됩니다" if exposed else f"좋아요! {san}"
        self._show_feedback(message, self._reason_text(item))

    def _show_played_move(self, item, uci):
        b = chess.Board(item["fen"])
        b.push_uci(uci)
        self.board.set_position(b.fen(), flipped=chess.Board(item["fen"]).turn == chess.BLACK)
        self.board.show_hint(uci)

    def _reveal(self):
        if not self.queue or self._feedback:
            return
        item = self.queue[0]
        key = item["id"]
        if key not in self._exposed:
            self.revealed += 1
            if not self._is_practice(item):
                self._apply_attempt(item, correct=False, attempts=max(1, self._attempt_counts.get(key, 1)), revealed=True)
        self._exposed.add(key)
        self.attempted.add(key)
        uci = _uci_of(item["fen"], self._target(item))
        if uci:
            self._show_played_move(item, uci)
        note = "연습 모드라 일정은 변경하지 않습니다." if self._is_practice(item) else f"{max(1, self.wrong_due_seconds // 60)}분 뒤 다시 복습합니다. 따라 두는 연습은 일정을 변경하지 않습니다."
        self._show_feedback(f"추천 수: {self._target(item)}", self._reason_text(item) + "\n" + note)
        self.btn_retry.setVisible(bool(uci))

    def _show_feedback(self, title, reason):
        self._feedback = True
        self.board.set_interactive(False)
        self.btn_reveal.hide()
        self.lbl_feedback.setText(title)
        theme.set_state(self.lbl_feedback, "success")
        self.lbl_reason.setText(reason)
        self.btn_next.setText("세션 결과 보기" if len(self.queue) == 1 else "다음 문제 →")
        self.btn_next.show()
        self.replay.setVisible(self._type(self.queue[0]) == "mistake" and bool(self._target(self.queue[0])))
        self.btn_previous.setEnabled(False)
        self.btn_step.setEnabled(False)
        self.lbl_replay.setText("변형을 선택하면 한 수씩 비교할 수 있습니다.")

    def _reason_text(self, item):
        if self._type(item) == "problem" and item.get("exploration_id"):
            return "탐색에서 직접 지정한 해법입니다. 엔진 최선수로 검증된 수는 아닙니다."
        if self._type(item) != "mistake":
            return "실제 기보의 지정 수를 재현하는 연습입니다." if item.get("origin") == "line" else "실수 분석에서 찾은 추천 수입니다."
        text = f"내 수 {item.get('my_san') or '?'}"
        if item.get("loss") is not None:
            text += f"\n[엔진] 저장된 평가 손실: {loss_label(item)}"
        from core import curriculum

        theme_key = item.get("theme") or ""
        if theme_key:
            text += f"\n[해석] 테마: {curriculum.THEMES.get(theme_key, theme_key)}"
        # Regenerate old unlabelled templates without modifying learner history.
        text += "\n" + curriculum.explain(item, theme_key or None)
        reply = item.get("reply_san")
        if reply and reply != "-":
            text += f"\n[엔진] 저장된 상대 응수: {reply}. 아래에서 변형을 확인하세요."
        else:
            text += "\n[엔진] 저장된 상대 응수가 없습니다."
        if len(self._accepted(item)) > 1:
            text += "\n[엔진] 함께 인정되는 저장된 수: " + ", ".join(self._accepted(item))
        return text

    def _open_explore(self):
        if not self.queue:
            return
        item = self.queue[0]
        dlg = ExploreDialog(
            item.get("fen") or chess.STARTING_FEN,
            game_id=item.get("source_game_id") or "",
            decision_id=None,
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
            sans.append(b.san(move))
            b.push(move)
        self.board.set_position(b.fen(), flipped=chess.Board(item["fen"]).turn == chess.BLACK)
        if self._replay_index:
            self.board.show_hint(self._replay_moves[self._replay_index - 1])
        self.lbl_replay.setText(f"{self._replay_index}/{len(self._replay_moves)}수 · " + (" → ".join(sans) or "원래 국면"))
        self.btn_previous.setEnabled(self._replay_index > 0)
        self.btn_step.setEnabled(self._replay_index < len(self._replay_moves))

    def _after_feedback(self):
        if not self._feedback:
            return
        self.done += 1
        self.queue.pop(0)
        self._show_current()

    def _apply_attempt(self, item, *, correct, attempts=1, hint_used=False, revealed=False, candidate_san=""):
        grade_name = sr_mod.attempt_grade(correct=correct, attempts=attempts, hint_used=hint_used, revealed=revealed)
        state = sr_mod.review_state_for_attempt(db.row_to_sr(item), correct=correct, attempts=attempts,
                                                hint_used=hint_used, revealed=revealed,
                                                wrong_due_seconds=self.wrong_due_seconds)
        update = db.update_mistake_sr if self._type(item) == "mistake" else db.update_problem_sr
        update(item["id"], state, first_try=(grade_name == "first_try"))
        try:
            db.save_training_attempt(item_type=self._type(item), item_id=item["id"], attempts=attempts,
                                     hint_used=hint_used, revealed=revealed,
                                     candidate_san=candidate_san, grade=grade_name)
        except Exception:
            pass
        item.update(vars(state))
        self.session_results.append({"theme": item.get("theme") or "tactic", "grade": grade_name, "revealed": revealed})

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
        self.setWindowTitle(title)
        self.resize(1000, 720)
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
        self.result_stats = stats
        self.panel.hide()
        summary = theme.label(f"{stats['done']}문제 완료\n첫 시도 성공 {stats['correct_first_try']}개\n정답 확인 {stats['revealed']}개", role="h1")
        summary.setWordWrap(True)
        self.layout().addWidget(summary)
        feedback = stats.get("feedback") or {}
        checklist = "\n".join(f"□ {x}" for x in feedback.get("checklist", []))
        note = theme.label((feedback.get("summary", "") + "\n다음 대국 체크리스트\n" + checklist + "\n" +
            ("연습 모드에서는 기존 복습 일정을 유지합니다." if self.panel.practice else
             "정답을 확인한 문제는 재학습 시간이 되면 다시 만납니다.")), role="muted")
        note.setWordWrap(True)
        self.layout().addWidget(note)
        close = QPushButton("학습 마치기")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        self.layout().addWidget(close)
