"""③ 解析管理页：单域名的记录表格增删改查、启停与批量改 TTL。"""

from __future__ import annotations

from collections import Counter

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...i18n import t
from ...models import RECORD_TYPES, DNSRecord, DomainRef, fmt_line, fmt_status, fmt_ttl, is_enabled
from ...providers.base import DnsProvider
from ..widgets import COLOR_ADD, COLOR_FAIL, StatusLabel, cell, make_table, ref_text


class ManagePage(QWidget):
    """域名下拉 + 记录表。

    表格的过滤、排序、重画都在这里；读记录、增删改是网络动作，由主窗口调度。
    """

    # 搜索每敲一个字符就整表重建，几百条记录时输入会一顿一顿的；
    # 停手 150ms 再重画，既跟手又不浪费
    SEARCH_DELAY_MS = 150

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.records: list[DNSRecord] = []
        self._provider: DnsProvider | None = None
        self._domain_counts: Counter = Counter()
        self._sort_col = 0
        self._sort_asc = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self.domain_combo = QComboBox()
        self.domain_combo.setEditable(False)
        self.domain_combo.setPlaceholderText(t("登录后自动加载"))
        self.domain_combo.setMinimumWidth(240)
        self.domain_combo.setMaximumWidth(420)
        self.domain_combo.setEnabled(False)
        self.domain_combo.currentTextChanged.connect(self._on_domain_changed)
        self.refresh_button = QPushButton(t("刷新记录"))
        self.refresh_button.clicked.connect(window.refresh_manage)
        self.refresh_button.setEnabled(False)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(t("主机记录 / 记录值"))
        self.search_edit.setClearButtonEnabled(True)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(self.SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self.render)
        self.search_edit.textChanged.connect(lambda _text: self._search_timer.start())

        self.type_filter = QComboBox()
        self.type_filter.addItem(t("全部"), "全部")
        for rtype in RECORD_TYPES:
            self.type_filter.addItem(rtype, rtype)
        self.type_filter.currentTextChanged.connect(lambda _text: self.render())

        row = QHBoxLayout()
        row.addWidget(QLabel(t("域名")))
        row.addWidget(self.domain_combo)
        row.addWidget(self.refresh_button)
        row.addSpacing(20)
        row.addWidget(QLabel(t("搜索")))
        row.addWidget(self.search_edit, 1)
        row.addWidget(QLabel(t("类型")))
        row.addWidget(self.type_filter)

        self.table = make_table(
            [t("主机记录"), t("类型"), t("记录值"), "TTL", t("优先级"), t("线路"), t("状态")],
            [130, 80, 380, 70, 70, 90, 80], stretch_col=2)
        self.table.doubleClicked.connect(lambda _: window.edit_record())
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_col, Qt.SortOrder.AscendingOrder)
        header.setToolTip(t("点击列标题排序，再点一次切换升序/降序"))
        header.sectionClicked.connect(self._on_header_clicked)

        self.add_button = QPushButton(t("新增解析"))
        self.add_button.clicked.connect(window.add_record)
        self.edit_button = QPushButton(t("编辑"))
        self.edit_button.clicked.connect(window.edit_record)
        self.delete_button = QPushButton(t("删除"))
        self.delete_button.clicked.connect(window.delete_records)
        self.enable_button = QPushButton(t("启用解析"))
        self.enable_button.clicked.connect(lambda: window.set_selected_status(True))
        self.disable_button = QPushButton(t("暂停解析"))
        self.disable_button.clicked.connect(lambda: window.set_selected_status(False))
        self.batch_ttl_button = QPushButton(t("批量改 TTL"))
        self.batch_ttl_button.clicked.connect(window.batch_update_ttl)
        self.verify_button = QPushButton(t("校验解析"))
        self.verify_button.clicked.connect(window.verify_records)
        self.buttons = [self.edit_button, self.delete_button, self.enable_button,
                        self.disable_button, self.batch_ttl_button, self.verify_button]
        for button in self.buttons:
            button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addSpacing(16)
        buttons.addWidget(self.enable_button)
        buttons.addWidget(self.disable_button)
        buttons.addSpacing(16)
        buttons.addWidget(self.batch_ttl_button)
        buttons.addWidget(self.verify_button)
        buttons.addStretch(1)

        self.status = StatusLabel("请先在「账号」页点「一键登录」", state="muted")

        layout.addLayout(row)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        layout.addWidget(self.status)

    # -- 域名下拉 ----------------------------------------------------------
    def set_refs(self, refs: list[DomainRef], selected: DomainRef | None) -> None:
        self._domain_counts = Counter(ref.domain for ref in refs)
        combo = self.domain_combo
        combo.blockSignals(True)
        combo.clear()
        for ref in refs:
            combo.addItem(ref_text(ref, self._domain_counts), ref)
        index = next((i for i in range(combo.count()) if combo.itemData(i) == selected), -1)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.setEnabled(bool(refs))
        combo.blockSignals(False)
        self.refresh_button.setEnabled(bool(refs))

    def clear(self) -> None:
        combo = self.domain_combo
        combo.blockSignals(True)
        combo.clear()
        combo.setEnabled(False)
        combo.blockSignals(False)
        self.refresh_button.setEnabled(False)
        for button in self.buttons:
            button.setEnabled(False)
        self.records = []
        self._provider = None
        self.table.setRowCount(0)
        self.set_status("请先在「账号」页点「一键登录」", state="muted")

    def current_ref(self) -> DomainRef | None:
        return self.domain_combo.currentData()

    def set_status(self, key: str, params: dict | None = None, state: str = "") -> None:
        """传「翻译键 + 参数」而不是翻译好的句子：换语言时状态栏要能重算。"""
        self.status.set_status(key, params, state)

    def _on_domain_changed(self, _text: str) -> None:
        if self.window.providers and self.current_ref() is not None:
            self.window.refresh_manage()

    # -- 表格 --------------------------------------------------------------
    def set_records(self, records: list[DNSRecord], provider: DnsProvider | None) -> None:
        self.records = records
        self._provider = provider
        self.render()

    def render(self) -> None:
        keyword = self.search_edit.text().strip().lower()
        type_filter = self.type_filter.currentData()
        rows = []
        for record in self.records:
            if type_filter != "全部" and record.rtype != type_filter:
                continue
            if keyword and keyword not in record.rr.lower() and keyword not in record.value.lower():
                continue
            rows.append(record)

        rows.sort(key=self._sort_key, reverse=not self._sort_asc)
        table = self.table
        table.setRowCount(len(rows))
        for row, record in enumerate(rows):
            anchor = cell(record.rr)
            anchor.setData(Qt.ItemDataRole.UserRole, record)
            table.setItem(row, 0, anchor)
            table.setItem(row, 1, cell(record.rtype, center=True))
            table.setItem(row, 2, cell(record.value))
            table.setItem(row, 3, cell(fmt_ttl(record.ttl), center=True))
            priority = str(record.priority) if record.priority else "-"
            table.setItem(row, 4, cell(priority, center=True))
            table.setItem(row, 5, cell(fmt_line(record.line), center=True))
            status_item = cell(fmt_status(record.status), center=True)
            status_item.setForeground(COLOR_ADD if is_enabled(record.status) else COLOR_FAIL)
            table.setItem(row, 6, status_item)
        for button in self.buttons:
            button.setEnabled(bool(self.records))
        if self._provider is not None and not self._provider.supports_disable:
            self.enable_button.setEnabled(False)
            self.disable_button.setEnabled(False)

    def _sort_key(self, record: DNSRecord):
        base = (record.rr != "@", record.rr.lower(), record.rtype.lower(), record.value.lower())
        column = self._sort_col
        if column == 1:
            return (record.rtype.lower(), base)
        if column == 2:
            return (record.value.lower(), base)
        if column == 3:
            return (int(record.ttl), base)
        if column == 4:
            return (int(record.priority or 0), base)
        if column == 5:
            return (fmt_line(record.line), base)
        if column == 6:
            return (fmt_status(record.status), base)
        return base

    def _on_header_clicked(self, column: int) -> None:
        if column == self._sort_col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = column
            self._sort_asc = True
        self.table.horizontalHeader().setSortIndicator(
            column,
            Qt.SortOrder.AscendingOrder if self._sort_asc else Qt.SortOrder.DescendingOrder)
        self.render()

    def selected_records(self) -> list[DNSRecord]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        records: list[DNSRecord] = []
        for row in rows:
            item = self.table.item(row, 0)
            record = item.data(Qt.ItemDataRole.UserRole) if item else None
            if record is not None:
                records.append(record)
        return records
