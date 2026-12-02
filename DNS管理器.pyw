# -*- coding: utf-8 -*-
"""无控制台启动器：双击本文件即可打开界面，不弹终端窗口。

真正的实现是 cloud_dns_manager.py 与 dnsmanager 包；这里只负责：
1. 把项目目录加入 sys.path 后导入并启动；
2. 依赖缺失或启动异常时用 Windows 弹窗提示——pythonw 没有控制台，否则错误会被吞掉。
"""

import os
import sys
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _alert(title: str, message: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
    except Exception:
        pass


def main() -> None:
    os.chdir(BASE_DIR)
    sys.path.insert(0, BASE_DIR)

    # i18n 在 dnsmanager 包里，得先把项目目录放进 sys.path 才能导入
    from dnsmanager.i18n import t

    def hook(exc_type, exc_value, exc_tb):
        _alert(t("云 DNS 管理器 - 运行出错"),
               "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))

    sys.excepthook = hook

    try:
        import cloud_dns_manager as app
        app.main()
    except SystemExit as exc:
        if exc.code not in (0, None):
            _alert(t("云 DNS 管理器 - 启动失败"), str(exc.code))
    except BaseException:
        _alert(t("云 DNS 管理器 - 启动失败"), traceback.format_exc())


if __name__ == "__main__":
    main()
