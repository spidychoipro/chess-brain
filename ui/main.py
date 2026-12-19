"""Main window: sidebar nav + header + stacked pages.

Home is the entry point: it shows today's work and the actions that lead to it.
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QPropertyAnimation, QTimer

from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import config as cfg_mod, db
from ui import theme

PAGES = [
    ("오늘", "home"),
    ("탐색", "explore"),
    ("내 대국", "mistakes"),
    ("성장", "stats"),
    ("설정", "settings"),
]

ICON_KEYS = {
    "home": "home",
    "explore": "training",
    "mistakes": "mistakes",
    "training": "training",
    "curriculum": "curriculum",
    "stats": "stats",
    "settings": "settings",
}

# 탭 클래스는 첫 방문 때 만들어서 시작 부하를 줄인다.
def _tab_classes():
    from ui.tabs.pages import TodayPage, GrowthPage, ExplorePage
    from ui.tabs.curriculum import CurriculumTab
    from ui.tabs.home import HomeTab
    from ui.tabs.mistakes import MistakesTab
    from ui.tabs.settings import SettingsTab
    from ui.tabs.stats import StatsTab
    from ui.tabs.training import TrainingTab

    return {
        "mistakes": MistakesTab,
        "training": TrainingTab,
        "curriculum": CurriculumTab,
        "home": TodayPage,
        "stats": GrowthPage,
        "explore": ExplorePage,
        "settings": SettingsTab,
    }


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("chess-brain")
        self.setWindowIcon(theme.icon("logo", theme.ACCENT))
        self.resize(1080, 680)
        self._pages = {}

        db.init_db()
        cfg_mod.load_config()
        self._config_warning=cfg_mod.LAST_LOAD_WARNING

        root = QWidget()
        root.setObjectName("Root")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # -- sidebar --------------------------------------------------------
        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        self.nav.setFixedWidth(190)
        for title, key in PAGES:
            self.nav.addItem(QListWidgetItem(theme.icon(ICON_KEYS[key]), title))

        # -- right column ---------------------------------------------------
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("Header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 12, 20, 12)
        glyph = QLabel("♞")
        glyph.setObjectName("BrandGlyph")
        brand = QLabel("chess-brain")
        brand.setObjectName("Brand")
        self.lbl_sub = theme.label("", role="small")
        self.lbl_sync = theme.label("대국 확인 중…", role="small")
        self.lbl_sync.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setObjectName("HeaderProgress")
        self.progress.setFixedWidth(150)
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.btn_update = QPushButton("업데이트 확인")
        self.btn_update.setProperty("variant", "ghost")
        self.btn_update.clicked.connect(self._check_updates)
        self.btn_cancel = QPushButton("취소")
        self.btn_cancel.setProperty("variant", "ghost")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_auto)
        self.btn_history_download = QPushButton("공식 전체 다운로드")
        self.btn_history_download.setProperty("variant", "primary")
        self.btn_history_download.setToolTip(
            "봇 목록 조회가 막혔을 때 Chess.com Game History 전체를 공식 다운로드로 가져옵니다.")
        self.btn_history_download.setVisible(False)
        self.btn_history_download.clicked.connect(self._open_history_download)
        self.btn_refresh = QPushButton("새로고침")
        self.btn_refresh.setProperty("variant", "ghost")
        self.btn_refresh.clicked.connect(self._refresh_all)
        header_layout.addWidget(glyph)
        header_layout.addWidget(brand)
        header_layout.addSpacing(12)
        header_layout.addWidget(self.lbl_sub, 1)
        header_layout.addWidget(self.lbl_sync)
        header_layout.addWidget(self.progress)
        header_layout.addWidget(self.btn_cancel)
        header_layout.addWidget(self.btn_history_download)
        header_layout.addWidget(self.btn_update)
        header_layout.addWidget(self.btn_refresh)

        self.stack = QStackedWidget()
        # 창이 먼저 뜨도록 홈 페이지는 이벤트 루프가 돈 뒤에 만든다 (#219).
        self._loading = theme.label("오늘 할 일을 준비하고 있어요…", role="muted")
        self.stack.addWidget(self._loading)

        right_layout.addWidget(header)
        if self._config_warning:
            warn=theme.label("⚠ "+self._config_warning,role="small"); warn.setWordWrap(True); right_layout.addWidget(warn)
        right_layout.addWidget(self.stack, 1)

        root_layout.addWidget(self.nav)
        root_layout.addWidget(right, 1)
        self.setCentralWidget(root)

        self.nav.currentRowChanged.connect(self._on_nav)
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(0)
        self.nav.blockSignals(False)
        self.setWindowTitle("chess-brain · 오늘")
        QTimer.singleShot(0, self._build_home_deferred)

        # 앱을 켜지 않은 사이 쌓인 대국을 자동으로 따라잡는다. 켜져 있는 동안에도
        # 10분마다 한 번씩 확인해서 드라이브에 새 대국이 들어오면 바로 읽는다.
        self._auto_worker = None
        # 켜질 때마다 과거 전부를 훑으면 시작이 늘어진다. 평소에는 최근 7일만
        # 빠르게 확인하고, 전체는 마지막 전체 수집이 6시간 넘었을 때만 한다.
        # 전체 수집은 설정의 '지금 가져오기'로 언제든 직접 실행할 수 있다.
        from core import chesscom as chesscom_mod

        full_due = chesscom_mod.should_full_fetch()
        # 앱은 즉시 쓸 수 있고, 동기화는 백그라운드 워커에서 단계별로 돈다.
        # 전체 확인이 필요하면 최근 대국 먼저 반영한 뒤 과거를 대조한다.
        QTimer.singleShot(700, lambda: self._auto_catch_up(fetch_all=full_due))
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(10 * 60 * 1000)
        # 부분 진행이 남아 있으면 주기 확인에서도 이어서 재개한다 (#211).
        self._sync_timer.timeout.connect(
            lambda: self._auto_catch_up(fetch_all=chesscom_mod.should_full_fetch()))
        self._sync_timer.start()

    # -- pages (lazy) -------------------------------------------------------

    def _page(self, key: str) -> QWidget:
        if key not in {k for _, k in PAGES} | {"training", "curriculum"}:
            raise ValueError(f"알 수 없는 화면: {key}")
        if key == "training":
            return self._page("home").training
        if key == "curriculum":
            return self._page("stats").curriculum
        if key not in self._pages:
            page = _tab_classes()[key]()
            self._pages[key] = page
            self.stack.addWidget(page)
            if key == "home":
                page.openReview.connect(self._goto_review)
                page.openImport.connect(self._goto_import)
                page.openSetup.connect(self._goto_setup)
                page.analyze.connect(self._goto_analyze)
                page.openTraining.connect(self._goto_training)
            if key == "settings":
                page.config_saved.connect(self._refresh_all)
            if key in ("explore", "stats"):
                page.openImport.connect(self._goto_import)
                page.openGames.connect(lambda: self._navigate("mistakes"))
        return self._pages[key]

    def _build_home_deferred(self) -> None:
        """창이 뜬 뒤 홈을 만들고 집계는 백그라운드로 채운다 (#219)."""
        home = self._page("home")
        if self.nav.currentRow() == 0:
            self.stack.setCurrentWidget(home)
        home.refresh_async()
        QTimer.singleShot(0, self._update_sub)

    # -- behavior -----------------------------------------------------------

    def _navigate(self, key):
        destination = {"training": "home", "curriculum": "stats"}.get(key, key)
        if destination not in {k for _, k in PAGES}:
            return False
        self.nav.setCurrentRow(next(i for i, (_, k) in enumerate(PAGES) if k == destination))
        page = self._page(destination)
        if hasattr(page, "tabs"):
            page.tabs.setCurrentIndex(1 if key in ("training", "curriculum") else 0)
        return True

    def _goto_review(self) -> None:
        self._navigate("mistakes")
        page = self._page("mistakes")
        page.cb_source.setCurrentIndex(page.cb_source.findData("both"))
        page.cb_grade.setCurrentIndex(page.cb_grade.findData("all"))
        page.cb_only_wrong.setChecked(False)
        page._review()

    def _goto_training(self, mode: str) -> None:
        self._navigate("training")
        page = self._page("training")
        page.cb_mode.setCurrentIndex(page.cb_mode.findData(mode))
        page.cb_source.setCurrentIndex(page.cb_source.findData("both"))
        page.cb_only_wrong.setChecked(False)
        page._start()

    def _goto_import(self) -> None:
        self._navigate("settings")
        settings = self._page("settings")
        settings.settings_tabs.setCurrentIndex(0)
        settings._import_pgn_files()

    def _goto_setup(self, target: str) -> None:
        self._navigate("settings")
        self._page("settings").focus_field(target)

    def _goto_analyze(self, source: str) -> None:
        self._navigate("mistakes")
        self._page("mistakes")._analyze(source)

    def _open_history_download(self) -> None:
        """401 안내에서 바로 공식 전체 다운로드로 이어진다 (#227)."""
        self._navigate("settings")
        settings = self._page("settings")
        settings.settings_tabs.setCurrentIndex(1)
        settings.scroll.ensureWidgetVisible(settings.btn_history_download)
        settings._history_download()

    def _check_updates(self) -> None:
        self._navigate("settings")
        settings = self._page("settings")
        if not getattr(self, "_update_connected", False):
            settings.update_checked.connect(self._on_update_checked)
            self._update_connected = True
        settings.check_update()

    def _on_update_checked(self, result: dict) -> None:
        if not result.get("ok"):
            self.show_toast("업데이트 확인 실패 — 네트워크를 확인해보세요.")
            return
        latest = result.get("latest") or "?"
        if result.get("available"):
            self.show_toast(f"새 버전 v{latest} 있어요. 아래 링크에서 받을 수 있어요.")
        else:
            self.show_toast(f"현재 v{result['current']} — 최신 버전이에요.")

    def show_toast(self, text: str) -> None:
        parent = self.centralWidget()
        toast = QLabel(text, parent)
        toast.setObjectName("Toast")
        toast.setWordWrap(True)
        width = min(520, max(280, parent.width() - 120))
        toast.setGeometry(60, 66, width, 44)
        effect = QGraphicsOpacityEffect(toast)
        toast.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity")
        animation.setDuration(180)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.start()
        self._toast_animation = animation  # keep it alive until it finishes
        toast.show()
        QTimer.singleShot(3200, toast.deleteLater)

    def _fade_page(self, page: QWidget) -> None:
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity")
        animation.setDuration(160)
        animation.setStartValue(0.55)
        animation.setEndValue(1.0)

        def _cleanup() -> None:
            page.setGraphicsEffect(None)
            self._page_effect = None
            self._page_animation = None

        animation.finished.connect(_cleanup)
        self._page_effect = effect
        self._page_animation = animation
        animation.start()

    def _on_nav(self, index: int) -> None:
        if not 0 <= index < len(PAGES):
            return
        for i, (_, key) in enumerate(PAGES):
            color = "#ffffff" if i == index else theme.MUTED
            self.nav.item(i).setIcon(theme.icon(ICON_KEYS[key], color))
        title, key = PAGES[index]
        self.setWindowTitle(f"chess-brain · {title}")
        page = self._page(key)
        self.stack.setCurrentWidget(page)
        self._fade_page(page)
        if hasattr(page, "refresh_async"):
            page.refresh_async()
        elif hasattr(page, "refresh"):
            QTimer.singleShot(0, page.refresh)
        QTimer.singleShot(0, self._update_sub)

    def _update_sub(self) -> None:
        mc = db.mistake_counts()
        pc = db.problem_counts()
        self.lbl_sub.setText(
            f"복습할 실수 {mc['due']} · 복습할 문제 {pc['due']} · 실수 총 {mc['total']}"
        )

    def _refresh_all(self) -> None:
        for page in self._pages.values():
            if hasattr(page, "refresh_async"):
                page.refresh_async()
            elif hasattr(page, "refresh"):
                page.refresh()
        self._update_sub()

    # -- automatic import ---------------------------------------------------

    def _auto_catch_up(self, fetch_all: bool = False) -> None:
        from core import config as cfg_mod
        from core import pipeline
        from ui.worker import PipelineWorker

        if getattr(self, "_selftest", False):
            # 빌드 검증은 1.5초 만에 끝나는데, 그 사이 시작한 스레드가 남으면
            # 종료 순간 크래시한다. 검증 모드에서는 자동 확인을 하지 않는다.
            self.lbl_sync.setText("자동 확인 건너뜀 (검증 모드)")
            return
        if self._auto_worker is not None and self._auto_worker.isRunning():
            return
        self.lbl_sync.setText("백그라운드 동기화 중… 앱은 그대로 쓸 수 있어요")
        self._auto_start = time.monotonic()
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.btn_cancel.setVisible(True)
        self.btn_cancel.setEnabled(True)
        worker = PipelineWorker(
            pipeline.auto_catch_up, cfg=cfg_mod.load_config(), fetch_all=fetch_all
        )
        self._auto_worker = worker
        worker.done.connect(self._on_auto_caught_up)
        worker.refreshed.connect(self._refresh_all)
        worker.message.connect(self._on_auto_message)
        worker.progressed.connect(self._on_auto_progress)
        worker.failed.connect(self._on_auto_failed)
        worker.ended.connect(self._on_auto_ended)
        worker.start()

    def _on_auto_message(self, message: str) -> None:
        """도구가 찍는 줄을 헤더에도 바로 보여준다 (무슨 일 하는지 보이게)."""
        text = str(message).strip().splitlines()
        if not text:
            return
        line = text[-1]
        if len(line) > 70:
            line = line[:67] + "…"
        self.lbl_sync.setText(line)

    def _on_auto_progress(self, done: int, total: int, message: str) -> None:
        elapsed = int(time.monotonic() - getattr(self, "_auto_start", time.monotonic()))
        lines = str(message).strip().splitlines()
        text = lines[-1] if lines else ""
        if len(text) > 42:
            text = text[:39] + "…"
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(int(done), total))
            self.lbl_sync.setText(f"대국 확인 {done}/{total} · {elapsed}초 · {text}")
        else:
            self.progress.setRange(0, 0)
            self.lbl_sync.setText(f"대국 확인 중 · {elapsed}초 · {text}")

    def _cancel_auto(self) -> None:
        worker = getattr(self, "_auto_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            self.btn_cancel.setEnabled(False)
            self.lbl_sync.setText("취소 중…")

    def _on_auto_ended(self, _state: str) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        if _state == "cancelled":
            self.lbl_sync.setText("동기화 취소됨 · 진행분은 저장돼 다음에 이어서 합니다")

    def _on_auto_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        self.lbl_sync.setText(f"대국 확인 실패: {message}")

    def _on_auto_caught_up(self, result: dict) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        new = int(result.get("new_games", 0) or 0)
        if new:
            self.show_toast(f"방치한 사이 대국 {new}개를 가져왔어요.")
        # "최신 상태"라고 단정하지 않고 확보/예상/미완료 이유를 보여준다.
        status = str(result.get("sync_status_text") or "").strip()
        if not status:
            status = f"새 대국 {new}개 가져옴" if new else "새 대국 없음"
        if new:
            status = f"새 대국 {new}개 · {status}"
        excluded = int(result.get("skipped_variant", 0) or 0) + int(
            result.get("purged_variant", 0) or 0
        )
        if excluded:
            status += f" · 변종 제외 {excluded}개"
        warnings = result.get("warnings") or []
        if warnings:
            status += " · " + str(warnings[0])
        self.lbl_sync.setText(status)
        self.lbl_sync.setToolTip(status)
        self.btn_history_download.setVisible(
            bool(result.get("history_download_recommended")))
        self._refresh_all()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt name
        running = [getattr(page, "_worker", None) for page in self._pages.values()]
        running += [
            getattr(getattr(page, "home", None), "_refresh_worker", None)
            for page in self._pages.values()
        ]
        running.append(getattr(self, "_auto_worker", None))
        running = [worker for worker in running if worker is not None and worker.isRunning()]
        if running:
            now = time.monotonic()
            deadline = getattr(self, "_close_deadline", None)
            if deadline is None:
                # 취소 후 최대 5초만 기다린다. 무한 재시도 금지 (#171).
                self._close_deadline = now + 5.0
                deadline = self._close_deadline
            if now < deadline:
                for worker in running:
                    worker.requestInterruption()
                self.lbl_sub.setText("진행 중인 작업을 정리한 뒤 종료합니다… (최대 5초)")
                event.ignore()
                QTimer.singleShot(400, self.close)
                return
            # 워커가 취소를 무시하면 작업 관리자 없이도 닫혀야 한다.
            try:
                from core import rclone as rclone_mod
                rclone_mod.stop_mount()
            except Exception:
                pass
            event.accept()
            os._exit(0)
        # 붙여둔 드라이브가 있으면 앱을 닫을 때 함께 해제한다.
        try:
            from core import rclone as rclone_mod

            rclone_mod.stop_mount()
        except Exception:
            pass
        super().closeEvent(event)
