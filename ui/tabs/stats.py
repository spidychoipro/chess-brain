"""Stats page: per-source accuracy and opportunity-vs-miss rates."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import coach, curriculum, learning
from ui import theme
from ui.tabs.curriculum import recommended_label, start_recommended_training


class StatsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cb_source = QComboBox()
        self.cb_source.addItem("사람", "human")
        self.cb_source.addItem("봇", "bot")
        self.cb_source.addItem("전체", "both")
        # 상대 필터 기본값은 모든 화면에서 '전체'로 통일한다 (#287 UX-11).
        self.cb_source.setCurrentIndex(self.cb_source.findData("both"))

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
        self.btn_refresh.clicked.connect(self._refresh_requested)

        toolbar = QHBoxLayout()
        toolbar.addWidget(theme.label("상대", role="muted"))
        toolbar.addWidget(self.cb_source)
        toolbar.addStretch(1)
        toolbar.addWidget(self.btn_refresh)

        # 패턴별 5열 표는 '패턴과 훈련' 탭에만 둔다 (#289 UX-10).
        # 여기서는 요약·추세를 보고 바로 훈련으로 이어지게 한다.
        self.btn_recommend = QPushButton(recommended_label())
        self.btn_recommend.setProperty("variant", "primary")
        self.btn_recommend.setToolTip("약한 패턴 위주로 추천 문제를 풉니다.")
        self.btn_recommend.clicked.connect(self._start_recommend)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        layout.addWidget(theme.label("성장", role="h1"))
        layout.addLayout(toolbar)
        layout.addWidget(summary)
        layout.addWidget(self.btn_recommend)
        self.lbl_tip = theme.label("", role="small"); self.lbl_tip.setWordWrap(True)
        layout.addWidget(self.lbl_tip)
        self.lbl_next = theme.label("", role="small"); self.lbl_next.setWordWrap(True)
        layout.addWidget(self.lbl_next)
        self.lbl_time_pressure = theme.label("", role="small"); self.lbl_time_pressure.setWordWrap(True)
        layout.addWidget(self.lbl_time_pressure)
        layout.addStretch(1)

        self._refresh_worker = None
        self._refresh_pending = False
        # 부모(GrowthPage)가 공유 집계를 맡으면 이 콜백으로 위임한다.
        self.on_refresh_requested = None
        self.cb_source.currentIndexChanged.connect(self._refresh_requested)
        self.set_loading()

    def _src(self):
        source = self.cb_source.currentData()
        return None if source == "both" else source

    def _refresh_requested(self) -> None:
        if self.on_refresh_requested is not None:
            self.on_refresh_requested()
        else:
            self.refresh_async()

    def set_loading(self) -> None:
        self.lbl_acc.setText("성장 지표를 불러오는 중…")
        self.lbl_tip.setText("대국 기록을 집계하고 있어요. 창은 그대로 쓸 수 있어요.")
        # 로딩 중 옛 추세·시간 압박 문구가 현재 값처럼 남지 않게 비운다.
        self.lbl_next.setText("")
        self.lbl_time_pressure.setText("")
        self.btn_recommend.setEnabled(False)

    def set_load_failed(self, msg: str) -> None:
        self.lbl_acc.setText("성장 지표를 불러오지 못했어요")
        self.lbl_tip.setText(f"성장 지표를 불러오지 못했어요: {msg}")
        self.lbl_next.setText("")
        self.lbl_time_pressure.setText("")
        # 집계가 실패해도 추천 훈련 자체는 시도할 수 있게 열어 둔다.
        self.btn_recommend.setEnabled(True)

    def _start_recommend(self) -> None:
        if start_recommended_training(self, source=self._src()):
            self._refresh_requested()

    @staticmethod
    def compute(src, result=None) -> dict:
        """무거운 집계를 UI 스레드 밖에서 계산한다. result를 주면 재사용한다."""
        if result is None:
            result = curriculum.opportunity_weakness_stats(weeks=4, source=src)
        return {
            "result": result,
            "trends": coach.growth_trends(source=src),
            "time_pressure": coach.time_pressure_line(source=src),
        }

    def refresh_async(self) -> None:
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        self.set_loading()
        from ui.worker import PipelineWorker
        src = self._src()
        worker = PipelineWorker(lambda on_progress=None: self.compute(src))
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

    def refresh(self) -> None:
        self.apply_data(self.compute(self._src()))

    def apply_data(self, data: dict) -> None:
        result = data["result"]
        self.lbl_acc.setText(curriculum.opportunity_summary_line(result))
        self.lbl_acc_caption.setText(
            "기회 대비 큰 손실 비율 · 표본이 30회 이상 쌓인 패턴만 강한 결론으로 표시"
        )
        trends = data["trends"]; cards = trends.get("cards", [])[:3]
        self.lbl_next.setText(learning.success_verdict(trends.get("cards", [])) + "\n"
            + "성장 추세 (기간당 측정 10회부터 패턴 후보, 30회부터 강한 결론)\n"
            + ("\n".join(coach.growth_card_line(c) for c in cards) if cards else "아직 추세를 판단할 표본이 없습니다.")
            + f"\n다음 행동: {trends.get('next_action','')}\n{trends.get('rating_note','')}")
        self.lbl_time_pressure.setText(data["time_pressure"])
        self.btn_recommend.setText(recommended_label())
        self.btn_recommend.setEnabled(True)
        if result.get("patterns"):
            self.lbl_tip.setText(
                "큰 손실 비율은 '기회가 있었던 판' 중 크게 틀린 비율입니다. "
                "표본이 적으면 판단 보류로 표시합니다. "
                "패턴별 표와 테마 훈련은 '패턴과 훈련' 탭에 있어요."
            )
        else:
            self.lbl_tip.setText(
                "아직 기회 기록을 모으고 있어요. 대국을 가져오고 분석하면 패턴별 기회와 큰 손실 비율을 확인할 수 있어요."
            )
