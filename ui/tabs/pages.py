"""Group existing learning screens under the five product destinations."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from ui import theme
from ui.tabs.home import HomeTab
from ui.tabs.training import TrainingTab
from ui.tabs.stats import StatsTab
from ui.tabs.curriculum import CurriculumTab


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


class GrowthPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.stats = StatsTab()
        self.curriculum = CurriculumTab()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.stats, "대국 지표")
        self.tabs.addTab(self.curriculum, "패턴과 훈련")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)

    def refresh(self):
        self.stats.refresh()
        self.curriculum.refresh()


class ExplorePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(theme.label("탐색", role="h1"))
        label = theme.label("내 대국에서 실수를 선택한 뒤 ‘다른 수 둬보기’를 누르면 탐색할 수 있어요.", role="muted")
        label.setWordWrap(True)
        layout.addWidget(label)
        layout.addStretch(1)
