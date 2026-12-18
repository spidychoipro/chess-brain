"""Stats page: per-source accuracy and opportunity-vs-miss rates."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import coach, curriculum, db
from core.utils import loss_label
from ui import theme


class StatsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cb_source = QComboBox()
        self.cb_source.addItem("사람", "human")
        self.cb_source.addItem("봇", "bot")
        self.cb_source.addItem("전체", "both")

        self.lbl_acc = theme.label("", role="big")
        self.lbl_acc.setWordWrap(True)
        self.lbl_acc_caption = theme.label("기회 대비 큰 손실 비율", role="caption")

        summary = theme.card()
        slay = QVBoxLayout(summary)
        slay.setContentsMargins(18, 16, 18, 16)
        slay.setSpacing(4)
        slay.addWidget(self.lbl_acc)
        slay.addWidget(self.lbl_acc_caption)

        self.btn_refresh = QPushButton("새로고침")
        self.btn_refresh.setProperty("variant", "ghost")
        self.btn_refresh.clicked.connect(self.refresh)

        toolbar = QHBoxLayout()
        toolbar.addWidget(theme.label("상대", role="muted"))
        toolbar.addWidget(self.cb_source)
        toolbar.addStretch(1)
        toolbar.addWidget(self.btn_refresh)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["패턴", "기회 수", "큰 손실 비율", "평균 손실", "표본 상태"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(theme.label("성장", role="h1"))
        layout.addLayout(toolbar)
        layout.addWidget(summary)
        layout.addWidget(theme.label("패턴별 기회 대비 결과", role="h2"))
        self.lbl_tip = theme.label("", role="small"); self.lbl_tip.setWordWrap(True)
        layout.addWidget(self.lbl_tip)
        self.lbl_next = theme.label("", role="small"); self.lbl_next.setWordWrap(True)
        layout.addWidget(self.lbl_next)
        self.lbl_time_pressure = theme.label("", role="small"); self.lbl_time_pressure.setWordWrap(True)
        layout.addWidget(self.lbl_time_pressure)
        layout.addWidget(self.table, 1)

        self.cb_source.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        source = self.cb_source.currentData()
        src = None if source == "both" else source
        result = curriculum.opportunity_weakness_stats(weeks=4, source=src)
        self.lbl_acc.setText(curriculum.opportunity_summary_line(result))
        self.lbl_acc_caption.setText(
            "기회 대비 큰 손실 비율 · 표본이 30회 이상 쌓인 패턴만 강한 결론으로 표시"
        )
        trends = coach.growth_trends(source=src); cards = trends.get("cards", [])[:3]
        self.lbl_next.setText("성장 추세 (기간당 측정 10회부터 패턴 후보, 30회부터 강한 결론)\n"
            + ("\n".join(coach.growth_card_line(c) for c in cards) if cards else "아직 추세를 판단할 표본이 없습니다.")
            + f"\n다음 행동: {trends.get('next_action','')}\n{trends.get('rating_note','')}")
        self.lbl_time_pressure.setText(coach.time_pressure_line(source=src))
        rows = curriculum.opportunity_rows(result)
        self.table.setRowCount(0)
        for vals in rows:
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        if rows:
            self.lbl_tip.setText(
                "큰 손실 비율은 '기회가 있었던 판' 중 크게 틀린 비율입니다. "
                "표본이 적으면 판단 보류로 표시합니다."
                "\n" + curriculum.opportunity_strength_line(result)
            )
        else:
            self.lbl_tip.setText(
                "아직 기회 기록을 모으고 있어요. 대국을 가져오고 분석하면 패턴별 기회와 큰 손실 비율을 확인할 수 있어요."
            )
