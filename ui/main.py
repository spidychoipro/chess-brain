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

from core import config as cfg_mod, db, timing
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
        # 이보다 좁으면 헤더 버튼·보드·표가 겹치거나 잘린다. 좁은 구간
        # (1024 미만)에서는 사이드바를 아이콘만으로 접어 본문을 지킨다.
        self.setMinimumSize(920, 620)
        self.resize(1080, 680)
        self._compact = None
        self._pages = {}
        # 탐색·내 대국이 공유하는 '미리 본 실수' 집합 (#286 UX-02).
        self._previewed_mistakes = set()

        # DB 초기화는 창이 뜬 뒤(_deferred_startup)로 미룬다. 창 표시 전에
        # 하면 백업 회전·마이그레이션·백필만큼 첫 화면이 늦어진다.
        self._db_ready = False
        self._closing = False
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
        self.brand = QLabel("chess-brain")
        self.brand.setObjectName("Brand")
        brand = self.brand
        self.lbl_sub = theme.label("", role="small")
        # 부제·동기화 문구는 헤더에서 제일 먼저 줄어들어야 버튼이 안 잘린다.
        self.lbl_sub.setMinimumWidth(0)
        self.lbl_sync = theme.label("대국 확인 중…", role="small")
        # 긴 경고/진단 문구가 헤더에서 겹치지 않게 한 줄로 줄이고
        # 전체 문구는 툴팁으로 보여준다.
        self.lbl_sync.setWordWrap(False)
        self.lbl_sync.setMaximumWidth(520)
        self.lbl_sync.setMinimumWidth(0)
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
        # clicked(bool)의 checked가 header_prefix로 들어가 헤더 앞에
        # "False"가 붙었다 (실기기 2026-12-21). 인자를 버리고 연결한다.
        self.btn_refresh.clicked.connect(lambda _checked=False: self._refresh_all())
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
        self._nav_index = 0
        self._prewarm_queue = []
        self._sub_worker = None
        self._sub_pending = False
        self._auto_worker = None
        self._sync_timer = None
        self._header_worker = None
        self._header_pending = False
        self._header_prefix = ""
        self._header_suffix = ""
        self._auto_failure = ""
        # 창이 먼저 뜨도록 DB 초기화와 동기화 예약은 이벤트 루프가 돈 뒤에 한다.
        QTimer.singleShot(0, self._deferred_startup)
        QTimer.singleShot(0, self._build_home_deferred)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        self._apply_responsive(event.size().width())

    def _apply_responsive(self, width: int) -> None:
        """좁은 창에서는 사이드바·헤더를 접어 본문과 버튼을 지킨다."""
        if not hasattr(self, "nav"):  # 생성자 안 resize()가 먼저 온다
            return
        compact = width < 1024
        if compact == getattr(self, "_compact", None):
            return
        self._compact = compact
        self.nav.setFixedWidth(72 if compact else 190)
        for i, (title, _key) in enumerate(PAGES):
            item = self.nav.item(i)
            item.setText("" if compact else title)
            item.setToolTip(title if compact else "")
        self.brand.setVisible(not compact)
        self.lbl_sub.setVisible(not compact)
        self.lbl_sync.setMaximumWidth(260 if compact else 520)
        self.progress.setFixedWidth(80 if compact else 150)

    def _ensure_db(self) -> None:
        """DB 초기화를 한 번만, 필요해지는 첫 순간에 한다.

        평소에는 창이 뜬 뒤 _deferred_startup 에서 끝나지만, 그 전에
        탭을 누르는 등 DB 가 먼저 필요해지면 여기서 동기적으로 끝낸다.
        """
        if getattr(self, "_db_ready", False):
            return
        db.init_db()
        self._db_ready = True
        timing.log("db-ready")

    def _deferred_startup(self) -> None:
        """창 표시 뒤: DB 초기화 → 자동 동기화 예약.

        앱을 켜지 않은 사이 쌓인 대국을 자동으로 따라잡는다. 켜져 있는
        동안에도 10분마다 한 번씩 확인한다. 자동 동기화 자체는 끄지
        않는다. 시작만 창 표시 뒤로 미룰 뿐이다.
        """
        if self._closing:
            return
        self._ensure_db()
        # 켜질 때마다 과거 전부를 훑으면 시작이 늘어진다. 평소에는 최근 7일만
        # 빠르게 확인하고, 전체는 마지막 전체 수집이 6시간 넘었을 때만 한다.
        # 전체 수집은 설정의 '지금 가져오기'로 언제든 직접 실행할 수 있다.
        QTimer.singleShot(700, self._start_auto_sync)
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(10 * 60 * 1000)
        # 부분 진행이 남아 있으면 주기 확인에서도 이어서 재개한다 (#211).
        self._sync_timer.timeout.connect(self._start_auto_sync)
        self._sync_timer.start()

    def _start_auto_sync(self) -> None:
        if self._closing:
            return
        from core import chesscom as chesscom_mod

        timing.log("sync-check")
        self._auto_catch_up(fetch_all=chesscom_mod.should_full_fetch())

    # -- pages (lazy) -------------------------------------------------------

    def _page(self, key: str) -> QWidget:
        if key not in {k for _, k in PAGES} | {"training", "curriculum"}:
            raise ValueError(f"알 수 없는 화면: {key}")
        if key == "training":
            return self._page("home").training
        if key == "curriculum":
            return self._page("stats").curriculum
        if key not in self._pages:
            self._ensure_db()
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
                page.data_changed.connect(self._refresh_all)
            if key == "mistakes":
                page._previewed = self._previewed_mistakes
                page.data_changed.connect(self._refresh_all)
            if key == "explore":
                page._previewed = self._previewed_mistakes
            if key in ("explore", "stats"):
                page.openImport.connect(self._goto_import)
                page.openGames.connect(lambda: self._navigate("mistakes"))
        return self._pages[key]

    def _build_home_deferred(self) -> None:
        """창이 뜬 뒤 홈을 만들고 집계는 백그라운드로 채운다 (#219)."""
        if self._closing:
            return
        home = self._page("home")
        if self.nav.currentRow() == 0:
            self.stack.setCurrentWidget(home)
        home.refresh_async()
        QTimer.singleShot(0, self._update_sub)
        QTimer.singleShot(0, self._refresh_header)
        # 첫 클릭 병목 제거: 유휴 시간에 나머지 탭을 하나씩 미리 만든다.
        # 한 번에 하나씩, 간격을 둬서 홈 조작을 막지 않는다.
        self._prewarm_queue = ["explore", "mistakes", "stats", "settings"]
        QTimer.singleShot(600, self._prewarm_next)

    def _prewarm_next(self) -> None:
        if self._closing or not self._prewarm_queue:
            return
        key = self._prewarm_queue.pop(0)
        if key not in self._pages:
            self._page(key)
        if self._prewarm_queue:
            QTimer.singleShot(400, self._prewarm_next)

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
        # 아이콘은 이전 탭과 새 탭 두 개만 다시 그린다.
        prev = getattr(self, "_nav_index", None)
        if prev is not None and prev != index and 0 <= prev < len(PAGES):
            self.nav.item(prev).setIcon(
                theme.icon(ICON_KEYS[PAGES[prev][1]], theme.MUTED))
        self.nav.item(index).setIcon(
            theme.icon(ICON_KEYS[PAGES[index][1]], "#ffffff"))
        self._nav_index = index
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
        """헤더 카운트는 백그라운드에서 조회한다. 탭 전환을 막지 않는다."""
        if self._closing:
            return
        worker = getattr(self, "_sub_worker", None)
        if worker is not None and worker.isRunning():
            self._sub_pending = True
            return
        self._ensure_db()
        from ui.worker import PipelineWorker
        worker = PipelineWorker(lambda on_progress=None: {
            "mc": db.mistake_counts(), "pc": db.problem_counts()})
        self._sub_worker = worker
        worker.done.connect(self._apply_sub)
        worker.ended.connect(self._on_sub_ended)
        worker.start()

    def _apply_sub(self, data: dict) -> None:
        mc, pc = data["mc"], data["pc"]
        self.lbl_sub.setText(
            f"복습할 실수 {mc['due']} · 복습할 문제 {pc['due']} · 실수 총 {mc['total']}"
        )

    def _on_sub_ended(self, _state: str) -> None:
        self._sub_worker = None
        if getattr(self, "_sub_pending", False):
            self._sub_pending = False
            self._update_sub()

    @staticmethod
    def _compute_header() -> dict:
        """백그라운드에서 확보 현황을 다시 조회한다."""
        from core import pipeline, sync_status

        snapshot = pipeline.completeness_snapshot()
        return {
            "text": sync_status.format_snapshot(snapshot, compact=True),
            "recommended": bool(
                snapshot.get("history_download_recommended")),
            "snapshot": snapshot,
        }

    def _set_sync_text(self, text: str) -> None:
        full = str(text or "")
        self.lbl_sync.setToolTip(full)
        shown = full if len(full) <= 96 else full[:95] + "…"
        self.lbl_sync.setText(shown)

    def _refresh_header(self, prefix: str = "", suffix: str = "",
                        force: bool = False) -> None:
        """헤더 확보 현황을 실제 DB 기준으로 다시 읽는다.

        예전에는 _refresh_all이 페이지와 실수 카운트만 갱신하고
        lbl_sync(확보 현황)는 자동 동기화 완료 때만 바뀌어, 중복
        정리 뒤에도 옛 숫자가 남고 새로고침 버튼도 소용없었다.
        """
        if getattr(self, "_closing", False):
            return
        # 시그널 인자(bool 등)가 접두사로 새지 않게 문자열만 받는다.
        self._header_prefix = prefix if isinstance(prefix, str) else ""
        self._header_suffix = suffix if isinstance(suffix, str) else ""
        auto = getattr(self, "_auto_worker", None)
        if not force and auto is not None and auto.isRunning():
            # 동기화 진행 문구를 덮지 않는다. 끝나면 다시 조회한다.
            self._header_pending = True
            return
        worker = getattr(self, "_header_worker", None)
        if worker is not None and worker.isRunning():
            # 조회 중에 데이터가 또 바뀌었을 수 있어 끝나면 다시 읽는다.
            self._header_pending = True
            return
        from ui.worker import PipelineWorker

        worker = PipelineWorker(
            lambda on_progress=None: self._compute_header())
        self._header_worker = worker
        worker.done.connect(self._apply_header)
        worker.failed.connect(
            lambda msg: self._set_sync_text(f"확보 현황 확인 실패: {msg}"))
        worker.ended.connect(self._on_header_ended)
        worker.start()

    def _apply_header(self, data: dict) -> None:
        prefix = getattr(self, "_header_prefix", "")
        suffix = getattr(self, "_header_suffix", "")
        text = f"{prefix}{data.get('text', '')}{suffix}"
        self._set_sync_text(text)
        self.lbl_sync.setToolTip(text)
        self.btn_history_download.setVisible(bool(data.get("recommended")))

    def _on_header_ended(self, _state: str) -> None:
        self._header_worker = None
        if getattr(self, "_header_pending", False):
            self._header_pending = False
            self._refresh_header(
                getattr(self, "_header_prefix", ""),
                getattr(self, "_header_suffix", ""))

    def _refresh_all(self, header_prefix: str = "",
                     header_suffix: str = "",
                     force_header: bool = False) -> None:
        self._ensure_db()
        for page in self._pages.values():
            if hasattr(page, "refresh_async"):
                page.refresh_async()
            elif hasattr(page, "refresh"):
                page.refresh()
        self._update_sub()
        self._refresh_header(header_prefix, header_suffix,
                             force=force_header)

    # -- automatic import ---------------------------------------------------

    def _auto_catch_up(self, fetch_all: bool = False) -> None:
        from core import config as cfg_mod
        from core import pipeline
        from ui.worker import PipelineWorker

        if getattr(self, "_selftest", False):
            # 빌드 검증은 1.5초 만에 끝나는데, 그 사이 시작한 스레드가 남으면
            # 종료 순간 크래시한다. 검증 모드에서는 자동 확인을 하지 않는다.
            self._set_sync_text("자동 확인 건너뜀 (검증 모드)")
            return
        if self._auto_worker is not None and self._auto_worker.isRunning():
            return
        timing.log("sync-start")
        self._set_sync_text("백그라운드 동기화 중… 앱은 그대로 쓸 수 있어요")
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
        self._set_sync_text(line)

    def _on_auto_progress(self, done: int, total: int, message: str) -> None:
        elapsed = int(time.monotonic() - getattr(self, "_auto_start", time.monotonic()))
        lines = str(message).strip().splitlines()
        text = lines[-1] if lines else ""
        if len(text) > 42:
            text = text[:39] + "…"
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(int(done), total))
            self._set_sync_text(f"대국 확인 {done}/{total} · {elapsed}초 · {text}")
        else:
            self.progress.setRange(0, 0)
            self._set_sync_text(f"대국 확인 중 · {elapsed}초 · {text}")

    def _cancel_auto(self) -> None:
        worker = getattr(self, "_auto_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            self.btn_cancel.setEnabled(False)
            self._set_sync_text("취소 중…")

    def _on_auto_ended(self, _state: str) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        if _state == "cancelled":
            self._set_sync_text("동기화 취소됨 · 진행분은 저장돼 다음에 이어서 합니다")
        if getattr(self, "_header_pending", False) and _state != "completed":
            self._header_pending = False
            prefix = ("동기화 취소됨 · " if _state == "cancelled"
                      else f"대국 확인 실패: {self._auto_failure} · "
                      if _state == "failed" and self._auto_failure else "")
            self._refresh_header(prefix, force=True)

    def _on_auto_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        self._auto_failure = str(message)
        self._set_sync_text(f"대국 확인 실패: {message}")
        self._header_pending = True

    def _on_auto_caught_up(self, result: dict) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        new = int(result.get("new_games", 0) or 0)
        if new:
            self.show_toast(f"방치한 사이 대국 {new}개를 가져왔어요.")
        # 확보 현황은 헤더 조회가 DB에서 다시 읽는다. 새 대국/경고만
        # 앞뒤에 붙여 잃지 않는다.
        prefix = f"새 대국 {new}개 · " if new else ""
        suffix = ""
        excluded = int(result.get("skipped_variant", 0) or 0) + int(
            result.get("purged_variant", 0) or 0
        )
        if excluded:
            suffix += f" · 변종 제외 {excluded}개"
        warnings = result.get("warnings") or []
        if warnings:
            suffix += " · " + str(warnings[0])
        self._header_pending = False
        self._refresh_all(header_prefix=prefix, header_suffix=suffix,
                          force_header=True)

    def _running_workers(self):
        """(사용자가 직접 시작한 작업, 재개 가능한 백그라운드 작업) 워커 목록.

        자동 동기화와 홈 새로고침은 진행분이 저장돼 다음 실행에서
        이어지므로 종료를 막을 이유가 없다. 분석처럼 사용자가 직접
        시작한 작업만 짧게 기다린다.
        """
        page_workers = [getattr(page, "_worker", None) for page in self._pages.values()]
        resumable = [
            getattr(getattr(page, "home", None), "_refresh_worker", None)
            for page in self._pages.values()
        ] + [
            getattr(page, "_refresh_worker", None)
            for page in self._pages.values()
        ]
        resumable.append(getattr(self, "_auto_worker", None))
        resumable.append(getattr(self, "_header_worker", None))
        resumable.append(getattr(self, "_sub_worker", None))
        running = lambda ws: [w for w in ws if w is not None and w.isRunning()]
        return running(page_workers), running(resumable)

    def _stop_mount(self) -> None:
        # 붙여둔 드라이브가 있으면 앱을 닫을 때 함께 해제한다.
        try:
            from core import rclone as rclone_mod

            rclone_mod.stop_mount()
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt name
        if getattr(self, "_force_close", False):
            timing.log("close-accepted")
            self._stop_mount()
            super().closeEvent(event)
            return
        timing.log("close-requested")
        self._closing = True
        if self._sync_timer is not None:
            self._sync_timer.stop()
        page_workers, resumable = self._running_workers()
        if page_workers:
            now = time.monotonic()
            deadline = getattr(self, "_close_deadline", None)
            if deadline is None:
                # 취소 후 최대 2.5초만 기다린다. 무한 재시도 금지 (#171).
                self._close_deadline = now + 2.5
                deadline = self._close_deadline
            if now < deadline:
                for worker in page_workers + resumable:
                    worker.requestInterruption()
                self.lbl_sub.setText("진행 중인 작업을 정리한 뒤 종료합니다… (최대 2.5초)")
                event.ignore()
                QTimer.singleShot(200, self.close)
                return
            # 워커가 취소를 무시하면 작업 관리자 없이도 닫혀야 한다.
            timing.log("close-forced")
            self._stop_mount()
            event.accept()
            os._exit(0)
        if resumable:
            # 재개 가능한 동기화만 돌고 있으면 창부터 바로 사라지게 한다.
            # 진행분은 저장돼 다음 실행에서 이어지므로 기다릴 필요가 없고,
            # 취소가 닿을 짧은 유예(0.8초) 뒤에는 프로세스를 끝낸다.
            for worker in resumable:
                worker.requestInterruption()
            timing.log("close-hidden-sync-running")
            event.ignore()
            self.hide()
            self._close_deadline = time.monotonic() + 0.8
            QTimer.singleShot(100, self._finish_close_when_idle)
            return
        timing.log("close-accepted")
        self._stop_mount()
        super().closeEvent(event)

    def _finish_close_when_idle(self) -> None:
        _page_workers, resumable = self._running_workers()
        if resumable and time.monotonic() < self._close_deadline:
            QTimer.singleShot(100, self._finish_close_when_idle)
            return
        if resumable:
            # 동기화가 취소에 응하지 않아도 종료가 늘어지면 안 된다.
            # 커밋된 진행분은 WAL 에 남아 다음 실행에서 복구·재개된다.
            timing.log("close-forced")
            self._stop_mount()
            os._exit(0)
        self._force_close = True
        self.close()
