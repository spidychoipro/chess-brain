"""커리큘럼 탭: 약한 테마를 찾아 훈련을 권하고, 재발 여부를 보여준다."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import config as cfg_mod
from core import curriculum
from ui import theme
from ui.widgets import ReviewDialog


def recommended_label() -> str:
    """추천 훈련 버튼 문구. 문제 수는 훈련 시간 설정과 같은 기준 (#289)."""
    limit = cfg_mod.session_problem_limit(cfg_mod.load_config())
    return f"추천 훈련 시작 (최대 {limit}문제)"


def start_recommended_training(parent, source=None, focus=None) -> bool:
    """추천 훈련을 시작한다. 성장 지표(stats)와 패턴 탭이 공유한다 (#289 UX-10)."""
    cfg = cfg_mod.load_config()
    items = curriculum.recommend(
        limit=cfg_mod.session_problem_limit(cfg), source=source, focus=focus)
    if not items:
        QMessageBox.information(
            parent, "훈련 커리큘럼",
            "아직 복습할 실수가 없습니다. 먼저 실수 분석을 돌려주세요.",
        )
        return False
    ReviewDialog(
        items, "mistake",
        wrong_due_seconds=int(cfg_mod.get(cfg, "sr.wrong_due_seconds", 600) or 600),
        title="커리큘럼 훈련" if focus else "추천 훈련", parent=parent,
    ).exec()
    return True


class CurriculumTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.cb_source = QComboBox()
        self.cb_source.addItem("사람", "human")
        self.cb_source.addItem("봇", "bot")
        self.cb_source.addItem("전체", "both")
        # 상대 필터 기본값은 모든 화면에서 '전체'로 통일한다 (#287 UX-11).
        self.cb_source.setCurrentIndex(self.cb_source.findData("both"))

        self.lbl_summary = theme.label("", role="big")
        self.lbl_note = theme.label("", role="small")
        self.lbl_note.setWordWrap(True)

        self.btn_recommend = QPushButton(recommended_label())
        self.btn_recommend.setProperty("variant", "primary")
        self.btn_recommend.clicked.connect(lambda: self._start())

        self.btn_theme = QPushButton("선택 테마 훈련")
        self.btn_theme.setProperty("variant", "ghost")
        self.btn_theme.clicked.connect(lambda: self._start(focus=True))

        toolbar = theme.card(flat=True)
        tool = QHBoxLayout(toolbar)
        tool.setContentsMargins(14, 10, 14, 10)
        tool.addWidget(theme.label("상대", role="muted"))
        tool.addWidget(self.cb_source)
        tool.addStretch(1)
        tool.addWidget(self.btn_theme)
        tool.addWidget(self.btn_recommend)

        summary = theme.card()
        slay = QVBoxLayout(summary)
        slay.setContentsMargins(18, 16, 18, 16)
        slay.setSpacing(4)
        slay.addWidget(self.lbl_summary)
        slay.addWidget(self.lbl_note)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["패턴", "기회 수", "큰 손실 비율", "평균 손실", "표본 상태"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)

        report = theme.card()
        rlay = QVBoxLayout(report)
        rlay.setContentsMargins(18, 14, 18, 14)
        rlay.addWidget(theme.label("재발 추적", role="h2"))
        self.lbl_report = theme.label("", role="small")
        self.lbl_report.setWordWrap(True)
        rlay.addWidget(self.lbl_report)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(theme.label("훈련 커리큘럼", role="h1"))
        layout.addWidget(toolbar)
        layout.addWidget(summary)
        layout.addWidget(theme.label("테마별 현재 상태", role="h2"))
        layout.addWidget(self.table, 1)
        layout.addWidget(report)

        self._refresh_worker = None
        self._refresh_pending = False
        self.on_refresh_requested = None
        self.cb_source.currentIndexChanged.connect(self._refresh_requested)
        self.set_loading()

    def _refresh_requested(self) -> None:
        if self.on_refresh_requested is not None:
            self.on_refresh_requested()
        else:
            self.refresh_async()

    def set_loading(self) -> None:
        self.lbl_summary.setText("패턴을 불러오는 중…")
        self.lbl_note.setText("대국 기록을 집계하고 있어요. 창은 그대로 쓸 수 있어요.")
        # 로딩 중 옛 표·재발 기록이 남아 현재 값처럼 보이지 않게 비운다.
        self._opportunity_rows = []
        self.table.setRowCount(0)
        self.lbl_report.setText("")
        self.btn_recommend.setEnabled(False)
        self.btn_theme.setEnabled(False)

    def set_load_failed(self, msg: str) -> None:
        self.lbl_summary.setText("패턴을 불러오지 못했어요")
        self.lbl_note.setText(f"패턴을 불러오지 못했어요: {msg}")
        self._opportunity_rows = []
        self.table.setRowCount(0)
        self.lbl_report.setText("")
        # 집계가 실패해도 추천 훈련 자체는 시도할 수 있게 열어 둔다.
        self.btn_recommend.setEnabled(True)
        self.btn_theme.setEnabled(False)

    @staticmethod
    def compute(source, result=None) -> dict:
        if result is None:
            result = curriculum.opportunity_weakness_stats(weeks=4, source=source)
        return {"result": result}

    def refresh_async(self) -> None:
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        self.set_loading()
        from ui.worker import PipelineWorker
        source = self._src()
        worker = PipelineWorker(lambda on_progress=None: self.compute(source))
        self._refresh_worker = worker
        worker.done.connect(self.apply_data)
        worker.failed.connect(self.set_load_failed)
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    def _on_refresh_ended(self, _state: str) -> None:
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def _src(self):
        source = self.cb_source.currentData()
        return None if source == "both" else source

    def _update_buttons(self):
        self.btn_theme.setEnabled(bool(self.table.selectedItems()))

    def refresh(self) -> None:
        self.apply_data(self.compute(self._src()))

    def apply_data(self, data: dict) -> None:
        result = data["result"]
        self.btn_recommend.setText(recommended_label())
        self.btn_recommend.setEnabled(True)
        self._opportunity_rows = result.get("patterns", [])
        self.table.setRowCount(0)
        for p in self._opportunity_rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            vals = curriculum.opportunity_rows({"patterns": [p]})[0]
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)

        if not self._opportunity_rows:
            self.lbl_summary.setText("아직 기회 기록이 없습니다")
            self.lbl_note.setText(
                "대국을 분석하면 패턴별 기회 수와 큰 손실 비율이 여기에 표시됩니다. "
                "표본이 적을 때는 판단을 보류합니다."
            )
            self.lbl_report.setText("아직 측정할 기록이 없습니다.")
            self._update_buttons()
            return

        # 요약 문구는 성장 지표 탭에만 둔다 (#289 UX-10). 여기는 훈련
        # 초점만 보여줘 같은 요약을 두 번 읽지 않게 한다.
        weak = result.get("weak", [])
        if weak:
            self.lbl_summary.setText(f"훈련 초점: {weak[0]['label']} 패턴")
        else:
            focus = self._opportunity_rows[0]
            self.lbl_summary.setText(
                f"{focus['label']} 패턴 관찰 중 · 표본이 쌓이면 훈련 초점을 정해요")
        recent = sum(p.get("recent", 0) for p in self._opportunity_rows)
        prior = sum(p.get("prior", 0) for p in self._opportunity_rows)
        self.lbl_note.setText(
            f"최근 4주 기회 {recent}회 · 직전 4주 {prior}회. "
            "큰 손실 비율은 기회가 있었던 판 중 크게 틀린 비율입니다."
            "\n" + curriculum.opportunity_strength_line(result)
        )

        lines = []
        for p in self._opportunity_rows:
            if p["prior"] == 0 and p["recent"] == 0:
                continue
            lines.append(curriculum.opportunity_period_line(p))
        self.lbl_report.setText(
            "\n".join(lines) if lines else
            "새 기회 기록이 쌓이면 직전 4주와 비교해 보여줍니다."
        )
        self._update_buttons()

    def _start(self, focus: bool = False) -> None:
        source = self._src()
        selected = None
        if focus and self.table.selectedItems():
            row = self.table.currentRow()
            if 0 <= row < len(getattr(self, "_opportunity_rows", [])):
                key = self._opportunity_rows[row]["pattern"]
                selected = curriculum.OPPORTUNITY_TO_THEME.get(key)
        if start_recommended_training(self, source=source, focus=selected):
            self._refresh_requested()
