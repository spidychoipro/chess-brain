"""Main page: 내 실수(My Mistakes).

Reviewing my mistakes is the point of the app. The list shows what I lost
the most, and the review button runs the spaced drill on what is due.
"""
from __future__ import annotations

import time

import chess
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from core import config as cfg_mod
from core import db
from core.utils import classify_loss, loss_label
from ui import theme
from ui.board import ChessBoard
from ui.widgets import ExploreDialog, FlowLayout, ReviewDialog, _uci_of
from ui.worker import PipelineWorker


def _fmt_ts(ts: int) -> str:
    if not ts:
        return "-"
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def _fmt_played_at(value) -> str:
    """대국 날짜 표시 (#290 UX-12). PGN 날짜(2026.12.21)를 그대로 읽히게."""
    text = str(value or "").strip()
    if not text or set(text) <= set("?.- "):
        return "-"
    return text.replace(".", "-")[:10]


def _fmt_move_no(row) -> str:
    """실수가 나온 수순. 국면의 수순·차례가 ply 해석보다 확실하다."""
    parts = str(row.get("fen") or "").split()
    if len(parts) >= 6 and parts[1] in ("w", "b") and parts[5].isdigit():
        return f"{parts[5]}수 {'백' if parts[1] == 'w' else '흑'}"
    ply = row.get("ply")
    return f"{int(ply) // 2 + 1}수" if ply is not None else "-"


def _opponent_type_label(row) -> str:
    if row.get("opponent_type") == "coach" or row.get("source") == "coach":
        return "코치"
    return "봇" if row.get("source") == "bot" else "사람"


def _opponent_label(row) -> str:
    """상대 이름이 있으면 이름으로, 없으면 유형으로 특정한다 (#290 UX-12)."""
    name = str(row.get("opponent_name") or "").strip()
    return name or _opponent_type_label(row)


