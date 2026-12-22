"""비상 수정 회귀 테스트 (2026-12-22 실기기 자동 종료·오른쪽 잘림).

원인 1: FlowLayout.addWidget를 덮어써 부모 없는 위젯을 만들면
레이아웃을 붙이는 순간 segfault로 앱이 닫혔다. 내 대국·설정 탭을
미리 만드는 prewarm이 시작 직후 그 경로를 탔다.
원인 2: PipelineWorker.ended 슬롯이 참조를 지우면 QThread가
스레드 종료 전에 파괴돼 abort 됐다.
원인 3: 오늘 탭 긴 안내 문구에 줄바꿈이 없어 최소 너비가
900px 넘게 밀려 좁은 창에서 오른쪽이 잘렸다.

Qt가 있는 환경에서는 실제로 위젯·워커를 만들어 확인하고,
없으면 소스 구조로 고정한다.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIDGETS = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
WORKER = (ROOT / "ui" / "worker.py").read_text(encoding="utf-8")
HOME = (ROOT / "ui" / "tabs" / "home.py").read_text(encoding="utf-8")
MAIN = (ROOT / "ui" / "main.py").read_text(encoding="utf-8")


class SourceStructureTests(unittest.TestCase):
    def test_flow_layout_does_not_override_add_widget(self):
        self.assertNotIn("def addWidget", WIDGETS)

    def test_worker_retained_until_finished(self):
        self.assertIn("_LIVE_WORKERS", WORKER)
        self.assertIn("self.finished.connect", WORKER)

    def test_home_long_note_wraps(self):
        self.assertIn("setup_note.setWordWrap(True)", HOME)
        self.assertIn("self.lbl_time.setWordWrap(True)", HOME)
        self.assertIn("FlowLayout(spacing=8)", HOME)

    def test_header_labels_can_shrink(self):
        self.assertIn("self.lbl_sync.setSizePolicy(QSizePolicy.Policy.Ignored",
                      MAIN)
        self.assertIn("width < 1180", MAIN)


try:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

    HAS_QT = True
except Exception:  # pragma: no cover - Qt 없는 환경
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "PySide6 없음")
class QtBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_flow_layout_attach_does_not_crash(self):
        from ui.widgets import FlowLayout

        window = QWidget()
        root = QVBoxLayout(window)
        flow = FlowLayout(spacing=8)
        for text in ("복습 시작", "분석", "정리", "새로고침"):
            flow.addWidget(QPushButton(text))
        root.addLayout(flow)  # 예전에는 여기서 segfault
        window.resize(360, 200)
        window.show()
        self.app.processEvents()
        self.assertEqual(flow.count(), 4)
        window.close()

    def test_worker_survives_reference_drop_on_ended(self):
        from ui.worker import PipelineWorker, _LIVE_WORKERS

        holder = {}

        def work(on_progress=None):
            return {"ok": True}

        worker = PipelineWorker(work)
        holder["worker"] = worker
        # ended 슬롯이 참조를 지우는 실제 패턴을 흉내 낸다.
        worker.ended.connect(lambda _state: holder.pop("worker", None))
        worker.start()
        self.assertTrue(worker.wait(5000))
        self.app.processEvents()
        self.assertNotIn(worker, _LIVE_WORKERS)


if __name__ == "__main__":
    unittest.main()
