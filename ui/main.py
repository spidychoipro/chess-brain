"""Main window: sidebar nav + header + stacked pages.

Home is the entry point: it shows today's work and the actions that lead to it.
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QPropertyAnimation, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut

from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import config as cfg_mod, timing  # db는 창 표시 뒤 지연 import (시작 속도)
from ui import theme

PAGES = [
    ("오늘", "home"),
    ("복습", "mistakes"),
    ("탐색", "explore"),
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
    def __init__(self, cfg=None):
        super().__init__()
        self.setWindowTitle("chess-brain")
        self.setWindowIcon(theme.icon("logo", theme.ACCENT))
        # 좁은 창 대응 (#291 UX-16): 예전 최소 920px는 150% 배율·분할
        # 화면(논리 너비 ~640-860px)과 충돌했다. 최소 너비를 720px로
        # 낮추고, 1024px 미만은 사이드바를 아이콘만으로, 860px 미만은
        # 헤더 버튼을 '더보기' 메뉴로 접어 본문과 버튼을 지킨다.
        # (150% 배율 실기기 확인은 PR의 Windows 확인 항목.)
        self.setMinimumSize(720, 560)
        self.resize(1080, 680)
        self._compact = None
        self._narrow = False
        self._history_recommended = False
        self._sync_full_text = ""
        self._sync_is_error = False
        self._sync_retry = None
        self._toast_queue = []
        self._toast_widget = None
        self._toast_timer = None
        self._shortcuts = []
        self._pages = {}
        # 탐색·내 대국이 공유하는 '미리 본 실수' 집합 (#286 UX-02).
        self._previewed_mistakes = set()

        # DB 초기화는 창이 뜬 뒤(_deferred_startup)로 미룬다. 창 표시 전에
        # 하면 백업 회전·마이그레이션·백필만큼 첫 화면이 늦어진다.
        self._db_ready = False
        self._closing = False
        if cfg is None:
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
        self.nav.setIconSize(QSize(20, 20))
        self.nav.setFixedWidth(190)
        self.nav.setAccessibleName("주요 화면")
        self.nav.setAccessibleDescription(
            "방향키로 화면을 고릅니다. Ctrl+1부터 Ctrl+5로도 이동할 수 있어요.")
        for title, key in PAGES:
            item = QListWidgetItem(theme.icon(ICON_KEYS[key]), title)
            # 좁은 창에서 글자가 접혀도 스크린 리더 이름은 남는다 (#291).
            item.setData(Qt.ItemDataRole.AccessibleTextRole, title)
            item.setToolTip(title)
            self.nav.addItem(item)

        # -- right column ---------------------------------------------------
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("Header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 8, 20, 8)
        glyph = QLabel("♞")
        glyph.setObjectName("BrandGlyph")
        glyph.setAccessibleName("")  # 장식용 글리프
        self.brand = QLabel("chess-brain")
        self.brand.setObjectName("Brand")
        brand = self.brand
        self.lbl_sub = theme.label("", role="small")
        # 부제·동기화 문구는 헤더에서 제일 먼저 줄어들어야 버튼이 안 잘린다.
        self.lbl_sub.setMinimumWidth(0)
        # 긴 문구가 최소 너비를 밀어 올리면 진행바·버튼과 겹친다.
        # 헤더 문구는 남는 공간만큼만 차지하고 잘리는 쪽이 맞다.
        self.lbl_sub.setSizePolicy(QSizePolicy.Policy.Ignored,
                                   QSizePolicy.Policy.Preferred)
        self.lbl_sync = theme.label("대국 확인 중…", role="small")
        # 긴 경고/진단 문구가 헤더에서 겹치지 않게 한 줄로 줄이고
        # 전체 문구는 툴팁으로 보여준다.
        self.lbl_sync.setWordWrap(False)
        self.lbl_sync.setMaximumWidth(360)
        self.lbl_sync.setMinimumWidth(0)
        self.lbl_sync.setSizePolicy(QSizePolicy.Policy.Ignored,
                                    QSizePolicy.Policy.Preferred)
        self.lbl_sync.setAccessibleName("동기화 상태")
        # 잘린 문구는 툴팁만이 아니라 '상세' 버튼으로도 볼 수 있어야
        # 한다 (키보드·터치에서는 툴팁이 닿지 않는다, #291 UX-08).
        self.btn_sync_detail = QPushButton("상세")
        self.btn_sync_detail.setProperty("variant", "ghost")
        self.btn_sync_detail.setAccessibleName("동기화 상태 상세 보기")
        self.btn_sync_detail.setToolTip("동기화 상태 전체 문구와 재시도를 봅니다")
        self.btn_sync_detail.setVisible(False)
        self.btn_sync_detail.clicked.connect(self._show_sync_detail)
        self.progress = QProgressBar()
        self.progress.setObjectName("HeaderProgress")
        self.progress.setMinimumWidth(56)
        self.progress.setMaximumWidth(150)
        self.progress.setSizePolicy(QSizePolicy.Policy.Expanding,
                                    QSizePolicy.Policy.Fixed)
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress.setAccessibleName("동기화 진행")
        self.btn_update = QPushButton("업데이트 확인")
        self.btn_update.setProperty("variant", "ghost")
        self.btn_update.setAccessibleName("업데이트 확인")
        self.btn_update.clicked.connect(self._check_updates)
        self.btn_cancel = QPushButton("취소")
        self.btn_cancel.setProperty("variant", "ghost")
        self.btn_cancel.setAccessibleName("동기화 취소")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_auto)
        self.btn_history_download = QPushButton("공식 전체 다운로드")
        self.btn_history_download.setProperty("variant", "primary")
        self.btn_history_download.setToolTip(
            "봇 목록 조회가 막혔을 때 Chess.com Game History 전체를 공식 다운로드로 가져옵니다.")
        self.btn_history_download.setVisible(False)
        self.btn_history_download.setAccessibleName("공식 전체 다운로드")
        self.btn_history_download.clicked.connect(self._open_history_download)
        self.btn_refresh = QPushButton("새로고침")
        self.btn_refresh.setProperty("variant", "ghost")
        self.btn_refresh.setAccessibleName("새로고침")
        self.btn_refresh.setToolTip("새로고침 (Ctrl+R)")
        # clicked(bool)의 checked가 header_prefix로 들어가 헤더 앞에
        # "False"가 붙었다 (실기기 2026-12-21). 인자를 버리고 연결한다.
        self.btn_refresh.clicked.connect(lambda _checked=False: self._refresh_all())
        # 좁은 창에서 헤더 버튼을 접어 넣는 메뉴 (#291 UX-16).
        # 취소 버튼은 진행 중 조작이라 접지 않고 항상 보인다.
        self.btn_overflow = QPushButton("더보기")
        self.btn_overflow.setProperty("variant", "ghost")
        self.btn_overflow.setAccessibleName("헤더 더보기 메뉴")
        self.btn_overflow.setToolTip("업데이트 확인·새로고침 등 헤더 동작")
        overflow_menu = QMenu(self.btn_overflow)
        self._act_history = overflow_menu.addAction(
            "공식 전체 다운로드", self._open_history_download)
        self._act_history.setVisible(False)
        overflow_menu.addAction("업데이트 확인", self._check_updates)
        overflow_menu.addAction(
            "새로고침", lambda: self._refresh_all())
        self.btn_overflow.setMenu(overflow_menu)
        self.btn_overflow.setVisible(False)
        # 문구 라벨이 줄어드는 만큼 버튼이 늘어나지 않게 한다.
        for button in (self.btn_sync_detail, self.btn_cancel,
                       self.btn_history_download, self.btn_update,
                       self.btn_refresh, self.btn_overflow):
            button.setSizePolicy(QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Fixed)
        self._header_layout = header_layout
        header_layout.addWidget(glyph)
        header_layout.addWidget(brand)
        header_layout.addSpacing(12)
        header_layout.addWidget(self.lbl_sub, 1)
        header_layout.addWidget(self.lbl_sync)
        header_layout.addWidget(self.btn_sync_detail)
        header_layout.addWidget(self.progress)
        header_layout.addWidget(self.btn_cancel)
        header_layout.addWidget(self.btn_history_download)
        header_layout.addWidget(self.btn_update)
        header_layout.addWidget(self.btn_refresh)
        header_layout.addWidget(self.btn_overflow)

        self.stack = QStackedWidget()
        # 창이 먼저 뜨도록 홈 페이지는 이벤트 루프가 돈 뒤에 만든다 (#219).
        self._loading = theme.label("오늘 할 일을 준비하고 있어요…", role="muted")
        self._loading.setAccessibleName("오늘 할 일을 준비하고 있어요")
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
        self._install_shortcuts()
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

    def _install_shortcuts(self) -> None:
        """주요 단축키 (#291 UX-07): 화면 이동·새로고침·설정."""
        def add(sequence, slot):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

        for index, (title, _key) in enumerate(PAGES):
            add(f"Ctrl+{index + 1}",
                lambda row=index: self.nav.setCurrentRow(row))
        add("Ctrl+R", lambda: self._refresh_all())
        add("F5", lambda: self._refresh_all())
        add("Ctrl+,", lambda: self._navigate("settings"))

    def _sync_header_actions(self) -> None:
        """헤더 버튼 표시: 좁으면 메뉴로 접고, 공식 다운로드는 필요할 때만."""
        narrow = getattr(self, "_narrow", False)
        recommended = getattr(self, "_history_recommended", False)
        self.btn_update.setVisible(False)  # 유틸리티는 더보기 메뉴로 (평가 2)
        self.btn_refresh.setVisible(not narrow)
        self.btn_history_download.setVisible(recommended and not narrow)
        self.btn_overflow.setVisible(True)
        self._act_history.setVisible(recommended)

    def _apply_responsive(self, width: int) -> None:
        """좁은 창에서는 사이드바·헤더를 접어 본문과 버튼을 지킨다.

        1180px 미만: 사이드바 아이콘만 + 브랜드/부제 숨김.
        860px 미만: 헤더 버튼을 '더보기' 메뉴로 접고 동기화 문구를
        더 줄인다 (150% 배율·분할 화면, #291 UX-16).
        기본 창 1080px에서도 사이드바 190px를 유지하면 본문이
        잘렸다 (2026-12-22 실기기). 접힘 기준을 기본 창보다 넓게 둔다.
        """
        if not hasattr(self, "btn_overflow"):  # 생성자 안 resize()가 먼저 온다
            return
        compact = width < 1180
        narrow = width < 860
        if (compact, narrow) == (getattr(self, "_compact", None),
                                  getattr(self, "_narrow", None)):
            return
        self._compact = compact
        self._narrow = narrow
        self.nav.setFixedWidth(72 if narrow else 160 if compact else 190)
        for i, (title, _key) in enumerate(PAGES):
            item = self.nav.item(i)
            item.setText("" if narrow else title)
            item.setToolTip(title)
        self.brand.setVisible(not compact)
        self.lbl_sub.setVisible(not compact)
        self.lbl_sync.setMaximumWidth(
            150 if narrow else 240 if compact else 360)
        self.progress.setMaximumWidth(64 if narrow else 96 if compact else 150)
        self._header_layout.setContentsMargins(
            12 if narrow else 20, 8, 12 if narrow else 20, 8)
        self._sync_header_actions()

    def _ensure_db(self) -> None:
        """DB 초기화를 한 번만, 필요해지는 첫 순간에 한다.

        평소에는 창이 뜬 뒤 _deferred_startup 에서 끝나지만, 그 전에
        탭을 누르는 등 DB 가 먼저 필요해지면 여기서 동기적으로 끝낸다.
        """
        if getattr(self, "_db_ready", False):
            return
        from core import db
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
        # 시작 직후 탭 미리 만들기가 홈 집계와 경쟁하면 창이
        # 늦게 뜨는 것처럼 느껴진다. 조금 늦춘다.
        QTimer.singleShot(3000, self._prewarm_next)
        # 테마 전환이 즉시 끝나게 유휴 시간에 전 테마를 미리 준비한다.
        QTimer.singleShot(1200, theme.prewarm_async)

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
            self.show_toast(
                "업데이트 확인 실패 — 네트워크를 확인해보세요.",
                kind="error", action_label="다시 확인",
                action=self._check_updates)
            return
        latest = result.get("latest") or "?"
        if result.get("available"):
            self.show_toast(
                f"새 버전 v{latest} 있어요. 설정에서 받을 수 있어요.",
                action_label="설정 열기",
                action=lambda: self._navigate("settings"))
        else:
            self.show_toast(f"현재 v{result['current']} — 최신 버전이에요.")

    def show_toast(self, text: str, kind: str = "info",
                   action_label: str | None = None, action=None,
                   duration_ms: int | None = None) -> None:
        """토스트 큐 (#291 UX-15).

        예전에는 고정 높이 44px·3.2초·겹침이라 긴 문구가 잘리고
        오류도 그냥 사라졌다. 이제 높이는 문구에 맞추고, 한 번에
        하나씩 큐로 보여주며, 오류는 닫을 때까지 남고 재시도 같은
        액션 버튼을 붙일 수 있다.
        """
        entry = {"text": str(text), "kind": kind,
                 "action_label": action_label, "action": action,
                 "duration_ms": duration_ms}
        if kind == "error":
            self._toast_queue.insert(0, entry)  # 오류가 대기열 앞쪽으로
        else:
            self._toast_queue.append(entry)
        if self._toast_widget is None:
            self._show_next_toast()

    def _show_next_toast(self) -> None:
        if not self._toast_queue:
            self._toast_widget = None
            return
        entry = self._toast_queue.pop(0)
        parent = self.centralWidget()
        toast = QFrame(parent)
        toast.setObjectName("Toast")
        toast.setProperty("state", entry["kind"])
        toast.setAccessibleName(
            ("오류: " if entry["kind"] == "error" else "") + entry["text"])
        layout = QHBoxLayout(toast)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        label = QLabel(entry["text"], toast)
        label.setWordWrap(True)
        label.setAccessibleName(entry["text"])
        layout.addWidget(label, 1)
        buttons_width = 0
        if entry["action_label"] and callable(entry["action"]):
            btn_action = QPushButton(entry["action_label"], toast)
            btn_action.setAccessibleName(entry["action_label"])
            btn_action.clicked.connect(
                lambda _=False, a=entry["action"], t=toast:
                (self._dismiss_toast(t), a()))
            layout.addWidget(btn_action)
            buttons_width += btn_action.sizeHint().width() + 10
        btn_close = QPushButton("닫기", toast)
        btn_close.setAccessibleName("알림 닫기")
        btn_close.clicked.connect(
            lambda _=False, t=toast: self._dismiss_toast(t))
        layout.addWidget(btn_close)
        buttons_width += btn_close.sizeHint().width()
        # 높이는 고정하지 않고 문구 길이에 맞춘다.
        width = min(560, max(240, parent.width() - 32))
        text_width = max(120, width - 32 - buttons_width)
        text_height = label.fontMetrics().boundingRect(
            QRect(0, 0, text_width, 10000),
            Qt.TextFlag.TextWordWrap, entry["text"]).height()
        height = max(text_height, btn_close.sizeHint().height()) + 24
        x = 16 if parent.width() < 860 else 60
        x = min(x, max(0, parent.width() - width - 8))
        toast.setGeometry(x, 66, width, height)
        effect = QGraphicsOpacityEffect(toast)
        toast.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity")
        animation.setDuration(180)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.start()
        self._toast_animation = animation  # keep it alive until it finishes
        self._toast_widget = toast
        toast.show()
        toast.raise_()
        duration = entry["duration_ms"]
        if duration is None and entry["kind"] != "error":
            duration = min(9000, 3600 + len(entry["text"]) * 45)
        if duration:  # 오류는 duration 없이 닫을 때까지 남는다
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda t=toast: self._dismiss_toast(t))
            timer.start(int(duration))
            self._toast_timer = timer

    def _dismiss_toast(self, toast) -> None:
        if toast is not self._toast_widget:
            return
        if self._toast_timer is not None:
            self._toast_timer.stop()
            self._toast_timer = None
        self._toast_widget = None
        toast.deleteLater()
        self._show_next_toast()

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

    def refresh_theme_chrome(self) -> None:
        """테마 전환 시 제목 아이콘·내비 아이콘·창 테두리를 테마 색으로."""
        from PySide6.QtWidgets import QApplication
        logo = theme.icon("logo", theme.ACCENT)
        self.setWindowIcon(logo)
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(logo)
            for w in app.topLevelWidgets():
                w.setWindowIcon(logo)
        current = getattr(self, "_nav_index", 0)
        for i, (_title, key) in enumerate(PAGES):
            color = "#ffffff" if i == current else theme.MUTED
            self.nav.item(i).setIcon(theme.icon(ICON_KEYS[key], color))
        try:
            from ui.window_style import apply_modern_window
            apply_modern_window(self)
        except Exception:
            pass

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
        theme.repolish_stale(page)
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
        from core import db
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

    def _set_sync_text(self, text: str, detail: str | None = None,
                       is_error: bool = False,
                       retry: str | None = None) -> None:
        """헤더 동기화 문구. 잘리거나 오류면 '상세' 버튼으로 전체와
        재시도 경로를 연다 — 툴팁 전용이면 키보드·터치로 닿지
        않는다 (#291 UX-08)."""
        full = str(detail if detail is not None else text or "")
        self.lbl_sync.setToolTip(full)
        self.lbl_sync.setAccessibleDescription(full)
        shown_source = str(text or "")
        shown = (shown_source if len(shown_source) <= 48
                 else shown_source[:47] + "…")
        self.lbl_sync.setText(shown)
        self._sync_full_text = full
        self._sync_is_error = bool(is_error)
        self._sync_retry = retry
        if hasattr(self, "btn_sync_detail"):
            truncated = len(full) > 48 or len(shown_source) > 48
            self.btn_sync_detail.setVisible(bool(is_error or truncated))
            self.btn_sync_detail.setText(
                "상세·재시도" if is_error and retry else "상세")

    def _show_sync_detail(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(
            "동기화 오류" if self._sync_is_error else "동기화 상태")
        box.setText(self._sync_full_text or self.lbl_sync.text())
        box.setAccessibleName(box.windowTitle())
        retry_button = None
        if self._sync_retry:
            retry_button = box.addButton(
                "다시 시도", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if retry_button is not None and box.clickedButton() is retry_button:
            if self._sync_retry == "header":
                self._refresh_header(force=True)
            elif self._sync_retry == "auto":
                self._start_auto_sync()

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
            lambda msg: self._set_sync_text(
                f"확보 현황 확인 실패: {msg}",
                is_error=True, retry="header"))
        worker.ended.connect(self._on_header_ended)
        worker.start()

    def _apply_header(self, data: dict) -> None:
        prefix = getattr(self, "_header_prefix", "")
        suffix = getattr(self, "_header_suffix", "")
        text = f"{prefix}{data.get('text', '')}{suffix}"
        self._set_sync_text(text)
        self._history_recommended = bool(data.get("recommended"))
        self._sync_header_actions()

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
        self._set_sync_text(line, detail=str(message).strip())

    def _on_auto_progress(self, done: int, total: int, message: str) -> None:
        elapsed = int(time.monotonic() - getattr(self, "_auto_start", time.monotonic()))
        lines = str(message).strip().splitlines()
        text = lines[-1] if lines else ""
        if len(text) > 42:
            text = text[:39] + "…"
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(int(done), total))
            self._set_sync_text(
                f"대국 확인 {done}/{total} · {elapsed}초 · {text}",
                detail=str(message).strip())
        else:
            self.progress.setRange(0, 0)
            self._set_sync_text(
                f"대국 확인 중 · {elapsed}초 · {text}",
                detail=str(message).strip())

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
        self._set_sync_text(f"대국 확인 실패: {message}",
                            is_error=True, retry="auto")
        # 오류 토스트는 닫을 때까지 남고 바로 재시도할 수 있다.
        self.show_toast(f"대국 확인 실패: {message}", kind="error",
                        action_label="다시 확인",
                        action=self._start_auto_sync)
        self._header_pending = True

    def _on_auto_caught_up(self, result: dict) -> None:
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)
        new = int(result.get("new_games", 0) or 0)
        if new:
            self.show_toast(f"방치한 사이 대국 {new}개를 가져왔어요.")
        deduped = int(result.get("dedupe_removed", 0) or 0)
        if deduped:
            self.show_toast(f"중복 대국 {deduped}판을 자동으로 정리했어요.")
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