class MistakesTab(QWidget):
    data_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._refresh_worker = None
        self._refresh_pending = False
        self._rows: list = []
        self._previewed = set()
        self._revealed = set()
        self._limit = 100

        self.cb_source = QComboBox()
        self.cb_source.addItem("사람", "human")
        self.cb_source.addItem("봇", "bot")
        self.cb_source.addItem("코치", "coach")
        self.cb_source.addItem("전체", "both")
        # both 로 분석했는데 목록은 Human 만 보여서 '사람만 했다'로 보이던 문제.
        # 기본을 Both 로 둬서 분석한 게 다 보이게 한다.
        self.cb_source.setCurrentIndex(self.cb_source.findData("both"))

        self.cb_only_wrong = QCheckBox("틀린 문제만")
        self.cb_only_wrong.setToolTip("복습에서 한 번 이상 틀린 실수만 표시합니다.")

        # 손실 폰 기준 등급 필터. Grok 지적처럼 '구분이 없다'는 걸 채운다.
        self.cb_grade = QComboBox()
        self.cb_grade.addItem("등급 전체", "all")
        self.cb_grade.addItem("블런더만", "blunder")
        self.cb_grade.addItem("실수 이상", "mistake")
        self.cb_grade.addItem("부정확만", "inaccuracy")

        self.lbl_stats = theme.label("", role="muted")
        self.lbl_stats.setWordWrap(True)
        self.empty_icon = theme.icon_label("empty", 44)
        self.lbl_empty = theme.label("", role="empty")
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.hide()
        self.empty_icon.hide()
        self.btn_analyze_h = QPushButton("사람전 분석")
        self.btn_analyze_b = QPushButton("봇전 분석")
        self.btn_analyze_all = QPushButton("전체 분석")
        for button in (self.btn_analyze_h, self.btn_analyze_b, self.btn_analyze_all):
            button.setToolTip("아직 분석하지 않은 대국을 Stockfish로 분석합니다.")
        # 이 화면의 주 동작은 복습이다. 분석·정리는 메뉴로 접고(#290 UX-12)
        # 복습 시작만 크고 진하게 둬서 위계를 만든다.
        self.btn_review = QPushButton("복습 시작")
        self.btn_review.setToolTip("복습할 시간이 된 실수와 새 실수를 최대 10개 풉니다.")
        self.btn_review.setProperty("variant", "primary")
        self.btn_review.setMinimumSize(150, 46)
        self.btn_analyze_menu = QPushButton("분석 ▾")
        self.btn_analyze_menu.setProperty("variant", "ghost")
        self.btn_analyze_menu.setToolTip("아직 분석하지 않은 대국을 Stockfish로 분석합니다.")
        self.btn_cleanup_menu = QPushButton("정리 ▾")
        self.btn_cleanup_menu.setProperty("variant", "ghost")
        self.btn_cleanup_menu.setToolTip("실수 카드를 정리하거나 정리한 카드를 되돌립니다.")
        self.btn_refresh = QPushButton("새로고침")
        self.btn_refresh.setProperty("variant", "ghost")
        self.btn_cleanup = QPushButton("카드 정리")
        self.btn_cleanup.setToolTip(
            "기존 실수 카드를 현재 기준으로 반복 재검증해, 손실이 임계값 미만이거나 "
            "이미 진 국면·중복 국면인 카드를 제외합니다. 삭제가 아니라 제외 표시라 "
            "되돌릴 수 있고, 학습 기록이 있는 카드는 제외하지 않습니다."
        )
        self.btn_cleanup.setProperty("variant", "ghost")
        self.btn_restore = QPushButton("정리 되돌리기")
        self.btn_restore.setToolTip("카드 정리로 제외한 카드를 전부 되돌립니다.")
        self.btn_restore.setProperty("variant", "ghost")

        # 분석 3개·정리 2개는 메뉴 안으로 접는다. 버튼 자체는 그대로 둬서
        # 기존 연결·작업 중 비활성화가 메뉴 안에서도 똑같이 동작한다.
        self.menu_analyze = QMenu(self.btn_analyze_menu)
        self.menu_cleanup = QMenu(self.btn_cleanup_menu)
        for menu, buttons in (
            (self.menu_analyze,
             (self.btn_analyze_h, self.btn_analyze_b, self.btn_analyze_all)),
            (self.menu_cleanup, (self.btn_cleanup, self.btn_restore)),
        ):
            for button in buttons:
                button.setProperty("variant", "ghost")
                action = QWidgetAction(menu)
                action.setDefaultWidget(button)
                menu.addAction(action)
                button.clicked.connect(menu.close)
        self.btn_analyze_menu.setMenu(self.menu_analyze)
        self.btn_cleanup_menu.setMenu(self.menu_cleanup)

        toolbar = theme.card(flat=True)
        tool_root = QVBoxLayout(toolbar)
        tool_root.setContentsMargins(14, 10, 14, 10)
        tool_root.setSpacing(0)

        # 보이는 동작은 복습·분석·정리·새로고침 4개뿐이다. 필터까지 한
        # 흐름에 넣어 좁은 창에서는 줄바꿈으로 넘긴다.
        action_row = FlowLayout(spacing=8)
        self.action_row = action_row
        action_row.setSpacing(8)
        action_row.addWidget(self.btn_review)
        action_row.addWidget(self.btn_analyze_menu)
        action_row.addWidget(self.btn_cleanup_menu)
        action_row.addWidget(self.btn_refresh)
        action_row.addWidget(QLabel("보기"))
        action_row.addWidget(self.cb_source)
        action_row.addWidget(QLabel("등급"))
        action_row.addWidget(self.cb_grade)
        action_row.addWidget(self.cb_only_wrong)
        tool_root.addLayout(action_row)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.bar.setFormat("%p%")
        self.lbl_progress = theme.label("", role="small")
        self.btn_cancel = QPushButton("중단")
        self.btn_cancel.setProperty("variant", "ghost")
        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(10)
        progress_row.addWidget(self.bar, 1)
        progress_row.addWidget(self.lbl_progress, 2)
        progress_row.addWidget(self.btn_cancel)
        self.progress_box = QWidget()
        self.progress_box.setLayout(progress_row)
        self.progress_box.hide()

        self.btn_more = QPushButton("더 보기")
        self.btn_more.setProperty("variant", "ghost")
        self.btn_more.hide()

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            [
                "손실",
                "등급",
                "상대",
                "날짜",
                "수순",
                "내 수",
                "추천 수",
                "응수",
                "해결",
                "다시 연습",
                "다음 복습",
            ]
        )
        self.table.setMinimumHeight(220)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(44)
        # 상대 이름 열만 남는 너비를 받고, 나머지는 내용 너비로 둔다.
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.verticalHeader().setDefaultSectionSize(34)
        # Review history stays available in row tooltips and the preview caption.
        for column in (8, 9, 10):
            self.table.setColumnHidden(column, True)
        for column, tip in enumerate((
            "평가 손실 (폰 단위). 메이트 관련 국면은 M으로 표시합니다.",
            "엔진 평가 손실에 따른 분류", "대국 상대 이름 (없으면 사람·봇·코치)",
            "대국 날짜", "실수가 나온 수순",
            "실제 대국에서 둔 수", "엔진이 추천하는 수 (기본 숨김, 정답 보기에서 공개)", "내 수에 대한 상대의 응수 (기본 숨김)",
        )):
            self.table.horizontalHeaderItem(column).setToolTip(tip)
        self.table.verticalHeader().setVisible(False)

        # 페이지 스크롤과 표 스크롤이 겹치던 이중 스크롤을 없앤다
        # (#290 UX-12). 머리말·툴바는 고정하고 표만 스크롤한다.
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 18, 28, 18)
        layout.setSpacing(12)
        layout.addWidget(theme.label("내 대국", role="h1"))
        layout.addWidget(
            theme.label(
                "내 대국에서 놓친 수를 확인하고, 복습할 시간이 된 실수부터 다시 풀어보세요.",
                role="muted",
            )
        )
        layout.addWidget(toolbar)
        layout.addWidget(self.lbl_stats)
        layout.addWidget(self.progress_box)
        layout.addWidget(self.empty_icon)
        layout.addWidget(self.lbl_empty)

        # 노테이션을 모르면 SAN 표가 무의미하니, 행을 고르면 보드가 뜨게 한다.
        self.board = ChessBoard()
        self.board.set_interactive(False)
        self.board.setMinimumSize(200, 200)
        self.lbl_preview_title = theme.label("포지션 미리보기", role="h2")
        self.lbl_preview_move = theme.label("", role="small")
        self.lbl_preview_move.setWordWrap(True)
        self.lbl_preview = theme.label("행을 고르면 여기에 포지션이 뜬다.", role="muted")
        self.lbl_preview.setWordWrap(True)
        self.btn_reveal = QPushButton("정답 보기")
        self.btn_reveal.setToolTip(
            "선택한 실수의 추천 수와 상대 응수를 공개합니다. "
            "훈련 전에 보면 복습 기록에 미리 본 것으로 남습니다."
        )
        self.btn_reveal.setProperty("variant", "ghost")
        self.btn_reveal.setEnabled(False)
        self.btn_explore = QPushButton("다른 수 둬보기")
        self.btn_explore.setProperty("variant", "ghost")
        self.btn_explore.setEnabled(False)

        side = QWidget()
        side_l = QVBoxLayout(side)
        side_l.setContentsMargins(0, 0, 0, 0)
        side_l.setSpacing(6)
        side_l.addWidget(self.lbl_preview_title)
        side_l.addWidget(self.board, 1)
        side_l.addWidget(self.lbl_preview_move)
        side_l.addWidget(self.lbl_preview)
        preview_btns = QHBoxLayout()
        preview_btns.setSpacing(8)
        preview_btns.addWidget(self.btn_reveal, 1)
        preview_btns.addWidget(self.btn_explore, 1)
        side_l.addLayout(preview_btns)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.table)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setHandleWidth(16)
        split.setChildrenCollapsible(False)
        # 작은 창에서도 양쪽이 다 보이게, 보드 쪽은 접을 수 있게 최소를 낮춘다.
        split.setSizes([520, 320])
        layout.addWidget(split, 1)
        layout.addWidget(self.btn_more)

        self.btn_refresh.clicked.connect(self.refresh_async)
        self.btn_analyze_h.clicked.connect(lambda: self._analyze("human"))
        self.btn_analyze_b.clicked.connect(lambda: self._analyze("bot"))
        self.btn_analyze_all.clicked.connect(lambda: self._analyze("both"))
        self.btn_review.clicked.connect(self._review)
        self.btn_cleanup.clicked.connect(self._cleanup)
        self.btn_restore.clicked.connect(self._restore_cleanup)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_more.clicked.connect(self._show_more)
        self.btn_explore.clicked.connect(self._explore_current)
        self.btn_reveal.clicked.connect(self._toggle_reveal)
        self.cb_source.currentIndexChanged.connect(self.refresh_async)
        self.cb_grade.currentIndexChanged.connect(self.refresh_async)
        self.cb_only_wrong.stateChanged.connect(self.refresh_async)
        self.table.currentCellChanged.connect(lambda *_: self._on_row())
        self.table.itemDoubleClicked.connect(lambda *_: self._review_current())
        self.lbl_stats.setText("실수 목록을 불러오는 중…")

    def _is_revealed(self, row) -> bool:
        return row["id"] in self._revealed

    def _toggle_reveal(self) -> None:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            return
        row = self._rows[idx]
        if row["id"] in self._revealed:
            self._revealed.discard(row["id"])
        else:
            self._revealed.add(row["id"])
            # 정답을 공개한 카드는 훈련 전에 미리 본 것으로 기록한다.
            self._previewed.add(row["id"])
        self._fill_row(idx, row)
        self._on_row()

    def _fill_row(self, i: int, r) -> None:
        revealed = self._is_revealed(r)
        grade = classify_loss(r.get("loss"))[1]
        vals = [
            "M" if "메이트" in loss_label(r) else f"{float(r.get('loss') or 0):.2f}",
            grade,
            _opponent_label(r),
            _fmt_played_at(r.get("played_at")),
            _fmt_move_no(r),
            r["my_san"],
            r["best_san"] if revealed else "•••",
            (r.get("reply_san") or "-") if revealed else "•••",
            str(r["correct"]),
            str(r["wrong"]),
            _fmt_ts(r["due_at"]),
        ]
        identity = (
            f"{_opponent_label(r)} ({_opponent_type_label(r)}) · "
            f"{_fmt_played_at(r.get('played_at'))} · {_fmt_move_no(r)}"
        )
        if revealed:
            tip = (
                f"{identity}\n{loss_label(r)}\n내 수 {r['my_san']} · 추천 수 {r['best_san']} · 응수 {r.get('reply_san') or '-'}\n"
                f"해결 {r['correct']} · 다시 연습 {r['wrong']} · 다음 복습 {_fmt_ts(r['due_at'])}"
            )
        else:
            tip = (
                f"{identity}\n{loss_label(r)}\n내 수 {r['my_san']} · 추천 수와 응수는 숨김 (정답 보기에서 공개)\n"
                f"해결 {r['correct']} · 다시 연습 {r['wrong']} · 다음 복습 {_fmt_ts(r['due_at'])}"
            )
        for c, v in enumerate(vals):
            item = self.table.item(i, c)
            if item is None:
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, item)
            else:
                item.setText(v)
            item.setToolTip(tip)

    def _on_row(self) -> None:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            self.btn_explore.setEnabled(False)
            self.btn_reveal.setEnabled(False)
            self.btn_reveal.setText("정답 보기")
            self.board.set_position(chess.STARTING_FEN)
            self.board.clear_marks()
            self.lbl_preview_move.setText("")
            self.lbl_preview_title.setText("포지션 미리보기")
            self.lbl_preview.setText("목록에서 실수를 선택하세요. 두 번 누르면 해당 문제를 연습합니다.")
            return
        r = self._rows[idx]
        revealed = self._is_revealed(r)
        self.btn_explore.setEnabled(True)
        self.btn_explore.setToolTip(
            "이 국면에서 다른 수를 두어봅니다."
            if revealed else
            "탐색에서 엔진 비교를 보면 추천 수를 미리 본 것으로 기록돼요.")
        self.btn_reveal.setEnabled(True)
        self.btn_reveal.setText("정답 가리기" if revealed else "정답 보기")
        self.lbl_preview_title.setText("선택한 실수")
        fen = r.get("fen") or chess.STARTING_FEN
        self.board.set_position(fen)
        self.board.clear_marks()
        my_san = r.get("my_san") or ""
        best_san = r.get("best_san") or ""
        reply_san = r.get("reply_san") or ""
        if reply_san == "-":   # 국면이 끝나 응수가 없는 경우
            reply_san = ""
        my_uci = _uci_of(fen, my_san)
        if my_uci:
            self.board.show_wrong(my_uci)
        grade = classify_loss(r.get("loss"))[1]
        if revealed:
            best_uci = _uci_of(fen, best_san)
            if best_uci:
                self.board.show_hint(best_uci)
            self.lbl_preview_move.setText(
                f"빨강: 내 수 {my_san or '?'}  ·  초록: 추천 수 {best_san or '?'}"
            )
            why = f"상대 응수 {reply_san}" if reply_san else "저장된 상대 응수 없음"
        else:
            self.lbl_preview_move.setText(
                f"빨강: 내 수 {my_san or '?'}  ·  추천 수는 숨김"
            )
            why = "추천 수와 상대 응수는 '정답 보기'를 눌러야 보입니다"
        self.lbl_preview.setText(
            f"{_opponent_label(r)} ({_opponent_type_label(r)}) · "
            f"{_fmt_played_at(r.get('played_at'))} · {_fmt_move_no(r)}\n"
            f"{grade} · {loss_label(r)} · {why}\n"
            f"해결 {r['correct']} · 다시 연습 {r['wrong']} · 다음 복습 {_fmt_ts(r['due_at'])}"
        )

    # -- data ---------------------------------------------------------------

    def _filter_state(self):
        source = self.cb_source.currentData()
        return {
            "source": source,
            "src": None if source == "both" else source,
            "only_wrong": self.cb_only_wrong.isChecked(),
            "grade": self.cb_grade.currentData(),
            "limit": self._limit,
        }

    @staticmethod
    def _compute_refresh(state: dict) -> dict:
        """백그라운드 계산: 카운트 + 목록 조회 (테이블 채우기는 UI에서)."""
        src, only_wrong = state["src"], state["only_wrong"]
        # 등급 조건은 LIMIT 전 DB 조회에서 적용하고 카운트도 같은 조건으로
        # 센다 (#287 UX-04). 예전에는 100개를 가져온 뒤 화면에서 걸러서,
        # 101번째부터 있는 등급이 '없어요'로 보였다.
        counts = db.mistake_counts(src, grade=state["grade"])
        gc = db.game_counts(src)
        rows = db.list_mistakes(limit=state["limit"], source=src,
                                only_wrong=only_wrong, grade=state["grade"])
        has_any = bool(rows) or bool(
            db.list_mistakes(limit=1, source=src, only_wrong=only_wrong))
        return {"state": state, "counts": counts, "gc": gc,
                "rows": rows, "has_any": has_any}

    def refresh_async(self, *_args) -> None:
        """탭 전환은 즉시 반응하고, 카운트·목록 조회는 백그라운드로."""
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        state = self._filter_state()
        worker = PipelineWorker(
            lambda on_progress=None: self._compute_refresh(state))
        self._refresh_worker = worker
        worker.done.connect(self._apply_refresh)
        worker.failed.connect(
            lambda msg: self.lbl_stats.setText(f"목록을 불러오지 못했어요: {msg}"))
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    def _on_refresh_ended(self, _state: str) -> None:
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def refresh(self) -> None:
        self._apply_refresh(self._compute_refresh(self._filter_state()))

    def _apply_refresh(self, data: dict) -> None:
        # 계산 중에 필터가 바뀌었으면 낡은 결과를 버리고 다시 계산한다.
        if data["state"] != self._filter_state():
            self._refresh_pending = True
            if self._refresh_worker is None or not self._refresh_worker.isRunning():
                self.refresh_async()
            return
        counts, gc = data["counts"], data["gc"]
        self.lbl_stats.setText(
            f"전체 {counts['total']}  ·  지금 복습 {counts['due']}  ·  "
            f"새 실수 {counts['unreviewed']}  ·  미분석 대국 {gc['pending']}"
        )
        rows = data["rows"]
        self.btn_more.setText(f"{self._limit}개 더 보기 · 전체 {counts['total']}개")
        self.btn_more.setVisible(len(rows) >= self._limit)
        self._rows = rows
        self.lbl_empty.setVisible(not rows)
        self.empty_icon.setVisible(not rows)
        if not rows:
            self.lbl_empty.setText(
                "이 조건에 맞는 실수가 없어요. 필터를 바꿔보세요."
                if data["has_any"]
                else "아직 쌓인 실수가 없어요. Stockfish 경로를 확인한 뒤 "
                     "'분석' 메뉴에서 '사람전 분석'이나 '봇전 분석'을 눌러보세요."
            )
        self.table.setRowCount(0)
        for r in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            self._fill_row(i, r)
        self._on_row()

    def _explore_current(self) -> None:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            return
        item = self._rows[idx]
        if not self._is_revealed(item):
            # 탐색의 엔진 비교로 추천 수를 볼 수 있으므로, 정답 보기와
            # 똑같이 미리보기로 기록한다 (#286 UX-02).
            self._previewed.add(item["id"])
        ExploreDialog(
            item.get("fen") or chess.STARTING_FEN,
            game_id=item.get("source_game_id") or "",
            source=item.get("source") or "human",
            ply=int(item.get("ply") or 0),
            mistake_id=item["id"],
            context_sans=item.get("context_sans") or "",
            original_san=item.get("my_san") or "",
            parent=self,
        ).exec()

    def _show_more(self) -> None:
        self._limit += 100
        self.refresh_async()

    def _cfg(self):
        return cfg_mod.load_config()

    def _review_current(self) -> None:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self._rows):
            return
        cfg = self._cfg()
        dialog = ReviewDialog(
            [self._rows[idx]],
            "mistake",
            wrong_due_seconds=int(cfg_mod.get(cfg, "sr.wrong_due_seconds", 600) or 600),
            title="실수 하나 복습",
            parent=self,
            practice=(self._rows[idx]["id"] in self._previewed or
                      (self._rows[idx].get("due_at") or 0) > int(time.time())),
        )
        dialog.exec()
        self.refresh()

    def _review(self) -> None:
        cfg = self._cfg()
        source = self.cb_source.currentData()
        src = None if source == "both" else source
        items = db.mistakes_due(limit=cfg_mod.session_problem_limit(cfg), source=src,
            only_wrong=self.cb_only_wrong.isChecked(), grade=self.cb_grade.currentData())
        for item in items:
            item["practice"] = item["id"] in self._previewed
        if not items:
            self.lbl_stats.setText(
                "지금 복습할 국면이 없어요. 복습 시간이 된 실수가 없거나 아직 "
                "분석한 대국이 없어요. 오늘 화면의 '대국 가져오기'로 PGN을 읽고 "
                "'분석' 메뉴에서 '사람전 분석'을 눌러보세요."
            )
            return
        cfg = self._cfg()
        dialog = ReviewDialog(
            items,
            "mistake",
            wrong_due_seconds=int(cfg_mod.get(cfg, "sr.wrong_due_seconds", 600) or 600),
            title="내 실수 복습",
            parent=self,
        )
        dialog.exec()
        self.refresh()

    def _analyze(self, source=None) -> None:
        from core import engine as engine_mod
        from core import pipeline

        if source is None:
            source = self.cb_source.currentData()
        selected = None if source == "both" else source
        cfg = self._cfg()
        if not engine_mod.engine_available(cfg_mod.get(cfg, "stockfish.path", "")):
            self.lbl_stats.setText(
                "설정에서 stockfish.exe 경로를 먼저 지정하세요. 경로가 없으면 실수 분석은 꺼져 있어요."
            )
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True)
        self._worker = PipelineWorker(
            pipeline.analyze_mistakes, cfg=cfg, source=selected, auto_sync=True
        )
        self._worker.message.connect(self.lbl_progress.setText)
        self._worker.progressed.connect(self._on_progress)
        self._worker.failed.connect(self._on_failed)
        self._worker.done.connect(self._on_analyzed)
        self._worker.ended.connect(self._on_ended)
        self._worker.start()

    def _cleanup(self) -> None:
        from core import card_filter

        if self._worker is not None and self._worker.isRunning():
            return
        answer = QMessageBox.question(
            self,
            "카드 정리",
            "기존 실수 카드를 현재 기준으로 반복 재검증할까요?\n"
            "손실이 임계값 미만이거나 이미 진 국면·중복 국면인 카드는 제외됩니다.\n"
            "삭제가 아니라 제외 표시라 '정리 되돌리기'로 되돌릴 수 있고,\n"
            "학습 기록이 있는 카드는 제외하지 않습니다.",
        )
        if answer != QMessageBox.Yes:
            return
        self._set_busy(True)
        self._worker = PipelineWorker(card_filter.cleanup_cards, cfg=self._cfg())
        self._worker.message.connect(self.lbl_progress.setText)
        self._worker.progressed.connect(self._on_progress)
        self._worker.failed.connect(self._on_failed)
        self._worker.done.connect(self._on_cleaned)
        self._worker.ended.connect(self._on_ended)
        self._worker.start()

    def _on_cleaned(self, result: dict) -> None:
        from core import card_filter

        checked = int(result.get("checked", 0) or 0)
        excluded = int(result.get("excluded", 0) or 0)
        passes = int(result.get("passes", 0) or 0)
        remaining = int(result.get("remaining", 0) or 0)
        protected = int(result.get("protected", 0) or 0)
        by_reason = result.get("by_reason") or {}
        detail = " · ".join(
            f"{card_filter.REASON_LABELS.get(k, k)} {v}장"
            for k, v in by_reason.items() if v
        )
        msg = (
            f"카드 정리 완료 — {checked}장 검사, {passes}회 반복, "
            f"{excluded}장 제외, {remaining}장 남음."
        )
        if detail:
            msg += f" ({detail})"
        if protected:
            msg += f" 학습 기록이 있어 제외하지 않은 카드 {protected}장."
        if result.get("cancelled"):
            msg += " 중단되어 일부만 정리됐어요."
        self.lbl_stats.setText(msg)
        self.refresh_async()
        self.data_changed.emit()

    def _restore_cleanup(self) -> None:
        from core import card_filter

        if self._worker is not None and self._worker.isRunning():
            return
        restored = card_filter.restore_filtered()
        if restored:
            self.lbl_stats.setText(f"카드 정리로 제외했던 {restored}장을 되돌렸어요.")
        else:
            self.lbl_stats.setText("되돌릴 카드가 없어요. 카드 정리로 제외한 카드가 없습니다.")
        self.refresh_async()
        self.data_changed.emit()

    def _set_busy(self, busy: bool) -> None:
        for button in (
            self.btn_analyze_h,
            self.btn_analyze_b,
            self.btn_analyze_all,
            self.btn_analyze_menu,
            self.btn_review,
            self.btn_cleanup,
            self.btn_cleanup_menu,
            self.btn_restore,
        ):
            button.setEnabled(not busy)
        self.progress_box.setVisible(busy)
        self.btn_cancel.setEnabled(busy)
        if busy:
            self.bar.setRange(0, 1)
            self.bar.setValue(0)
            self.lbl_progress.setText("준비 중…")

    def _on_ended(self, state: str) -> None:
        self._set_busy(False)
        if state == "cancelled":
            self.lbl_progress.setText("중단됨 — 분석이 멈췄어요.")
        elif state == "failed":
            self.lbl_progress.setText("분석이 실패했어요. 설정의 로그를 확인해보세요.")
        else:
            self.lbl_progress.clear()

    def _on_progress(self, done: int, total: int, message: str) -> None:
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(min(done, total))
            self.lbl_progress.setText(message)
        elif message:
            self.lbl_progress.setText(message)

    def _cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self.btn_cancel.setEnabled(False)
            self.lbl_progress.setText("중단 요청함…")

    def _on_failed(self, msg: str) -> None:
        QMessageBox.warning(self, "실수 분석", msg)

    def _on_analyzed(self, result: dict) -> None:
        games = int(result.get("games", 0) or 0)
        mistakes = int(result.get("mistakes", 0) or 0)
        problems = int(result.get("problems", 0) or 0)
        filled = int(result.get("filled", 0) or 0)
        reason = result.get("reason", "")
        if mistakes:
            msg = f"게임 {games}개 분석 완료 — 실수 {mistakes}개 / 복습문제 {problems}개."
            if filled:
                msg += f"\n기존 국면의 상대 응수 {filled}개도 채웠어요."
        elif games:
            msg = (
                f"게임 {games}개를 분석했어요. 현재 기준에 맞는 새 복습 국면은 없어요.\n"
                "더 작은 손실도 살펴보려면 고급 설정의 실수 임계값을 조정해주세요."
            )
        elif reason == "all_analyzed":
            if filled:
                msg = f"새로 분석할 대국은 없어요. 기존 국면의 상대 응수 {filled}개를 채웠어요."
            else:
                msg = "가져온 대국을 모두 분석했어요. 오늘 세션에서 복습해보세요."
        elif not result.get("folder_ok", True):
            msg = (
                "분석할 대국과 로컬 PGN 폴더를 찾지 못했어요:\n"
                f"{result.get('folder', '') or '(비어 있음)'}\n"
                "설정에서 실제 폴더를 고르거나, 드라이브 문자(X:)를 쓰려면 "
                "WinFsp를 설치하고 드라이브를 연결해주세요."
            )
        else:
            msg = (
                "분석할 대국이 없어요. 오늘 화면의 '대국 가져오기'로 PGN을 읽거나 "
                "설정에서 드라이브 파일을 받아보세요."
            )
        remaining = int(result.get("pending_remaining", 0) or 0)
        if remaining:
            msg += f"\n아직 {remaining}판 남았어요. 다시 분석을 누르면 이어서 합니다."
        self.lbl_stats.setText(msg.replace("\n", " "))
        self.refresh_async()
        self.data_changed.emit()
