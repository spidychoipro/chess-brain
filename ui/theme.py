"""Design tokens + one QSS sheet.

Qt stylesheets are not CSS2, so this sticks to the safe subset (colors,
borders, radii, padding, fonts). Everything else is layout work in the tabs.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import (
    QColor, QFont, QGuiApplication, QIcon, QPainter, QPalette, QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QLabel, QWidget

# -- tokens -----------------------------------------------------------------
BG = "#141a12"
SURFACE = "#1e261b"
SURFACE_2 = "#28331f"
SURFACE_3 = "#34402a"
# 비텍스트 대비(WCAG 3:1): 테두리는 인접 배경(BG·SURFACE·SURFACE_2)
# 모두에서 3:1을 넘어야 한다. 옛 #313847은 1.2~1.6:1이었다 (#291 UX-19).
BORDER = "#93a37e"
# SURFACE_3(호버·토스트) 위에서도 3:1을 넘는 강한 테두리/스크롤 손잡이.
BORDER_STRONG = "#a7b893"
# 카드·사이드바 같은 면 구분용 연한 테두리. 밝은 BORDER를 모든
# 박스에 쓰면 와이어프레임처럼 보인다 (2026-12-22 스크린샷 평가).
BORDER_SOFT = "#2e3a28"
PRESSED = "#222b1c"
DISABLED_TEXT = "#9aa78c"
DISABLED_BG = "#1a2117"
TABLE_ALT = "#232d1e"
SELECTED_ROW = "#3d4f2c"
WHITE = "#ffffff"
TEXT = "#f0ecd8"
MUTED = "#b6bfa4"
ACCENT = "#a9c46b"
ACCENT_HI = "#c4d98d"
# 버튼·진행바 배경용. ACCENT 그대로 쓰면 흰 글자 대비가 3.16:1이라 AA 미달.
ACCENT_STRONG = "#4d6b2f"
ACCENT_STRONG_HI = "#5c7f38"
SUCCESS = "#8fce62"
SUCCESS_TEXT = "#06210f"
DANGER = "#f08a7a"
WARNING = "#e8b84b"
# 진행바: 채운 부분(ACCENT_STRONG)과 빈 부분 모두에서 글자가 보여야 한다.
# 옛 ACCENT(연두) 채움 + 크림 글자는 100%에서 안 보였다.
PROGRESS_BG = "#20291d"
PROGRESS_TEXT = "#fefefe"

# -- themes -----------------------------------------------------------------
# 기본 팔레트 스냅샷. 다른 테마는 이 색들을 1:1로 바꿔 스타일시트를 만든다.
_DEFAULT_PALETTE = {
    "BG": BG, "SURFACE": SURFACE, "SURFACE_2": SURFACE_2,
    "SURFACE_3": SURFACE_3, "BORDER": BORDER,
    "BORDER_STRONG": BORDER_STRONG, "BORDER_SOFT": BORDER_SOFT,
    "PRESSED": PRESSED, "DISABLED_TEXT": DISABLED_TEXT,
    "DISABLED_BG": DISABLED_BG, "TABLE_ALT": TABLE_ALT,
    "SELECTED_ROW": SELECTED_ROW, "WHITE": WHITE, "TEXT": TEXT,
    "MUTED": MUTED, "ACCENT": ACCENT, "ACCENT_HI": ACCENT_HI,
    "ACCENT_STRONG": ACCENT_STRONG,
    "ACCENT_STRONG_HI": ACCENT_STRONG_HI, "SUCCESS": SUCCESS,
    "SUCCESS_TEXT": SUCCESS_TEXT, "DANGER": DANGER, "WARNING": WARNING,
    "PROGRESS_BG": PROGRESS_BG, "PROGRESS_TEXT": PROGRESS_TEXT,
}

def _palette(**kw):
    pal = dict(_DEFAULT_PALETTE); pal.update(kw); return pal

THEMES = {
    "default": ("기본 (초록·크림)", _DEFAULT_PALETTE),
    "dracula": ("Dracula", _palette(
        BG="#282a36", SURFACE="#343746", SURFACE_2="#44475a",
        SURFACE_3="#565b75", BORDER="#a8b2d1", BORDER_STRONG="#c3cbe8",
        BORDER_SOFT="#44475a", PRESSED="#2f3244", DISABLED_TEXT="#9aa3c0",
        DISABLED_BG="#2b2e3d", TABLE_ALT="#303342", SELECTED_ROW="#4a4e69",
        TEXT="#f8f8f2", MUTED="#c9cee3", ACCENT="#bd93f9",
        ACCENT_HI="#d6b8ff", ACCENT_STRONG="#6d4fa1",
        ACCENT_STRONG_HI="#7e5cb5", SUCCESS="#50fa7b",
        SUCCESS_TEXT="#10261a", DANGER="#ff8a8a", WARNING="#f1fa8c",
        PROGRESS_BG="#343746")),
    "dark": ("다크", _palette(
        BG="#121214", SURFACE="#1c1c1f", SURFACE_2="#26262a",
        SURFACE_3="#333338", BORDER="#9a9aa3", BORDER_STRONG="#b8b8c0",
        BORDER_SOFT="#2c2c30", PRESSED="#1a1a1c", DISABLED_TEXT="#8e8e96",
        DISABLED_BG="#171719", TABLE_ALT="#202024", SELECTED_ROW="#34343c",
        TEXT="#f2f2f0", MUTED="#bdbdc4", ACCENT="#d8b36a",
        ACCENT_HI="#eccf8f", ACCENT_STRONG="#7a5c22",
        ACCENT_STRONG_HI="#8f6d2a", SUCCESS="#7fc97f",
        SUCCESS_TEXT="#0d2110", DANGER="#f09383", WARNING="#e8b84b",
        PROGRESS_BG="#26262a")),
    "light": ("라이트", _palette(
        BG="#f3efe4", SURFACE="#fffdf4", SURFACE_2="#ece5d2",
        SURFACE_3="#ddd2b8", BORDER="#6b7256", BORDER_STRONG="#59614a",
        BORDER_SOFT="#d8d0ba", PRESSED="#e2d9c2", DISABLED_TEXT="#7a7d6e",
        DISABLED_BG="#e8e2d0", TABLE_ALT="#f6f1e0", SELECTED_ROW="#dfe6c8",
        TEXT="#24281c", MUTED="#565c48", ACCENT="#4d6b2f",
        ACCENT_HI="#3d5724", ACCENT_STRONG="#4d6b2f",
        ACCENT_STRONG_HI="#5c7f38", SUCCESS="#3d7a2e",
        SUCCESS_TEXT="#ffffff", DANGER="#b33a2b", WARNING="#9a6b12",
        PROGRESS_BG="#6b7256")),
}
DEFAULT_THEME = "default"
_current_theme = DEFAULT_THEME

def normalize_theme(name) -> str:
    return name if name in THEMES else DEFAULT_THEME

# -- palette 기반 테마 전환 --------------------------------------------------
# 예전에는 테마마다 색 리터럴이 박힌 스타일시트를 만들어 전환 때
# app.setStyleSheet로 갈아 끼웠다. 그 호출이 전 위젯을 repolish해서
# Windows 실측 1.2~1.7초가 걸렸다 (2026-12-22 로그). 지금은 스타일시트
# 한 장을 처음 한 번만 걸고, 색은 전부 palette(role) 참조로 둔다.
# 전환은 setPalette + 보이는 위젯 repolish로 끝난다 (apply 참고).
#
# QSS palette()가 읽는 역할은 Qt 6.8 전까지 17개뿐이라(accent·
# placeholder-text·tooltip-*는 6.8+), 토큰 24개를 아래처럼 접는다.
# 접힌 토큰은 가까운 색으로 대체된다: SURFACE_3→TABLE_ALT,
# ACCENT_STRONG_HI→ACCENT_STRONG(호버는 테두리로 표시),
# BORDER→BORDER_STRONG, PRESSED/DISABLED_BG→SURFACE,
# SELECTED_ROW→ACCENT_STRONG, SUCCESS_TEXT→BG,
# PROGRESS_TEXT→WHITE, DISABLED_TEXT→MUTED.
# MUTED·DANGER는 남는 역할(light·midlight)에 얹는다. 네이티브
# 베벨에만 쓰이는 역할이라 QSS 화면에는 영향이 거의 없다.
_TOKEN_ROLE = {
    "BG": "window", "SURFACE": "base", "SURFACE_2": "button",
    "SURFACE_3": "alternate-base", "BORDER": "shadow",
    "BORDER_STRONG": "shadow", "BORDER_SOFT": "mid",
    "PRESSED": "base", "DISABLED_TEXT": "light",
    "DISABLED_BG": "base", "TABLE_ALT": "alternate-base",
    "SELECTED_ROW": "highlight", "WHITE": "highlighted-text",
    "TEXT": "text", "MUTED": "light", "ACCENT": "link",
    "ACCENT_HI": "link-visited", "ACCENT_STRONG": "highlight",
    "ACCENT_STRONG_HI": "highlight", "SUCCESS": "bright-text",
    "SUCCESS_TEXT": "window", "DANGER": "midlight",
    "WARNING": "midlight", "PROGRESS_BG": "dark",
    "PROGRESS_TEXT": "highlighted-text",
}

_SHEET_CACHE: dict = {}

def stylesheet(name=None) -> str:
    """전 테마 공용 스타일시트 한 장. 색은 palette() 참조뿐이다."""
    name = normalize_theme(name)
    if name in _SHEET_CACHE:
        return _SHEET_CACHE[name]
    sheet = STYLESHEET
    # 긴 색부터 바꿔 부분 겹침을 피한다. 기본 색은 전부 서로 다르다.
    for key in sorted(_DEFAULT_PALETTE, key=lambda k: -len(_DEFAULT_PALETTE[k])):
        sheet = sheet.replace(
            _DEFAULT_PALETTE[key], f"palette({_TOKEN_ROLE[key]})")
    _SHEET_CACHE[name] = sheet
    return sheet


_PALETTE_CACHE: dict = {}

def build_palette(name=None) -> QPalette:
    """테마 색을 담은 QPalette. 전환은 이걸 setPalette 하는 게 전부다."""
    name = normalize_theme(name)
    if name in _PALETTE_CACHE:
        return _PALETTE_CACHE[name]
    pal = THEMES[name][1]
    role = QPalette.ColorRole
    active = {
        role.Window: pal["BG"], role.WindowText: pal["TEXT"],
        role.Base: pal["SURFACE"],
        role.AlternateBase: pal["TABLE_ALT"], role.Text: pal["TEXT"],
        role.Button: pal["SURFACE_2"], role.ButtonText: pal["TEXT"],
        role.Light: pal["MUTED"], role.Midlight: pal["DANGER"],
        role.Mid: pal["BORDER_SOFT"], role.Dark: pal["PROGRESS_BG"],
        role.Shadow: pal["BORDER_STRONG"],
        role.Highlight: pal["ACCENT_STRONG"],
        role.HighlightedText: pal["WHITE"], role.Link: pal["ACCENT"],
        role.LinkVisited: pal["ACCENT_HI"],
        role.BrightText: pal["SUCCESS"],
        role.ToolTipBase: pal["SURFACE_3"],
        role.ToolTipText: pal["TEXT"],
        role.PlaceholderText: pal["MUTED"],
    }
    if hasattr(role, "Accent"):
        active[role.Accent] = pal["ACCENT"]
    palette = QPalette()
    for group in (QPalette.ColorGroup.Active,
                  QPalette.ColorGroup.Inactive):
        for r, hex_color in active.items():
            palette.setColor(group, r, QColor(hex_color))
    disabled = dict(active)
    disabled.update({
        role.Window: pal["DISABLED_BG"], role.Base: pal["DISABLED_BG"],
        role.Button: pal["DISABLED_BG"],
        role.WindowText: pal["DISABLED_TEXT"],
        role.Text: pal["DISABLED_TEXT"],
        role.ButtonText: pal["DISABLED_TEXT"],
    })
    for r, hex_color in disabled.items():
        palette.setColor(QPalette.ColorGroup.Disabled, r, QColor(hex_color))
    _PALETTE_CACHE[name] = palette
    return palette

# Windows 기본 고정 폰트를 쓴다. Noto Sans KR / Cascadia Mono 는 설치된 게
# variable font라 Qt DirectWrite에서 획이 뒤섞여 보인다. 정적 폰트로 고정.
FONT_UI = "Malgun Gothic"
FONT_MONO = "Consolas"
# 폰트 폴백 (#291 UX-18·19): Malgun/Consolas가 없는 환경(다른 OS·최소
# Windows)에서도 글자가 깨지지 않게 정적 폰트만 순서대로 둔다.
# variable font(Noto Sans KR 등)는 DirectWrite 획 섞임 때문에 넣지 않는다.
FONT_UI_FALLBACKS = [FONT_UI, "Segoe UI", "Apple SD Gothic Neo", "sans-serif"]
FONT_MONO_FALLBACKS = [FONT_MONO, "Courier New", "monospace"]
FONT_SYMBOL_FALLBACKS = ["Segoe UI Symbol", "Noto Sans Symbols 2", "DejaVu Sans"]
FONT_UI_STACK = ", ".join(f'"{f}"' if " " in f else f for f in FONT_UI_FALLBACKS)
FONT_MONO_STACK = ", ".join(
    f'"{f}"' if " " in f else f for f in FONT_MONO_FALLBACKS)
FONT_SYMBOL_STACK = ", ".join(f'"{f}"' for f in FONT_SYMBOL_FALLBACKS)

STYLESHEET = f"""
QWidget {{
    font-family: {FONT_UI_STACK};
    color: {TEXT};
    font-size: 14px;
}}
#Toast {{
    background: {SURFACE_3};
    color: {TEXT};
    border: 1px solid {ACCENT};
    border-radius: 10px;
    padding: 0px;
    font-size: 13px;
}}
#Toast[state="error"] {{
    border: 2px solid {DANGER};
}}
#Toast QLabel {{
    background: transparent;
    font-size: 13px;
}}
#Toast QPushButton {{
    padding: 4px 10px;
    border-radius: 7px;
}}
#Toast QPushButton:focus {{
    border: 2px solid {ACCENT_HI};
    padding: 3px 9px;
}}
#Root, QDialog {{
    background: {BG};
}}
#Sidebar {{
    background: {SURFACE};
    border-right: 1px solid {BORDER_SOFT};
}}
#Header {{
    background: {SURFACE};
    border-bottom: 1px solid {BORDER_SOFT};
}}
#Brand {{
    font-size: 17px;
    font-weight: 700;
    color: {TEXT};
}}
#BrandGlyph {{
    font-family: {FONT_SYMBOL_STACK};
    font-size: 22px;
}}
#HeaderSub {{
    color: {MUTED};
    font-size: 12px;
}}

