"""Group existing learning screens under the five product destinations."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from core import curriculum, db

from ui import theme
from ui.tabs.home import HomeTab
from ui.tabs.training import TrainingTab
from ui.tabs.stats import StatsTab
from ui.tabs.curriculum import CurriculumTab
import chess
from ui.board import ChessBoard
from ui.widgets import ExploreDialog


class TodayPage(QWidget):
    openReview = Signal()
    openImport = Signal()
    openSetup = Signal(str)
    analyze = Signal(str)
    openTraining = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.home = HomeTab()
        self.training = TrainingTab()
        self.tabs = QTabWidget()
        self.home_scroll = QScrollArea()
        self.home_scroll.setWidgetResizable(True)
        # 가로 스크롤로 숨기지 않는다. 본문이 창 너비에 맞춰 줄어야 한다.
        self.home_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.home_scroll.setFrameShape(QFrame.NoFrame)
        self.home_scroll.setWidget(self.home)
        self.tabs.addTab(self.home_scroll, "오늘 할 일")
        self.tabs.addTab(self.training, "기보 연습")
        self.tabs.tabBar().hide()  # 중첩 탭 제거: 목적지 1개=역할 1개
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self.home.openReview.connect(self.openReview.emit)
        self.home.openImport.connect(self.openImport.emit)
        self.home.openSetup.connect(self.openSetup.emit)
        self.home.analyze.connect(self.analyze.emit)
        self.home.openTraining.connect(self.openTraining.emit)

    def refresh(self):
        self.home.refresh()
        self.training.refresh()

    def refresh_async(self):
        self.home.refresh_async()
        self.training.refresh_async()


class GrowthPage(QWidget):
    openImport = Signal()
    openGames = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stats = StatsTab()
        self.curriculum = CurriculumTab()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.stats, "대국 지표")
        self.tabs.addTab(self.curriculum, "패턴과 훈련")
        self.tabs.tabBar().hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty_card = theme.card()
        empty = QVBoxLayout(self.empty_card)
        self.lbl_empty = theme.label("", role="muted")
        self.lbl_empty.setWordWrap(True)
        self.btn_prepare = QPushButton("확인 중…")
        self.btn_prepare.setProperty("variant", "ghost")
        # 조회 전에는 대국이 있는지 모르므로 눌러도 엉뚱한 곳으로
        # 보내지 않게 비활성화한다. _apply가 값을 채우면 켜진다.
        self.btn_prepare.setEnabled(False)
        self.btn_prepare.clicked.connect(self._prepare)
        empty.addWidget(self.lbl_empty)
        empty.addWidget(self.btn_prepare)
        layout.addWidget(self.empty_card)
        layout.addWidget(self.tabs)
        self._games_total = None
        self._refresh_worker = None
        self._refresh_pending = False
        # 두 탭의 상대 선택이 바뀌면 공유 집계로 한 번에 다시 계산한다.
        self.stats.on_refresh_requested = self.refresh_async
        self.curriculum.on_refresh_requested = self.refresh_async
        self.empty_card.setVisible(False)

    def _compute(self, stats_src, curr_src) -> dict:
        """같은 상대 기준의 기회 집계는 한 번만 계산해 세 곳이 공유한다."""
        cache = {}

        def result_for(src):
            if src not in cache:
                cache[src] = curriculum.opportunity_weakness_stats(weeks=4, source=src)
            return cache[src]

        overall = result_for(None)
        return {
            "stats_src": stats_src,
            "curr_src": curr_src,
            "stats": StatsTab.compute(stats_src, result_for(stats_src)),
            "curriculum": CurriculumTab.compute(curr_src, result_for(curr_src)),
            "measured": sum(p.get("measured", 0) for p in overall.get("patterns", [])),
            "games_total": db.game_counts()["total"],
        }

    def refresh_async(self):
        """탭 전환은 즉시 반응하고, 집계는 백그라운드에서 채운다."""
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        self.stats.set_loading()
        self.curriculum.set_loading()
        from ui.worker import PipelineWorker
        stats_src, curr_src = self.stats._src(), self.curriculum._src()
        worker = PipelineWorker(
            lambda on_progress=None: self._compute(stats_src, curr_src))
        self._refresh_worker = worker
        worker.done.connect(self._apply)
        worker.failed.connect(self._apply_failed)
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    def _on_refresh_ended(self, _state: str) -> None:
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def _apply_failed(self, msg: str) -> None:
        # 실패해도 옛 표·문구가 현재 값처럼 남지 않게 각 탭이 정리한다.
        self.stats.set_load_failed(msg)
        self.curriculum.set_load_failed(msg)
        if self._games_total is None:
            # 한 번도 조회에 성공하지 못했으면 다시 확인할 길을 연다.
            self.empty_card.setVisible(True)
            self.lbl_empty.setText(f"성장 지표를 불러오지 못했어요: {msg}")
            self.btn_prepare.setText("다시 확인하기")
            self.btn_prepare.setEnabled(True)

    def refresh(self):
        self._apply(self._compute(self.stats._src(), self.curriculum._src()))

    def _apply(self, data: dict) -> None:
        # 계산 중에 상대 선택이 바뀌었으면 낡은 결과를 버리고 다시 계산한다.
        if (data["stats_src"] != self.stats._src()
                or data["curr_src"] != self.curriculum._src()):
            self._refresh_pending = True
            return
        self.stats.apply_data(data["stats"])
        self.curriculum.apply_data(data["curriculum"])
        self.empty_card.setVisible(not data["measured"])
        self.lbl_empty.setText(
            "대국 기록을 모으고 있어요. 가져온 대국을 분석하면 기회 대비 손실을 관찰할 수 있어요. "
            "기록이 부족할 때는 실력의 향상이나 약점을 단정하지 않아요."
        )
        self._games_total = data["games_total"]
        self.btn_prepare.setText("내 대국에서 분석 준비하기" if data["games_total"] else "대국 파일 가져오기")
        self.btn_prepare.setEnabled(True)

    def _prepare(self):
        if self._games_total is None:
            # 조회 실패 뒤의 '다시 확인하기'. 모르는 상태로 이동하지 않는다.
            self.btn_prepare.setText("확인 중…")
            self.btn_prepare.setEnabled(False)
            self.refresh_async()
            return
        (self.openGames if self._games_total else self.openImport).emit()


class ExplorePage(QWidget):
    """탐색 진입 화면 (#286 UX-03).

    예전에는 안내+버튼 2개의 런처뿐이라 국면을 고를 수 없었고, 주 경로가
    ghost·보조 경로가 primary로 위계가 뒤집혀 있었다. 이제 최근 실수
    국면을 여기서 바로 골라 탐색으로 들어가고, 상태마다 주 행동 하나만
    primary로 둔다.
    """

    openImport = Signal()
    openGames = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(theme.label("탐색", role="h1"))
        self.lbl_purpose = theme.label("다른 수를 두면 어떻게 달라질지 직접 확인해보세요.", role="h2")
        self.lbl_purpose.setWordWrap(True)
        layout.addWidget(self.lbl_purpose)
        self.lbl_empty = theme.label("", role="muted")
        self.lbl_empty.setWordWrap(True)
        layout.addWidget(self.lbl_empty)
        self.lbl_recent = theme.label("최근 실수 국면", role="h2")
        layout.addWidget(self.lbl_recent)
        self.list_recent = QListWidget()
        self.list_recent.setMinimumHeight(220)
        self.list_recent.itemSelectionChanged.connect(self._sync_recent_button)
        self.list_recent.itemDoubleClicked.connect(lambda _item: self._explore_recent())
        # 빈 절반 대신 선택 국면 보드를 보여준다 (UI 평가 3).
        self.board_preview = ChessBoard()
        self.board_preview.set_interactive(False)
        self.board_preview.setFixedSize(300, 300)
        recent_row = QHBoxLayout()
        recent_row.addWidget(self.list_recent, 1)
        recent_row.addWidget(self.board_preview, 0)
        layout.addLayout(recent_row)
        self.lbl_recent_note = theme.label(
            "추천 수는 목록에 숨겨져 있어요. 탐색에서 엔진 비교를 보면 "
            "그 국면은 미리 본 것으로 기록돼요.", role="small")
        self.lbl_recent_note.setWordWrap(True)
        layout.addWidget(self.lbl_recent_note)
        self.btn_explore_recent = QPushButton("선택한 국면 탐색하기")
        self.btn_explore_recent.setProperty("variant", "ghost")
        self.btn_explore_recent.setEnabled(False)
        self.btn_explore_recent.clicked.connect(self._explore_recent)
        self.btn_explore_recent.setMaximumWidth(340)
        layout.addWidget(self.btn_explore_recent, 0, Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        self.btn_prepare = QPushButton()
        self.btn_prepare.setProperty("variant", "ghost")
        self.btn_prepare.clicked.connect(self._prepare)
        row.addWidget(self.btn_prepare)
        self.btn_start = QPushButton("시작 국면에서 바로 탐색하기")
        # 시작 국면은 보조 경로다. 주 경로는 상태에 따라 정한다 (#286 UX-03).
        self.btn_start.setProperty("variant", "ghost")
        self.btn_start.clicked.connect(lambda: ExploreDialog(chess.STARTING_FEN, parent=self).exec())
        row.addWidget(self.btn_start)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self._games_total = None
        self._recent = []
        # 내 대국 탭과 같은 집합을 공유하면 여기서 본 국면도 미리보기로
        # 남는다. MainWindow가 같은 객체를 넣어 준다 (#286 UX-02).
        self._previewed = set()
        self._refresh_worker = None
        self._refresh_pending = False
        self.lbl_empty.setText("대국 기록을 확인하고 있어요…")
        self.btn_prepare.setText("확인 중…")
        # 조회 전 클릭이 대국이 있어도 가져오기로 보내던 오동작 방지.
        self.btn_prepare.setEnabled(False)
        self.refresh_async()

    @staticmethod
    def _compute() -> dict:
        return {"games": db.game_counts()["total"],
                "recent": db.recent_mistake_positions(limit=5)}

    def refresh_async(self):
        """탭 전환·생성에서 동기 DB 조회를 하지 않는다."""
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        from ui.worker import PipelineWorker
        worker = PipelineWorker(lambda on_progress=None: self._compute())
        self._refresh_worker = worker
        worker.done.connect(self._apply_counts)
        worker.failed.connect(self._apply_failed)
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    def _apply_failed(self, msg: str) -> None:
        if self._games_total is not None:
            return  # 이미 아는 값이 있으면 그 경로를 그대로 쓴다.
        self.lbl_empty.setText(f"대국 기록을 확인하지 못했어요: {msg}")
        self.btn_prepare.setText("다시 확인하기")
        self.btn_prepare.setEnabled(True)
        self._set_variant(self.btn_prepare, "primary")

    def _on_refresh_ended(self, _state):
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def _apply_counts(self, data):
        self._games_total = data.get("games", 0)
        self._render(self._games_total, data.get("recent") or [])

    def refresh(self):
        data = self._compute()
        self._games_total = data["games"]
        self._render(data["games"], data["recent"])

    @staticmethod
    def _set_variant(button, variant):
        if button.property("variant") != variant:
            button.setProperty("variant", variant)
            button.style().unpolish(button)
            button.style().polish(button)

    @staticmethod
    def _recent_label(row) -> str:
        # 추천 수·응수는 보여주지 않는다 (정답 숨김 원칙).
        source = "봇전" if row.get("source") == "bot" else "사람전"
        try:
            loss = float(row.get("loss") or 0)
        except (TypeError, ValueError):
            loss = 0.0
        ply = int(row.get("ply") or 0)
        where = f"{ply // 2 + 1}수째" if ply else "국면"
        return f"{where:<8}내 수 {row.get('my_san') or '?':<8}손실 {loss:.2f}폰    {source}"

    def _render(self, games, recent=None):
        self._recent = list(recent or [])
        self.list_recent.clear()
        for row in self._recent:
            self.list_recent.addItem(QListWidgetItem(self._recent_label(row)))
        has_recent = bool(self._recent)
        self.lbl_recent.setVisible(has_recent)
        self.list_recent.setVisible(has_recent)
        self.board_preview.setVisible(has_recent)
        self.lbl_recent_note.setVisible(has_recent)
        self.btn_explore_recent.setVisible(has_recent)
        if has_recent:
            self.lbl_empty.setText(
                "최근 실수 국면을 골라 바로 탐색해보세요. 다른 국면은 내 대국에서 고를 수 있어요.")
            self.btn_prepare.setText("내 대국에서 다른 국면 선택하기")
            # 주 행동은 선택한 국면 탐색, 나머지는 보조 (#286 UX-03).
            self._set_variant(self.btn_explore_recent, "primary")
            self._set_variant(self.btn_prepare, "ghost")
            if self.list_recent.currentRow() < 0:
                self.list_recent.setCurrentRow(0)
        elif games:
            self.lbl_empty.setText(
                "아직 탐색할 실수 국면이 없어요. 내 대국에서 분석하면 최근 국면이 여기에 모여요. "
                "그전에는 시작 국면에서 바로 탐색할 수 있어요.")
            self.btn_prepare.setText("내 대국에서 국면 선택하기")
            self._set_variant(self.btn_prepare, "primary")
            self._set_variant(self.btn_explore_recent, "ghost")
        else:
            self.lbl_empty.setText(
                "먼저 PGN 대국 파일을 가져와주세요. 대국을 분석한 뒤 실수 국면을 골라 "
                "다른 수를 두어볼 수 있어요. 그전에는 시작 국면에서 바로 탐색할 수 있어요.")
            self.btn_prepare.setText("대국 파일 가져오기")
            self._set_variant(self.btn_prepare, "primary")
            self._set_variant(self.btn_explore_recent, "ghost")
        self._set_variant(self.btn_start, "ghost")
        self.btn_prepare.setEnabled(True)
        self._sync_recent_button()

    def _sync_recent_button(self):
        idx = self.list_recent.currentRow()
        self.btn_explore_recent.setEnabled(0 <= idx < len(self._recent))
        if 0 <= idx < len(self._recent):
            self.board_preview.set_position(
                self._recent[idx].get("fen") or chess.STARTING_FEN)

    def _explore_recent(self):
        idx = self.list_recent.currentRow()
        if idx < 0 or idx >= len(self._recent):
            return
        item = self._recent[idx]
        # 엔진 비교로 추천 수를 볼 수 있으니 미리보기로 기록한다 (#286 UX-02).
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
        self.refresh_async()

    def _prepare(self):
        if self._games_total is None:
            # 조회 실패 뒤의 '다시 확인하기'. 모르는 상태로 이동하지 않는다.
            self.btn_prepare.setText("확인 중…")
            self.btn_prepare.setEnabled(False)
            self.refresh_async()
            return
        (self.openGames if self._games_total else self.openImport).emit()
