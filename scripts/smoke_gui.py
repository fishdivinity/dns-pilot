"""一次性冒烟测试：在没有显示器的环境下把界面真正建出来。

覆盖三件事：
  1. 启动期的 NameError / 缺导入——这类错误只有真去构造窗口才会暴露；
  2. 中英两种语言都能建完——翻译表漏一条键、占位符对不上会在这里直接炸；
  3. 换语言时「重建窗口 + 搬运状态」这条路能走通。

用法（PowerShell）：
    $env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_gui.py
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

import cloud_dns_manager as app_module  # noqa: E402
from dnsmanager import i18n  # noqa: E402
from dnsmanager.config import load_config  # noqa: E402
from dnsmanager.theme import apply_theme  # noqa: E402


def build(app: QApplication, language: str) -> str:
    i18n.set_language(language)
    window = app_module.MainWindow()
    window.show()

    # 顺带把各对话框建一次：它们的构造里最容易漏 import 或漏翻译
    app_module.AboutDialog(window)
    app_module.AccountDialog(window)
    app_module.RecordDialog(window, "example.com")
    app_module.SettingsDialog(window, "C:/tmp/config.json", "auto", language)
    title = window.windowTitle()
    window.close()
    window.deleteLater()
    app.processEvents()
    return title


def switch_language(app: QApplication) -> tuple[str, str]:
    """走一遍「保存语言 → 重建窗口 → 搬运状态」的路径。"""
    i18n.set_language("zh")
    old = app_module.MainWindow()
    old.show()
    i18n.set_language("en")
    fresh = app_module.MainWindow()
    fresh._adopt_state(old)
    fresh.show()
    app.processEvents()
    titles = (old.windowTitle(), fresh.windowTitle())
    old.close()
    fresh.close()
    old.deleteLater()
    fresh.deleteLater()
    app.processEvents()
    return titles


def main() -> int:
    # CI 的控制台可能不是 UTF-8（Windows runner 默认 cp1252），
    # 直接打印中文窗口标题会抛 UnicodeEncodeError，把一次成功的冒烟变成失败。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # QApplication 必须在整个脚本生命周期内保持被引用：放在 build() 里的话，
    # 函数一返回它就被回收，下一次建控件会直接 "Must construct a QApplication"。
    app = QApplication(sys.argv)
    apply_theme(app, load_config().get("theme", "auto"))

    for language in ("zh", "en"):
        print(f"smoke ok [{language}]:", build(app, language))

    before, after = switch_language(app)
    if before == after:
        print(f"language switch did not change the window title: {before!r}", file=sys.stderr)
        return 1
    print("language switch ok:", before, "->", after)
    return 0


if __name__ == "__main__":
    sys.exit(main())
