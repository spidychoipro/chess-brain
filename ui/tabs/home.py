"""Home page: today's work, one-click actions and a first-run checklist."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from core import config as cfg_mod
from core import coach, coach_loop, curriculum, db, home_state
from core.product import FREE_CORE_NOTICE
from ui import theme


def _stat_card(big: str, caption: str) -> QWidget:
    card = theme.card(flat=True)
    # 좁은 창에서 카드 4개가 오른쪽으로 잘리지 않게 카드와 글자가
    # 함께 줄어들 수 있어야 한다 (2026-12-22 실기기 잘림).
    card.setMinimumWidth(0)
    card.setSizePolicy(QSizePolicy.Policy.Expanding,
                       QSizePolicy.Policy.Preferred)
    # 숫자 크게 위, 라벨 작게 아래 (2026-12-22 스크린샷 평가).
    # 가로 배치+양끝 정렬은 가운데가 텅 비어 보였다.
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 6, 14, 6)
    lay.setSpacing(2)
    number = theme.label(big, role="stat")
    number.setMinimumWidth(0)
    text = theme.label(caption, role="caption")
    text.setWordWrap(True)
    text.setMinimumWidth(0)
    lay.addWidget(number)
    lay.addWidget(text)
    card.number_label = number
    return card


def _step_row(number: str, text: str, button: QPushButton) -> QWidget:
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    mark = theme.label(number, role="h2")
    label = theme.label(text, role="muted")
    label.setWordWrap(True)
    lay.addWidget(mark, 0)
    lay.addWidget(label, 1)
    lay.addWidget(button, 0)
    row.mark = mark
    row.text_label = label
    row.button = button
    row.number = number
    return row


class HomeTab(QWidget):
    openReview = Signal()
    openImport = Signal()
    openSetup = Signal(str)
    analyze = Signal(str)
    openTraining = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.lbl_now = theme.label("", role="h2")
        self.lbl_now.setWordWrap(True)

        self.lbl_reason = theme.label("", role="muted")
        self.lbl_reason.setWordWrap(True)
        self.lbl_time = theme.label("", role="small")
        self.lbl_time.setWordWrap(True)
        self.lbl_personal = theme.label("", role="small")
        self.lbl_personal.setWordWrap(True)
        self._session_items = []
        # 주 버튼은 세션이 없을 때 가져오기/분석 CTA로 바뀐다 (#289 UX-09).
        self._primary_action = "session"
        self._setup_pending = 0
        self.btn_review = QPushButton("오늘 복습 시작")
        self.btn_review.setProperty("variant", "primary")
        self.btn_review.setToolTip("복습할 시간이 된 실수와 새 실수를 풉니다.")
        # 기보 연습 화면은 있는데 들어가는 길이 없어 사라진 것처럼 보였다.
        self.btn_more = QPushButton("더 보기")
        self.btn_more.setProperty("variant", "ghost")
        self.btn_more.setToolTip("통계와 대국 가져오기·분석 버튼을 펼칩니다.")
        self.btn_training = QPushButton("기보 연습")
        self.btn_training.setProperty("variant", "ghost")
        self.btn_training.setToolTip("내 대국 기보의 수를 맞히는 연습을 엽니다.")
        self.btn_import = QPushButton("대국 가져오기")
        self.btn_import.setProperty("variant", "ghost")
        self.btn_import.setToolTip("지정한 PGN 폴더에서 새 대국을 읽습니다.")
        self.btn_human = QPushButton("사람전 분석")
        self.btn_bot = QPushButton("봇전 분석")
        self.btn_all = QPushButton("전체 분석")
        for button in (self.btn_human, self.btn_bot, self.btn_all):
            button.setProperty("variant", "ghost")
        # 오늘 화면은 창 모드에서 스크롤 없이 한눈에 들어와야 한다.
        # 버튼 기본 패딩(위아래 10px)으로는 카드들이 세로로 길어진다.
        self.btn_review.setFixedHeight(42)
        self.btn_more.setFixedHeight(42)
        # 카드 전체 폭 버튼은 시선을 과하게 빼앗는다 (평가 5).
        self.btn_review.setMaximumWidth(340)
        for button in (self.btn_training, self.btn_import, self.btn_human,
                       self.btn_bot, self.btn_all):
            button.setFixedHeight(36)
        self.btn_human.setToolTip("사람과 둔 대국만 Stockfish로 분석합니다.")
        self.btn_bot.setToolTip("봇과 둔 대국만 Stockfish로 분석합니다.")
        self.btn_all.setToolTip("아직 분석하지 않은 모든 대국을 분석합니다.")

        # 버튼 4개를 한 줄에 고정하면 좁은 창에서 오른쪽 버튼이 잘린다.
        # 모자라면 다음 줄로 넘긴다.
        from ui.widgets import FlowLayout

        actions = FlowLayout(spacing=8)
        actions.addWidget(self.btn_training)
        actions.addWidget(self.btn_import)
        actions.addWidget(self.btn_all)
        self.btn_human.hide(); self.btn_bot.hide()  # 분석은 전체 분석 하나로 묶음

        self.card_due_m = _stat_card("-", "복습할 실수")
        self.card_due_p = _stat_card("-", "복습할 기보 문제")
        self.card_new = _stat_card("-", "아직 안 본 실수")
        self.card_today = _stat_card("-", "오늘 푼 항목")

        grid = QGridLayout()
        grid.setSpacing(8)
        for column, card in enumerate(
            (self.card_due_m, self.card_due_p, self.card_new, self.card_today)
        ):
            grid.addWidget(card, 0, column)
            grid.setColumnStretch(column, 1)

        # 분석이 끝날 때까지 유지되는 안내 (#289 UX-09). 대국 1판만
        # 가져와도 사라지지 않고, 분석이 선택인 사용자는 숨길 수 있다.
        self.setup_card = theme.card()
        setup = QVBoxLayout(self.setup_card)
        setup.setContentsMargins(16, 8, 16, 8)
        setup.setSpacing(5)
        setup_header = QHBoxLayout()
        setup_header.addWidget(theme.label("처음 시작하기", role="h2"))
        setup_header.addStretch(1)
        self.btn_setup_dismiss = QPushButton("안내 숨기기")
        self.btn_setup_dismiss.setProperty("variant", "ghost")
        self.btn_setup_dismiss.setToolTip("이 안내를 다시 보지 않습니다.")
        setup_header.addWidget(self.btn_setup_dismiss)
        setup.addLayout(setup_header)
        # 줄바꿈이 없으면 이 한 줄이 화면 최소 너비를 900px 넘게
        # 밀어 올려 좁은 창에서 오른쪽이 통째로 잘린다.
        setup_note = theme.label(
            "PGN 파일을 가져오면 기보 연습을 바로 시작할 수 있어요. "
            "실수 분석까지 마치면 오늘 복습을 만들 수 있어요. 분석 설정은 선택 사항이에요.",
            role="muted",
        )
        setup_note.setWordWrap(True)
        setup_note.setMinimumWidth(0)
        setup.addWidget(setup_note)
        self.btn_setup_pgn = QPushButton("PGN 파일 선택")
        self.btn_setup_sf = QPushButton("분석 설정")
        self.btn_setup_import = QPushButton("복습 시작")
        for button in (self.btn_setup_pgn, self.btn_setup_sf, self.btn_setup_import):
            button.setProperty("variant", "ghost")
            button.setFixedHeight(34)
        self.btn_setup_dismiss.setFixedHeight(34)
        self._setup_rows = [
            _step_row("1", "대국 파일 가져오기", self.btn_setup_pgn),
            _step_row("2", "실수 분석 설정 (선택)", self.btn_setup_sf),
            _step_row("3", "오늘 학습 시작", self.btn_setup_import),
        ]
        for row in self._setup_rows:
            setup.addWidget(row)

        self.empty_icon = theme.icon_label("empty", 28)
        self.lbl_empty = theme.label("", role="empty")
        self.lbl_empty.setWordWrap(True)
        # 조회 전에는 빈 상태인지 모르므로 숨긴다. 안 숨기면 격자
        # 아이콘+빈 점선 박스가 그대로 보였다 (2026-12-22 실기기).
        self.empty_icon.hide()
        self.lbl_empty.hide()
        self.lbl_time.hide()
        self.lbl_personal.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(6)
        # 제목과 무료 안내는 한 행에 둔다. 각각 한 줄씩 차지하면
        # 그만큼 아래 카드가 창 밖으로 밀린다.
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        title_row.addWidget(theme.label("오늘", role="h1"))
        title_row.addStretch(1)
        layout.addLayout(title_row)
        self.session_card = theme.card()
        self.session_card.setProperty("state", "primary")
        session = QVBoxLayout(self.session_card)
        session.setContentsMargins(16, 10, 16, 10)
        session.setSpacing(5)
        for widget in (self.lbl_now, self.lbl_reason, self.lbl_time, self.lbl_personal):
            session.addWidget(widget)
        from PySide6.QtCore import Qt as _Qt
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addWidget(self.btn_review, 0)
        button_row.addWidget(self.btn_more, 0)
        button_row.addStretch(1)
        session.addLayout(button_row)
        layout.addWidget(self.session_card)
        self.status_card = theme.card(flat=True)
        status = QHBoxLayout(self.status_card)
        status.setContentsMargins(12, 8, 12, 8)
        status.setSpacing(10)
        status.addWidget(theme.label("대국 준비", role="caption"))
        status.addLayout(actions, 1)
        layout.addWidget(self.status_card)
        layout.addLayout(grid)
        # 첫 화면은 진단·오늘 훈련·재검증만. 통계와 준비 버튼은
        # "더 보기" 뒤에 둔다 (개발자 본인이 안 쓰는 문제, 2026-12-31).
        self._more_open = False
        self.status_card.hide()
        self._stat_grid = grid
        layout.addWidget(self.setup_card)
        # 조회 전에는 통계와 처음 시작하기를 보여주지 않는다.
        # 대국이 있는 사용자에게도 그대로 떠서 기괴해 보였다.
        for card in (self.card_due_m, self.card_due_p,
                     self.card_new, self.card_today):
            card.hide()
        self.setup_card.hide()
        # 빈 상태 안내는 세션 카드·체크리스트와 중복이라 화면에
        # 넣지 않는다. 격자 아이콘+점선 박스만 남아 "이게 뭔가요"가
        # 됐다 (2026-12-22). 문구는 lbl_empty에 남겨 둔다.
        layout.addStretch(1)
        self.lbl_free = theme.label(FREE_CORE_NOTICE, role="small")
        self.lbl_free.setWordWrap(True)
        layout.addWidget(self.lbl_free)

        self._refresh_worker = None
        self._refresh_pending = False
        self.lbl_now.setText("오늘 할 일을 준비하고 있어요…")
        self.lbl_reason.setText("대국 기록을 읽는 중입니다. 창은 그대로 쓸 수 있어요.")
        self.btn_review.setEnabled(False)
        self.btn_review.clicked.connect(self._primary_clicked)
        self.btn_more.clicked.connect(self._toggle_more)
        self.btn_training.clicked.connect(lambda: self.openTraining.emit("recall"))
        self.btn_import.clicked.connect(self.openImport.emit)
        self.btn_human.clicked.connect(lambda: self.analyze.emit("human"))
        self.btn_bot.clicked.connect(lambda: self.analyze.emit("bot"))
        self.btn_all.clicked.connect(lambda: self.analyze.emit("both"))
        self.btn_setup_pgn.clicked.connect(self.openImport.emit)
        self.btn_setup_sf.clicked.connect(lambda: self.openSetup.emit("stockfish"))
        self.btn_setup_import.clicked.connect(self._setup_clicked)
        self.btn_setup_dismiss.clicked.connect(self._dismiss_setup)

    def _compute_refresh(self) -> dict:
        """무거운 집계를 UI 스레드 밖에서 계산한다 (#219)."""
        cfg = cfg_mod.load_config()
        limit = cfg_mod.session_problem_limit(cfg)
        minutes = cfg_mod.session_minutes(cfg)
        games = db.game_counts()
        # 코치 루프: 진단 한 문장 → 오늘 훈련 하나 → 실전 재검증.
        diagnosis = coach_loop.diagnose(
            curriculum.theme_stats(), games_total=games["total"],
            games_pending=games["pending"])
        session = coach.compose_today_session(limit=limit, minutes=minutes)
        if diagnosis["theme"]:
            # 오늘 훈련은 진단된 약점 하나로 좁힌다. 섞어 주면
            # "뭘 훈련하는지"가 흐려져 코칭 효과가 느껴지지 않았다.
            cap = min(max(1, limit),
                      max(1, minutes * 60 // coach.SECONDS_PER_PROBLEM))
            focused = curriculum.recommend(limit=cap, focus=diagnosis["theme"])
            if focused:
                items = []
                for row in focused:
                    item = dict(row)
                    item.update(session_kind="weakness",
                                session_reason=f"진단 약점 '{diagnosis['label']}' 훈련",
                                estimated_seconds=coach.SECONDS_PER_PROBLEM,
                                item_type="mistake")
                    items.append(item)
                session = {"items": items, "count": len(items),
                           "estimated_minutes": round(
                               len(items) * coach.SECONDS_PER_PROBLEM / 60, 1),
                           "reasons": [f"진단 약점 '{diagnosis['label']}'만 훈련"]}
        try:
            metrics = coach.pattern_period_metrics()
        except Exception:
            metrics = None
        return {
            "cfg": cfg,
            "mc": db.mistake_counts(),
            "pc": db.problem_counts(),
            "today": db.today_review_counts(),
            "games": games,
            "session": session,
            "diagnosis": diagnosis,
            "reverification": coach_loop.reverification(
                metrics, diagnosis["theme"]),
            "personal": coach.personalization_summary(),
        }

    def refresh_async(self) -> None:
        """창을 막지 않고 백그라운드에서 오늘 화면을 채운다 (#219)."""
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            self._refresh_pending = True
            return
        from ui.worker import PipelineWorker

        worker = PipelineWorker(lambda on_progress=None: self._compute_refresh())
        self._refresh_worker = worker
        worker.done.connect(self._apply_refresh)
        worker.failed.connect(
            lambda msg: self.lbl_reason.setText(f"오늘 화면을 불러오지 못했어요: {msg}")
        )
        worker.ended.connect(self._on_refresh_ended)
        worker.start()

    def _on_refresh_ended(self, _state: str) -> None:
        self._refresh_worker = None
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh_async()

    def refresh(self) -> None:
        self._apply_refresh(self._compute_refresh())

    def _apply_refresh(self, data: dict) -> None:
        cfg = data["cfg"]
        mc = data["mc"]
        pc = data["pc"]
        today = data["today"]
        games = data["games"]
        for card in (self.card_due_m, self.card_due_p,
                     self.card_new, self.card_today):
            card.setVisible(self._more_open)
        self._set_number(self.card_due_m, str(mc["due"]))
        self._set_number(self.card_due_p, str(pc["due"]))
        self._set_number(self.card_new, str(mc["unreviewed"]))
        self._set_number(self.card_today, str(today["total"]))

        session = data["session"]
        self._session_items = session["items"]
        self._session_kind = "today" if self._session_items else ""
        count = len(self._session_items)
        personal = data["personal"]
        # 개인화 근거가 최대 5줄까지 늘어 세션 카드가 길어졌다.
        # 화면에는 앞 2줄만, 전체는 툴팁으로 보여준다.
        self.lbl_personal.setText("\n".join(personal[:2]))
        self.lbl_personal.setToolTip("\n".join(personal))
        self.lbl_personal.setVisible(bool(personal))
        self.lbl_time.show()
        # 세션이 없어도 주 버튼은 지금 할 수 있는 행동을 제안한다.
        self._primary_action, primary_label = home_state.primary_action(
            session_count=count, games_total=games["total"],
            games_pending=games["pending"])
        self.btn_review.setText(primary_label)
        self.btn_review.setEnabled(True)
        self.btn_review.setToolTip({
            "session": "복습할 시간이 된 실수와 새 실수를 풉니다.",
            "import": "PGN 대국 파일을 가져옵니다.",
            "analyze": "아직 분석하지 않은 대국을 모두 분석합니다.",
        }[self._primary_action])
        self._setup_pending = games["pending"] if games["total"] else 0
        diagnosis = data.get("diagnosis") or {}
        reverification = data.get("reverification") or {}
        if count:
            title = coach_loop.training_title(
                diagnosis.get("theme"), count, session["estimated_minutes"])
            self.lbl_now.setText(diagnosis.get("sentence", "") + "\n" + title)
            checklist = coach.CHECKLISTS.get(diagnosis.get("theme") or "",
                                             coach.CHECKLISTS["tactic"])
            self.lbl_reason.setText(f"훈련할 때 이것만 확인하세요: {checklist}")
            self.lbl_time.setText(reverification.get("line", "")
                                  + f" 예상 약 {session['estimated_minutes']:g}분이에요.")
            if self._primary_action == "session":
                self.btn_review.setText("오늘 훈련 시작")
            theme.set_state(self.lbl_now, "accent")
        elif not games["total"]:
            self.lbl_now.setText("아직 가져온 대국이 없어요. '대국 가져오기'부터 눌러보세요.")
            self.lbl_reason.setText("보유한 PGN 대국을 가져오면 오늘 풀 문제를 준비할 수 있어요.")
            self.lbl_time.setText("대국을 가져온 뒤 예상 시간을 알려드려요.")
            theme.set_state(self.lbl_now, "accent")
        elif games["pending"]:
            self.lbl_now.setText(
                f"아직 분석하지 않은 대국이 {games['pending']}판 있어요. 분석하면 오늘 복습을 만들 수 있어요.")
            self.lbl_reason.setText("분석이 끝나면 실수 패턴으로 오늘 풀 문제를 준비해드려요.")
            self.lbl_time.setText("분석 뒤 예상 시간을 알려드려요.")
            theme.set_state(self.lbl_now, "accent")
        else:
            self.lbl_now.setText(
                (diagnosis.get("sentence", "") + "\n" if diagnosis else "")
                + "오늘 할 훈련은 없어요. 새 대국을 가져오면 다음 훈련을 준비할 수 있어요.")
            self.lbl_reason.setText("다음 복습 시간이 되면 오늘 훈련을 다시 안내해드려요.")
            self.lbl_time.setText(reverification.get("line", "지금은 예정된 복습이 없어요."))
            theme.set_state(self.lbl_now, "muted")

        checklist = home_state.setup_checklist(
            games_total=games["total"], games_analyzed=games["analyzed"],
            games_pending=games["pending"],
            stockfish_configured=bool(cfg_mod.get(cfg, "stockfish.path", "") or ""),
            dismissed=bool(cfg_mod.get(cfg, "ui.setup_checklist_dismissed", False)),
        )
        steps = checklist["steps"]
        # 3단계는 분석 완료가 기준이다. 남은 대국이 있으면 그 자리에서
        # 바로 분석을 시작할 수 있게 버튼 문구를 바꾼다.
        analysis_row = self._setup_rows[2]
        if games["total"] and games["pending"]:
            analysis_row.text_label.setText(
                f"남은 대국 {games['pending']}판 분석해 실수 찾기")
            self.btn_setup_import.setText("전체 분석")
            self.btn_setup_import.setEnabled(True)
        else:
            analysis_row.text_label.setText("대국 분석하고 오늘 학습 시작")
            self.btn_setup_import.setText("복습 시작")
            self.btn_setup_import.setEnabled(bool(count))
        for row, key in zip(self._setup_rows, ("pgn", "stockfish", "analysis")):
            is_done = steps[key]
            row.mark.setText("✓" if is_done else row.number)
            theme.set_state(row.mark, "success" if is_done else "")
            theme.set_state(row.text_label, "success" if is_done else "")
            row.button.setVisible(not is_done)
        self.setup_card.setVisible(checklist["visible"])

        if not games["total"]:
            self.lbl_empty.setText(
                "'대국 가져오기'에서 PGN 파일을 골라주세요. 파일을 가져오면 오늘 풀 문제를 준비해드려요."
            )
            self.lbl_empty.hide()
            self.empty_icon.hide()
        elif not mc["total"] and not pc["total"]:
            self.lbl_empty.setText(
                "대국은 있지만 실수가 없어요. Stockfish 경로를 확인하고 "
                "'사람전 분석' 또는 '봇전 분석'을 눌러보세요."
            )
            self.lbl_empty.hide()
            self.empty_icon.hide()
        else:
            self.lbl_empty.hide()
            self.empty_icon.hide()

    def _set_number(self, card: QWidget, value: str) -> None:
        # 역할 문자열로 찾으면 스타일 변경 때 조용히 깨진다
        # (h2에서 h1로 바꾼 뒤 통계가 '-'로 남았다, 2026-12-22).
        card.number_label.setText(value)

    def _toggle_more(self) -> None:
        self._more_open = not self._more_open
        self.status_card.setVisible(self._more_open)
        for card in (self.card_due_m, self.card_due_p,
                     self.card_new, self.card_today):
            card.setVisible(self._more_open)
        self.btn_more.setText("접기" if self._more_open else "더 보기")

    def _primary_clicked(self) -> None:
        if self._primary_action == "import":
            self.openImport.emit()
        elif self._primary_action == "analyze":
            self.analyze.emit("both")
        else:
            self._start_session()

    def _setup_clicked(self) -> None:
        if self._setup_pending:
            self.analyze.emit("both")
        else:
            self._start_session()

    def _dismiss_setup(self) -> None:
        cfg = cfg_mod.load_config()
        cfg_mod.set_(cfg, "ui.setup_checklist_dismissed", True)
        cfg_mod.save_config(cfg)
        self.setup_card.setVisible(False)

    def _start_session(self) -> None:
        if not self._session_items:
            return
        from ui.widgets import ReviewDialog

        cfg = cfg_mod.load_config()
        dialog = ReviewDialog(
            list(self._session_items), "mistake",
            wrong_due_seconds=int(cfg_mod.get(cfg, "sr.wrong_due_seconds", 600) or 600),
            title="오늘 복습", parent=self,
        )
        dialog.exec()
        self.refresh()
