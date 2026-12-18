"""外观主题：跟随 Windows「默认应用模式」，也可手动锁定浅色 / 深色。"""

from __future__ import annotations

import contextlib
import os

from PyQt6.QtWidgets import QProxyStyle, QStyle

THEME_OPTIONS = [
    ("auto", "跟随系统（默认应用模式）"),
    ("light", "浅色"),
    ("dark", "深色"),
]

# 界面语义色：Python 侧（表格文字）直接引用，qss 侧用 %OK% 这类占位符在
# load_qss() 里替换——同一个颜色只有这一处定义，改主题不用两头对照。
MUTED = "#8a8f98"
OK = "#1f9d55"
WARN = "#b7791f"
DANGER = "#c92a2a"
DONE = "#0b7285"

# 表格线：表头分隔线、单元格网格线、外框共用同一个颜色，避免同一条边界上出现
# 「表头白、行内灰」两种线。深浅色各给一个，浅色下别太黑、深色下别太亮。
LINES = {"light": "#cfd1d4", "dark": "#4a4d51"}


def windows_app_light() -> bool | None:
    """读 Windows 的「默认应用模式」：AppsUseLightTheme=1 为浅色。

    注意不是 SystemUsesLightTheme（那个控制任务栏/开始菜单的「Windows 模式」）。
    """
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            key.Close()
        return bool(value)
    except Exception:
        return None


def system_light() -> bool:
    value = windows_app_light()
    if value is not None:
        return value
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication
        scheme = QApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Light:
            return True
        if scheme == Qt.ColorScheme.Dark:
            return False
    except Exception:
        pass
    return True


def resolve_mode(setting: str) -> str:
    if setting in ("light", "dark"):
        return setting
    return "light" if system_light() else "dark"


def load_qss(mode: str = "light") -> str:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "style.qss")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except Exception:
        return ""
    tokens = {"%MUTED%": MUTED, "%OK%": OK, "%WARN%": WARN,
              "%DANGER%": DANGER, "%DONE%": DONE,
              "%LINE%": LINES.get(mode, LINES["light"])}
    for token, value in tokens.items():
        text = text.replace(token, value)
    return text


# 链接颜色按主题给：qdarktheme 不动 palette 的 Link，默认深蓝在深色背景上几乎看不见
LINK_COLORS = {"light": "#0078d4", "dark": "#8ab4f7"}


class _TipStyle(QProxyStyle):
    """悬停提示的节奏：Qt 默认要停约 700ms 才弹，看长值像没反应。

    提示内容怎么折行见 ui/widgets.wrap_tooltip；这里只管多久出来、换到下一个控件
    要不要重新等。Fusion 仍然是底座，别的行为一概不动。
    """

    WAKE_UP_MS = 250
    FALL_ASLEEP_MS = 120

    def styleHint(self, hint, option=None, widget=None, returnData=None) -> int:
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return self.WAKE_UP_MS
        if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return self.FALL_ASLEEP_MS
        return super().styleHint(hint, option, widget, returnData)


def _set_link_palette(app, mode: str) -> None:
    from PyQt6.QtGui import QColor, QPalette

    palette = app.palette()
    link = QColor(LINK_COLORS[mode])
    palette.setColor(QPalette.ColorRole.Link, link)
    palette.setColor(QPalette.ColorRole.LinkVisited, link)
    app.setPalette(palette)


def apply_theme(app, setting: str) -> str:
    """把主题应用到 QApplication，返回实际使用的 light/dark。"""
    mode = resolve_mode(setting)
    try:
        app.setStyle("Fusion")
        app.setStyle(_TipStyle("Fusion"))
        app.setPalette(app.style().standardPalette())
    except Exception:
        pass

    base = ""
    try:
        import qdarktheme
        if hasattr(qdarktheme, "setup_theme"):
            qdarktheme.setup_theme(mode)
            base = app.styleSheet()
        else:
            base = qdarktheme.load_stylesheet(mode)
    except Exception:
        base = ""
    with contextlib.suppress(Exception):
        _set_link_palette(app, mode)
    app.setStyleSheet((base or "") + "\n" + load_qss(mode))
    return mode
