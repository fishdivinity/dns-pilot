"""各个对话框：错误提示、解析记录、账号、设置与关于。

从主程序拆出来后只负责收集输入、展示结果：网络请求交给 worker，配置读写交给
config。颜色不在这里写死——灰色说明用 form.hint_label，状态文字用
widgets.set_state 挂 state，图标按钮用 widgets.icon_button，其余交给
style.qss 按 objectName / state 决定。
"""

from __future__ import annotations

import ipaddress
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlparse

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from .. import __author__, __license__, __url__, __version__
from ..checkrules import (
    BUILTIN_RESOLVERS,
    RESOLVERS,
    Resolver,
    ResolverSettings,
    canonical_line,
    recommend_resolvers,
)
from ..config import APP_TITLE, app_dir, appdata_dir, config_path
from ..dnscheck import CheckResult, Report
from ..i18n import LANGUAGES, t
from ..models import (
    LINE_LABELS,
    RECORD_TYPES,
    TTL_CHOICES,
    Account,
    DNSRecord,
    fmt_line,
)
from ..providers import PROVIDER_LABELS, make_provider
from ..theme import THEME_OPTIONS
from .form import (
    COMBO_WIDTH,
    DIALOG_MARGIN,
    FIELD_WIDTH,
    SECTION_SPACING,
    TOTAL_WIDTH,
    fixed,
    hint_label,
    make_form,
    section_label,
    title_label,
)
from .widgets import (
    COLOR_ADD,
    COLOR_FAIL,
    COLOR_SKIP,
    COLOR_UPDATE,
    break_long_words,
    cell,
    icon_button,
    make_table,
    set_state,
    ui_icon,
    wrap_tooltip,
)
from .worker import Worker

# 账号「测试连接」用的超时：只试一次，比正式操作的 20 秒 × 3 次短得多
TEST_TIMEOUT = 8

# 对话框里临时起的线程（测试连接、重新校验）可能在对话框关掉之后才返回，
# 这里拿住引用，等它自己结束再放手，避免半路被回收
_DIALOG_WORKERS: set[Worker] = set()


def _start_background_worker(worker: Worker) -> None:
    """起一个不挂在对话框上的线程，跑完自己释放。"""
    worker.finished.connect(worker.deleteLater)
    _DIALOG_WORKERS.add(worker)
    worker.finished.connect(lambda: _DIALOG_WORKERS.discard(worker))
    worker.start()


