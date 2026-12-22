"""Design tokens + one QSS sheet.

Qt stylesheets are not CSS2, so this sticks to the safe subset (colors,
borders, radii, padding, fonts). Everything else is layout work in the tabs.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QLabel, QWidget

# -- tokens -----------------------------------------------------------------
BG = "#0f1115"
SURFACE = "#1c1f24"
SURFACE_2 = "#252a35"
SURFACE_3 = "#303746"
# 비텍스트 대비(WCAG 3:1): 테두리는 인접 배경(BG·SURFACE·SURFACE_2)
# 모두에서 3:1을 넘어야 한다. 옛 #313847은 1.2~1.6:1이었다 (#291 UX-19).
BORDER = "#6b768c"
# SURFACE_3(호버·토스트) 위에서도 3:1을 넘는 강한 테두리/스크롤 손잡이.
BORDER_STRONG = "#7a8499"
# 카드·사이드바 같은 면 구분용 연한 테두리. 밝은 BORDER를 모든
# 박스에 쓰면 와이어프레임처럼 보인다 (2026-12-22 스크린샷 평가).
BORDER_SOFT = "#2b313d"
PRESSED = "#1f2431"
DISABLED_TEXT = "#8a93a6"
DISABLED_BG = "#1b1e26"
TABLE_ALT = "#1f232c"
SELECTED_ROW = "#2b3a5e"
WHITE = "#ffffff"
TEXT = "#e8eaf0"
MUTED = "#98a0b3"
ACCENT = "#5b8cff"
ACCENT_HI = "#6f9bff"
# 키보드 포커스 링 전용. ACCENT_HI(밝은 파랑) 2px 테두리가 화면에서
# 기괴하게 튀어 보인다는 스크린샷 평가(2026-12-22)로 채도를 낮췄다.
# 두께 2px와 인접 배경 대비 3:1 이상(SURFACE_3에서도 4.0:1)은 유지한다.
FOCUS = "#8496b8"
# 버튼·진행바 배경용. ACCENT 그대로 쓰면 흰 글자 대비가 3.16:1이라 AA 미달.
ACCENT_STRONG = "#2f5fc4"
ACCENT_STRONG_HI = "#3a6bd8"
SUCCESS = "#3fbf7f"
SUCCESS_TEXT = "#06210f"
DANGER = "#ef5f6b"
WARNING = "#f0b429"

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
* {{
    font-family: {FONT_UI_STACK};
}}
QWidget {{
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
    border: 2px solid {FOCUS};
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
    border: 1px solid {BORDER_SOFT};
    border-radius: 12px;
}}
QFrame#CardFlat {{
    background: {SURFACE_2};
    border: 1px solid {BORDER_SOFT};
    border-radius: 10px;
}}
QFrame#Card[state="primary"] {{
    background: {SURFACE_2};
    border: 1px solid {BORDER_SOFT};
}}

QLabel[role="h1"] {{ font-size: 26px; font-weight: 700; }}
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
   링 없이 항목 배경 변화로만 표시한다. 선택+포커스는 한 단계 밝게. */
QListWidget#Nav:focus {{ border: none; outline: 0; }}
QListWidget#Nav::item:focus {{ background: {SURFACE_3}; color: {TEXT}; }}
QListWidget#Nav::item:selected:focus {{ background: {ACCENT_STRONG_HI}; color: {WHITE}; }}

QPushButton {{
    background: {SURFACE_2};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    border-radius: 10px;
    padding: 8px 16px;
}}
QPushButton:hover {{ background: {SURFACE_3}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:disabled {{ color: {DISABLED_TEXT}; background: {DISABLED_BG}; border-color: {BORDER}; }}
/* 키보드 포커스 (#291 UX-07): 1px 같은 색 테두리로는 안 보였다.
   2px 테두리 + 패딩 보정으로 레이아웃이 밀리지 않게 하되, 색은
   밝은 파랑 대신 채도 낮은 FOCUS로 연하게 (2026-12-22 평가). */
QPushButton:focus {{
    border: 2px solid {FOCUS};
    padding: 7px 15px;
}}
QPushButton[variant="primary"] {{
    background: {ACCENT_STRONG};
    border: 1px solid {ACCENT_STRONG};
    color: {WHITE};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {ACCENT_STRONG_HI}; border-color: {ACCENT_STRONG_HI}; }}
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
QPushButton[variant="ghost"]:focus {{ border: 2px solid {FOCUS}; padding: 7px 15px; }}
QPushButton[variant="primary"]:focus {{ border: 2px solid {FOCUS}; padding: 7px 15px; }}
QPushButton[variant="success"]:focus {{ border: 2px solid {FOCUS}; padding: 7px 15px; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {SURFACE_2};
    border: 1px solid {BORDER_STRONG};
    border-radius: 9px;
    padding: 8px 10px;
    selection-background-color: {ACCENT_STRONG};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 2px solid {FOCUS};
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
QTableWidget:focus {{ border: 2px solid {FOCUS}; }}
QTableWidget::item {{ padding: 6px 8px; }}
QTableWidget::item:selected {{ background: {SELECTED_ROW}; color: {TEXT}; }}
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
    background: {SURFACE_2};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    height: 18px;
    text-align: center;
    color: {TEXT};
    font-size: 11px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}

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
QTabBar::tab:focus {{ border: 2px solid {FOCUS}; }}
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
QCheckBox::indicator:focus {{ border: 2px solid {FOCUS}; }}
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


def apply(app) -> None:
    app.setStyleSheet(STYLESHEET)
    app.setFont(ui_font(10))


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
_ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96)


def _device_pixel_ratio() -> float:
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    return max(1.0, float(ratio or 1.0))


def icon(key: str, color: str = MUTED) -> QIcon:
    """Build a QIcon from an inline SVG, rendered per size and DPR.

    각 논리 크기를 화면 배율(DPR)만큼 큰 픽스맵으로 SVG에서 직접
    렌더링하고 devicePixelRatio를 표시해, 확대 없이 선명하게 보인다.
    """
    svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'>" + _ICON_SVG.get(
        key, _ICON_SVG["home"]
    ).format(c=color, BG=BG, SURFACE=SURFACE) + "</svg>"
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    ratio = _device_pixel_ratio()
    result = QIcon()
    for size in _ICON_SIZES:
        pixels = max(1, round(size * ratio))
        pixmap = QPixmap(pixels, pixels)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    return result


def icon_label(key: str, size: int = 44, color: str = MUTED) -> QLabel:
    """A centered icon for empty states and other decorative spots."""
    label = QLabel()
    label.setPixmap(icon(key, color).pixmap(size, size))
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    # 장식용 아이콘: 스크린 리더가 읽을 이름이 아니다.
    label.setAccessibleName("")
    return label
