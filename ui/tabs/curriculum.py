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

        self.btn_recommend = QPushButton("오늘의 추천 10문제")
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
        worker.failed.connect(
            lambda msg: self.lbl_note.setText(f"패턴을 불러오지 못했어요: {msg}"))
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

        self.lbl_summary.setText(curriculum.opportunity_summary_line(result))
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
        items = curriculum.recommend(limit=10, source=source, focus=selected)
        if not items:
            QMessageBox.information(
                self, "훈련 커리큘럼",
                "아직 복습할 실수가 없습니다. 먼저 실수 분석을 돌려주세요.",
            )
            return
        cfg = cfg_mod.load_config()
        ReviewDialog(
            items, "mistake",
            wrong_due_seconds=int(cfg_mod.get(cfg, "sr.wrong_due_seconds", 600) or 600),
            title="커리큘럼 훈련", parent=self,
        ).exec()
        self._refresh_requested()