class ErrorDialog(QDialog):
    """错误提示：一句结论 + 收起来的原文。

    厂商原文经常是几百字符、没有空格的签名串，直接塞进消息框会把窗口撑成又宽
    又截断的一条。这里结论固定宽度、用高度换宽度，原文放进可滚动、可复制的区域。
    """

    TEXT_WIDTH = 460

    def __init__(self, parent, title: str, summary: str, detail: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._detail = detail

        icon = QLabel()
        # 图标按当前屏幕的缩放比取，150% 下才不会把 28px 的小图放大到发糊
        screen = self.screen()
        ratio = screen.devicePixelRatio() if screen is not None else 1.0
        icon.setPixmap(self.style().standardIcon(
            QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(QSize(28, 28), ratio))
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)

        text = QLabel(break_long_words(summary))
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # 有详情时按固定宽度排版；没有详情就按内容收窄，别让一句话撑出一个空荡荡的宽框
        width = self.TEXT_WIDTH
        if not detail:
            width = min(width, max(240, text.fontMetrics().horizontalAdvance(text.text()) + 6))
        text.setFixedWidth(width)

        self.detail_edit = QPlainTextEdit(detail)
        self.detail_edit.setReadOnly(True)
        self.detail_edit.setFixedWidth(width)
        self.detail_edit.setFixedHeight(140)
        # 只读区域不该一展开就抢焦点、泛蓝框；点一下仍可选中和滚动
        self.detail_edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        # 灰底、等宽的原文区域由 style.qss 的 QPlainTextEdit#detail 给
        self.detail_edit.setObjectName("detail")
        self.detail_edit.setVisible(False)

        # 详情跟摘要同一起始边，不要缩到图标左边去
        content = QVBoxLayout()
        content.setSpacing(10)
        content.addWidget(text)
        content.addWidget(self.detail_edit)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        if detail:
            self.toggle_button = QPushButton(t("详情"))
            self.toggle_button.setObjectName("ghost")
            self.toggle_button.setCheckable(True)
            self.toggle_button.toggled.connect(self._show_detail)
            self.copy_button = QPushButton(t("复制详情"))
            self.copy_button.setObjectName("ghost")
            self.copy_button.clicked.connect(self._copy_detail)
            buttons.addWidget(self.toggle_button)
            buttons.addWidget(self.copy_button)
            self._copy_reset = QTimer(self)
            self._copy_reset.setSingleShot(True)
            self._copy_reset.setInterval(1200)
            self._copy_reset.timeout.connect(lambda: self.copy_button.setText(t("复制详情")))
        close_button = QPushButton(t("关闭"))
        close_button.setObjectName("primary")
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)

        body = QHBoxLayout()
        body.setSpacing(14)
        body.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(content, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addLayout(body)
        layout.addLayout(buttons)

    def _show_detail(self, shown: bool) -> None:
        self.detail_edit.setVisible(shown)
        self.toggle_button.setText(t("收起详情") if shown else t("详情"))
        # 先让布局按新的可见性算一遍，再按 sizeHint 缩回去；
        # 直接 adjustSize() 用的是隐藏前的旧尺寸，收回详情后窗口不会变矮
        self.layout().activate()
        self.adjustSize()

    def _copy_detail(self) -> None:
        QApplication.clipboard().setText(self._detail)
        self.copy_button.setText(t("已复制"))
        self._copy_reset.start()


def show_error(parent, title: str, summary: str, detail: str = "") -> None:
    """错误统一走这里：摘要说清楚，排查原文收进「详情」。"""
    ErrorDialog(parent, title, summary, detail).exec()


# ---------------------------------------------------------------------------
# 解析校验结果
# ---------------------------------------------------------------------------
_STATUS_TEXT = {
    "ok": "生效",
    "proxied": "已代理",
    "mismatch": "不符",
    "missing": "无记录",
    "error": "查询失败",
    "paused": "已暂停",
    "pending": "等待查询",
    "warn": "提示",
    "bad": "问题",
}
_STATUS_COLOR = {
    "ok": COLOR_ADD,
    "proxied": COLOR_UPDATE,
    "mismatch": COLOR_FAIL,
    "missing": COLOR_UPDATE,
    "error": COLOR_SKIP,
    "paused": COLOR_SKIP,
    "pending": COLOR_SKIP,
    "warn": COLOR_UPDATE,
    "bad": COLOR_FAIL,
}
# 点状态列排序时按「越严重越靠前」排，而不是按翻译后的文字比大小
_STATUS_ORDER = {"bad": 0, "error": 1, "mismatch": 2, "missing": 3,
                 "warn": 4, "paused": 5, "proxied": 6, "pending": 7, "ok": 8}


@dataclass
class _Slot:
    """表格里的一行：一条记录 × 一个解析器，或者一条离线检查。"""

    uid: int
    record: DNSRecord
    resolver: Resolver | None = None
    result: CheckResult | None = None


class VerifyDialog(QDialog):
    """解析校验结果：每条记录在每个公共解析器上分别查到了什么。

    窗口先弹出来、表格先摆满「等待查询」，查到一条填一条——批量时几十条记录全查
    完要好几秒，等齐了再弹，用户会以为程序卡住了。

    汇总不写「通过 / 失败」两个词。刚改完记录时缓存里还是旧值，那不是故障；
    反过来，返回值跟记录不一样也不一定是配错了——线路、CNAME 展开都可能让它
    看起来「不一致」。所以只说现状，以及下一步该看哪里。
    """

    WIDTH = 820
    # 排序状态下每条结果都要挪行，合并这么久的多次结果再一次重画
    RENDER_DELAY_MS = 80

    # 工作线程里查到一条就发一次；Qt 会把它排到界面线程执行，控件只在主线程碰
    row_ready = pyqtSignal(object)
    progress_ready = pyqtSignal(int, int)

    def __init__(self, parent, records: list[DNSRecord],
                 run: Callable[[Callable[[CheckResult], None],
                                Callable[[int, int], None],
                                threading.Event], Report],
                 resolvers=RESOLVERS):
        super().__init__(parent)
        self.records = records
        self.resolvers = tuple(resolvers)
        self._run = run
        self.report: Report | None = None
        self._worker: Worker | None = None
        self._cancel = threading.Event()
        # 表格的数据比控件活得久：排序、重画都从这份 slot 列表重建，控件只是投影
        self._slots: list[_Slot] = []
        # 当前表格顺序（合并后的记录仍按行展开成一条条 slot），复制结果用它
        self._rows: list[_Slot] = []
        self._pending: dict[tuple[int, str], _Slot] = {}
        self._row_of: dict[int, int] = {}
        self._uid = 0
        self._sort_col = -1          # -1 表示不排序，按「记录 → 解析器」的固定顺序
        self._sort_asc = True
        self._dirty = False
        self.setWindowTitle(t("解析校验"))

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setFixedWidth(self.WIDTH)
        self.summary.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        # 图例与 NS：灰字、只在有话说时出现。NS 只有在结论不对时才有解释力；
        # 运营商解析器只要在列里就必须先解释灰字，否则用户不知道那几行为什么不算数。
        self.note = hint_label("")
        self.note.setWordWrap(True)
        self.note.setFixedWidth(self.WIDTH)
        self.note.setVisible(False)

        # 推荐补测：按所选记录的线路提示没在本次清单里的内置解析器，点按钮才加进本次校验。
        self._suggested: list[Resolver] = []
        self.suggest_label = hint_label("")
        self.suggest_button = QPushButton(t("补测这些"))
        self.suggest_button.clicked.connect(self._add_suggested)
        self.suggest_bar = QWidget()
        suggest_layout = QHBoxLayout(self.suggest_bar)
        suggest_layout.setContentsMargins(0, 0, 0, 0)
        suggest_layout.setSpacing(10)
        suggest_layout.addWidget(self.suggest_label, 1)
        suggest_layout.addWidget(self.suggest_button, 0, Qt.AlignmentFlag.AlignTop)
        self.suggest_bar.setVisible(False)

        self.table = make_table(
            [t("记录"), t("类型"), t("解析器"), t("状态"), t("返回的值"), "TTL"],
            [190, 55, 175, 75, 300, 55], stretch_col=4)
        header = self.table.horizontalHeader()
        # 一开始是不排序的（「记录 → 解析器」的固定顺序），所以先不显示排序箭头
        header.setSortIndicatorShown(False)
        header.setToolTip(t("点击列标题排序，再点一次切换升序/降序"))
        header.sectionClicked.connect(self._on_header_clicked)

        self.recheck_button = QPushButton(t("重新校验"))
        self.recheck_button.clicked.connect(self.start)
        self.copy_button = QPushButton(t("复制结果"))
        self.copy_button.setObjectName("ghost")
        self.copy_button.clicked.connect(self._copy_result)
        self._copy_reset = QTimer(self)
        self._copy_reset.setSingleShot(True)
        self._copy_reset.setInterval(1200)
        self._copy_reset.timeout.connect(lambda: self.copy_button.setText(t("复制结果")))
        close_button = QPushButton(t("关闭"))
        close_button.setObjectName("primary")
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addWidget(self.recheck_button)
        footer.addStretch(1)
        footer.addWidget(self.copy_button)
        footer.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addWidget(self.summary)
        layout.addWidget(self.note)
        layout.addWidget(self.suggest_bar)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

        self.row_ready.connect(self._on_row)
        self.progress_ready.connect(self._on_progress)
        self.finished.connect(self._cancel_work)

        # 排序状态下每条结果都要挪行；合并 80ms 内的多条，别让整表一秒重画十几遍
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(self.RENDER_DELAY_MS)
        self._render_timer.timeout.connect(self._flush_render)

    # -- 查询 --------------------------------------------------------------
    def _cancel_work(self, *_args: object) -> None:
        """对话框关掉后通知后台任务停手：已排队的查询不再发出。"""
        self._cancel.set()

    def start(self) -> None:
        """先摆满「等待查询」的行再起线程；重新校验走同一条路。"""
        if self._worker is not None and self._worker.isRunning():
            return
        self._cancel = threading.Event()
        self.recheck_button.setEnabled(False)
        self._slots.clear()
        self._rows.clear()
        self._pending.clear()
        self._row_of.clear()
        self._dirty = False
        self._uid = 0
        for record in self.records:
            for resolver in self.resolvers:
                self._uid += 1
                slot = _Slot(self._uid, record, resolver)
                self._slots.append(slot)
                self._pending[(id(record), resolver.address)] = slot
        self._render()
        self.note.setVisible(False)
        self.note.setText("")
        self._suggested = []
        self.suggest_bar.setVisible(False)
        self.summary.setText(t("正在查询…（{done}/{total}）", done=0, total=len(self._slots)))
        set_state(self.summary, "muted")

        def job(_log, _progress):
            return self._run(self.row_ready.emit, self.progress_ready.emit, self._cancel)

        worker = Worker(job)
        worker.done.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        _start_background_worker(worker)

    def _on_row(self, item: CheckResult) -> None:
        slot = self._slot_for(item)
        slot.result = item
        row = self._row_of.get(slot.uid)
        if self._sort_col < 0 and row is not None:
            # 记录列是合并的、每一行早就在表里，这里只重画这条结果自己的几个格子
            self._paint_slot(row, slot)
            return
        # 排序状态下顺序会变，离线检查还会给某条记录新增一行，交给整表重画
        self._dirty = True
        self._render_timer.start()

    def _slot_for(self, item: CheckResult) -> _Slot:
        """按「记录 + 解析器」找预建的 slot；离线检查没有分析器，现攒一个。"""
        if item.resolver is not None:
            slot = self._pending.pop((id(item.record), item.resolver.address), None)
            if slot is not None:
                return slot
        self._uid += 1
        slot = _Slot(self._uid, item.record, item.resolver)
        self._slots.append(slot)
        return slot

    def _on_progress(self, done: int, total: int) -> None:
        self.summary.setText(t("正在查询…（{done}/{total}）", done=done, total=total))

    def _on_finished(self, report: Report) -> None:
        self._worker = None
        self.recheck_button.setEnabled(True)
        if self._cancel.is_set():
            return
        self.report = report
        self._dirty = False
        self._render()
        text, state = self._summary(report)
        self.summary.setText(text)
        set_state(self.summary, state)
        note = self._note_text(report, state)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self._update_suggestions()

    def _on_failed(self, message) -> None:
        self._worker = None
        self.recheck_button.setEnabled(True)
        if self._cancel.is_set():
            return
        self.summary.setText(t("校验失败"))
        set_state(self.summary, "danger")
        # 对话框已经关掉时结果没人看，别再弹一个盖在别处的框
        if self.isVisible():
            show_error(self, t("校验失败"), str(message), getattr(message, "detail", ""))

    # -- 结论 --------------------------------------------------------------
    def _summary(self, report: Report) -> tuple[str, str]:
        text, state = self._verdict_text(report)
        if report.rules:
            text += "\n" + t("另有 {count} 处配置问题，见表格「配置检查」行。",
                             count=len(report.rules))
            if state == "ok":
                # 解析都通了，但配置有隐患，不能给一个绿灯让用户以为万事大吉
                state = "warn"
        return text, state

    def _note_text(self, report: Report, state: str) -> str:
        """结论下面的灰字：先解释灰字解析器，再提醒 NS 位置。"""
        parts = []
        if any(resolver.reference for resolver in self.resolvers):
            parts.append(t("灰字的解析器是运营商 DNS（省级部署、会劫持不存在的域名），"
                           "结果只作参考，不计入上面的结论。"))
        if report.nameservers and state != "ok":
            parts.append(t("域名 NS：{servers}。若这些 NS 不属于该服务商，改记录不会生效。",
                           servers="、".join(report.nameservers)))
        if any(item.status == "proxied" for item in report.results):
            parts.append(t("「已代理」的记录开启了 Cloudflare 代理，返回的是边缘地址，"
                           "不与记录里填的源站值比对。"))
        return "\n".join(parts)

    def _update_suggestions(self) -> None:
        """按所选记录的线路，提示这次没测到的内置解析器；只给建议，不自动改清单。"""
        lines = list(dict.fromkeys(canonical_line(record.line) for record in self.records))
        suggested = recommend_resolvers(lines, self.resolvers)
        self._suggested = suggested
        known_lines = ({resolver.line for resolver in BUILTIN_RESOLVERS}
                       | {resolver.line for resolver in self.resolvers}
                       | {resolver.line for resolver in suggested})
        missing = [line for line in lines if line not in known_lines and line != "默认"]
        parts = []
        if suggested:
            parts.append(t("建议补测：{names}",
                           names="、".join(t(resolver.label) for resolver in suggested)))
        if missing:
            parts.append(t("所选记录的「{lines}」线路没有对应解析器，可在设置里添加自定义解析器。",
                           lines="、".join(t(line) for line in missing)))
        text = "\n".join(parts)
        self.suggest_label.setText(text)
        self.suggest_button.setVisible(bool(suggested))
        self.suggest_bar.setVisible(bool(text))

    def _add_suggested(self) -> None:
        """把建议的解析器加进本次校验（不改设置），然后重新查一遍。"""
        if not self._suggested:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        existing = {resolver.address for resolver in self.resolvers}
        additions = tuple(resolver for resolver in self._suggested
                          if resolver.address not in existing)
        if not additions:
            return
        self.resolvers = self.resolvers + additions
        self.start()

    def _verdict_text(self, report: Report) -> tuple[str, str]:
        """一句话结论 + 状态色；顺序按「越严重越先说」。"""
        counts = report.counts()
        total = len(report.records)
        ok = counts.get("ok", 0)
        paused = counts.get("paused", 0)
        error = counts.get("error", 0)
        proxied = sum(1 for item in report.results
                      if item.status == "proxied"
                      and (item.resolver is None or not item.resolver.reference))
        if counts.get("ok") == total:
            if proxied:
                if report.failed_queries:
                    return t("解析正常：{total} 条记录都能解析（其中 {proxied} 条解析器结果"
                             "来自已代理记录，未比对源站值；{failed} 次查询没响应）。",
                             total=total, proxied=proxied,
                             failed=report.failed_queries), "ok"
                return t("解析正常：{total} 条记录都能解析（其中 {proxied} 条解析器结果"
                         "来自已代理记录，未比对源站值）。",
                         total=total, proxied=proxied), "ok"
            # 有解析器没回话时要说一声：结论只覆盖答应过的那几个
            if report.failed_queries:
                return t("解析正常：{total} 条记录都查到了期望的值（{failed} 次查询没响应）。",
                         total=total, failed=report.failed_queries), "ok"
            return t("解析正常：{total} 条记录都查到了期望的值。", total=total), "ok"
        if ok and ok + paused == total:
            if proxied:
                if report.failed_queries:
                    return t("解析正常：{ok} 条记录通过校验，另有 {paused} 条已暂停"
                             "（其中 {proxied} 条解析器结果来自已代理记录，未比对源站值；"
                             "{failed} 次查询没响应）。",
                             ok=ok, paused=paused, proxied=proxied,
                             failed=report.failed_queries), "ok"
                return t("解析正常：{ok} 条记录通过校验，另有 {paused} 条已暂停"
                         "（其中 {proxied} 条解析器结果来自已代理记录，未比对源站值）。",
                         ok=ok, paused=paused, proxied=proxied), "ok"
            # 暂停不是解析不一致，不能跟着落到下面的旧缓存警告
            if report.failed_queries:
                return t("解析正常：{ok} 条记录查到了期望的值，另有 {paused} 条已暂停"
                         "（{failed} 次查询没响应）。",
                         ok=ok, paused=paused, failed=report.failed_queries), "ok"
            return t("解析正常：{ok} 条记录查到了期望的值，另有 {paused} 条已暂停。",
                     ok=ok, paused=paused), "ok"
        if error == total:
            return t("查询失败：{total} 条记录都没拿到回答或可用结果，请展开表格查看原因。",
                     total=total), "danger"
        if paused == total:
            return t("选中的记录都已暂停，解析不出来是正常的。"), "muted"
        if counts.get("missing"):
            return t("有 {count} 条记录查不到。若域名 NS 不在这个服务商，写入不会生效。",
                     count=counts["missing"]), "danger"
        if counts.get("mismatch"):
            return t("有 {count} 条记录的返回值与记录不一致，常被同名的其它记录或线路覆盖。",
                     count=counts["mismatch"]), "danger"
        if error:
            return t("有 {count} 条记录没拿到回答或可用结果，请展开表格查看原因。",
                     count=error), "danger"
        # 不写「已生效 x/y 条」：这里数的是「整条记录在每个解析器上都对」的记录数，
        # 表格里却是一行一个解析器，两个数对不上会让人以为工具在瞎报
        return t("部分解析器已返回新值，其余结果还不一致（多为旧缓存），"
                 "等旧 TTL 过期后再校验。"), "warn"

    def _resize_table(self) -> None:
        """按行数长高，最多露到一屏；再多就滚动。"""
        rows = self.table.rowCount()
        self.table.setMinimumHeight(min(max(26 * rows + 44, 160), 560))

    # -- 表格 --------------------------------------------------------------
    def _groups(self) -> list[list[_Slot]]:
        """按记录分块：同一条记录的解析器行、离线检查行挨在一起，记录名只写一次。"""
        groups: dict[int, list[_Slot]] = {}
        for slot in self._slots:
            groups.setdefault(id(slot.record), []).append(slot)
        return list(groups.values())

    def _render(self) -> None:
        """从 slot 列表重建整张表；排序以记录为单位，块内再按所点列排。

        合并了记录列就必须整块一起动：一行一行排会把这个记录的几行拆散，
        表格上会出现好几段同名的合并格。
        """
        groups = self._groups()
        if self._sort_col >= 0:
            groups = [sorted(group, key=self._sort_key, reverse=not self._sort_asc)
                      for group in groups]
            groups.sort(key=lambda group: min(self._sort_key(slot) for slot in group),
                        reverse=not self._sort_asc)
        table = self.table
        scroll = table.verticalScrollBar().value()
        table.setUpdatesEnabled(False)
        table.clearSpans()
        table.setRowCount(0)
        self._row_of.clear()
        self._rows = [slot for group in groups for slot in group]
        row = 0
        for group in groups:
            start = row
            for index, slot in enumerate(group):
                table.insertRow(row)
                if index == 0:
                    table.setItem(row, 0, cell(slot.record.fqdn))
                    table.setItem(row, 1, cell(slot.record.rtype, center=True))
                self._paint_slot(row, slot)
                self._row_of[slot.uid] = row
                row += 1
            if len(group) > 1:
                table.setSpan(start, 0, len(group), 1)
                table.setSpan(start, 1, len(group), 1)
        table.setUpdatesEnabled(True)
        self._resize_table()
        table.verticalScrollBar().setValue(scroll)

    def _paint_slot(self, row: int, slot: _Slot) -> None:
        table = self.table
        reference = slot.resolver is not None and slot.resolver.reference
        table.setItem(row, 2, cell(self._slot_resolver_text(slot),
                                   color=COLOR_SKIP if reference else None))
        item = slot.result
        if item is None:
            table.setItem(row, 3, cell(t(_STATUS_TEXT["pending"]),
                                       color=COLOR_SKIP, center=True))
            table.setItem(row, 4, cell("-"))
            table.setItem(row, 5, cell("-", center=True))
            return
        table.setItem(row, 3, cell(t(_STATUS_TEXT.get(item.status, item.status)),
                                   color=_STATUS_COLOR.get(item.status, COLOR_SKIP),
                                   center=True))
        # 长值会被列宽截断成「…」，悬停能看全；报错原文往往就是被截的那一段
        value = cell(item.display)
        value.setToolTip(wrap_tooltip(item.display))
        table.setItem(row, 4, value)
        table.setItem(row, 5, cell(str(item.ttl) if item.values else "-", center=True))

    def _slot_resolver_text(self, slot: _Slot) -> str:
        """解析器名 + 这条路是 UDP 还是 HTTPS；离线检查没有解析器。"""
        if slot.resolver is None:
            return t("配置检查")
        name = t(slot.resolver.label)
        if slot.result is not None and slot.result.transport == "doh":
            name += " · HTTPS"
        return name

    def _sort_key(self, slot: _Slot):
        """点哪一列就按哪一列排；状态列按「问题在前」的严重度排，不按文字。"""
        item = slot.result
        column = self._sort_col
        if column == 0:
            return slot.record.fqdn.lower()
        if column == 1:
            return slot.record.rtype.lower()
        if column == 2:
            return self._slot_resolver_text(slot).lower()
        if column == 3:
            return _STATUS_ORDER.get(item.status if item else "pending", 99)
        if column == 4:
            return (item.display if item else "").lower()
        if column == 5:
            return item.ttl if item and item.values else -1
        return slot.uid

    def _on_header_clicked(self, column: int) -> None:
        if column == self._sort_col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = column
            self._sort_asc = True
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            column,
            Qt.SortOrder.AscendingOrder if self._sort_asc else Qt.SortOrder.DescendingOrder)
        self._render()

    def _flush_render(self) -> None:
        if self._dirty:
            self._dirty = False
            self._render()

    def _copy_result(self) -> None:
        """拷走的永远是表里现在的内容，查询进行中也能用。

        按 slot 顺序读，不从格子读：记录列是合并的，只有每块第一行有文字。
        """
        lines = [self.windowTitle(), "", self.summary.text()]
        if self.note.text():
            lines.append(self.note.text())
        for slot in self._rows:
            item = slot.result
            lines.append("\t".join([
                slot.record.fqdn,
                slot.record.rtype,
                self._slot_resolver_text(slot),
                t(_STATUS_TEXT.get(item.status, item.status)) if item
                else t(_STATUS_TEXT["pending"]),
                item.display if item else "-",
                str(item.ttl) if item and item.values else "-",
            ]))
        QApplication.clipboard().setText("\n".join(lines))
        self.copy_button.setText(t("已复制"))
        self._copy_reset.start()