QFrame#Card {{
    background: {SURFACE};
    border: none;
    border-radius: 4px;
}}
QFrame#CardFlat {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QFrame#Card[state="primary"] {{
    background: {SURFACE_2};
    border: none;
    border-left: 3px solid {ACCENT};
    border-radius: 4px;
}}

QLabel[role="h1"] {{ font-size: 26px; font-weight: 700; }}
QLabel[role="stat"] {{ font-size: 26px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 17px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="small"] {{ color: {MUTED}; font-size: 12px; }}
QLabel[role="big"] {{ font-size: 34px; font-weight: 700; }}
QLabel[role="caption"] {{ color: {MUTED}; font-size: 12px; font-weight: 600; }}
QLabel[state="accent"] {{ color: {ACCENT}; font-weight: 700; }}

QLabel[state="success"] {{ color: {SUCCESS}; font-weight: 600; }}
QLabel[state="danger"] {{ color: {DANGER}; font-weight: 600; }}
QLabel[state="muted"] {{ color: {MUTED}; }}
QLabel[role="empty"] {{
    color: {MUTED};
    font-size: 13px;
    padding: 10px;
    border: 1px dashed {BORDER_SOFT};
    border-radius: 10px;
}}

QLabel#LineText {{
    font-family: {FONT_MONO_STACK};
    font-size: 17px;
    color: {TEXT};
    background: {BG};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
    padding: 18px;
}}
/* 복습 오른쪽은 카드 더미가 아니라 기보 용지 한 장처럼 (2026-12-22).
   알약 배지·큰 안내문·동일한 둥근 박스가 AI 템플릿처럼 보였다. */
