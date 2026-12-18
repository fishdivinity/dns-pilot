"""界面里反复出现的小构件：图标、表格、单元格、日志与状态文字。

对话框和三个页面共用这里的同一套实现，同类控件不再各写一份（也就不会
出现「这个提示偏灰、那个提示另一个灰」）。颜色只在 theme.py 定义。
"""

from __future__ import annotations

import os
import sys
import time

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QBrush, QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from .. import theme
from ..i18n import t

# 计划表里按动作 / 结果给文字上色；颜色只在 theme.py 里定义
COLOR_ADD = QColor(theme.OK)
COLOR_UPDATE = QColor(theme.WARN)
COLOR_SKIP = QColor(theme.MUTED)
COLOR_DONE = QColor(theme.DONE)
COLOR_FAIL = QColor(theme.DANGER)


def asset_path(name: str) -> str:
    """附带资源（图标）的位置：打包后从 _MEIPASS 读，源码运行从仓库根读。"""
    packed = getattr(sys, "_MEIPASS", None)
    base = packed or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "assets", name)


def app_icon() -> QIcon:
    """窗口与任务栏图标；资源缺失时返回空图标，不影响启动。"""
    for name in ("icon.ico", "icon-256.png"):
        path = asset_path(name)
        if os.path.exists(path):
            return QIcon(path)
    return QIcon()


def ui_icon(name: str) -> QIcon:
    """界面里的小图标：PNG 由 scripts/build_icon.py 从 lucide 的 SVG 生成。

    每个名字给 16 与 32 两张，32 那张标 2 倍缩放比，高分屏下才不会糊；
    文件缺失时返回空图标，按钮仍在，只是看不见图案。
    """
    icon = QIcon()
    for size, ratio in ((16, 1), (32, 2)):
        pixmap = QPixmap(asset_path(os.path.join("icons", f"{name}-{size}.png")))
        if pixmap.isNull():
            continue
        pixmap.setDevicePixelRatio(ratio)
        icon.addPixmap(pixmap)
    return icon


def set_state(widget: QWidget, state: str) -> None:
    """给控件挂语义状态（muted / ok / warn / danger），颜色由 style.qss 决定。

    改动态属性不会自动重算样式，必须 unpolish + polish 一次；状态没变时跳过，
    否则每刷新一行状态文字都要重排一次样式。
    """
    if widget.property("state") == state:
        return
    widget.setProperty("state", state)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class StatusLabel(QLabel):
    """一行状态文字：存的是「翻译键 + 参数」，不是渲染好的句子。

    换语言会重建整套窗口。若把旧窗口里渲染好的文字抄进新窗口，那条提示就停在
    上一种语言；这里把描述带过去，由新窗口按当前语言重算。
    """

    def __init__(self, key: str, params: dict | None = None, state: str = "") -> None:
        super().__init__()
        self.set_status(key, params, state)

    def set_status(self, key: str, params: dict | None = None, state: str = "") -> None:
        self._key = key
        self._params = dict(params or {})
        self.setText(t(key, **self._params))
        set_state(self, state)

    def adopt(self, other: StatusLabel) -> None:
        """照另一个状态文字的描述重渲染：同一个状态，用当前语言重新说一遍。"""
        self.set_status(other._key, other._params, str(other.property("state") or ""))


def make_table(headers: list[str], widths: list[int], stretch_col: int = -1) -> QTableWidget:
    """建一张只读表：整行选中、交替底色、隐藏行号。

    stretch_col 指定哪一列吃掉窗口多余宽度（通常是「记录值」这种最长的列），
    其余列给固定宽度，避免一列长值把表格撑到看不见别的列。
    """
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(26)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    for index, width in enumerate(widths):
        table.setColumnWidth(index, width)
    if 0 <= stretch_col < len(widths):
        header.setSectionResizeMode(stretch_col, QHeaderView.ResizeMode.Stretch)
    table.setWordWrap(False)
    return table


def cell(text: str, color: QColor | None = None, center: bool = False) -> QTableWidgetItem:
    """造一个不可编辑的单元格；color 用来区分新增/覆盖/跳过与成功/失败。"""
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if color is not None:
        item.setForeground(QBrush(color))
    if center:
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def ref_text(ref, counts) -> str:
    """域名下拉框里的一项怎么写。

    同名域名挂在多个账号下时必须带上账号名，否则下拉框里两条一模一样，
    用户没法看出哪条指向哪个账号。
    """
    if counts.get(ref.domain, 0) > 1:
        return t("{domain}（{account}）", domain=ref.domain, account=t(ref.account_label))
    return ref.domain


def append_log(pane: QPlainTextEdit | None, text: str) -> None:
    """往日志面板追加一行（带时间戳）并滚到底部；面板还没建好时静默跳过。"""
    if pane is None:
        return
    pane.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")
    pane.verticalScrollBar().setValue(pane.verticalScrollBar().maximum())


def break_long_words(text: str, width: int = 40) -> str:
    """在没有空格的长串（签名、URL）里插零宽空格，标签才会往下换行。"""
    words = []
    for word in str(text).split(" "):
        if len(word) > width:
            word = "\u200b".join(word[i:i + width] for i in range(0, len(word), width))
        words.append(word)
    return " ".join(words)


def wrap_tooltip(text: str, width: int = 64) -> str:
    """把长文本折成多行再当悬停提示：纯文本提示框自己不会换行。

    一行到底的提示框碰到长异常原文、签名串会横向拉出屏幕，左侧永远看不见。
    这里按固定宽度硬折行（没有空格的串也断），提示框就固定在屏幕里；接近右边缘
    时 QToolTip 会自己翻到光标左侧。
    """
    lines: list[str] = []
    for paragraph in str(text or "").splitlines() or [""]:
        line = ""
        for word in paragraph.split(" "):
            chunks = [word[i:i + width] for i in range(0, len(word), width)] or [""]
            for chunk in chunks:
                if not line:
                    line = chunk
                elif len(line) + 1 + len(chunk) <= width:
                    line += " " + chunk
                else:
                    lines.append(line)
                    line = chunk
        lines.append(line)
    return "\n".join(lines)


def icon_button(tooltip: str, icon: QIcon) -> QPushButton:
    """24×24 的纯图标按钮（如「复制完整域名」），样式由 QPushButton#icon 决定。"""
    button = QPushButton()
    button.setObjectName("icon")
    button.setIcon(icon)
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(24, 24)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    return button