# ---------------------------------------------------------------------------
# 记录编辑对话框
# ---------------------------------------------------------------------------
class RecordDialog(QDialog):
    """新增或编辑一条解析记录。

    填主机记录时会实时算并显示完整域名，用户能立刻确认「www」最终落在哪个域名上；
    记录类型决定哪些字段有意义（只有 MX 用优先级），输入时顺便提示这个类型是干什么的。
    """

    def __init__(self, parent, domain: str, record: DNSRecord | None = None,
                 line_enabled: bool = True):
        super().__init__(parent)
        self.domain = domain
        self.record = record
        self.setWindowTitle(t("编辑解析记录") if record else t("新增解析记录"))
        # 宽度交给内容决定（见 dnsmanager/ui/form.py），不再写死最小宽度

        self.rr_edit = QLineEdit(record.rr if record else "")
        self.rr_edit.setPlaceholderText(t("如 www、@（根域名）或 aa；也可直接粘贴完整域名"))
        self.type_combo = QComboBox()
        self.type_combo.addItems(RECORD_TYPES)
        if record:
            self.type_combo.setCurrentText(record.rtype)
        self.value_edit = QLineEdit(record.value if record else "")
        self.ttl_combo = QComboBox()
        self.ttl_combo.setEditable(True)
        self.ttl_combo.addItems(TTL_CHOICES)
        self.ttl_combo.setCurrentText(str(record.ttl if record else 600))
        self.priority_combo = QComboBox()
        self.priority_combo.setEditable(True)
        # 常见 MX 优先级给几个可选项，也可以直接输数字；和别的字段一样宽，
        # 免得一行行长短不齐（原来这里是 QSpinBox，定宽后反而像个空格子）
        self.priority_combo.addItems(["10", "5", "20", "30", "50"])
        self.priority_combo.setCurrentText(
            str(record.priority) if record and record.priority is not None
            else ("0" if record and str(record.value or "").strip() == "." else "10"))
        self.line_combo = QComboBox()
        self.line_combo.setEditable(False)
        for line in LINE_LABELS:
            self.line_combo.addItem(t(line), line)
        self.line_combo.setToolTip(
            t("按访问者所用运营商分流；一般保持「默认」即可，只有做多线分流时才需要选"))
        self.line_combo.setEnabled(line_enabled)
        if not line_enabled:
            self.line_combo.setToolTip(t("当前服务商不支持按线路分流，只能使用默认线路"))
        if record:
            self.line_combo.setCurrentText(fmt_line(record.line))

        self.hint = hint_label("")
        self.hint.setFixedWidth(TOTAL_WIDTH)

        # 完整域名常被拿去填别处（CNAME 目标、服务器白名单），所以旁边给个按钮，
        # 点一下直接进剪贴板；按钮只管复制当前算出来的值，不参与保存。
        self.fqdn_label = hint_label("")
        self._icon_copy = ui_icon("copy")
        self._icon_copied = ui_icon("copy-check")
        self.fqdn_copy = icon_button(t("复制完整域名"), self._icon_copy)
        self.fqdn_copy.clicked.connect(self._copy_fqdn)
        self._fqdn = ""
        self._copy_reset = QTimer(self)
        self._copy_reset.setSingleShot(True)
        self._copy_reset.setInterval(1200)
        self._copy_reset.timeout.connect(self._reset_copy)

        fqdn_row = QWidget()
        fqdn_layout = QHBoxLayout(fqdn_row)
        fqdn_layout.setContentsMargins(0, 0, 0, 0)
        fqdn_layout.setSpacing(8)
        fqdn_layout.addWidget(self.fqdn_label)
        fqdn_layout.addWidget(self.fqdn_copy)

        form = make_form()
        form.addRow(t("主机记录"), fixed(self.rr_edit, FIELD_WIDTH))
        form.addRow("", fqdn_row)
        form.addRow(t("记录类型"), fixed(self.type_combo, FIELD_WIDTH))
        form.addRow(t("记录值"), fixed(self.value_edit, FIELD_WIDTH))
        form.addRow(t("TTL(秒)"), fixed(self.ttl_combo, FIELD_WIDTH))
        form.addRow(t("MX 优先级"), fixed(self.priority_combo, FIELD_WIDTH))
        form.addRow(t("解析线路"), fixed(self.line_combo, FIELD_WIDTH))
        form.addRow(self.hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self.rr_edit.textChanged.connect(self._update_fqdn)
        self.type_combo.currentTextChanged.connect(self._update_hint)
        self._update_hint(self.type_combo.currentText())
        self._update_fqdn()

    # -- 交互 -------------------------------------------------------------
    def _update_fqdn(self) -> None:
        rr = self.rr_edit.text().strip()
        domain_lower = self.domain.lower()
        if not rr or rr == "@" or rr.lower() == domain_lower:
            name = self.domain
        elif rr.lower().endswith("." + domain_lower):
            # 占位提示说过可以直接粘贴完整域名，这里别再把域名拼第二遍
            name = rr
        else:
            name = f"{rr}.{self.domain}"
        self._fqdn = name
        self.fqdn_label.setText(t("完整域名：{name}", name=name))

    def _copy_fqdn(self) -> None:
        QApplication.clipboard().setText(self._fqdn)
        self.fqdn_copy.setIcon(self._icon_copied)
        self._copy_reset.start()

    def _reset_copy(self) -> None:
        self.fqdn_copy.setIcon(self._icon_copy)

    def _sync_priority(self) -> None:
        self.priority_combo.setEnabled(self.type_combo.currentText().upper() == "MX")

    def _update_hint(self, rtype: str) -> None:
        self._sync_priority()
        hints = {
            "A": "让域名指向一台服务器的 IPv4 地址，例如 1.2.3.4",
            "AAAA": "让域名指向一台服务器的 IPv6 地址，例如 2400:3200::1",
            "CNAME": "让域名指向另一个域名，访问时自动跟过去（不要带 http://）",
            "MX": "收邮件用的服务器；优先级数字越小越先尝试",
            "TXT": "给域名加一段文字说明，常用于验证所有权、防伪造邮件",
            "NS": "指定由哪个服务器解析这个子域名，一般不用手动改",
            "SRV": "服务地址，格式：优先级 权重 端口 目标域名",
            "CAA": "规定哪些证书机构可以给这个域名签发证书",
        }
        hint_text = t(hints.get(rtype.upper(), ""))
        self.hint.setText(hint_text)
        self.value_edit.setPlaceholderText(hint_text)

    def _on_accept(self) -> None:
        try:
            self._validate()
        except ValueError as exc:
            QMessageBox.warning(self, t("参数有误"), str(exc))
            return
        self.accept()

    # -- 校验 -------------------------------------------------------------
    def _validate(self) -> None:
        self._normalize_rr()
        rtype = self.type_combo.currentText().upper()
        self._validate_value(rtype)
        self._validate_ttl()
        if rtype == "MX":
            self._validate_priority()

    def _normalize_rr(self) -> None:
        """把从控制台抄来的完整域名折成主机记录。"""
        rr = self.rr_edit.text().strip()
        if not rr:
            raise ValueError(t("主机记录不能为空；根域名请填 @"))
        if rr.lower().endswith("." + self.domain.lower()):
            rr = rr[: -(len(self.domain) + 1)]
            self.rr_edit.setText(rr)
        if rr.lower() == self.domain.lower():
            self.rr_edit.setText("@")

    def _validate_value(self, rtype: str) -> None:
        value = self.value_edit.text().strip()
        if not value:
            raise ValueError(t("记录值不能为空"))
        if rtype == "A":
            try:
                ipaddress.IPv4Address(value)
            except ValueError:
                raise ValueError(t("{value} 不是合法的 IPv4 地址", value=value)) from None
        elif rtype == "AAAA":
            try:
                ipaddress.IPv6Address(value)
            except ValueError:
                raise ValueError(t("{value} 不是合法的 IPv6 地址", value=value)) from None
        elif rtype == "CNAME":
            if "://" in value or "/" in value or " " in value:
                raise ValueError(t("CNAME 目标只能填域名，不能带协议、斜杠或空格"))
            if value.endswith("."):
                self.value_edit.setText(value.rstrip("."))

    def _validate_ttl(self) -> None:
        try:
            ttl = int(self.ttl_combo.currentText().strip())
        except ValueError:
            raise ValueError(t("TTL 必须是整数秒")) from None
        if ttl < 1 or ttl > 86400:
            raise ValueError(t("TTL 取值范围为 1-86400 秒（免费版实际最小 600）"))

    def _validate_priority(self) -> None:
        try:
            priority = int(self.priority_combo.currentText().strip())
        except ValueError:
            raise ValueError(t("MX 优先级需为 1-65535 的整数")) from None
        if self.value_edit.text().strip() == ".":
            if priority != 0:
                raise ValueError(t("Null MX（记录值为 .）的优先级必须为 0"))
            return
        if not 1 <= priority <= 65535:
            raise ValueError(t("MX 优先级需为 1-65535 的整数"))

    def result_data(self) -> dict:
        rtype = self.type_combo.currentText().upper()
        return {
            "rr": self.rr_edit.text().strip() or "@",
            "rtype": rtype,
            "value": self.value_edit.text().strip(),
            "ttl": int(self.ttl_combo.currentText().strip()),
            "priority": int(self.priority_combo.currentText().strip()) if rtype == "MX" else None,
            "line": self.line_combo.currentData() or "默认",
        }


# ---------------------------------------------------------------------------
# 账号对话框
# ---------------------------------------------------------------------------
class AccountDialog(QDialog):
    """添加或编辑一个账号。

    四个服务商的密钥叫法不同（AccessKey / SecretId / API Token），
    所以字段名、是否显示 Secret 都由 PROVIDER_UI 这张表驱动，切换服务商时整表重排。
    Cloudflare 只有 Token，Secret 行直接隐藏，避免用户以为少填了什么。
    """

    PROVIDER_UI: ClassVar[dict[str, tuple[str, str, str, str]]] = {
        "aliyun": ("阿里云（云解析 DNS）", "AccessKey ID", "AccessKey Secret",
                   "建议用只授权「云解析 DNS」的 RAM 子账号。"),
        "tencent": ("腾讯云（DNSPod）", "SecretId", "SecretKey",
                    "建议用只授权 DNSPod 的子账号。"),
        "huawei": ("华为云（DNS）", "AccessKey", "SecretKey",
                   "建议用只授权 DNS 的 IAM 用户。"),
        "cloudflare": ("Cloudflare（API Token）", "API Token", "（无需 Secret）",
                       "在 Cloudflare 后台创建带 Zone 读取 / DNS 编辑权限的 API Token。"),
    }

    def __init__(self, parent, account: Account | None = None):
        super().__init__(parent)
        self.account = account
        self.setWindowTitle(t("编辑账号") if account else t("添加账号"))

        self.provider_combo = QComboBox()
        for provider_id, ui in self.PROVIDER_UI.items():
            self.provider_combo.addItem(t(ui[0]), provider_id)
        if account:
            index = self.provider_combo.findData(account.provider)
            if index >= 0:
                self.provider_combo.setCurrentIndex(index)

        self.label_edit = QLineEdit(account.label if account else "")
        self.label_edit.setPlaceholderText(t("起个名字，例如「阿里云-主号」"))
        self.key_edit = QLineEdit(account.key_id if account else "")
        self.secret_edit = QLineEdit(account.secret if account else "")
        self.secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        show_secret = QCheckBox(t("显示"))
        show_secret.toggled.connect(
            lambda on: self.secret_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        secret_row = QHBoxLayout()
        secret_row.setContentsMargins(0, 0, 0, 0)
        secret_row.setSpacing(8)
        # Secret 输入框和右侧「显示」勾选框一起撑满字段宽度，勾选框不被挤出去
        self.secret_edit.setFixedWidth(FIELD_WIDTH - 64)
        secret_row.addWidget(self.secret_edit)
        secret_row.addWidget(show_secret)
        self.secret_widget = QWidget()
        self.secret_widget.setLayout(secret_row)

        self.endpoint_edit = QLineEdit(account.endpoint if account else "")
        self.endpoint_edit.setPlaceholderText(t("一般留空，使用官方接口地址"))

        self.key_label = QLabel(t("密钥 ID"))
        self.secret_label = QLabel(t("密钥 Secret"))
        self.hint = hint_label("")
        self.hint.setFixedWidth(TOTAL_WIDTH)

        form = make_form()
        form.addRow(t("服务商"), fixed(self.provider_combo, FIELD_WIDTH))
        form.addRow(t("名称"), fixed(self.label_edit, FIELD_WIDTH))
        form.addRow(self.key_label, fixed(self.key_edit, FIELD_WIDTH))
        form.addRow(self.secret_label, self.secret_widget)
        form.addRow(t("API 地址"), fixed(self.endpoint_edit, FIELD_WIDTH))
        form.addRow(self.hint)

        # 保存前先测一次：密钥填错时云厂商接口会直接报错，但填错的账号照样能存进本机，
        # 等到「一键登录」才发现所有域名都读不出来。
        self._test_worker: Worker | None = None
        self._test_token = 0
        self._test_started_token = 0
        # 状态贴在「测试连接」右边：它说的是这个按钮的结果，不该另起一段和上面的说明并排
        self.test_status = QLabel(t("测通后才能保存。"))
        self.test_status.setWordWrap(False)
        self.test_status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        set_state(self.test_status, "muted")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(t("保存"))
        self.ok_button.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        self.test_button = QPushButton(t("测试连接"))
        self.test_button.clicked.connect(self._test_connection)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addWidget(self.test_button)
        footer.addWidget(self.test_status, 1)
        footer.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addLayout(form)
        layout.addLayout(footer)

        self.provider_combo.currentTextChanged.connect(lambda _: self._apply_provider())
        self.provider_combo.currentIndexChanged.connect(self._invalidate_test)
        for edit in (self.key_edit, self.secret_edit, self.endpoint_edit):
            edit.textChanged.connect(self._invalidate_test)
        self._apply_provider()

    def _apply_provider(self) -> None:
        _title, key_label, secret_label, hint = self.PROVIDER_UI.get(
            self.provider_combo.currentData(), ("", "密钥 ID", "密钥 Secret", ""))
        self.key_label.setText(t(key_label))
        self.secret_label.setText(t(secret_label))
        self.key_edit.setPlaceholderText(t(key_label))
        self.secret_edit.setPlaceholderText(t(secret_label))
        self.hint.setText(t(hint))
        self.secret_widget.setVisible(self.provider_combo.currentData() != "cloudflare")

    def _on_accept(self) -> None:
        try:
            self.accept_data()
        except ValueError as exc:
            QMessageBox.warning(self, t("参数有误"), str(exc))
            return
        self.accept()

    # -- 测试连接 ---------------------------------------------------------
    def _set_status(self, text: str, kind: str = "muted") -> None:
        # kind 里 "fail" 是业务叫法，qss 的状态名是 danger
        set_state(self.test_status, "danger" if kind == "fail" else kind)
        self.test_status.setText(text)

    def _invalidate_test(self, *_args) -> None:
        """密钥或地址一改，之前测通过的结果就不再代表当前输入。"""
        self._test_token += 1
        self.ok_button.setEnabled(False)
        if self._test_worker is None:
            self.test_status.setToolTip("")
            self._set_status(t("请重新测试。"), "muted")

    def _test_connection(self) -> None:
        if self._test_worker is not None and self._test_worker.isRunning():
            return
        try:
            data = self.accept_data()
        except ValueError as exc:
            self._set_status(str(exc), "fail")
            return
        account = Account(id="", provider=data["provider"], label=data["label"],
                          key_id=data["key_id"], secret=data["secret"],
                          endpoint=data["endpoint"])
        provider = make_provider(account)
        # 测试只想知道「能不能用」：只试一次，超时也比正式请求短，
        # 填错地址时不用干等厂商客户端默认的 20 秒 × 3 次重试
        provider.client.timeout = TEST_TIMEOUT
        provider.client.attempts = 1
        self._test_started_token = self._test_token
        self.test_button.setEnabled(False)
        self.ok_button.setEnabled(False)
        self._set_status(t("正在测试连接…"), "muted")

        def job(_log, _progress):
            return provider.list_domains()

        # 不挂到对话框上：测试中途关窗时线程自己跑完即可，对话框销毁后信号自动断开。
        worker = Worker(job)
        worker.done.connect(self._on_test_passed)
        worker.failed.connect(self._on_test_failed)
        self._test_worker = worker
        _start_background_worker(worker)

    def _finish_test(self) -> None:
        self._test_worker = None
        self.test_button.setEnabled(True)

    def _on_test_passed(self, domains) -> None:
        self._finish_test()
        if self._test_started_token != self._test_token:
            self._set_status(t("请重新测试。"), "muted")
            return
        self.ok_button.setEnabled(True)
        self.test_status.setToolTip(t("共 {count} 个域名", count=len(domains)))
        self._set_status(t("测试通过。"), "ok")

    def _on_test_failed(self, message: str) -> None:
        self._finish_test()
        if self._test_started_token != self._test_token:
            self._set_status(t("请重新测试。"), "muted")
            return
        self.ok_button.setEnabled(False)
        self.test_status.setToolTip("")
        self._set_status(t("测试失败。"), "fail")
        # 测试途中关掉对话框的话，结果已经没人关心了，别再弹一个盖在别处的框
        if self.isVisible():
            show_error(self, t("连接失败"), str(message), getattr(message, "detail", ""))

    def accept_data(self) -> dict:
        provider = self.provider_combo.currentData()
        key_id = self.key_edit.text().strip()
        secret = self.secret_edit.text().strip()
        if not key_id:
            raise ValueError(t("密钥不能为空"))
        if provider != "cloudflare" and not secret:
            raise ValueError(t("密钥 Secret 不能为空"))
        # 默认名存中文原文：config.json 是数据，不该因为当时界面是英文就写死英文
        label = self.label_edit.text().strip() or PROVIDER_LABELS.get(provider, "账号")
        return {
            "provider": provider,
            "label": label,
            "key_id": key_id,
            "secret": secret,
            "endpoint": self.endpoint_edit.text().strip(),
        }


class CustomResolverDialog(QDialog):
    """添加或编辑一个自定义解析器。

    自定义解析器不写进内置目录：只有名称、IPv4、可选 DoH、对应的线路视角
    和「是否只作参考」这几项。DoH 必须 https；留空时查询仍会先走 UDP。
    """

    def __init__(self, parent=None, resolver: Resolver | None = None,
                 taken: set[str] | None = None):
        super().__init__(parent)
        self._taken = set(taken or ())
        self._result: Resolver | None = None
        self.setWindowTitle(t("编辑自定义解析器") if resolver else t("添加自定义解析器"))

        self.name_edit = QLineEdit(resolver.label if resolver else "")
        self.name_edit.setPlaceholderText(t("如：家里宽带的 DNS"))
        self.address_edit = QLineEdit(resolver.address if resolver else "")
        self.address_edit.setPlaceholderText(t("如：202.96.128.86"))
        self.doh_edit = QLineEdit(resolver.doh if resolver else "")
        self.doh_edit.setPlaceholderText(t("留空则只走 UDP 查询"))
        self.line_combo = QComboBox()
        for line in LINE_LABELS:
            self.line_combo.addItem(t(line), line)
        index = self.line_combo.findData(resolver.line if resolver else "默认")
        if index >= 0:
            self.line_combo.setCurrentIndex(index)
        self.reference_check = QCheckBox(t("只作参考（不计入上面的结论）"))
        self.reference_check.setChecked(bool(resolver and resolver.reference))
        self.hint = hint_label(t("线路用于「建议补测」：测哪条线路的记录，"
                                 "就会优先推荐对应线路的解析器。"
                                 "DoH 可以留空，留空只走 UDP 查询。"))

        self.hint.setFixedWidth(TOTAL_WIDTH)

        form = make_form()
        form.addRow(t("名称"), fixed(self.name_edit, FIELD_WIDTH))
        form.addRow(t("IPv4 地址"), fixed(self.address_edit, FIELD_WIDTH))
        form.addRow(t("DoH 地址（可选）"), fixed(self.doh_edit, FIELD_WIDTH))
        form.addRow(t("线路"), fixed(self.line_combo, FIELD_WIDTH))
        form.addRow("", self.reference_check)
        form.addRow(self.hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def accept_data(self) -> Resolver:
        name = self.name_edit.text().strip()
        if not name:
            raise ValueError(t("名称不能为空"))
        address = self.address_edit.text().strip()
        try:
            ipaddress.IPv4Address(address)
        except ValueError:
            raise ValueError(t("请输入合法的 IPv4 地址，例如 1.2.3.4")) from None
        if address in self._taken:
            raise ValueError(t("该地址已在解析器列表中"))
        doh = self.doh_edit.text().strip()
        if doh:
            parsed = urlparse(doh)
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(t("DoH 地址需为 https:// 开头的完整地址"))
        return Resolver(address=address, label=name, doh=doh,
                        reference=self.reference_check.isChecked(),
                        line=self.line_combo.currentData() or "默认",
                        source="", custom=True, default_on=False)

    def _on_accept(self) -> None:
        try:
            self._result = self.accept_data()
        except ValueError as exc:
            QMessageBox.warning(self, t("参数有误"), str(exc))
            return
        self.accept()

    def resolver(self) -> Resolver | None:
        return self._result


# ---------------------------------------------------------------------------
# 设置对话框（外观、解析器、数据保存位置）
# ---------------------------------------------------------------------------
class SettingsDialog(QDialog):
    """设置数据保存位置与外观。

    这里只负责收集选择；真正搬配置由主窗口做，失败时整个设置不生效，
    避免出现「界面说换好了、配置其实还在旧目录」。
    """

    # 解析器表要同时放下名称、IP、线路和角色，英文下 TOTAL_WIDTH 会把名称列挤断；
    # 设置对话框单独放宽一点，其余表单仍是 TOTAL_WIDTH。
    WIDTH = 560

    def __init__(self, parent, current_file: str, current_theme: str = "auto",
                 current_language: str = "auto",
                 resolver_settings: ResolverSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle(t("设置"))
        saved = resolver_settings or ResolverSettings()
        self._enabled_resolvers = set(saved.enabled)
        self._custom_resolvers = list(saved.custom)
        self._all_resolvers: list[Resolver] = []

        # 两块内容各自成一个 QFormLayout：标签右对齐、字段定宽，
        # 比原来「一行一个控件、全部拉满」更容易扫读。
        self.theme_combo = QComboBox()
        for value, label in THEME_OPTIONS:
            self.theme_combo.addItem(t(label), value)
        index = self.theme_combo.findData(current_theme)
        if index >= 0:
            self.theme_combo.setCurrentIndex(index)

        self.language_combo = QComboBox()
        for value, label in LANGUAGES:
            self.language_combo.addItem(t(label), value)
        index = self.language_combo.findData(current_language)
        if index >= 0:
            self.language_combo.setCurrentIndex(index)

        appearance = make_form()
        appearance.addRow(t("外观"), fixed(self.theme_combo, COMBO_WIDTH))
        appearance.addRow(t("语言"), fixed(self.language_combo, COMBO_WIDTH))

        self.resolver_table = make_table(
            [t("启用"), t("名称"), t("地址"), t("线路"), t("角色")],
            [58, 198, 120, 76, 88], stretch_col=1)
        self.resolver_table.setFixedWidth(self.WIDTH)
        self.resolver_table.setFixedHeight(196)
        self.resolver_table.itemSelectionChanged.connect(self._sync_resolver_buttons)
        self.add_resolver_button = QPushButton(t("添加自定义…"))
        self.add_resolver_button.clicked.connect(self._add_custom_resolver)
        self.edit_resolver_button = QPushButton(t("编辑所选…"))
        self.edit_resolver_button.clicked.connect(self._edit_custom_resolver)
        self.delete_resolver_button = QPushButton(t("删除所选"))
        self.delete_resolver_button.clicked.connect(self._delete_custom_resolver)
        resolver_buttons = QHBoxLayout()
        resolver_buttons.setContentsMargins(0, 0, 0, 0)
        resolver_buttons.setSpacing(8)
        resolver_buttons.addWidget(self.add_resolver_button)
        resolver_buttons.addWidget(self.edit_resolver_button)
        resolver_buttons.addWidget(self.delete_resolver_button)
        resolver_buttons.addStretch(1)
        self.resolver_hint = hint_label(
            t("勾选的解析器会用于解析校验，至少要保留一个「基准」解析器。"))
        self.resolver_hint.setFixedWidth(self.WIDTH)
        resolvers = QVBoxLayout()
        resolvers.setContentsMargins(0, 0, 0, 0)
        resolvers.setSpacing(8)
        resolvers.addWidget(self.resolver_table)
        resolvers.addLayout(resolver_buttons)
        resolvers.addWidget(self.resolver_hint)

        self.radio_app = QRadioButton(t("程序目录：{path}", path=app_dir()))
        self.radio_user = QRadioButton(t("用户目录：{path}", path=appdata_dir()))
        self.radio_custom = QRadioButton(t("自定义目录："))
        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText(t("选择或输入一个文件夹"))
        self.custom_edit.setFixedWidth(FIELD_WIDTH - 112)
        browse = QPushButton(t("浏览…"))
        browse.setFixedWidth(96)
        browse.clicked.connect(self._browse)
        custom_row = QHBoxLayout()
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(8)
        custom_row.addWidget(self.custom_edit)
        custom_row.addWidget(browse)
        custom_row.addStretch(1)
        self.custom_widget = QWidget()
        self.custom_widget.setLayout(custom_row)

        current_dir = os.path.dirname(os.path.abspath(current_file))
        if os.path.abspath(current_dir) == os.path.abspath(app_dir()):
            self.radio_app.setChecked(True)
        elif os.path.abspath(current_dir) == os.path.abspath(appdata_dir()):
            self.radio_user.setChecked(True)
        else:
            self.radio_custom.setChecked(True)
            self.custom_edit.setText(current_dir)

        open_button = QPushButton(t("打开所在文件夹"))
        open_button.clicked.connect(self._open_folder)
        open_row = QHBoxLayout()
        open_row.setContentsMargins(0, 0, 0, 0)
        open_row.addWidget(open_button)
        open_row.addStretch(1)

        # 路径单独一行、不换行：长路径折成两截比看不全更难受
        path_edit = QLineEdit(current_file)
        path_edit.setReadOnly(True)
        path_edit.setFixedWidth(self.WIDTH)
        path_edit.setCursorPosition(0)
        path_edit.setToolTip(wrap_tooltip(current_file))

        location = QVBoxLayout()
        location.setContentsMargins(0, 0, 0, 0)
        location.setSpacing(8)
        location.addWidget(self.radio_app)
        location.addWidget(self.radio_user)
        location.addWidget(self.radio_custom)
        location.addWidget(self.custom_widget)
        location.addWidget(path_edit)
        location.addLayout(open_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(8)
        layout.addWidget(section_label(t("外观与语言")))
        layout.addLayout(appearance)
        layout.addSpacing(SECTION_SPACING)
        layout.addWidget(section_label(t("解析校验")))
        layout.addLayout(resolvers)
        layout.addSpacing(SECTION_SPACING)
        layout.addWidget(section_label(t("数据位置")))
        layout.addLayout(location)
        layout.addSpacing(SECTION_SPACING)
        layout.addWidget(buttons)

        for radio in (self.radio_app, self.radio_user, self.radio_custom):
            radio.toggled.connect(self._sync_custom)
        self._sync_custom()
        self._fill_resolvers_table()

    # -- 解析器清单 ---------------------------------------------------------
    def _fill_resolvers_table(self) -> None:
        table = self.resolver_table
        table.blockSignals(True)
        table.setRowCount(0)
        self._all_resolvers = list(BUILTIN_RESOLVERS) + list(self._custom_resolvers)
        for row, resolver in enumerate(self._all_resolvers):
            table.insertRow(row)
            table.setItem(row, 0, cell(""))
            # 勾选框用真正居中的 QCheckBox：表格自带的勾选指示器永远靠单元格左边，
            # setTextAlignment 挪不动它，表头居中后看着偏得很明显。
            holder = QWidget()
            box = QCheckBox(holder)
            box.setChecked(resolver.address in self._enabled_resolvers)
            check_layout = QHBoxLayout(holder)
            check_layout.setContentsMargins(0, 0, 0, 0)
            check_layout.addWidget(box, 0, Qt.AlignmentFlag.AlignCenter)
            table.setCellWidget(row, 0, holder)
            name = cell(resolver.label if resolver.custom else t(resolver.label))
            tips = []
            if resolver.doh:
                tips.append(t("DoH：{url}", url=resolver.doh))
            if resolver.source:
                tips.append(t("官方来源：{url}", url=resolver.source))
            if tips:
                name.setToolTip("\n".join(tips))
            table.setItem(row, 1, name)
            table.setItem(row, 2, cell(resolver.address))
            table.setItem(row, 3, cell(t(fmt_line(resolver.line)), center=True))
            table.setItem(row, 4, cell(
                t("参考") if resolver.reference else t("基准"),
                color=COLOR_SKIP if resolver.reference else None, center=True))
        table.blockSignals(False)
        self._sync_resolver_buttons()

    def _resolver_checkbox(self, row: int) -> QCheckBox | None:
        holder = self.resolver_table.cellWidget(row, 0)
        return holder.findChild(QCheckBox) if holder is not None else None

    def _sync_resolver_checks(self) -> None:
        """把表格里的勾选状态收进内存；重建表格或保存前都要先调它。"""
        for row, resolver in enumerate(self._all_resolvers):
            box = self._resolver_checkbox(row)
            if box is not None and box.isChecked():
                self._enabled_resolvers.add(resolver.address)
            else:
                self._enabled_resolvers.discard(resolver.address)

    def _selected_custom_resolver(self) -> Resolver | None:
        row = self.resolver_table.currentRow()
        if 0 <= row < len(self._all_resolvers):
            resolver = self._all_resolvers[row]
            if resolver.custom:
                return resolver
        return None

    def _sync_resolver_buttons(self) -> None:
        custom = self._selected_custom_resolver() is not None
        self.edit_resolver_button.setEnabled(custom)
        self.delete_resolver_button.setEnabled(custom)

    def _add_custom_resolver(self) -> None:
        self._sync_resolver_checks()
        taken = {resolver.address for resolver in self._all_resolvers}
        dialog = CustomResolverDialog(self, taken=taken)
        if not dialog.exec():
            return
        resolver = dialog.resolver()
        if resolver is None:
            return
        self._custom_resolvers.append(resolver)
        self._enabled_resolvers.add(resolver.address)
        self._fill_resolvers_table()

    def _edit_custom_resolver(self) -> None:
        original = self._selected_custom_resolver()
        if original is None:
            return
        self._sync_resolver_checks()
        taken = {resolver.address for resolver in self._all_resolvers
                 if resolver.address != original.address}
        dialog = CustomResolverDialog(self, original, taken)
        if not dialog.exec():
            return
        edited = dialog.resolver()
        if edited is None:
            return
        was_enabled = original.address in self._enabled_resolvers
        index = self._custom_resolvers.index(original)
        self._custom_resolvers[index] = edited
        self._enabled_resolvers.discard(original.address)
        if was_enabled:
            self._enabled_resolvers.add(edited.address)
        self._fill_resolvers_table()

    def _delete_custom_resolver(self) -> None:
        resolver = self._selected_custom_resolver()
        if resolver is None:
            return
        self._sync_resolver_checks()
        answer = QMessageBox.question(
            self, t("删除自定义解析器"),
            t("确定删除自定义解析器「{name}」吗？", name=resolver.label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._custom_resolvers = [item for item in self._custom_resolvers
                                  if item.address != resolver.address]
        self._enabled_resolvers.discard(resolver.address)
        self._fill_resolvers_table()

    def chosen_resolvers(self) -> ResolverSettings:
        self._sync_resolver_checks()
        return ResolverSettings(set(self._enabled_resolvers), list(self._custom_resolvers))

    def _sync_custom(self) -> None:
        # 只有选中「自定义目录」时才允许手输路径；「浏览…」一直可用——
        # 直接点它选完目录后会自动选中这一项。
        self.custom_edit.setEnabled(self.radio_custom.isChecked())

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, t("选择配置保存目录"),
                                                self.custom_edit.text() or app_dir())
        if path:
            self.custom_edit.setText(path)
            self.radio_custom.setChecked(True)

    def _open_folder(self) -> None:
        target = os.path.dirname(os.path.abspath(self.chosen_dir()))
        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.warning(self, t("打开失败"), str(exc))

    def chosen_dir(self) -> str:
        if self.radio_app.isChecked():
            return app_dir()
        if self.radio_user.isChecked():
            return appdata_dir()
        return os.path.abspath(os.path.expanduser(self.custom_edit.text().strip() or app_dir()))

    def chosen_theme(self) -> str:
        return self.theme_combo.currentData() or "auto"

    def chosen_language(self) -> str:
        return self.language_combo.currentData() or "auto"

    def _on_accept(self) -> None:
        if not self.chosen_dir():
            QMessageBox.warning(self, t("路径为空"), t("请选择保存目录。"))
            return
        if not any(not resolver.reference for resolver in self.chosen_resolvers().active()):
            QMessageBox.warning(
                self, t("需要保留基准解析器"),
                t("至少要启用一个「基准」解析器，否则无法判断解析是否正常。"))
            return
        self.accept()


# ---------------------------------------------------------------------------
# 关于对话框
# ---------------------------------------------------------------------------
class AboutDialog(QDialog):
    """版本、作者、许可证与项目地址。

    单独放一个对话框，是因为「作者是谁、这版是几」属于运行时可见信息，
    塞进状态栏会被下一条提示冲掉。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("关于"))

        title = title_label(f"{t(APP_TITLE)} {__version__}")

        # 路径是一整串，塞在整段文字里换行会被从中间折断；单独一个只读输入框：
        # 宽度固定、可横向滚动、可整段选中复制，长路径也不会把对话框撑变形。
        path_edit = QLineEdit(config_path())
        path_edit.setReadOnly(True)
        path_edit.setFixedWidth(TOTAL_WIDTH)
        path_edit.setCursorPosition(0)
        path_edit.setToolTip(wrap_tooltip(config_path()))

        def value(text: str) -> QLabel:
            label = QLabel(text)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            return label

        # 项目地址要能直接点开，不然用户只能照着抄一遍
        url = QLabel(f'<a href="{__url__}">{__url__}</a>')
        url.setOpenExternalLinks(True)
        url.setTextFormat(Qt.TextFormat.RichText)
        url.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)

        form = make_form()
        form.addRow(t("作者"), value(__author__))
        form.addRow(t("许可证"), value(__license__))
        form.addRow(t("项目地址"), url)
        form.addRow(t("配置文件"), path_edit)

        hint = hint_label(t("支持阿里云、腾讯云、华为云、Cloudflare 的跨账号、跨服务商解析管理。"))
        hint.setFixedWidth(TOTAL_WIDTH)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("关闭"))
        buttons.accepted.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        layout.setSpacing(SECTION_SPACING)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(buttons)