#ReviewSide QPushButton, #ReviewSide QComboBox {{
    border-radius: 2px;
    text-align: left;
    padding: 8px 12px;
}}
#ReviewSide QPushButton:focus, #ReviewSide QComboBox:focus {{
    padding: 7px 11px;
}}
QLabel#ReviewTurn {{ font-size: 17px; font-weight: 700; }}
QLabel#ReviewNotation {{
    font-family: {FONT_MONO_STACK};
    font-size: 13px;
    border-top: 1px solid {BORDER_SOFT};
    border-bottom: 1px solid {BORDER_SOFT};
    padding: 8px 0px;
}}
QProgressBar#ReviewProgress {{
    border: none;
    border-radius: 0px;
    background: {BORDER_SOFT};
}}
QProgressBar#ReviewProgress::chunk {{
    background: {ACCENT};
    border-radius: 0px;
}}

QLabel#AnswerText {{
    font-family: {FONT_MONO_STACK};
    font-size: 15px;
    color: {MUTED};
}}

QListWidget#Nav {{
    background: transparent;
    border: none;
    outline: 0;
    padding: 6px;
}}
QListWidget#Nav::item {{
    color: {MUTED};
    font-size: 15px;
    padding: 13px 14px;
    border-radius: 10px;
    margin: 2px 6px;
}}
QListWidget#Nav::item:hover {{
    background: {SURFACE_2};
    color: {TEXT};
}}
QListWidget#Nav::item:selected {{
    background: {ACCENT_STRONG};
    color: {WHITE};
    font-weight: 600;
}}
/* 사이드바 전체 파란 테두리 제거 (2026-12-22 평가): 포커스는
   선택 항목 배경으로만 표시한다. */
