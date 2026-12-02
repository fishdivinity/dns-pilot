"""外观主题：跟随 Windows「默认应用模式」，也可手动锁定浅色 / 深色。"""

from __future__ import annotations

import os

THEME_OPTIONS = [
    ("auto", "跟随系统（默认应用模式）"),
    ("light", "浅色"),
    ("dark", "深色"),
]
THEME_LABELS = dict(THEME_OPTIONS)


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


def load_qss() -> str:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "style.qss")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except Exception:
        return ""


def apply_theme(app, setting: str) -> str:
    """把主题应用到 QApplication，返回实际使用的 light/dark。"""
    mode = resolve_mode(setting)
    try:
        app.setStyle("Fusion")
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
    app.setStyleSheet((base or "") + "\n" + load_qss())
    return mode
