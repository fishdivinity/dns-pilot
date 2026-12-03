"""后台线程：把一段耗时函数挪出主线程，用信号把结果交回界面。"""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from ..providers.base import ErrorText, ProviderError


class Worker(QThread):
    """把一段耗时函数挪到子线程执行，用信号把结果交回主线程。

    func 的签名固定为 func(log, progress)：log(str) 追加一行日志，
    progress(当前, 总数) 推进进度条。界面侧只连四个信号，不直接碰线程对象，
    这样所有窗口操作都留在主线程，避免跨线程改控件。
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(object)
    log = pyqtSignal(str)
    progress = pyqtSignal(int, int)

    def __init__(self, func, parent=None):
        super().__init__(parent)
        self._func = func

    def run(self) -> None:
        # 子线程里抛出的异常不会自动冒到界面上，必须先转成信号；否则线程静默退出，
        # 用户只看到按钮变灰却没有任何提示。
        try:
            result = self._func(self.log.emit, self.progress.emit)
        except ProviderError as exc:
            # 云厂商错误：摘要给人看，原文留给错误框的「详情」
            self.failed.emit(ErrorText(exc.friendly(), exc.detail()))
        except Exception as exc:
            self.failed.emit(ErrorText(f"{type(exc).__name__}: {exc}"))
        else:
            self.done.emit(result)