QListWidget#Nav:focus {{ border: none; outline: 0; }}
QListWidget#Nav::item:focus {{ background: {SURFACE_3}; color: {TEXT}; }}
QListWidget#Nav::item:selected:focus {{ background: {ACCENT_STRONG}; color: {WHITE}; }}

QPushButton {{
    background: {SURFACE_2};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    border-radius: 4px;
    padding: 8px 16px;
}}
QPushButton:hover {{ background: {SURFACE_3}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:disabled {{ color: {DISABLED_TEXT}; background: {DISABLED_BG}; border-color: {BORDER}; }}
/* 키보드 포커스 (#291 UX-07): 1px 같은 색 테두리로는 안 보였다.
   2px 밝은 테두리 + 패딩 보정으로 레이아웃이 밀리지 않게 한다. */
QPushButton:focus {{
    border: 2px solid {ACCENT_HI};
    padding: 7px 15px;
}}
QPushButton[variant="primary"] {{
    background: {ACCENT_STRONG};
    border: 1px solid {ACCENT_STRONG};
    color: {WHITE};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {ACCENT_STRONG_HI}; border-color: {ACCENT_HI}; }}
QPushButton[variant="success"] {{
    background: {SUCCESS}; border: 1px solid {SUCCESS};
    color: {SUCCESS_TEXT}; font-weight: 700;
}}
QPushButton[variant="ghost"] {{
    background: transparent;
    border: 1px solid {BORDER_STRONG};
    color: {MUTED};
}}
QPushButton[variant="ghost"]:hover {{ color: {TEXT}; border-color: {ACCENT}; }}
/* 위계 맨 아래: 테두리 없는 글자 버튼. 보조 행동이 주 행동과
   같은 무게로 보이지 않게 한다. */
QPushButton[variant="quiet"] {{
    background: transparent; border: none; color: {MUTED};
    padding: 6px 2px;
}}
QPushButton[variant="quiet"]:hover {{ color: {TEXT}; text-decoration: underline; }}
QPushButton[variant="quiet"]:focus {{ border: none; padding: 6px 2px; color: {TEXT}; }}
QPushButton[variant="ghost"]:focus {{ border: 2px solid {ACCENT_HI}; padding: 7px 15px; }}
QPushButton[variant="primary"]:focus {{ border: 2px solid {WHITE}; padding: 7px 15px; }}
QPushButton[variant="success"]:focus {{ border: 2px solid {WHITE}; padding: 7px 15px; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {SURFACE_2};
    border: 1px solid {BORDER_STRONG};
    border-radius: 9px;
    padding: 8px 10px;
    selection-background-color: {ACCENT_STRONG};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 2px solid {ACCENT_HI};
    padding: 7px 9px;
}}
QLineEdit#AnswerInput {{
    font-family: {FONT_MONO_STACK};
    font-size: 19px;
    padding: 12px 14px;
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{
    image: none;
    border-style: solid;
    border-width: 6px 5px 0 5px;
    border-color: {TEXT} transparent transparent transparent;
    margin-right: 7px;
}}
QComboBox QAbstractItemView {{
    background: {SURFACE_2};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT_STRONG};
    outline: 0;
}}

