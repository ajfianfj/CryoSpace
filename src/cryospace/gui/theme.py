"""Design tokens (design-system/cryospace/MASTER.md, adapted) as Qt stylesheets.

Inter (the design system's suggestion) isn't installed on Windows and has no Chinese
glyphs, so the UI uses Segoe UI for Latin text and Microsoft YaHei UI for Chinese.
"""

from __future__ import annotations

FONT_FAMILY = '"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'
FONT_FAMILIES = ["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"]
BODY_PT = 10.5

LIGHT = {
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "on_primary": "#FFFFFF",
    "background": "#F8FAFC",
    "card": "#FFFFFF",
    "text": "#0F172A",
    "muted_text": "#475569",
    "border": "#E2E8F0",
    "muted": "#F1F5F9",
    "warning": "#B45309",  # amber, 4.5:1 on white
    "warning_bg": "#FEF3C7",
    "success": "#047857",
    "success_bg": "#ECFDF5",
    "danger": "#DC2626",
    "danger_bg": "#FEE2E2",
    "bar_system": "#64748B",
    "bar_games": "#3B82F6",
    "bar_cleanable": "#F59E0B",
    "bar_free": "#E2E8F0",
    "focus": "#2563EB",
    "disabled_text": "#475569",
}

DARK = {
    "primary": "#2563EB",  # white on it: 5.2:1
    "primary_hover": "#1D4ED8",
    "on_primary": "#FFFFFF",
    "background": "#0F172A",
    "card": "#1E293B",
    "text": "#E2E8F0",
    "muted_text": "#94A3B8",
    "border": "#334155",
    "muted": "#273449",
    "warning": "#FBBF24",
    "warning_bg": "#3B2F12",
    "success": "#34D399",
    "success_bg": "#0F2E26",
    "danger": "#F87171",
    "danger_bg": "#3B1A1A",
    "bar_system": "#94A3B8",
    "bar_games": "#3B82F6",
    "bar_cleanable": "#F59E0B",
    "bar_free": "#334155",
    "focus": "#60A5FA",
    "disabled_text": "#CBD5E1",
}


def palette(dark: bool) -> dict[str, str]:
    return DARK if dark else LIGHT


def is_dark() -> bool:
    """Follows the Windows app theme (Settings → Personalization → Colors)."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        return bool(hints.colorScheme() == Qt.ColorScheme.Dark)
    except (ImportError, AttributeError, RuntimeError):
        return False


def stylesheet(dark: bool) -> str:
    c = palette(dark)
    return f"""
* {{ font-family: {FONT_FAMILY}; font-size: {BODY_PT}pt; color: {c["text"]}; }}
QMainWindow, QDialog, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background: {c["background"]};
}}
QLabel#title {{ font-size: 16pt; font-weight: 600; }}
QLabel#headline {{ font-size: 22pt; font-weight: 700; color: {c["success"]}; }}
QLabel#muted, QLabel.muted {{ color: {c["muted_text"]}; }}
QLabel#badge {{ color: {c["warning"]}; font-weight: 600; }}
QLabel#impact_low, QLabel#impact_medium, QLabel#impact_high {{
    font-weight: 600; border-radius: 6px; padding: 1px 8px;
}}
QLabel#impact_low {{ color: {c["success"]}; background: {c["success_bg"]}; }}
QLabel#impact_medium {{ color: {c["warning"]}; background: {c["warning_bg"]}; }}
QLabel#impact_high {{ color: {c["danger"]}; background: {c["danger_bg"]}; }}
QLabel#danger {{ color: {c["danger"]}; }}
QFrame#card {{ background: {c["card"]}; border: 1px solid {c["border"]}; border-radius: 10px; }}
QFrame#success {{ background: {c["success_bg"]}; border-radius: 10px; }}
QFrame#success QLabel {{ color: {c["success"]}; }}
QFrame#warning {{ background: {c["warning_bg"]}; border-radius: 8px; }}
QFrame#warning QLabel {{ color: {c["warning"]}; }}
QPushButton {{
    background: {c["card"]}; border: 1px solid {c["border"]}; border-radius: 8px;
    padding: 10px 16px; min-height: 24px;
}}
QPushButton:hover {{ border-color: {c["primary"]}; }}
QPushButton:focus {{ outline: none; border: 2px solid {c["focus"]}; }}
QPushButton:disabled {{ color: {c["disabled_text"]}; }}
QPushButton#primary {{
    background: {c["primary"]}; color: {c["on_primary"]}; border: none; font-weight: 600;
}}
QPushButton#primary:hover {{ background: {c["primary_hover"]}; }}
QPushButton#primary:focus {{ border: 2px solid {c["focus"]}; }}
QPushButton#primary:disabled {{ background: {c["border"]}; color: {c["disabled_text"]}; }}
QPushButton#danger {{ color: {c["danger"]}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox#badge {{ color: {c["warning"]}; font-weight: 600; }}
QPlainTextEdit, QAbstractItemView {{
    background: {c["card"]}; color: {c["text"]}; border: 1px solid {c["border"]};
    border-radius: 6px; selection-background-color: {c["primary"]};
}}
QRadioButton {{ spacing: 8px; }}
QCheckBox:disabled {{ color: {c["muted_text"]}; }}
QCheckBox:focus {{ outline: 1px dotted {c["focus"]}; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {c["card"]}; border: 1px solid {c["border"]}; border-radius: 6px; padding: 6px;
}}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 2px solid {c["focus"]};
}}
QProgressBar {{
    background: {c["muted"]}; border: none; border-radius: 4px; height: 8px; text-align: center;
}}
QProgressBar::chunk {{ background: {c["primary"]}; border-radius: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c["border"]}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {c["muted_text"]}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QTabWidget::pane {{ border: 1px solid {c["border"]}; border-radius: 8px; }}
QTabBar::tab {{ padding: 8px 14px; background: {c["muted"]}; color: {c["text"]};
    border: 1px solid {c["border"]}; border-bottom: none; }}
QTabBar::tab:selected {{ background: {c["card"]}; color: {c["focus"]}; font-weight: 600; }}
"""
