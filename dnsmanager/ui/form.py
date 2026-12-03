"""对话框与页面共用的表单几何与文字样式。

各对话框原来各自设了不同的最小宽度、字段又全部拉满，于是同一个程序里
「账号」对话框的输入框 420px 宽、「记录」对话框 300px 宽，看起来像两个软件。
这里把几条规则集中定义，界面只引用常量：

  · 标签列右对齐、固定宽度，文字不会把输入框往右顶；
  · 字段列给固定宽度，不随对话框变宽而拉伸——输入框长得像一条跑道最难用；
  · 行距、组间距统一；
  · 对话框宽度按内容算，不再写死 setMinimumWidth。

文字颜色不在这里定：灰色提示、状态色都由 style.qss 按 objectName / state 决定，
这里只负责「这是哪一类文字」。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFormLayout, QLabel, QWidget

# 标签列与字段列
LABEL_WIDTH = 92
FIELD_WIDTH = 320
# 下拉框要放下「跟随系统（默认应用模式）」这类最长的选项，比普通字段再宽一点
COMBO_WIDTH = 240
# 跨两列的长文本（说明、提示）用这个宽度，和表单整体对齐
TOTAL_WIDTH = LABEL_WIDTH + 14 + FIELD_WIDTH

# 行间距 / 组间距
ROW_SPACING = 10
SECTION_SPACING = 14
DIALOG_MARGIN = 22


def make_form() -> QFormLayout:
    """右对齐标签、字段不拉伸的两列表单。"""
    form = QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(ROW_SPACING)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    # 关键：字段按自身 sizeHint 排布，而不是把剩余宽度平均分给它们
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    return form


def fixed(widget: QWidget, width: int = FIELD_WIDTH) -> QWidget:
    """给字段一个固定宽度；返回同一个控件，方便链式写。"""
    widget.setFixedWidth(width)
    return widget


def hint_label(text: str) -> QLabel:
    """次要说明文字：灰色、自动换行、可选中复制。"""
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def title_label(text: str) -> QLabel:
    """页面标题：整个界面只有每页开头那一行用。"""
    label = QLabel(text)
    label.setObjectName("title")
    return label


def section_label(text: str) -> QLabel:
    """小节标题：比正文小一号、加粗，和上方内容拉开距离。"""
    label = QLabel(text)
    label.setObjectName("section")
    return label