QTableWidget {{
    background: {SURFACE};
    alternate-background-color: {TABLE_ALT};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
    gridline-color: {BORDER_SOFT};
    outline: 0;
}}
QTableWidget:focus {{ border: 2px solid {ACCENT_HI}; }}
QTableWidget::item {{ padding: 6px 8px; }}
QTableWidget::item:selected {{ background: {SELECTED_ROW}; color: {WHITE}; }}
QHeaderView::section {{
    background: {SURFACE_2};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER_SOFT};
    padding: 9px 8px;
    font-weight: 600;
}}
QTableCornerButton::section {{ background: {SURFACE_2}; border: none; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {SURFACE_2}; border-radius: 4px; }}

QProgressBar {{
    background: {PROGRESS_BG};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    height: 18px;
    text-align: center;
    color: {PROGRESS_TEXT};
    font-size: 11px; font-weight: 700;
}}
QProgressBar::chunk {{ background: {ACCENT_STRONG}; border-radius: 5px; }}

QPlainTextEdit {{
    background: {BG};
    border: 1px solid {BORDER_SOFT};
    border-radius: 9px;
    padding: 8px;
    color: {MUTED};
}}

QTabWidget::pane {{ background: {BG}; border: 1px solid {BORDER_SOFT}; border-radius: 8px; }}
QTabBar::tab {{ background: {SURFACE}; color: {MUTED}; padding: 6px 14px; border: 1px solid {BORDER_SOFT}; }}
QTabBar::tab:selected {{ background: {SURFACE_2}; color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:focus {{ border: 2px solid {ACCENT_HI}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget {{ background: {BG}; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QWidget#SettingsContent {{ background: transparent; }}

QCheckBox {{ spacing: 8px; color: {MUTED}; }}
QCheckBox:focus {{ color: {TEXT}; }}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid {BORDER_STRONG};
    background: {SURFACE_2};
}}
QCheckBox::indicator:focus {{ border: 2px solid {ACCENT_HI}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {MUTED}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 4px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
"""


def ui_font(point_size: int = 10) -> QFont:
    """UI 폰트. 첫 폰트가 없어도 폴백 순서대로 대체된다 (#291)."""
    font = QFont()
    font.setFamilies(FONT_UI_FALLBACKS)
    font.setPointSize(point_size)
    return font


LAST_APPLY_STATS: dict = {}

# setPalette만으로는 이미 polish된 위젯의 palette() 색이 안 바뀐다.
# 스타일시트 스타일이 polish 시점 팔레트로 위젯 팔레트를 굳혀 두기
# 때문이다 (2026-12-22: Dracula인데 라이트 크림 배경으로 남음).
# 그래서 전환 때는 보이는 위젯만 즉시 repolish하고, 숨은 위젯은
# 유휴 시간에 조금씩 나눠 repolish한다. setStyleSheet 재적용
# (전 위젯 repolish, Windows 1.2~1.7초)보다 훨씬 싸다.
_stale_widgets: list = []
_stale_generation = 0


def _repolish(widget) -> None:
    try:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()
    except RuntimeError:
        pass  # 이미 삭제된 위젯


# 숨은 위젯 repolish는 첫 전환 때 특히 비싸다 (위젯마다 스타일
# 규칙 매칭이 처음이라 500개면 수백 ms). 전환 직후 singleShot(0)로
# 8ms씩 몰아 돌리면 보이는 화면의 첫 paint와 같은 이벤트 루프에서
# 경쟁해, apply는 15ms인데 paint가 600~700ms로 찍혔다 (2026-12-22
# Windows 로그: 첫 dracula/dark만 paint 727/643ms, 이후 ~45ms).
# 그래서 drain은 첫 paint가 끝난 뒤로 미루고, 프레임 사이(16ms)에
# 4ms씩만 돌려 입력·paint를 막지 않는다. 그 전에 페이지로 이동하면
# repolish_stale가 그 페이지만 즉시 처리하므로 옛 색이 보이지 않는다.
_DRAIN_DELAY_MS = 400
_DRAIN_INTERVAL_MS = 16
_DRAIN_SLICE_S = 0.004


def _drain_stale(generation: int) -> None:
    import time
    if generation != _stale_generation or not _stale_widgets:
        return
    deadline = time.perf_counter() + _DRAIN_SLICE_S
    while _stale_widgets and time.perf_counter() < deadline:
        _repolish(_stale_widgets.pop())
    if _stale_widgets:
        QTimer.singleShot(
            _DRAIN_INTERVAL_MS, lambda: _drain_stale(generation))


def repolish_stale(root) -> None:
    """root 아래 아직 옛 테마 색인 위젯을 지금 repolish한다.

    페이지 전환 직전에 부르면 유휴 처리가 끝나기 전이라도
    새 페이지가 옛 색으로 잠깐 보이는 일이 없다.
    """
    if not _stale_widgets:
        return
    keep = []
    for widget in _stale_widgets:
        try:
            inside = widget is root or root.isAncestorOf(widget)
        except RuntimeError:
            continue
        if inside:
            _repolish(widget)
        else:
            keep.append(widget)
    _stale_widgets[:] = keep


def apply(app, name=None) -> str:
    """테마를 즉시 적용하고 정규화된 테마 이름을 돌려준다.

    스타일시트는 처음 한 번만 건다(색이 palette() 참조라 테마와
    무관하다). 전환은 setPalette + 보이는 위젯 repolish로 끝나고,
    숨은 위젯은 유휴 시간에 나눠 repolish한다.
    """
    import time
    started = time.perf_counter()
    global _current_theme, _stale_generation
    _current_theme = normalize_theme(name)
    # 새로 만드는 아이콘도 현재 테마 색을 쓰게 토큰을 맞춘다.
    for key, value in THEMES[_current_theme][1].items():
        globals()[key] = value
    changed = getattr(app, "_cb_theme_applied", None) != _current_theme
    if changed:
        # 스타일시트보다 팔레트를 먼저 걸어야 첫 polish부터 맞다.
        app.setPalette(build_palette(_current_theme))
        app._cb_theme_applied = _current_theme
    if not getattr(app, "_cb_sheet_applied", False):
        app.setStyleSheet(stylesheet(_current_theme))
        app._cb_sheet_applied = True
    elif changed:
        _stale_generation += 1
        visible, hidden = [], []
        for top in app.topLevelWidgets():
            for widget in [top, *top.findChildren(QWidget)]:
                (visible if widget.isVisible() else hidden).append(widget)
        for widget in visible:
            _repolish(widget)
        _stale_widgets[:] = hidden
        if hidden:
            generation = _stale_generation
            QTimer.singleShot(
                _DRAIN_DELAY_MS, lambda: _drain_stale(generation))
    LAST_APPLY_STATS.clear()
    LAST_APPLY_STATS.update(
        ms=(time.perf_counter() - started) * 1000,
        # 로그 형식 유지용. 이제 숨은 페이지를 떼지 않는다.
        detached_pages=0, detached_widgets=len(_stale_widgets))
    # 폰트 재설정은 전 위젯 재배치를 부른다. 처음 한 번만 건다.
    if not getattr(app, "_cb_font_set", False):
        app.setFont(ui_font(10))
        app._cb_font_set = True
    return _current_theme


def card(parent: QWidget | None = None, flat: bool = False) -> QFrame:
    f = QFrame(parent)
    f.setObjectName("CardFlat" if flat else "Card")
    return f


def label(
    text: str = "",
    role: str | None = None,
    state: str | None = None,
    parent: QWidget | None = None,
) -> QLabel:
    lbl = QLabel(text, parent)
    if role:
        lbl.setProperty("role", role)
    if state:
        lbl.setProperty("state", state)
    return lbl


def set_state(widget: QWidget, state: str) -> None:
    """Change a dynamic QSS property and repolish so it takes effect."""
    widget.setProperty("state", state)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


# -- icons -------------------------------------------------------------------
# Unicode chess glyphs look different per font and cannot be stroked cleanly.
# These tiny SVGs keep every nav item the same weight and alignment.
_ICON_SVG = {
    "home": "<path fill='{c}' d='M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z'/>",
    "mistakes": (
        "<circle cx='12' cy='12' r='9' fill='none' stroke='{c}' stroke-width='2'/>"
        "<rect x='11' y='6' width='2' height='8' rx='1' fill='{c}'/>"
        "<circle cx='12' cy='17' r='1.2' fill='{c}'/>"
    ),
    "training": (
        "<path fill='{c}' d='M5 20V9l5 2 2-7 7 5-4 11z'/>"
        "<circle cx='10' cy='8' r='1' fill='{BG}'/>"
    ),
    "curriculum": (
        "<path fill='{c}' d='M4 4h7a3 3 0 0 1 3 3v13a3 3 0 0 0-3-2H4z'/>"
        "<path fill='{c}' d='M20 4h-3a3 3 0 0 0-3 3v13a3 3 0 0 1 3-2h3z'/>"
    ),
    "logo": (
        "<rect x='1' y='1' width='22' height='22' rx='5' fill='{SURFACE}' "
        "stroke='{c}' stroke-width='1.5'/>"
        "<path fill='{c}' d='M6.5 18V9l4 2 1.5-6L17.5 9l-2 9z'/>"
        "<circle cx='12' cy='8' r='0.9' fill='{BG}'/>"
    ),
    "stats": (
        "<rect x='4' y='12' width='3' height='8' rx='1' fill='{c}'/>"
        "<rect x='10' y='7' width='3' height='13' rx='1' fill='{c}'/>"
        "<rect x='16' y='4' width='3' height='16' rx='1' fill='{c}'/>"
    ),
    "settings": (
        "<path stroke='{c}' stroke-width='2' d='M4 7h16M4 12h16M4 17h16'/>"
        "<circle cx='9' cy='7' r='2.5' fill='{SURFACE}' stroke='{c}' stroke-width='2'/>"
        "<circle cx='15' cy='12' r='2.5' fill='{SURFACE}' stroke='{c}' stroke-width='2'/>"
        "<circle cx='11' cy='17' r='2.5' fill='{SURFACE}' stroke='{c}' stroke-width='2'/>"
    ),
    "empty": (
        "<rect x='3' y='3' width='18' height='18' rx='2' fill='none' "
        "stroke='{c}' stroke-width='1.6'/>"
        "<path stroke='{c}' stroke-width='1.6' d='M3 9h18M3 15h18M9 3v18M15 3v18'/>"
        "<circle cx='12' cy='12' r='2.2' fill='{SURFACE}' stroke='{c}' stroke-width='1.6'/>"
    ),
}


# 아이콘을 쓰는 논리 크기들. 24px 한 장만 만들면 150% 배율·큰 빈 상태
# 아이콘(44px)에서 래스터가 확대돼 흐려진다 (#291 UX-19).
# 실제로 쓰는 크기만 렌더링한다. 예전엔 아이콘마다 8장을 그려서
# 테마 전환 때 내비+로고 6개 x 8장 = 48회 SVG 렌더가 딜레이였다.
_ICON_SIZES = {
    "logo": (16, 20, 24, 32, 48, 64),   # 제목표시줄·작업표시줄
    "empty": (28, 44),                  # 빈 상태 라벨
}
_ICON_SIZES_DEFAULT = (20,)             # 내비 (iconSize 20 고정)


def _device_pixel_ratio() -> float:
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    return max(1.0, float(ratio or 1.0))


_ICON_CACHE: dict = {}


def icon(key: str, color: str | None = None, bg: str | None = None,
         surface: str | None = None) -> QIcon:
    """Build a QIcon from an inline SVG, rendered per size and DPR.

    각 논리 크기를 화면 배율(DPR)만큼 큰 픽스맵으로 SVG에서 직접
    렌더링하고 devicePixelRatio를 표시해, 확대 없이 선명하게 보인다.
    """
    color = color or MUTED
    bg = bg or BG
    surface = surface or SURFACE
    cache_key = (key, color, bg, surface, _device_pixel_ratio())
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]
    svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'>" + _ICON_SVG.get(
        key, _ICON_SVG["home"]
    ).format(c=color, BG=bg, SURFACE=surface) + "</svg>"
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    ratio = _device_pixel_ratio()
    result = QIcon()
    for size in _ICON_SIZES.get(key, _ICON_SIZES_DEFAULT):
        pixels = max(1, round(size * ratio))
        pixmap = QPixmap(pixels, pixels)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    _ICON_CACHE[cache_key] = result
    return result


# 작업표시줄·Alt+Tab이 요구하는 물리 크기들. DPR 태그가 붙은 픽스맵만
# 든 QIcon은 Windows가 HICON으로 바꿀 때 크기를 못 골라 기본 창
# 아이콘(흰 창 그림)으로 떨어진다 (2026-12-22 run-dev 확인). 그래서
# 창 아이콘은 DPR 태그 없이 물리 크기 그대로 렌더링해 따로 만든다.
_WINDOW_ICON_SIZES = (16, 24, 32, 40, 48, 64, 128, 256)
_WINDOW_ICON_CACHE: dict = {}


def window_icon(color: str | None = None) -> QIcon:
    """제목표시줄·작업표시줄용 로고 아이콘 (테마 색, 물리 크기)."""
    color = color or ACCENT
    cache_key = (color, BG, SURFACE)
    if cache_key in _WINDOW_ICON_CACHE:
        return _WINDOW_ICON_CACHE[cache_key]
    svg = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'>"
           + _ICON_SVG["logo"].format(c=color, BG=BG, SURFACE=SURFACE)
           + "</svg>")
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    result = QIcon()
    for size in _WINDOW_ICON_SIZES:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    _WINDOW_ICON_CACHE[cache_key] = result
    return result


def icon_label(key: str, size: int = 44, color: str | None = None) -> QLabel:
    """A centered icon for empty states and other decorative spots."""
    label = QLabel()
    label.setPixmap(icon(key, color).pixmap(size, size))
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    # 장식용 아이콘: 스크린 리더가 읽을 이름이 아니다.
    label.setAccessibleName("")
    return label


_NAV_ICON_KEYS = ("home", "mistakes", "training", "stats", "settings")


def _prewarm_theme(name) -> None:
    _title, pal = THEMES[name]
    stylesheet(name)
    build_palette(name)
    icon("logo", pal["ACCENT"], pal["BG"], pal["SURFACE"])
    for key in _NAV_ICON_KEYS:
        icon(key, pal["MUTED"], pal["BG"], pal["SURFACE"])
        icon(key, "#ffffff", pal["BG"], pal["SURFACE"])


def prewarm_async() -> None:
    """테마 하나씩 유휴 틱에 나눠 prewarm한다.

    전 테마 아이콘을 한 번에 렌더하면 그 틱이 수십~수백 ms 막혀,
    시작 직후 첫 조작·첫 테마 전환과 겹치면 병목으로 느껴진다.
    """
    names = list(THEMES)

    def step():
        if not names:
            return
        _prewarm_theme(names.pop(0))
        if names:
            QTimer.singleShot(50, step)

    step()


def prewarm() -> None:
    """모든 테마의 스타일시트·아이콘을 미리 만들어 둔다.

    창이 뜬 뒤 유휴 시간에 한 번 돌리면, 테마를 고르는 순간에는
    캐시만 써서 전환이 즉시 끝난다. 현재 테마 토큰은 건드리지 않는다.
    """
    for name in THEMES:
        _prewarm_theme(name)
