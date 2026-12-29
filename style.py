"""共享界面样式与日志工具。"""

from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QPlainTextEdit

STYLE_SHEET = """
QMainWindow, QWidget { background: #f4f6fa; color: #213047; }
QGroupBox {
    background: #ffffff; border: 1px solid #d9e1ec; border-radius: 8px;
    margin-top: 12px; padding: 14px 12px 12px 12px; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #2b5ca8; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background: #ffffff; border: 1px solid #cbd5e3; border-radius: 5px;
    padding: 5px 7px; selection-background-color: #cfe0ff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border: 1px solid #4a86e8;
}
QPushButton {
    background: #ffffff; border: 1px solid #c3cedd; border-radius: 5px;
    padding: 6px 12px; color: #213047; min-height: 26px;
}
QPushButton:hover { background: #eaf1fc; border-color: #8fb4ef; }
QPushButton:pressed { background: #d8e6fb; }
QPushButton:disabled { color: #9aa6b6; background: #f0f2f5; }
QPushButton#primary { background: #2f6fe4; border-color: #2f6fe4; color: #ffffff; font-weight: 600; }
QPushButton#primary:hover { background: #225bc7; }
QPushButton#nav {
    background: #e8eef8; border: 1px solid #d0d9e6; color: #355076;
    font-weight: 600; padding: 8px 18px; min-height: 32px;
}
QPushButton#nav:hover { background: #dbe7fa; }
QPushButton#nav:checked { background: #2f6fe4; border-color: #2f6fe4; color: #ffffff; }
QFrame#featureCard {
    background: #ffffff; border: 1px solid #d9e1ec; border-radius: 10px;
}
QFrame#featureCard:hover { border: 1px solid #8fb4ef; background: #fbfdff; }
QMenuBar { background: #ffffff; border-bottom: 1px solid #d9e1ec; }
QMenuBar::item:selected { background: #e8f0fc; }
QMenu { background: #ffffff; border: 1px solid #cbd5e3; }
QMenu::item:selected { background: #e8f0fc; }
QScrollBar:vertical { width: 10px; background: #eef2f7; border: none; }
QScrollBar::handle:vertical { background: #c4d0e0; border-radius: 4px; min-height: 24px; }
"""

# 可调整的各部分字号（单位 px）。顺序即界面展示顺序。
# (说明, 默认值, 最小值, 最大值)
FONT_PARTS: dict[str, tuple[str, int, int, int]] = {
    "base": ("基础文字（表单、按钮、菜单、导航）", 12, 8, 20),
    "hero": ("首页大标题", 22, 14, 36),
    "page_title": ("功能页标题", 17, 12, 28),
    "card_icon": ("首页卡片图标", 26, 14, 44),
    "card_title": ("首页卡片标题", 16, 12, 28),
    "hint": ("说明与提示文字", 9, 7, 16),
    "log": ("日志与文件预览", 9, 7, 16),
}

DEFAULT_FONT_SIZES: dict[str, int] = {k: v[1] for k, v in FONT_PARTS.items()}

_SETTINGS_ORG = "HS2ModTool"
_SETTINGS_APP = "HS2ModTool"


def normalize_font_sizes(sizes: dict[str, int] | None) -> dict[str, int]:
    """只保留已知部分并限制在各自允许范围内。"""
    result = dict(DEFAULT_FONT_SIZES)
    if not sizes:
        return result
    for key, (_label, default, low, high) in FONT_PARTS.items():
        value = sizes.get(key, default)
        try:
            num = int(value)
        except (TypeError, ValueError):
            num = default
        result[key] = max(low, min(high, num))
    return result


def build_style_sheet(sizes: dict[str, int] | None = None) -> str:
    """在基础样式上叠加按部分设定的字号规则。"""
    s = normalize_font_sizes(sizes)
    font_rules = (
        f"QWidget, QMenuBar, QMenu, QMenu::item, QToolTip {{ font-size: {s['base']}px; }}\n"
        f"*#heroTitle {{ font-size: {s['hero']}px; }}\n"
        f"*#pageTitle {{ font-size: {s['page_title']}px; }}\n"
        f"*#cardIcon {{ font-size: {s['card_icon']}px; }}\n"
        f"*#cardTitle {{ font-size: {s['card_title']}px; }}\n"
        f"*#hintText {{ font-size: {s['hint']}px; }}\n"
        f"*#logView, *#previewLabel {{ font-size: {s['log']}px; }}\n"
    )
    return STYLE_SHEET + "\n" + font_rules


def load_font_sizes() -> dict[str, int]:
    settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    raw = settings.value("font_sizes", {})
    if isinstance(raw, dict):
        return normalize_font_sizes(raw)
    return dict(DEFAULT_FONT_SIZES)


def apply_font_sizes(sizes: dict[str, int] | None = None) -> dict[str, int]:
    """应用并保存字号设置到 QApplication，返回实际生效值。"""
    normalized = normalize_font_sizes(sizes)
    app = QApplication.instance()
    if app is not None:
        app.setStyleSheet(build_style_sheet(normalized))
    settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    settings.setValue("font_sizes", normalized)
    return normalized


LOG_COLORS = {
    "ok": QColor("#12855a"),
    "warn": QColor("#c47b00"),
    "error": QColor("#c0392b"),
    "info": QColor("#35465e"),
}


def append_log(view: QPlainTextEdit, level: str, message: str) -> None:
    """向只读日志控件追加一行带颜色与级别前缀的日志。"""
    cursor = view.textCursor()
    cursor.movePosition(QTextCursor.End)
    fmt = QTextCharFormat()
    fmt.setForeground(LOG_COLORS.get(level, LOG_COLORS["info"]))
    if level in ("ok", "error"):
        fmt.setFontWeight(QFont.Bold)
    cursor.setCharFormat(fmt)
    cursor.insertText(f"[{level.upper()}] {message}\n")
    view.setTextCursor(cursor)
    view.ensureCursorVisible()
