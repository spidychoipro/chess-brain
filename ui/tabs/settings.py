"""Settings page: drive folder, Stockfish, thresholds, defaults."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import config as cfg_mod
from core import drive
from core import rclone as rclone_mod
from core import update as update_mod
from core import version
from core.product import FREE_CORE_NOTICE
from ui import theme
from ui.widgets import FlowLayout, collapsible_help
from ui.worker import PipelineWorker


def import_pgn_files(paths, cfg, on_progress=None, is_cancelled=None):
    """사용자가 고른 로컬 PGN/ZIP을 가져온다.

    Bot/Human 폴더에서 온 파일은 폴더 분류를 존중하고, 그 외에는
    PGN Link(game/computer=봇, game/live·daily=사람)로 분류한다.
    Zen/Firefox에서 직접 Game History를 다운로드한 파일도 이 경로로
    넣으면 봇 대국이 사람전으로 섞이지 않는다.
    """
    from core import history_download, limits, pipeline
    totals = {"games": 0, "new_games": 0, "problems": 0, "files": 0, "errors": 0,
              "skipped_variant": 0, "purged_variant": 0,
              "bot_games": 0, "human_games": 0, "unknown_games": 0}
    for name in paths:
        if is_cancelled and is_cancelled():
            raise InterruptedError("가져오기를 중단했어요.")
        path = Path(name).resolve()
        explicit = drive.classify_source(path.parts)
        if explicit or path.suffix.lower() not in (".pgn", ".zip"):
            result = pipeline.ingest_pgn_text(
                limits.read_file_text_capped(path, label="PGN 파일"),
                explicit or "human", cfg,
                file_id="local:" + str(path),
                modified_time=str(int(path.stat().st_mtime)),
                on_progress=on_progress,
                opponent_type=explicit or "unknown",
                classification_source="manual-import-folder:" + str(path.parent),
                classification_confidence=0.9 if explicit else 0.0)
            result = dict(result, files=1)
        else:
            result = history_download.import_download_file(
                path, cfg, on_progress=on_progress, is_cancelled=is_cancelled)
        for key in totals:
            totals[key] += int(result.get(key) or 0)
    return totals


class SettingsTab(QWidget):
    config_saved = Signal()
    data_changed = Signal()
    update_checked = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = cfg_mod.load_config()
        self._worker = None
        self._refresh_worker = None
        self._refresh_pending = False

        self.in_username = QLineEdit()
        self.in_username.setPlaceholderText("chess.com 아이디 (내가 둔 수 판별용)")

        self.chk_auto_fetch = QCheckBox("앱을 켤 때 chess.com에서 새 대국 받아오기")
        self.in_fetch_script = QLineEdit()
        self.in_fetch_script.setPlaceholderText(
            "(레거시) 외부 수집 도구 경로 — 이제 앱 내장 동기화를 씁니다"
        )
        self.btn_fetch_now = QPushButton("지금 chess.com에서 받기")
        self.btn_fetch_now.setProperty("variant", "ghost")
        self.btn_fetch_now.clicked.connect(self._fetch_now)
        self.btn_fetch_log = QPushButton("수집 로그 열기")
        self.btn_fetch_log.setProperty("variant", "ghost")
        self.btn_fetch_log.clicked.connect(self._open_fetch_log)
        self.chk_history_fallback = QCheckBox(
            "공식 Game History 전체 다운로드를 봇 대국 주 경로로 사용")
        self.btn_history_download = QPushButton("전체 대국 공식 다운로드로 가져오기")
        self.btn_history_download.setProperty("variant", "primary")
        self.btn_history_download.clicked.connect(self._history_download)
        self.btn_everyday_browser = QPushButton("평소 브라우저로 가져오기")
        self.btn_everyday_browser.setProperty("variant", "ghost")
        self.btn_everyday_browser.clicked.connect(self._everyday_browser)
        self.btn_dedupe = QPushButton("중복 대국 정리")
        self.btn_dedupe.setProperty("variant", "ghost")
        self.btn_dedupe.clicked.connect(self._dedupe_games)
        self.btn_userscript_install = QPushButton("유저스크립트 설치")
        self.btn_userscript_install.setProperty("variant", "ghost")
        self.btn_userscript_install.clicked.connect(self._userscript_install)
        self.lbl_everyday_help = collapsible_help(
            "평소 브라우저로 가져오기 도움말\n"
            "이미 로그인된 평소 브라우저(Zen·Brave 등 기본 브라우저)로 "
            "Game History 페이지를 열어줍니다. 처음 한 번만 "
            "Tampermonkey/Violentmonkey에 유저스크립트를 설치하면"
            "('유저스크립트 설치' 버튼), 페이지에 뜨는 "
            "'chess-brain 전체 다운로드' 버튼 한 번으로 페이지마다 "
            "전체 선택해 다운로드하고, 앱이 다운로드 폴더에서 파일을 "
            "가져갑니다. 비밀번호와 로그인 세션은 앱이 건드리지 않습니다."
        )
        self.lbl_completeness = theme.label(
            "확보 현황을 확인하는 중…", role="muted")
        self.lbl_completeness.setWordWrap(True)
        self.lbl_history_help = collapsible_help(
            "공식 전체 다운로드 도움말 — 봇 대국은 로그인해야 보이는 본인 전용 자료라 이 경로가 기본이에요.\n"
            "처음 한 번 앱 전용 브라우저에서 Chess.com에 직접 로그인하면, "
            "이후에는 실시간·일일·봇·코치 탭을 각각 페이지 단위로 "
            "다운로드해 탭 출처로 분류합니다. 탭 합계가 전체 총판수와 "
            "맞을 때만 완료로 처리합니다. 비밀번호는 앱이 저장하지 "
            "않습니다. 자동 조종은 Chromium 계열"
            "(Chrome·Brave·Vivaldi·Opera·Arc·Whale·Edge)만 됩니다. "
            "Zen/Firefox를 쓰면 Game History를 직접 다운로드해 기본 탭의 "
            "'PGN 파일 가져오기'로 넣으세요. 봇/사람은 PGN Link로 분류됩니다."
        )

        self.cb_browser = QComboBox()
        self.cb_browser.currentIndexChanged.connect(self._browser_picked)
        self.in_browser_path = QLineEdit()
        self.in_browser_path.setPlaceholderText(
            "공식 다운로드 브라우저 .exe (비우면 기본 브라우저 우선 · Zen/Firefox는 수동 안내)")
        self.btn_browse_browser = QPushButton("브라우저 선택")
        self.btn_browse_browser.setProperty("variant", "ghost")
        self.btn_browse_browser.clicked.connect(self._browse_browser)

        self.in_parent = QLineEdit()
        self.in_parent.setPlaceholderText("구글드라이브 부모 폴더 ID 또는 공유 URL")

        self.in_api_key = QLineEdit()
        self.in_api_key.setPlaceholderText(
            "API 키 (폴더를 '링크가 있는 모든 사용자'로 공유한 경우 · 로그인 불필요)"
        )
        self.in_api_key.setEchoMode(QLineEdit.EchoMode.Password)

        self.lbl_folder = theme.label("-", role="muted")
        self.btn_cred = QPushButton("credentials.json 선택")
        self.btn_cred.setProperty("variant", "ghost")
        self.btn_cred.clicked.connect(self._pick_credentials)
        self.btn_auth = QPushButton("구글 인증 (브라우저)")
        self.btn_auth.setProperty("variant", "ghost")
        self.btn_auth.clicked.connect(self._authorize)
        self.btn_check = QPushButton("폴더 확인")
        self.btn_check.setProperty("variant", "ghost")
        self.btn_check.clicked.connect(self._check_folder)
        self.btn_sync = QPushButton("드라이브 동기화")
        self.btn_sync.setProperty("variant", "primary")
        self.btn_sync.clicked.connect(self._sync)
        self.btn_pull = QPushButton("드라이브 → 로컬로 받기")
        self.btn_pull.setProperty("variant", "primary")
        self.btn_pull.clicked.connect(self._pull_drive)

        drive_actions = QHBoxLayout()
        drive_actions.addWidget(self.btn_cred)
        drive_actions.addWidget(self.btn_auth)
        drive_actions.addWidget(self.btn_check)
        drive_actions.addStretch(1)
        drive_actions2 = QHBoxLayout()
        drive_actions2.addWidget(self.btn_pull)
        drive_actions2.addWidget(self.btn_sync)
        drive_actions2.addStretch(1)

        drive_form = QFormLayout()
        drive_form.addRow(theme.label("부모 폴더", role="muted"), self.in_parent)
        drive_form.addRow(theme.label("API 키", role="muted"), self.in_api_key)
        drive_form.addRow(theme.label("폴더 상태", role="muted"), self.lbl_folder)
        drive_form.addRow("", drive_actions)
        drive_form.addRow("", drive_actions2)

        self.lbl_drive_help = collapsible_help(
            "가장 쉬운 길 (API 키): 드라이브에서 부모 폴더 우클릭 → 공유 → "
            "'링크가 있는 모든 사용자 · 뷰어' 로 바꾸고, Cloud Console 에서 API 키 하나만 "
            "발급(동의화면 불필요)해 위 'API 키' 칸에 붙여넣기 → '드라이브 → 로컬로 받기'.\n"
            "비공개로 쓰려면: OAuth 클라이언트(데스크톱 앱) json 을 'credentials.json 선택' "
            "으로 고르고 '구글 인증' (브라우저 로그인).\n"
            "받아둔 파일은 로컬 PGN 폴더에 저장돼요. 이후에는 이 고급 탭의 '대국 가져오기'를 눌러주세요."
        )

        card_drive = theme.card()
        cd = QVBoxLayout(card_drive)
        cd.setContentsMargins(18, 16, 18, 16)
        cd.setSpacing(10)
        cd.addWidget(theme.label("구글드라이브 (선택·무료)", role="h2"))
        cd.addLayout(drive_form)
        cd.addWidget(self.lbl_drive_help)

        # -- local folder (API 없음 = 돈 안 듦) -------------------------------
        self.in_local = QLineEdit()
        self.in_local.setPlaceholderText("PGN 게임 폴더 (예: C:\\chess\\games)")
        self.btn_browse_local = QPushButton("폴더 선택")
        self.btn_browse_local.setProperty("variant", "ghost")
        self.btn_browse_local.clicked.connect(self._browse_local)
        self.lbl_local = collapsible_help(
            "하위 폴더 이름(Bot / Human)으로 봇전과 사람전을 구분해요. 외부 서비스 연결은 필요하지 않아요.\n"
            "드라이브에 있는 PGN을 쓰려면: (1) 드라이브에서 폴더를 zip 으로 받아 여기에 풀기, "
            "또는 (2) Google Drive for Desktop 을 설치해 나타나는 로컬 경로를 여기 지정. "
            "두 방법 모두 앱의 구글 인증(credentials.json)은 필요하지 않아요."
        )
        self.btn_local_sync = QPushButton("대국 가져오기")
        self.btn_local_sync.setProperty("variant", "primary")
        self.btn_local_sync.clicked.connect(self._sync_local)
        self.btn_open_local = QPushButton("폴더 열기")
        self.btn_open_local.setProperty("variant", "ghost")
        self.btn_open_local.clicked.connect(self._open_local)

        local_row = QHBoxLayout()
        local_row.addWidget(self.in_local, 1)
        local_row.addWidget(self.btn_browse_local)
        local_actions = QHBoxLayout()
        local_actions.addWidget(self.btn_local_sync)
        local_actions.addWidget(self.btn_open_local)
        local_actions.addStretch(1)

        card_local = theme.card()
        cl = QVBoxLayout(card_local)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(10)
        cl.addWidget(theme.label("로컬 PGN 폴더 (무료·API 없음)", role="h2"))
        cl.addLayout(local_row)
        cl.addLayout(local_actions)
        cl.addWidget(self.lbl_local)

        card_chesscom = theme.card()
        cch = QVBoxLayout(card_chesscom)
        cch.setContentsMargins(18, 16, 18, 16)
        cch.setSpacing(10)
        cch.addWidget(theme.label("chess.com 자동 수집", role="h2"))
        lbl_chesscom_intro = theme.label(
                "앱을 켜면 최근 7일치만 빠르게 확인해서 바로 훈련을 시작할 수 있게 해요. "
                "과거 전부는 6시간에 한 번 자동으로 훑고, 아래 버튼으로 언제든 직접 받을 수 있어요. "
                "사람 게임은 공개 API, 봇 게임은 공식 Game History 전체 다운로드로 가져옵니다. "
                "3일치 30판이든 5개월치 300판이든 똑같이 처리되고, 이미 받은 게임은 다시 받지 않습니다.",
                role="muted",
            )
        lbl_chesscom_intro.setWordWrap(True)
        cch.addWidget(lbl_chesscom_intro)
        cch.addWidget(self.lbl_completeness)
        # 실행 버튼이 도움말·브라우저 선택 뒤에 있어 첫 화면 아래로
        # 밀리던 문제(UX-13): 핵심 행동을 카드 상단에 둔다.
        # 버튼 5개 한 줄은 좁은 창에서 잘린다. 넘치면 줄바꿈한다.
        fetch_actions = FlowLayout(spacing=8)
        fetch_actions.addWidget(self.btn_history_download)
        fetch_actions.addWidget(self.btn_fetch_now)
        fetch_actions.addWidget(self.btn_everyday_browser)
        fetch_actions.addWidget(self.btn_userscript_install)
        fetch_actions.addWidget(self.btn_fetch_log)
        cch.addLayout(fetch_actions)
        cch.addWidget(self.chk_auto_fetch)
        cch.addWidget(self.chk_history_fallback)
        cch.addWidget(theme.label("공식 다운로드 브라우저", role="muted"))
        cch.addWidget(self.cb_browser)
        browser_row = QHBoxLayout()
        browser_row.addWidget(self.in_browser_path, 1)
        browser_row.addWidget(self.btn_browse_browser)
        cch.addLayout(browser_row)
        cch.addWidget(theme.label("레거시 수집 도구 경로 (선택)", role="muted"))
        cch.addWidget(self.in_fetch_script)
        cch.addWidget(self.lbl_history_help)
        cch.addWidget(self.lbl_everyday_help)
        self.card_chesscom = card_chesscom
        self._chesscom_layout = cch

        # -- rclone (구글 인증은 rclone 이 담당 = 앱은 설정 필요 없음) ---------
        self.in_rclone_remote = QLineEdit()
        self.in_rclone_remote.setPlaceholderText("rclone 원격 경로 (예: gdrive:chess-brian)")
        self.in_rclone_bin = QLineEdit()
        self.in_rclone_bin.setPlaceholderText("rclone.exe 경로 (비우면 PATH 자동 탐색)")
        self.btn_rclone_bin = QPushButton("찾아보기")
        self.btn_rclone_bin.setProperty("variant", "ghost")
        self.btn_rclone_bin.clicked.connect(self._browse_rclone)
        self.in_rclone_conf = QLineEdit()
        self.in_rclone_conf.setPlaceholderText("rclone.conf 경로 (비우면 기본 위치)")
        self.btn_rclone_conf = QPushButton("찾아보기")
        self.btn_rclone_conf.setProperty("variant", "ghost")
        self.btn_rclone_conf.clicked.connect(self._browse_rclone_conf)
        self.btn_rclone = QPushButton("rclone 으로 받기")
        self.btn_rclone.setProperty("variant", "primary")
        self.btn_rclone.clicked.connect(self._pull_rclone)

        # mount: 드라이브를 로컬 드라이브 문자로 붙인다(복사 없이 실시간)
        self.in_mount_point = QLineEdit()
        self.in_mount_point.setPlaceholderText("붙일 드라이브 문자 (예: X:)")
        self.btn_mount = QPushButton("드라이브 마운트")
        self.btn_mount.setProperty("variant", "primary")
        self.btn_mount.clicked.connect(self._mount_drive)
        self.btn_unmount = QPushButton("마운트 해제")
        self.btn_unmount.setProperty("variant", "ghost")
        self.btn_unmount.clicked.connect(self._unmount_drive)
        self.btn_use_mount = QPushButton("마운트 폴더를 로컬 PGN 폴더로")
        self.btn_use_mount.setProperty("variant", "ghost")
        self.btn_use_mount.clicked.connect(self._use_mount_as_local)
        self.lbl_mount = theme.label("-", role="muted")

        rclone_bin_row = QHBoxLayout()
        rclone_bin_row.addWidget(self.in_rclone_bin, 1)
        rclone_bin_row.addWidget(self.btn_rclone_bin)
        rclone_conf_row = QHBoxLayout()
        rclone_conf_row.addWidget(self.in_rclone_conf, 1)
        rclone_conf_row.addWidget(self.btn_rclone_conf)
        mount_actions = QHBoxLayout()
        mount_actions.addWidget(self.btn_mount)
        mount_actions.addWidget(self.btn_unmount)
        mount_actions.addWidget(self.btn_use_mount)
        mount_actions.addStretch(1)
        rclone_form = QFormLayout()
        rclone_form.addRow(theme.label("rclone 원격", role="muted"), self.in_rclone_remote)
        rclone_form.addRow(theme.label("rclone.exe", role="muted"), rclone_bin_row)
        rclone_form.addRow(theme.label("rclone.conf", role="muted"), rclone_conf_row)
        rclone_form.addRow(theme.label("드라이브 문자", role="muted"), self.in_mount_point)
        rclone_form.addRow(theme.label("마운트 상태", role="muted"), self.lbl_mount)
        rclone_form.addRow("", self.btn_rclone)
        rclone_form.addRow("", mount_actions)
        self.lbl_rclone = collapsible_help(
            "rclone을 사용하면 앱에 구글 API 키나 OAuth 설정을 넣지 않아도 돼요. 인증은 rclone에서 관리해요. "
            "rclone.conf를 다른 위치에 두었다면 해당 경로를 입력해주세요(예: "
            "C:\\Users\\<나>\\.config\\chesspgn-auto\\rclone.conf).\n"
            "① 'rclone 으로 받기': .pgn 을 '로컬 PGN 폴더'로 복사한 뒤 '대국 가져오기'를 누르면 됨.\n"
            "② '드라이브 마운트': 드라이브를 로컬 드라이브 문자(예: X:)로 붙인다. 복사가 필요 없어 늘 최신이지만 "
            "Windows에서는 WinFsp가 필요해요. 연결한 드라이브 문자를 로컬 PGN 폴더로 지정해주세요."
        )

        card_rclone = theme.card()
        cr = QVBoxLayout(card_rclone)
        cr.setContentsMargins(18, 16, 18, 16)
        cr.setSpacing(10)
        cr.addWidget(theme.label("rclone (선택·구글 설정 불필요)", role="h2"))
        cr.addLayout(rclone_form)
        cr.addWidget(self.lbl_rclone)

        # -- stockfish -------------------------------------------------------
        self.in_stockfish = QLineEdit()
        self.in_stockfish.setPlaceholderText("stockfish.exe 경로 (선택)")
        self.btn_detect_sf = QPushButton("자동 감지")
        self.btn_detect_sf.setProperty("variant", "ghost")
        self.btn_detect_sf.clicked.connect(self._detect_stockfish)
        self.btn_browse_sf = QPushButton("찾아보기")
        self.btn_browse_sf.setProperty("variant", "ghost")
        self.btn_browse_sf.clicked.connect(self._browse_stockfish)

        sf_row = QHBoxLayout()
        sf_row.addWidget(self.in_stockfish, 1)
        sf_row.addWidget(self.btn_detect_sf)
        sf_row.addWidget(self.btn_browse_sf)

        self.sp_depth = QSpinBox()
        # 예전엔 4..30 이었는데 27 같은 값이 들어가면 분석이 사실상 안 끝난다.
        self.sp_depth.setRange(6, 16)
        self.cb_quality = QComboBox()
        for title, depth in (("빠르게", 6), ("균형", 12), ("자세히", 16), ("직접 설정", None)):
            self.cb_quality.addItem(title, depth)
        self.cb_quality.currentIndexChanged.connect(self._quality_changed)
        self.sp_depth.valueChanged.connect(self._sync_quality)
        self.cb_theme = QComboBox()
        for key, (title, _pal) in theme.THEMES.items():
            self.cb_theme.addItem(title, key)
        self.cb_theme.currentIndexChanged.connect(self._theme_changed)
        self.sp_minutes = QSpinBox()
        self.sp_minutes.setRange(1, 60)
        self.sp_minutes.setSuffix("분")
        self.sp_threshold = QDoubleSpinBox()
        self.sp_threshold.setRange(0.1, 10.0)
        self.sp_threshold.setSingleStep(0.1)
        self.sp_threshold.setSuffix(" pawn")

        sf_form = QFormLayout()
        sf_form.addRow(theme.label("Stockfish 경로", role="muted"), sf_row)
        sf_form.addRow(theme.label("분석 depth", role="muted"), self.sp_depth)
        sf_form.addRow(
            "",
            theme.label(
                "낮을수록 빠름 · 12 권장. 16은 확실히 더 느리다(한 판에 수 분).",
                role="small",
            ),
        )
        sf_form.addRow(theme.label("실수 임계값(loss)", role="muted"), self.sp_threshold)
        self.sp_recent_full = QSpinBox(); self.sp_recent_full.setRange(0, 100000)
        self.sp_old_sample = QSpinBox(); self.sp_old_sample.setRange(0, 100000)
        self.sp_analysis_minutes = QSpinBox(); self.sp_analysis_minutes.setRange(0, 1440)
        self.sp_analysis_minutes.setSuffix("분 (0=제한 없음)")
        sf_form.addRow(theme.label("최근 전수 분석 판수", role="muted"), self.sp_recent_full)
        sf_form.addRow(theme.label("오래된 대국 표본 판수", role="muted"), self.sp_old_sample)
        sf_form.addRow(theme.label("분석 1회 최대 시간", role="muted"), self.sp_analysis_minutes)
        lbl_analysis_note = theme.label(
            "대국이 많을 때 depth를 낮추지 않고 최근 전수 + 오래된 대국 층화 표본부터 분석해요. 나머지는 다음 실행에 이어서 합니다.",
            role="small")
        lbl_analysis_note.setWordWrap(True)
        sf_form.addRow("", lbl_analysis_note)

        self.lbl_sf = collapsible_help(
            "Stockfish는 대국의 실수 분석에 사용해요. 엔진 없이도 기보 연습을 할 수 있어요.\n"
            "'자동 감지'로 로컬 엔진을 찾거나, 설치한 엔진을 '찾아보기'로 선택해주세요."
        )

        card_sf = theme.card()
        cs = QVBoxLayout(card_sf)
        cs.setContentsMargins(18, 16, 18, 16)
        cs.setSpacing(10)
        cs.addWidget(theme.label("Stockfish (옵션)", role="h2"))
        cs.addLayout(sf_form)
        cs.addWidget(self.lbl_sf)

        # -- defaults --------------------------------------------------------
        self.cb_source = QComboBox()
        self.cb_source.addItem("사람", "human")
        self.cb_source.addItem("봇", "bot")
        self.cb_source.addItem("전체", "both")
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("다음 수 맞추기 (Recall)", "recall")
        self.cb_mode.addItem("실수 집중 훈련 (Drill)", "drill")

        df = QFormLayout()
        df.addRow(theme.label("트레이닝 기본 소스", role="muted"), self.cb_source)
        df.addRow(theme.label("트레이닝 기본 모드", role="muted"), self.cb_mode)

        card_defaults = theme.card()
        cd2 = QVBoxLayout(card_defaults)
        cd2.setContentsMargins(18, 16, 18, 16)
        cd2.setSpacing(10)
        cd2.addWidget(theme.label("기본값", role="h2"))
        cd2.addLayout(df)

        card_update = theme.card()
        cu = QVBoxLayout(card_update)
        cu.setContentsMargins(18, 16, 18, 16)
        cu.setSpacing(10)
        cu.addWidget(theme.label("업데이트", role="h2"))
        self.lbl_version = theme.label(f"현재 버전 v{version.__version__}", role="muted")
        cu.addWidget(self.lbl_version)
        update_actions = QHBoxLayout()
        self.btn_update_check = QPushButton("업데이트 확인")
        self.btn_update_check.setProperty("variant", "ghost")
        self.btn_update_check.clicked.connect(self.check_update)
        self.btn_release = QPushButton("릴리스 페이지 열기")
        self.btn_release.setProperty("variant", "ghost")
        self.btn_release.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(version.RELEASES_URL))
        )
        update_actions.addWidget(self.btn_update_check)
        update_actions.addWidget(self.btn_release)
        update_actions.addStretch(1)
        cu.addLayout(update_actions)

        card_backup = theme.card()
        cback = QVBoxLayout(card_backup)
        cback.setContentsMargins(18, 16, 18, 16)
        cback.setSpacing(10)
        cback.addWidget(theme.label("백업", role="h2"))
        backup_note = theme.label(
                "앱을 켤 때마다 설정과 학습 DB를 최근 5개까지 따로 저장해요. "
                "빌드 백업은 프로젝트의 backups 폴더에도 남아요.",
                role="muted",
            )
        backup_note.setWordWrap(True)
        cback.addWidget(backup_note)
        self.btn_backup_folder = QPushButton("백업 폴더 열기")
        self.btn_backup_folder.setProperty("variant", "ghost")
        self.btn_backup_folder.clicked.connect(self._open_backup)
        self.btn_restore_backup=QPushButton("백업 복구…")
        self.btn_restore_backup.setProperty("variant", "ghost")
        self.btn_restore_backup.clicked.connect(self._restore_backup)
        backup_actions = QHBoxLayout()
        backup_actions.setSpacing(8)
        backup_actions.addWidget(self.btn_backup_folder)
        backup_actions.addWidget(self.btn_restore_backup)
        backup_actions.addStretch(1)
        cback.addLayout(backup_actions)

        self.btn_save = QPushButton("설정 저장")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.clicked.connect(self._save)

        self.log = QPlainTextEdit()
        self.log.setPlaceholderText("대국 가져오기/분석 로그")
        self.log.setMinimumHeight(140)

        # 긴 설정 폼이 작은 창에서 잘리지 않도록 스크롤 영역으로 감싼다
        content = QWidget()
        content.setObjectName("SettingsContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(14)
        layout.addWidget(card_local)
        layout.addWidget(card_chesscom)
        layout.addWidget(card_rclone)
        layout.addWidget(card_drive)
        layout.addWidget(card_sf)
        layout.addWidget(card_defaults)
        layout.addWidget(card_update)
        layout.addWidget(theme.label("로그", role="caption"))
        layout.addWidget(self.log, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(content)
        self.scroll = scroll

        basic = QWidget()
        basic_layout = QVBoxLayout(basic)
        basic_layout.setContentsMargins(0, 0, 8, 0)
        basic_layout.setSpacing(14)
        self.lbl_free = theme.label(FREE_CORE_NOTICE, role="muted")
        self.lbl_free.setWordWrap(True)
        basic_layout.addWidget(self.lbl_free)
        # 기본 탭 폼은 카드 안에 넣고 입력 너비를 제한한다. 창이 넓을 때
        # 입력·버튼이 화면 끝까지 늘어나 라벨과 멀어 보이던 문제 방지.
        card_basic = theme.card()
        cb = QVBoxLayout(card_basic)
        cb.setContentsMargins(18, 16, 18, 16)
        cb.setSpacing(10)
        cb.addWidget(theme.label("기본 설정", role="h2"))
        basic_form = QFormLayout()
        basic_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        basic_form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        basic_form.setHorizontalSpacing(16)
        basic_form.setVerticalSpacing(12)
        basic_form.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.in_username.setMaximumWidth(360)
        self.cb_quality.setMaximumWidth(360)
        self.cb_theme.setMaximumWidth(360)
        self.sp_minutes.setMaximumWidth(140)
        self.btn_import_files = QPushButton("PGN 파일 가져오기")
        self.btn_import_files.setProperty("variant", "ghost")
        self.btn_import_files.clicked.connect(self._import_pgn_files)
        for btn in (self.btn_import_files, self.btn_dedupe):
            btn.setMinimumWidth(220)
            btn.setMaximumWidth(360)
        basic_form.addRow(theme.label("chess.com 아이디 (선택)", role="muted"), self.in_username)
        basic_form.addRow(theme.label("대국 가져오기", role="muted"), self.btn_import_files)
        # 중복 정리는 확보 수가 전체를 넘을 때 바로 찾아야 해서 기본 탭 위쪽에 둔다.
        basic_form.addRow(theme.label("중복 대국", role="muted"), self.btn_dedupe)
        basic_form.addRow(theme.label("분석 품질", role="muted"), self.cb_quality)
        basic_form.addRow(theme.label("오늘 훈련 시간", role="muted"), self.sp_minutes)
        basic_form.addRow(theme.label("테마", role="muted"), self.cb_theme)
        cb.addLayout(basic_form)
        basic_layout.addWidget(card_basic)
        basic_layout.addWidget(card_backup)
        basic_layout.addStretch(1)
        self.basic_scroll = QScrollArea()
        self.basic_scroll.setWidgetResizable(True)
        self.basic_scroll.setFrameShape(QFrame.NoFrame)
        self.basic_scroll.setWidget(basic)
        self.settings_tabs = QTabWidget()
        self.settings_tabs.addTab(self.basic_scroll, "기본")
        self.settings_tabs.addTab(scroll, "고급")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 24, 24, 24)
        outer.setSpacing(20)
        outer.addWidget(theme.label("설정", role="h1"))
        # 눌러도 됐는지 안 됐는지 모르겠다는 문제가 있어서, 마지막 동작 결과를
        # 제목 아래에 항상 남긴다(로그까지 안 내려가도 보이게).
        self.lbl_status = theme.label("준비됨.", role="muted")
        self.lbl_status.setWordWrap(True)
        outer.addWidget(self.lbl_status)
        # 자동 저장 정책 고지(UX-13): 작업마다 몰래 전체 저장하던
        # 동작을 한 가지 규칙으로 통일하고 화면에 적어 둔다.
        self.lbl_save_policy = theme.label(
            "저장 규칙: 입력 변경은 '설정 저장'으로 저장돼요. 실행 버튼"
            "(가져오기·동기화·다운로드 등)을 누르면 현재 입력이 먼저 "
            "자동 저장되고, 파일 선택·자동 감지는 그 항목만 즉시 저장돼요.",
            role="small",
        )
        self.lbl_save_policy.setWordWrap(True)
        outer.addWidget(self.lbl_save_policy)
        outer.addWidget(self.settings_tabs, 1)
        save_row = QHBoxLayout()
        self.btn_cancel_work = QPushButton("작업 취소")
        self.btn_cancel_work.setProperty("variant", "ghost")
        self.btn_cancel_work.setVisible(False)
        self.btn_cancel_work.clicked.connect(self._cancel_work)
        save_row.addWidget(self.btn_cancel_work)
        save_row.addStretch(1)
        self.btn_save.setMinimumWidth(200)
        save_row.addWidget(self.btn_save)
        outer.addLayout(save_row)

        self._dirty = False
        self._loading = False
        self._load_into_widgets()
        self._watch_dirty()

    # -- config <-> widgets -------------------------------------------------

    def focus_field(self, target: str) -> None:
        """홈의 첫 시작 체크리스트에서 넘어온 항목으로 화면을 옮긴다."""
        widgets = {
            "pgn": self.in_local,
            "username": self.in_username,
            "stockfish": self.in_stockfish,
        }
        widget = widgets.get(target)
        if widget is None:
            return
        self.settings_tabs.setCurrentIndex(0 if target == "username" else 1)
        (self.basic_scroll if target == "username" else self.scroll).ensureWidgetVisible(widget)
        widget.setFocus()
        widget.selectAll()
        note = (
            "선택 항목이에요. 비워 두면 기본 색으로 내 수를 판별합니다."
            if target == "username"
            else "여기를 채운 뒤 '설정 저장'을 누르세요."
        )
        self._set_status(note, "accent")

    def refresh(self) -> None:
        """탭에 들어올 때마다 마운트/확보 상태를 실제와 맞춘다 (비동기)."""
        self.refresh_async()

    def refresh_async(self, *_args) -> None:
        """탭 전환은 즉시 반응하고, 무거운 확인은 백그라운드에서 채운다.

        브라우저 감지(tasklist·레지스트리·경로 확인), Stockfish 폴더
        탐색, 확보 현황 DB 조회는 Windows에서 수백 ms~수 초 걸릴 수
        있어 UI 스레드에서 하면 설정 탭 진입이 프리징처럼 느껴진다.
        """
        self._refresh_mount_status()  # poll() 한 번이라 싸다
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        if not hasattr(self, "_completeness_loaded"):
            self.lbl_completeness.setText("확보 현황을 확인하는 중…")
        browser_path = self.in_browser_path.text().strip()
        need_stockfish = not self.in_stockfish.text().strip()
        cfg = self.cfg
        worker = PipelineWorker(
            lambda on_progress=None: self._compute_refresh(
                cfg, browser_path, need_stockfish))
        self._refresh_worker = worker
        worker.done.connect(self._apply_refresh)
        worker.failed.connect(self._on_refresh_failed)
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    @staticmethod
    def _compute_refresh(cfg, browser_path, need_stockfish) -> dict:
        """백그라운드 계산: 확보 현황 + 브라우저 목록 + Stockfish 빠른 탐색."""
        from core import history_download, pipeline, sync_status
        data = {"browser_path": browser_path, "browsers": None,
                "completeness_text": None, "stockfish_path": None}
        try:
            data["completeness_text"] = sync_status.format_snapshot(
                pipeline.completeness_snapshot())
        except Exception as exc:  # noqa: BLE001
            data["completeness_text"] = f"확보 현황 확인 실패: {exc}"
        try:
            data["browsers"] = history_download.detected_browsers(cfg)
        except Exception:  # noqa: BLE001
            data["browsers"] = []
        if need_stockfish:
            try:
                from core import engine as engine_mod
                data["stockfish_path"] = engine_mod.find_stockfish(fast=True)
            except Exception:  # noqa: BLE001
                data["stockfish_path"] = None
        return data

    def _on_refresh_failed(self, msg: str) -> None:
        self.lbl_completeness.setText(f"확보 현황 확인 실패: {msg}")
        self._set_status(f"확보 현황 확인 실패: {msg}", "danger")

    def _on_refresh_ended(self, _state: str) -> None:
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def _apply_refresh(self, data: dict) -> None:
        if data.get("completeness_text"):
            self.lbl_completeness.setText(data["completeness_text"])
            self._completeness_loaded = True
            if "확인 실패" in data["completeness_text"]:
                self._set_status(data["completeness_text"], "danger")
        # 계산 중에 사용자가 경로를 바꿨으면 낡은 목록으로 덮지 않는다.
        if (data.get("browsers") is not None
                and self.in_browser_path.text().strip() == data["browser_path"]):
            self._apply_browser_picker(data["browsers"])
        if data.get("stockfish_path") and not self.in_stockfish.text().strip():
            self._apply_stockfish(data["stockfish_path"], quiet=True)

    def _refresh_completeness(self, snapshot=None) -> None:
        try:
            from core import pipeline, sync_status
            snap = snapshot or pipeline.completeness_snapshot()
            self.lbl_completeness.setText(sync_status.format_snapshot(snap))
        except Exception as exc:
            self.lbl_completeness.setText(f"확보 현황 확인 실패: {exc}")
            self._set_status(f"확보 현황 확인 실패: {exc}", "danger")

    def _load_into_widgets(self) -> None:
        # 복구/초기 로딩으로 위젯을 채우는 건 사용자 변경이 아니다.
        # dirty로 표시되면 복구 직후에도 '저장 안 됨'으로 오해한다.
        self._loading = True
        try:
            self._fill_widgets_from_config()
        finally:
            self._loading = False

    def _fill_widgets_from_config(self) -> None:
        c = self.cfg
        self.in_username.setText(cfg_mod.get(c, "chesscom.username", "") or "")
        self.chk_auto_fetch.setChecked(bool(cfg_mod.get(c, "chesscom.auto_fetch", False)))
        self.chk_history_fallback.setChecked(bool(cfg_mod.get(c, "chesscom.history_download_fallback", True)))
        self.in_fetch_script.setText(cfg_mod.get(c, "chesscom.sync_script", "") or "")
        self.in_browser_path.setText(cfg_mod.get(c, "chesscom.browser_path", "") or "")
        self._seed_browser_picker()
        self.in_parent.setText(cfg_mod.get(c, "google_drive.parent_folder_id", "") or "")
        self.in_api_key.setText(cfg_mod.get(c, "google_drive.api_key", "") or "")
        name = cfg_mod.get(c, "google_drive.parent_folder_name", "") or ""
        self.lbl_folder.setText(name or "-")
        self.in_stockfish.setText(cfg_mod.get(c, "stockfish.path", "") or "")
        self.in_local.setText(cfg_mod.get(c, "local.pgn_folder", "") or "")
        self.in_rclone_remote.setText(cfg_mod.get(c, "rclone.remote", "") or "")
        self.in_rclone_bin.setText(cfg_mod.get(c, "rclone.binary", "") or "")
        self.in_rclone_conf.setText(cfg_mod.get(c, "rclone.config", "") or "")
        self.in_mount_point.setText(cfg_mod.get(c, "rclone.mount_point", "") or "")
        self.sp_depth.setValue(max(6, min(16, int(cfg_mod.get(c, "stockfish.depth", 12) or 12))))
        self._sync_quality(self.sp_depth.value())
        self.sp_minutes.setValue(int(cfg_mod.get(c, "training.session_minutes", 7) or 7))
        self.sp_threshold.setValue(float(cfg_mod.get(c, "mistakes.loss_threshold", 0.80) or 0.80))
        self.sp_recent_full.setValue(max(0, int(cfg_mod.get(c, "analysis.recent_full_games", 500) or 0)))
        self.sp_old_sample.setValue(max(0, int(cfg_mod.get(c, "analysis.old_sample_games", 500) or 0)))
        _am = cfg_mod.get(c, "analysis.max_minutes_per_run", 60)
        self.sp_analysis_minutes.setValue(60 if _am is None else max(0, int(_am)))
        idx = self.cb_theme.findData(theme.normalize_theme(cfg_mod.get(c, "ui.theme", "default")))
        self.cb_theme.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.cb_source.findData(cfg_mod.get(c, "training.default_source", "both"))
        self.cb_source.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.cb_mode.findData(cfg_mod.get(c, "training.default_mode", "recall"))
        self.cb_mode.setCurrentIndex(idx if idx >= 0 else 0)
        self._refresh_mount_status()
        # 확보 현황·브라우저 목록·Stockfish 빠른 탐색은 refresh_async가
        # 백그라운드로 채운다. 생성자에서 동기 실행하면 첫 진입이 멈춘다.

    def _collect(self) -> None:
        self.cfg = cfg_mod.load_config()
        cfg_mod.set_(self.cfg, "chesscom.username", self.in_username.text().strip())
        cfg_mod.set_(self.cfg, "chesscom.auto_fetch", self.chk_auto_fetch.isChecked())
        cfg_mod.set_(self.cfg, "chesscom.history_download_fallback", self.chk_history_fallback.isChecked())
        cfg_mod.set_(self.cfg, "chesscom.sync_script", self.in_fetch_script.text().strip())
        cfg_mod.set_(self.cfg, "chesscom.browser_path", self.in_browser_path.text().strip())
        cfg_mod.set_(self.cfg, "google_drive.parent_folder_id", self.in_parent.text().strip())
        cfg_mod.set_(self.cfg, "google_drive.api_key", self.in_api_key.text().strip())
        cfg_mod.set_(self.cfg, "local.pgn_folder", self.in_local.text().strip())
        cfg_mod.set_(self.cfg, "rclone.remote", self.in_rclone_remote.text().strip())
        cfg_mod.set_(self.cfg, "rclone.binary", self.in_rclone_bin.text().strip())
        cfg_mod.set_(self.cfg, "rclone.config", self.in_rclone_conf.text().strip())
        cfg_mod.set_(self.cfg, "rclone.mount_point", self.in_mount_point.text().strip())
        cfg_mod.set_(self.cfg, "stockfish.path", self.in_stockfish.text().strip())
        cfg_mod.set_(self.cfg, "stockfish.depth", int(self.sp_depth.value()))
        cfg_mod.set_(self.cfg, "mistakes.loss_threshold", float(self.sp_threshold.value()))
        cfg_mod.set_(self.cfg, "analysis.recent_full_games", int(self.sp_recent_full.value()))
        cfg_mod.set_(self.cfg, "analysis.old_sample_games", int(self.sp_old_sample.value()))
        cfg_mod.set_(self.cfg, "analysis.max_minutes_per_run", int(self.sp_analysis_minutes.value()))
        cfg_mod.set_(self.cfg, "training.default_source", self.cb_source.currentData())
        cfg_mod.set_(self.cfg, "training.default_mode", self.cb_mode.currentData())
        cfg_mod.set_(self.cfg, "training.session_minutes", self.sp_minutes.value())
        cfg_mod.set_(self.cfg, "ui.theme", self.cb_theme.currentData())

    def _watch_dirty(self) -> None:
        """입력 위젯이 바뀌면 저장 버튼에 변경 표시를 남긴다."""
        for edit in (self.in_username, self.in_fetch_script,
                     self.in_browser_path, self.in_parent, self.in_api_key,
                     self.in_local, self.in_rclone_remote, self.in_rclone_bin,
                     self.in_rclone_conf, self.in_mount_point,
                     self.in_stockfish):
            edit.textChanged.connect(self._mark_dirty)
        for check in (self.chk_auto_fetch, self.chk_history_fallback):
            check.toggled.connect(self._mark_dirty)
        # cb_browser 선택은 그 항목만 즉시 저장되므로 dirty 대상이 아니다.
        for combo in (self.cb_quality, self.cb_source, self.cb_mode):
            combo.currentIndexChanged.connect(self._mark_dirty)
        for spin in (self.sp_depth, self.sp_minutes, self.sp_threshold,
                     self.sp_recent_full, self.sp_old_sample,
                     self.sp_analysis_minutes):
            spin.valueChanged.connect(self._mark_dirty)

    def _mark_dirty(self, *_args) -> None:
        if getattr(self, "_loading", False):
            return
        if self._dirty:
            return
        self._dirty = True
        self.btn_save.setText("설정 저장 ●")
        # 작업 중에는 진행 상태 문구를 덮지 않는다. 버튼 표시만 남긴다.
        if self._worker is None or not self._worker.isRunning():
            self._set_status(
                "저장되지 않은 변경이 있어요. '설정 저장'을 눌러주세요.",
                "accent")

    def _sync_dirty_ui(self) -> None:
        self.btn_save.setText("설정 저장 ●" if self._dirty else "설정 저장")

    def _save(self) -> bool:
        self._collect()
        try:
            cfg_mod.save_config(self.cfg)
        except Exception as exc:  # noqa: BLE001 - 저장 실패를 화면에 남긴다
            self._log(f"저장 실패: {exc}")
            self._set_status(f"설정 저장 실패: {exc}", "danger")
            return False
        self._dirty = False
        self._sync_dirty_ui()
        self._log("저장 완료.")
        # 기본 탭에서도 보이게 상태 라벨에 남긴다(로그는 고급 탭에 있다).
        self._set_status("설정 저장됨.", "success")
        self.config_saved.emit()
        return True

    def _save_for_action(self) -> bool:
        """실행 버튼 공통 규칙: 현재 입력을 먼저 자동 저장한다(고지됨).

        저장에 실패하면 작업을 시작하지 않는다. 예전에는 실패해도
        낡은/미저장 설정으로 작업이 돌아 상태 문구까지 덮였다.
        """
        if self._dirty:
            if not self._save():
                return False
            self._log("실행 전에 현재 설정을 자동 저장했어요.")
        else:
            self._collect()
        return True

    def _persist_fields(self, mapping: dict, success_status: str = "",
                        was_dirty: bool | None = None, emit_saved: bool = True) -> bool:
        """항목 하나만 즉시 저장한다(파일 선택·자동 감지용).

        다른 미저장 입력까지 몰래 저장하지 않도록 파일에서 다시
        읽어 해당 키만 바꾼다. 실패하면 dirty로 남겨 수동 저장을
        유도하고 상태 라벨에 이유를 표시한다.
        """
        try:
            cfg = cfg_mod.load_config()
            for key, value in mapping.items():
                cfg_mod.set_(cfg, key, value)
            cfg_mod.save_config(cfg)
        except Exception as exc:  # noqa: BLE001
            self._dirty = True
            self._sync_dirty_ui()
            self._log(f"자동 저장 실패: {exc}")
            self._set_status(
                f"자동 저장 실패: {exc} — '설정 저장'으로 다시 시도해주세요.",
                "danger")
            return False
        for key, value in mapping.items():
            cfg_mod.set_(self.cfg, key, value)
        if was_dirty is False:
            self._dirty = False
            self._sync_dirty_ui()
        if success_status:
            note = (" 다른 미저장 변경은 그대로 남아 있어요."
                    if self._dirty else "")
            self._set_status(success_status + note, "success")
            self._log(success_status)
        if emit_saved:
            self.config_saved.emit()
        return True

    # -- actions ------------------------------------------------------------

    def _theme_changed(self, _index):
        if getattr(self, "_loading", False):
            return
        import time
        started = time.perf_counter()
        name = theme.normalize_theme(self.cb_theme.currentData())
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, name)
        applied = time.perf_counter()
        window = self.window()
        refresh = getattr(window, "refresh_theme_chrome", None)
        if callable(refresh):
            refresh()
        chrome = time.perf_counter()
        stats = theme.LAST_APPLY_STATS
        # 사용자가 콘솔(run-dev)에서 바로 확인하는 전환 시간 로그.
        # paint는 다음 이벤트 루프까지 = 실제 화면 반영까지의 시간.
        def _log_paint():
            print(f"[theme] {name} apply={(applied-started)*1000:.1f}ms "
                  f"chrome={(chrome-applied)*1000:.1f}ms "
                  f"paint={(time.perf_counter()-started)*1000:.1f}ms "
                  f"숨은페이지={stats.get('detached_pages', 0)} "
                  f"제외위젯={stats.get('detached_widgets', 0)}",
                  flush=True)
        QTimer.singleShot(0, _log_paint)
        # 저장은 화면이 먼저 바뀐 뒤로 미룬다. 파일 읽고 쓰기가 전환
        # 딜레이로 느껴지지 않게. config_saved를 쏘면 전 화면
        # 새로고침(_refresh_all)이 돌아 굼떠지므로 쏘지 않는다.
        QTimer.singleShot(300, lambda: self._persist_fields(
            {"ui.theme": name},
            f"테마를 '{theme.THEMES[name][0]}'로 바꿨어요.",
            emit_saved=False))

    def _sync_quality(self, depth):
        index = self.cb_quality.findData(depth)
        self.cb_quality.setCurrentIndex(index if index >= 0 else self.cb_quality.count() - 1)

    def _quality_changed(self, _index):
        depth = self.cb_quality.currentData()
        if depth is not None:
            self.sp_depth.setValue(depth)

    def _seed_browser_picker(self):
        """감지 전에도 현재 선택이 보이도록 자동/사용자 지정 항목만 넣는다."""
        current = self.in_browser_path.text().strip()
        self.cb_browser.blockSignals(True)
        self.cb_browser.clear()
        self.cb_browser.addItem(
            "자동 (기본 브라우저 우선 · 없으면 최근에 쓴 브라우저 · 직접 고르면 그 선택이 우선)", "")
        if current:
            self.cb_browser.addItem(f"사용자 지정 — {current}", current)
            self.cb_browser.setCurrentIndex(1)
        self.cb_browser.blockSignals(False)

    def _apply_browser_picker(self, browsers):
        """백그라운드로 감지한 브라우저 전부(개수 무관)를 목록으로 보여준다."""
        current = self.in_browser_path.text().strip()
        self.cb_browser.blockSignals(True)
        self.cb_browser.clear()
        self.cb_browser.addItem(
            "자동 (기본 브라우저 우선 · 없으면 최근에 쓴 브라우저 · 직접 고르면 그 선택이 우선)", "")
        seen = set()
        for b in browsers:
            kind = ("Chromium · 자동 다운로드 가능" if b["family"] == "chromium"
                    else "Firefox 계열 · 수동 다운로드 안내"
                    if b["family"] == "firefox" else "계열 미확인")
            if b.get("default"):
                kind += " · 기본 브라우저"
            elif b.get("last_active"):
                kind += " · 최근 사용"
            self.cb_browser.addItem(f"{b['name']} ({kind}) — {b['path']}",
                                    b["path"])
            seen.add(b["path"])
        if current and current not in seen:
            self.cb_browser.addItem(f"사용자 지정 — {current}", current)
        idx = self.cb_browser.findData(current)
        self.cb_browser.setCurrentIndex(idx if idx >= 0 else 0)
        self.cb_browser.blockSignals(False)

    def _browser_picked(self, _index):
        if getattr(self, "_loading", False):
            return
        path = self.cb_browser.currentData() or ""
        was_dirty = self._dirty
        self.in_browser_path.blockSignals(True)
        self.in_browser_path.setText(path)
        self.in_browser_path.blockSignals(False)
        # 목록에서 고른 선택은 그 항목만 즉시 저장한다(정책 고지).
        # 콤보 변경 자체가 dirty를 켰을 수 있어 was_dirty 기준으로 되돌린다.
        if not self._persist_fields(
                {"chesscom.browser_path": path},
                "브라우저 선택을 저장했어요.", was_dirty=was_dirty):
            return
        if path:
            from core import history_download
            if history_download.browser_family(path) == "firefox":
                msg = ("Firefox 계열을 골랐어요. 자동 다운로드는 안 되고, "
                       "Game History를 직접 받아 'PGN 파일 가져오기'로 "
                       "넣는 수동 경로로 안내합니다. 선택은 저장됐어요.")
                self._log(msg)
                self._set_status(msg, "accent")

    def _browse_browser(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Chromium 계열 브라우저 실행 파일 선택", "",
            "실행 파일 (*.exe);;모든 파일 (*)")
        if path:
            was_dirty = self._dirty
            self.in_browser_path.blockSignals(True)
            self.in_browser_path.setText(path)
            self.in_browser_path.blockSignals(False)
            if self._persist_fields(
                    {"chesscom.browser_path": path},
                    f"브라우저 경로를 저장했어요: {path}",
                    was_dirty=was_dirty):
                self.refresh_async()

    def _import_pgn_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "대국 파일 선택", "", "PGN/ZIP (*.pgn *.zip);;모든 파일 (*)")
        if not paths:
            return
        if not self._save_for_action():
            return
        self._run(self.btn_import_files, import_pgn_files, "가져오는 중…", paths=paths, cfg=self.cfg)

    def _log(self, msg: str) -> None:
        self.log.appendPlainText(msg)

    def _note_busy(self) -> None:
        self._log("이미 작업이 실행 중입니다.")
        self._set_status(
            "이미 작업이 실행 중이에요. 끝나면 다시 눌러주세요.", "accent")

    def _cancel_work(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            self.btn_cancel_work.setEnabled(False)
            self._set_status("취소 요청함… 작업이 멈추면 알려드릴게요.",
                             "accent")

    def _set_status(self, text: str, state: str = "muted") -> None:
        self.lbl_status.setText(text)
        theme.set_state(self.lbl_status, state)

    def check_update(self) -> None:
        """GitHub 태그를 한 번만 조회해서 결과를 시그널로 알린다."""
        self._run(
            self.btn_update_check,
            update_mod.check_latest,
            "업데이트 확인 중…",
            on_done=self._on_update_checked,
            on_failed=self._on_update_failed,
        )

    def _on_update_failed(self, msg: str) -> None:
        self._set_status(f"업데이트 확인 실패: {msg}", "danger")
        self._log(f"업데이트 확인 실패: {msg}")
        self.update_checked.emit(
            {"ok": False, "error": msg, "current": version.__version__})

    def _on_update_checked(self, result: dict) -> None:
        if not isinstance(result, dict):
            result = {"ok": False, "error": str(result), "current": version.__version__}
        self.update_checked.emit(result)
        if result.get("ok") and result.get("available"):
            self._set_status(
                f"새 버전 v{result['latest']} — '릴리스 페이지 열기'에서 받으세요.", "accent"
            )
            self.lbl_version.setText(
                f"현재 v{result['current']} · 최신 v{result['latest']}"
            )
        elif result.get("ok"):
            self._set_status("현재 버전이 최신이에요.", "success")
        else:
            self._set_status("업데이트 확인 실패 — 네트워크를 확인해보세요.", "danger")

    def _summarize(self, result: dict) -> str:
        if not isinstance(result, dict):
            return str(result)
        if "pages_done" in result:
            if result.get("needs_login"):
                return result.get("error") or "브라우저에서 로그인한 뒤 다시 눌러주세요."
            if result.get("complete"):
                tabs = result.get("tab_counts") or {}
                if tabs:
                    return (f"공식 전체 다운로드 완료 · 실시간 {tabs.get('live', 0)} · "
                            f"일일 {tabs.get('daily', 0)} · 봇 {tabs.get('bot', 0)} · "
                            f"코치 {tabs.get('coach', 0)} · "
                            f"새 대국 {result.get('new_games', 0)}판 · "
                            f"{result.get('sync_status_text', '')}")
                return (f"공식 전체 다운로드 완료 · {result.get('pages_done', 0)}페이지 · "
                        f"새 대국 {result.get('new_games', 0)}판 "
                        f"(봇 {result.get('bot_tab_games', result.get('bot_games', 0))} · "
                        f"사람 {result.get('human_games', 0)}) · "
                        f"{result.get('sync_status_text', '')}")
            return result.get("error") or "공식 전체 다운로드 미완료 — 다시 누르면 이어서 받습니다."
        if result.get("mounted"):
            return f"드라이브 마운트됨: {result.get('mount_point', '')}"
        if "duplicate_files_removed" in result:
            files = int(result.get("duplicate_files_removed", 0) or 0)
            nbytes = int(result.get("duplicate_files_bytes", 0) or 0)
            if nbytes >= 1024 * 1024:
                size_text = f"{nbytes / (1024 * 1024):.1f}MB"
            elif nbytes >= 1024:
                size_text = f"{nbytes / 1024:.1f}KB"
            else:
                size_text = f"{nbytes}B"
            file_info = result.get("duplicate_files") or {}
            failed = int(file_info.get("failed", 0) or 0)
            failed_tail = f" · 파일 {failed}개는 건너뜀" if failed else ""
            return (f"중복 대국 {result.get('removed', 0)}판 제거 · "
                    f"빈 행 {result.get('empty_removed', 0)}개 정리 · "
                    f"중복 다운로드 파일 {files}개 제거 ({size_text})"
                    f"{failed_tail}")
        excluded = int(result.get("skipped_variant", 0) or 0) + int(
            result.get("purged_variant", 0) or 0
        )
        variant_tail = f" · 변종 제외 {excluded}개" if excluded else ""
        if "problems" in result and "files" not in result:
            tail = f" · 내려받음 {result['downloaded']}" if "downloaded" in result else ""
            return f"게임 {result.get('games', 0)} · 새 문제 {result.get('problems', 0)}{tail}{variant_tail}"
        if result.get("sync_status_text"):
            warnings = result.get("warnings") or []
            tail = f" · {warnings[0]}" if warnings else ""
            return (f"새 게임 {result.get('new_games', 0)} · "
                    f"{result['sync_status_text']}{tail}")
        if "files" in result:
            fetched = int(result.get("fetched", 0) or 0)
            head = f"chess.com {fetched}개 받음 · " if fetched else ""
            return (
                head
                + f"파일 {result.get('files', 0)} · 새 게임 {result.get('new_games', 0)}"
                + f" · 문제 {result.get('problems', 0)}{variant_tail}"
            )
        if "problems" in result:
            return f"게임 {result.get('games', 0)} · 새 문제 {result.get('problems', 0)}{variant_tail}"
        return str(result)

    def _run(
        self,
        btn,
        fn,
        busy_text: str,
        on_done=None,
        on_failed=None,
        **kwargs,
    ) -> bool:
        """워커 실행 + 버튼에 '진행 중' 표시(눌렀는지 알 수 있게)."""
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return False
        orig = btn.text()
        self._worker = PipelineWorker(fn, **kwargs)
        self._worker.message.connect(self._log)
        self._worker.done.connect(on_done or self._on_done)
        self._worker.failed.connect(on_failed or self._on_sync_failed)
        self._worker.ended.connect(self._on_work_ended)
        # 작업 중 다른 동작 버튼을 눌러 로그에만 안내가 남던 문제 방지:
        # 관련 버튼을 잠그고, 취소 버튼을 보여준다.
        action_buttons = (
            self.btn_fetch_now, self.btn_history_download,
            self.btn_everyday_browser, self.btn_dedupe,
            self.btn_import_files, self.btn_local_sync, self.btn_sync,
            self.btn_pull, self.btn_rclone, self.btn_mount,
            self.btn_unmount, self.btn_detect_sf, self.btn_update_check,
            self.btn_save,
        )
        was_enabled = {b: b.isEnabled() for b in action_buttons}
        for button in action_buttons:
            button.setEnabled(False)
        btn.setText(busy_text)
        self.btn_cancel_work.setVisible(True)
        self.btn_cancel_work.setEnabled(True)
        self._set_status(f"{busy_text} ...", "muted")

        def _restore() -> None:
            for button, enabled in was_enabled.items():
                button.setEnabled(enabled)
            btn.setText(orig)
            self.btn_cancel_work.setVisible(False)
            self._refresh_mount_status()

        self._worker.finished.connect(_restore)
        self._worker.start()
        return True

    def _on_work_ended(self, state: str) -> None:
        if state == "cancelled":
            self._log("작업이 취소됐어요.")
            self._set_status("작업이 취소됐어요.", "accent")

    _CRED_STEPS = (
        "credentials.json이 없어요. 구글드라이브 연결을 선택했다면 다음 순서로 준비해주세요:\n"
        "1) console.cloud.google.com 에서 프로젝트 생성\n"
        "2) APIs & Services > Library 에서 'Google Drive API' 사용 설정\n"
        "3) OAuth consent screen > External 로 만들고, Test users 에 본인 구글 계정 추가\n"
        "4) Credentials > Create credentials > OAuth client ID > Application type: Desktop app\n"
        "5) 만들면 JSON 이 내려받아짐 → 여기서 'credentials.json 선택' 으로 그 파일 고르기\n"
        "6) '구글 인증' 누르고 브라우저 로그인"
    )

    def _pick_credentials(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "credentials.json 선택 (OAuth 클라이언트 JSON)", "", "JSON (*.json);;모든 파일 (*)"
        )
        if not path:
            return
        try:
            dest = drive.install_credentials(path)
        except Exception as exc:  # noqa: BLE001
            self._log(f"credentials.json 저장 실패: {exc}")
            self._set_status(f"credentials.json 저장 실패: {exc}", "danger")
            return
        self._log(f"credentials.json 저장됨: {dest}")
        self._set_status(
            "credentials.json 저장됨. 이제 '구글 인증'을 누르면 브라우저가 열려요.",
            "success")

    def _authorize(self) -> None:
        try:
            drive.build_service(interactive=True)
            self._log("구글 인증 완료. config/token.json 생성됨.")
            self._set_status("구글 인증 완료.", "success")
        except ModuleNotFoundError as exc:
            self._log(
                f"구글 드라이브 라이브러리가 없음: {exc}\n"
                "pip install -r requirements.txt 후 exe 재빌드(build.ps1) 필요."
            )
            self._set_status(
                "구글 인증 실패: 드라이브 라이브러리가 없어요. 로그를 확인해주세요.",
                "danger")
        except FileNotFoundError:
            self._log(self._CRED_STEPS)
            self._set_status(
                "구글 인증 실패: credentials.json이 없어요. 로그의 준비 순서를 확인해주세요.",
                "danger")
        except Exception as exc:
            self._log(f"인증 실패: {exc}")
            self._set_status(f"구글 인증 실패: {exc}", "danger")

    def _check_folder(self) -> None:
        if not self._save_for_action():
            return
        try:
            service = drive.build_service(interactive=False)
            if service is None:
                msg = "먼저 'API 키'를 넣거나 '구글 인증'을 하세요."
                self._log(msg)
                self._set_status(f"폴더 확인 실패: {msg}", "danger")
                return
            fid = drive.resolve_folder_id(service, self.in_parent.text())
            info = drive.get_folder(service, fid)
            if not info:
                self._log("폴더를 찾을 수 없습니다.")
                self._set_status("폴더 확인 실패: 폴더를 찾을 수 없어요.", "danger")
                return
            self.lbl_folder.setText(info["name"])
            self._persist_fields(
                {"google_drive.parent_folder_name": info["name"]},
                f"폴더 확인: {info['name']}", was_dirty=self._dirty)
        except Exception as exc:  # noqa: BLE001
            self._log(f"폴더 확인 실패: {exc}")
            self._set_status(f"폴더 확인 실패: {exc}", "danger")

    def _browse_stockfish(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "stockfish.exe 선택", "", "실행 파일 (*.exe);;모든 파일 (*)"
        )
        if path:
            was_dirty = self._dirty
            self.in_stockfish.blockSignals(True)
            self.in_stockfish.setText(path)
            self.in_stockfish.blockSignals(False)
            self._persist_fields(
                {"stockfish.path": path},
                f"Stockfish 경로를 저장했어요: {path}", was_dirty=was_dirty)

    def _detect_stockfish(self, quick: bool = False) -> None:
        """PATH·앱 옆·설치 위치에서 stockfish*.exe 를 찾는다.

        다운로드/문서 폴더에 떨어진 파일은 자동 실행하지 않으므로
        찾지 않는다. 그런 파일은 찾아보기로 직접 선택해야 한다.

        ``quick=True`` 는 흔한 자리만 본다(탭 열 때 조용히). 버튼은 전체 탐색인데
        몇 초 걸릴 수 있어 워커 스레드에서 돌린다.
        """
        from core import engine as engine_mod

        if quick:
            try:
                path = engine_mod.find_stockfish(fast=True)
            except Exception as exc:  # noqa: BLE001
                self._log(f"Stockfish 자동 감지 실패: {exc}")
                self._set_status(f"Stockfish 자동 감지 실패: {exc}", "danger")
                return
            self._apply_stockfish(path, quiet=True)
            return

        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._log("Stockfish 찾는 중...")
        self._run(
            self.btn_detect_sf,
            self._run_detect,
            "찾는 중…",
            on_done=self._on_detect_done,
            on_failed=lambda e: (
                self._log(f"자동 감지 실패: {e}"),
                self._set_status(f"Stockfish 자동 감지 실패: {e}", "danger")),
        )

    def _run_detect(self, on_progress=None) -> dict:
        from core import engine as engine_mod

        return {"path": engine_mod.find_stockfish()}

    def _on_detect_done(self, result: dict) -> None:
        self._apply_stockfish(result.get("path"))

    def _apply_stockfish(self, path, quiet: bool = False) -> None:
        if not path:
            if not quiet:
                msg = ("Stockfish를 찾지 못했어요. 설치한 엔진을 '찾아보기'로 "
                       "선택해주세요. 기보 연습은 엔진 없이 사용할 수 있어요.")
                self._log(msg)
                self._set_status(msg, "accent")
            return
        # 자동 감지 결과는 표시만 하지 않고 그 항목만 즉시 저장한다
        # (UX-06). 예전 quiet 경로는 저장도 dirty 표시도 없어 닫으면
        # 사라졌고, 버튼 경로는 다른 미저장 입력까지 몰래 저장했다.
        was_dirty = self._dirty
        self.in_stockfish.blockSignals(True)
        self.in_stockfish.setText(path)
        self.in_stockfish.blockSignals(False)
        self._persist_fields(
            {"stockfish.path": path},
            f"Stockfish 자동 감지해 저장했어요: {path}",
            was_dirty=was_dirty)

    def _refresh_mount_status(self) -> None:
        try:
            running = rclone_mod.mount_running()
        except Exception:  # noqa: BLE001
            self.lbl_mount.setText("마운트 상태 확인 실패")
            self.btn_unmount.setEnabled(False)
            return
        point = self.in_mount_point.text().strip()
        self.lbl_mount.setText(f"붙어 있음: {point}" if running else ("-" if not point else "안 붙음"))
        self.btn_unmount.setEnabled(running)

    def _mount_drive(self) -> None:
        from core import pipeline

        if not self.in_rclone_remote.text().strip():
            msg = "rclone 원격 경로를 입력하세요. (예: gdrive:chess분석)"
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not self.in_mount_point.text().strip():
            msg = "붙일 드라이브 문자를 입력하세요. (예: X:)"
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not self._save_for_action():
            return
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(
            self.btn_mount,
            pipeline.mount_drive,
            "마운트 중…",
            on_done=self._on_mount_done,
            cfg=self.cfg,
        )

    def _unmount_drive(self) -> None:
        from core import pipeline

        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(
            self.btn_unmount,
            pipeline.unmount_drive,
            "해제 중…",
            on_done=lambda _r: self._on_mount_done({}),
            cfg=self.cfg,
        )

    def _on_mount_done(self, result: dict) -> None:
        self._refresh_mount_status()
        point = result.get("mount_point")
        if point:
            self._log(f"드라이브 마운트 완료: {point}")
            self._set_status(f"마운트됨: {point}", "success")
            # 붙였으면 바로 로컬 PGN 폴더로 써먹을 수 있게 안내 겸 자동 지정 제안
            if not self.in_local.text().strip():
                self._use_mount_as_local()
        else:
            self._set_status("마운트 해제됨.", "muted")

    def _use_mount_as_local(self) -> None:
        point = self.in_mount_point.text().strip()
        if not point:
            msg = "드라이브 문자를 먼저 입력하세요. (예: X:)"
            self._log(msg)
            self._set_status(msg, "danger")
            return
        was_dirty = self._dirty
        self.in_local.blockSignals(True)
        self.in_local.setText(rclone_mod.normalize_mount_point(point))
        self.in_local.blockSignals(False)
        self._persist_fields(
            {"local.pgn_folder": self.in_local.text()},
            f"로컬 PGN 폴더를 마운트 위치로 지정해 저장했어요: {self.in_local.text()}",
            was_dirty=was_dirty)

    def _browse_local(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "PGN 게임 폴더 선택")
        if path:
            was_dirty = self._dirty
            self.in_local.blockSignals(True)
            self.in_local.setText(path)
            self.in_local.blockSignals(False)
            self._persist_fields(
                {"local.pgn_folder": path},
                f"로컬 PGN 폴더를 저장했어요: {path}", was_dirty=was_dirty)

    def _open_backup(self) -> None:
        from core import backup as backup_mod

        try:
            folder = backup_mod.backup_dir()
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError("폴더를 열지 못했어요")
        except Exception as exc:  # noqa: BLE001
            self._log(f"백업 폴더 열기 실패: {exc}")
            self._set_status(f"백업 폴더 열기 실패: {exc}", "danger")

    def _restore_backup(self):
        from core import backup as backup_mod
        try:
            folder = backup_mod.backup_dir()
            folder.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            self._log(f"백업 폴더 확인 실패: {exc}")
            self._set_status(f"백업 복구 실패: {exc}", "danger")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "백업 파일 선택", str(folder), "백업 (*.db *.json)")
        if not path:
            return
        warn = ("현재 파일을 복구 전 스냅샷으로 남긴 뒤 선택한 백업으로 "
                "교체합니다.")
        if self._dirty:
            warn += " 저장하지 않은 설정 변경은 복구된 값으로 교체돼 사라져요."
        if QMessageBox.question(
                self, "백업 복구", warn + " 계속할까요?") != QMessageBox.Yes:
            self._set_status("백업 복구를 취소했어요.", "muted")
            return
        try:
            dest = backup_mod.restore_backup(Path(path))
        except Exception as exc:  # noqa: BLE001
            self._log(f"백업 복구 실패: {exc}")
            self._set_status(f"백업 복구 실패: {exc}", "danger")
            QMessageBox.warning(self, "복구 실패", str(exc))
            return
        # UX-06: 복구된 설정을 위젯에 다시 채우지 않으면 다음 저장 때
        # 화면에 남아 있던 옛 값이 복구 설정을 덮어쓴다.
        self.cfg = cfg_mod.load_config()
        self._load_into_widgets()
        self._dirty = False
        self._sync_dirty_ui()
        self._log(f"백업 복구 완료: {dest}")
        self._set_status(
            "백업 복구 완료 — 화면 설정을 복구된 값으로 새로고침했어요.",
            "success")
        self.config_saved.emit()
        self.data_changed.emit()
        self.refresh_async()

    def _fetch_now(self) -> None:
        """chess.com 에서 새 대국을 받고 바로 로컬 PGN 까지 읽는다."""
        from core import pipeline as pipeline_mod

        if not self._save_for_action():
            return
        from core import chesscom as chesscom_mod
        self._run(
            self.btn_fetch_now,
            pipeline_mod.auto_catch_up,
            "chess.com에서 받는 중…",
            cfg=self.cfg,
            # 수동 버튼도 전체가 due일 때만 전체로 돈다 (#223).
            fetch_all=chesscom_mod.should_full_fetch(),
        )

    def _history_download(self) -> None:
        """공식 Game History 전체 다운로드 (#227/#243 주 경로)."""
        from core import pipeline as pipeline_mod
        if not self.in_username.text().strip():
            self._log("먼저 기본 탭에서 chess.com 아이디를 입력하세요.")
            self._set_status("chess.com 아이디가 필요해요.", "danger")
            return
        if not self._save_for_action():
            return
        self._run(
            self.btn_history_download,
            pipeline_mod.download_all_history,
            "공식 전체 다운로드 중… 브라우저가 열리면 로그인만 직접 해주세요",
            cfg=self.cfg,
        )

    def _dedupe_games(self) -> None:
        """중복 대국을 합친다. 실행 전 DB 백업을 남긴다."""
        if QMessageBox.question(
                self, "중복 대국 정리",
                "같은 대국이 여러 개 저장된 경우 하나로 합치고, "
                "다운로드 폴더에서 내용이 완전히 같은 PGN/ZIP "
                "중복 파일도 대표 파일 하나만 남기고 지웁니다. "
                "분석·카드·학습 기록은 보존되고, 실행 전 DB 백업을 "
                "남깁니다. 계속할까요?") != QMessageBox.Yes:
            return
        from core import dedupe
        self._run(self.btn_dedupe, dedupe.merge_duplicate_games,
                  "중복 대국 정리 중…")

    def _everyday_browser(self) -> None:
        """평소 브라우저로 가져오기: 기본 브라우저로 열고 폴더 감시."""
        from core import everyday_browser
        if not self.in_username.text().strip():
            self._log("먼저 기본 탭에서 chess.com 아이디를 입력하세요.")
            self._set_status("chess.com 아이디가 필요해요.", "danger")
            return
        if not self._save_for_action():
            return
        self._run(
            self.btn_everyday_browser,
            everyday_browser.open_and_watch,
            "평소 브라우저 다운로드 기다리는 중… 페이지 버튼을 눌러주세요",
            cfg=self.cfg,
        )

    def _userscript_install(self) -> None:
        """유저스크립트 설치 페이지를 평소 브라우저로 연다."""
        from core import everyday_browser
        if not QDesktopServices.openUrl(
                QUrl(everyday_browser.USERSCRIPT_RAW_URL)):
            msg = "유저스크립트 설치 페이지를 열지 못했어요. 기본 브라우저를 확인해주세요."
            self._log(msg)
            self._set_status(msg, "danger")
            return
        self._set_status(
            "유저스크립트 설치 페이지를 열었어요. 설치 확인 창이 뜨는지 확인해주세요.",
            "accent")
        self._log(
            "유저스크립트 설치 페이지를 열었습니다. Tampermonkey/"
            "Violentmonkey가 설치돼 있으면 설치 확인 창이 뜹니다. "
            "안 뜨면 먼저 Tampermonkey를 설치하세요. 스크립트 원본: "
            + everyday_browser.USERSCRIPT_REL)

    def _open_fetch_log(self) -> None:
        from core import chesscom as chesscom_mod

        try:
            path = chesscom_mod.log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.touch()
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError("로그 파일을 열지 못했어요")
        except Exception as exc:  # noqa: BLE001
            self._log(f"수집 로그 열기 실패: {exc}")
            self._set_status(f"수집 로그 열기 실패: {exc}", "danger")

    def _open_local(self) -> None:
        path = self.in_local.text().strip()
        if not path or not os.path.isdir(path):
            msg = "먼저 로컬 PGN 폴더를 선택하세요."
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            msg = f"폴더를 열지 못했어요: {path}"
            self._log(msg)
            self._set_status(msg, "danger")

    def _sync_local(self) -> None:
        from core import pipeline

        if not self.in_local.text().strip():
            self._log("먼저 로컬 PGN 폴더를 선택하세요.")
            self._set_status("먼저 로컬 PGN 폴더를 선택하세요.", "danger")
            return
        if not self._save_for_action():
            return
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(
            self.btn_local_sync,
            pipeline.sync_local_folder,
            "대국 가져오는 중…",
            cfg=self.cfg,
        )

    def _sync(self) -> None:
        from core import pipeline

        if not self._save_for_action():
            return
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(self.btn_sync, pipeline.sync_drive, "동기화 중…", cfg=self.cfg)

    def _pull_drive(self) -> None:
        from core import pipeline

        if not self.in_local.text().strip():
            msg = "먼저 '로컬 PGN 폴더'를 지정하세요. 내려받은 PGN 을 여기에 저장합니다."
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not self._save_for_action():
            return
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(
            self.btn_pull,
            pipeline.pull_drive_to_local,
            "받는 중…",
            cfg=self.cfg,
        )

    def _browse_rclone(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "rclone.exe 선택", "", "실행 파일 (*.exe);;모든 파일 (*)"
        )
        if path:
            was_dirty = self._dirty
            self.in_rclone_bin.blockSignals(True)
            self.in_rclone_bin.setText(path)
            self.in_rclone_bin.blockSignals(False)
            self._persist_fields(
                {"rclone.binary": path},
                f"rclone 경로를 저장했어요: {path}", was_dirty=was_dirty)

    def _browse_rclone_conf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "rclone.conf 선택", "", "rclone 설정 (*.conf);;모든 파일 (*)"
        )
        if path:
            was_dirty = self._dirty
            self.in_rclone_conf.blockSignals(True)
            self.in_rclone_conf.setText(path)
            self.in_rclone_conf.blockSignals(False)
            self._persist_fields(
                {"rclone.config": path},
                f"rclone.conf 경로를 저장했어요: {path}", was_dirty=was_dirty)

    def _pull_rclone(self) -> None:
        from core import pipeline

        if not self.in_local.text().strip():
            msg = "먼저 '로컬 PGN 폴더'를 지정하세요. rclone 이 여기로 받아옵니다."
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not self.in_rclone_remote.text().strip():
            msg = "rclone 원격 경로를 입력하세요. (예: gdrive:chess-brian)"
            self._log(msg)
            self._set_status(msg, "danger")
            return
        if not self._save_for_action():
            return
        if self._worker is not None and self._worker.isRunning():
            self._note_busy()
            return
        self._run(
            self.btn_rclone,
            pipeline.pull_rclone_to_local,
            "받는 중…",
            cfg=self.cfg,
        )

    def _on_sync_failed(self, err: str) -> None:
        self._set_status(f"실패 — {err}", "danger")
        self.data_changed.emit()
        # 자격증명/도구가 없어서 실패한 경우엔 다음에 뭘 할지까지 보여준다.
        if "credentials.json" in err:
            self._log(self._CRED_STEPS)
            return
        if "드라이브 접근 자격" in err:
            self._log(
                "드라이브 연결 방법을 선택해주세요:\n"
                "1) rclone (구글 설정 불필요, 추천): rclone 원격 경로를 넣고 'rclone 으로 받기'.\n"
                "2) API 키: 부모 폴더를 '링크가 있는 모든 사용자 · 뷰어'로 공유하고 "
                "Cloud Console > Credentials > Create credentials > API key 로 키를 만들어 "
                "위 'API 키' 칸에 붙여넣기.\n"
                "3) 구글 인증: 'credentials.json 선택' 후 '구글 인증'."
            )
            return
        if "rclone 을 찾을 수 없습니다" in err:
            self._log(
                "rclone.exe를 찾지 못했어요. 설치한 실행 파일의 경로를 고급 설정에서 선택해주세요."
            )
            return
        self._log(f"실패: {err}")

    def _on_done(self, result: dict) -> None:
        self._log(f"완료: {result}")
        incomplete = bool(result.get("history_download_recommended")) or (
            "completeness" in result
            and not (result.get("completeness") or {}).get("complete"))
        self._set_status(
            f"{'미완료' if incomplete else '완료'} — {self._summarize(result)}",
            "accent" if incomplete else "success")
        if isinstance(result.get("completeness"), dict):
            self._refresh_completeness(result["completeness"])
            self._completeness_loaded = True
        else:
            self.refresh_async()
        self.data_changed.emit()
