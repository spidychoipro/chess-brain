"""Group existing learning screens under the five product destinations."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from core import curriculum, db

from ui import theme
from ui.tabs.home import HomeTab
from ui.tabs.training import TrainingTab
from ui.tabs.stats import StatsTab
from ui.tabs.curriculum import CurriculumTab
import chess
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
        self.home_scroll.setFrameShape(QFrame.NoFrame)
        self.home_scroll.setWidget(self.home)
        self.tabs.addTab(self.home_scroll, "오늘 할 일")
        self.tabs.addTab(self.training, "기보 연습")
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
        self.stats.lbl_tip.setText(f"성장 지표를 불러오지 못했어요: {msg}")
        self.curriculum.lbl_note.setText(f"패턴을 불러오지 못했어요: {msg}")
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
        self.btn_prepare = QPushButton()
        self.btn_prepare.setProperty("variant", "ghost")
        self.btn_prepare.clicked.connect(self._prepare)
        layout.addWidget(self.btn_prepare)
        self.btn_start = QPushButton("시작 국면에서 바로 탐색하기")
        self.btn_start.setProperty("variant", "primary")
        self.btn_start.clicked.connect(lambda: ExploreDialog(chess.STARTING_FEN, parent=self).exec())
        layout.addWidget(self.btn_start)
        layout.addStretch(1)
        self._games_total = None
        self._refresh_worker = None
        self._refresh_pending = False
        self.lbl_empty.setText("대국 기록을 확인하고 있어요…")
        self.btn_prepare.setText("확인 중…")
        # 조회 전 클릭이 대국이 있어도 가져오기로 보내던 오동작 방지.
        self.btn_prepare.setEnabled(False)
        self.refresh_async()

    def refresh_async(self):
        """탭 전환·생성에서 동기 DB 조회를 하지 않는다."""
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        from ui.worker import PipelineWorker
        worker = PipelineWorker(
            lambda on_progress=None: {"games": db.game_counts()["total"]})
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

    def _on_refresh_ended(self, _state):
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def _apply_counts(self, data):
        self._games_total = data.get("games", 0)
        self._render(self._games_total)

    def refresh(self):
        games = db.game_counts()["total"]
        self._games_total = games
        self._render(games)

    def _render(self, games):
        self.lbl_empty.setText(
            "내 대국에서 국면을 선택하고 ‘다른 수 둬보기’를 눌러주세요. 다른 수를 두거나 되돌리고, 탐색 내용을 저장할 수 있어요."
            if games else "먼저 PGN 대국 파일을 가져와주세요. 대국을 분석한 뒤 내 대국에서 국면을 골라 다른 수를 두어볼 수 있어요."
        )
        self.btn_prepare.setText("내 대국에서 국면 선택하기" if games else "대국 파일 가져오기")
        self.btn_prepare.setEnabled(True)

    def _prepare(self):
        if self._games_total is None:
            # 조회 실패 뒤의 '다시 확인하기'. 모르는 상태로 이동하지 않는다.
            self.btn_prepare.setText("확인 중…")
            self.btn_prepare.setEnabled(False)
            self.refresh_async()
            return
        (self.openGames if self._games_total else self.openImport).emit()
