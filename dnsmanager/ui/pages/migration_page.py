"""② 批量迁移页：选源 / 目标域名、读取记录、勾选计划、执行与导出。"""

from __future__ import annotations

from collections import Counter

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...i18n import t
from ...models import DomainRef, PlanItem, fmt_line, fmt_ttl, is_pending
from ..widgets import (
    COLOR_ADD,
    COLOR_DONE,
    COLOR_FAIL,
    COLOR_SKIP,
    COLOR_UPDATE,
    cell,
    make_table,
    ref_text,
)


class MigrationPage(QWidget):
    """源/目标选择 + 迁移计划表。

    「源和目标不能相同、选重了就自动互换」这套规则留在这里：它只关于这两个
    下拉框。读记录、写记录是网络动作，由主窗口调度。
    """

    def __init__(self, window):
        super().__init__()
        self.window = window
        self._boxes: list[QCheckBox] = []
        self._syncing = False
        self._last_source: DomainRef | None = None
        self._last_target: DomainRef | None = None
        # 同名域名出现在多个账号下时要带上账号名，先数一遍再格式化，别每个选项扫一次
        self._domain_counts: Counter = Counter()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self.source_combo = QComboBox()
        self.source_combo.setPlaceholderText(t("登录后自动加载"))
        self.source_combo.setMinimumWidth(230)
        self.source_combo.setMaximumWidth(420)
        self.source_combo.setEnabled(False)
        self.source_combo.currentTextChanged.connect(self._on_source_changed)
        self.target_combo = QComboBox()
        self.target_combo.setPlaceholderText(t("登录后自动加载"))
        self.target_combo.setMinimumWidth(230)
        self.target_combo.setMaximumWidth(420)
        self.target_combo.setEnabled(False)
        self.target_combo.currentTextChanged.connect(self._on_target_changed)
        self.read_button = QPushButton(t("读取源记录"))
        self.read_button.clicked.connect(window.load_source)
        self.read_button.setEnabled(False)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel(t("源域名")))
        row1.addWidget(self.source_combo)
        row1.addWidget(QLabel(t("目标域名")))
        row1.addWidget(self.target_combo)
        row1.addWidget(self.read_button)
        row1.addStretch(1)

        self.overwrite_check = QCheckBox(t("覆盖目标已存在的同名同类型记录"))
        self.overwrite_check.setChecked(bool(window.config.get("overwrite", True)))
        self.ttl_policy = QComboBox()
        for policy in ("沿用源记录", "统一 600", "统一 3600"):
            self.ttl_policy.addItem(t(policy), policy)

        row2 = QHBoxLayout()
        row2.addWidget(self.overwrite_check)
        row2.addWidget(QLabel(t("TTL 策略")))
        row2.addWidget(self.ttl_policy)
        row2.addWidget(QLabel(t("（NS/SOA 系统记录自动跳过）")))
        row2.addStretch(1)

        self.plan_table = make_table(
            [t("选择"), t("主机记录"), t("完整域名"), t("类型"), t("记录值"), "TTL",
             t("优先级"), t("线路"), t("操作"), t("结果/说明")],
            [46, 110, 230, 70, 320, 70, 70, 80, 70, 320], stretch_col=9)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        self.log.setPlaceholderText(t("迁移日志会显示在这里"))

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.plan_table)
        splitter.addWidget(self.log)
        splitter.setSizes([430, 200])

        select_all = QPushButton(t("全选"))
        select_all.clicked.connect(lambda: self.set_all_checked(True))
        select_none = QPushButton(t("全不选"))
        select_none.clicked.connect(lambda: self.set_all_checked(False))
        export_button = QPushButton(t("导出计划 CSV"))
        export_button.clicked.connect(window.export_plan)
        self.run_button = QPushButton(t("开始迁移"))
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(window.start_migration)

        actions = QHBoxLayout()
        actions.addWidget(select_all)
        actions.addWidget(select_none)
        actions.addWidget(export_button)
        actions.addStretch(1)
        actions.addWidget(self.run_button)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setTextVisible(True)

        layout.addLayout(row1)
        layout.addLayout(row2)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.progress)
        layout.addLayout(actions)

    # -- 选择 -------------------------------------------------------------
    def source_ref(self) -> DomainRef | None:
        return self.source_combo.currentData()

    def target_ref(self) -> DomainRef | None:
        return self.target_combo.currentData()

    def source_text(self) -> str:
        ref = self.source_ref()
        return self._ref_text(ref) if ref else "-"

    def target_text(self) -> str:
        ref = self.target_ref()
        return self._ref_text(ref) if ref else "-"

    def overwrite_enabled(self) -> bool:
        return self.overwrite_check.isChecked()

    def ttl_override(self) -> int | None:
        policy = self.ttl_policy.currentData()
        if policy == "统一 600":
            return 600
        return 3600 if policy == "统一 3600" else None

    def _ref_text(self, ref: DomainRef) -> str:
        return ref_text(ref, self._domain_counts)

    def _fill_combo(self, combo: QComboBox, refs: list[DomainRef],
                    selected: DomainRef | None) -> None:
        combo.blockSignals(True)
        combo.clear()
        for ref in refs:
            combo.addItem(self._ref_text(ref), ref)
        index = next((i for i in range(combo.count()) if combo.itemData(i) == selected), -1)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.setEnabled(bool(refs))
        combo.blockSignals(False)

    @staticmethod
    def _preferred(current: DomainRef | None, domain: str,
                   refs: list[DomainRef]) -> DomainRef | None:
        if current in refs:
            return current
        if domain:
            match = next((ref for ref in refs if ref.domain == domain), None)
            if match is not None:
                return match
        return refs[0]

    def set_refs(self, refs: list[DomainRef], saved_source: str = "",
                 saved_target: str = "") -> None:
        """登录/刷新后重填两个下拉框，并尽量保留用户原来的选择。"""
        self._domain_counts = Counter(ref.domain for ref in refs)
        if not refs:
            self.clear()
            return

        source = self._preferred(self.source_combo.currentData(), saved_source, refs)
        target = self._preferred(self.target_combo.currentData(), saved_target, refs)
        if target == source:
            target = next((ref for ref in refs if ref != source), source)
        if target == source and len({ref.domain for ref in refs}) > 1:
            target = next(ref for ref in refs if ref.domain != source.domain)

        self._fill_combo(self.source_combo, refs, source)
        self._fill_combo(self.target_combo, refs, target)
        self._last_source = self.source_combo.currentData()
        self._last_target = self.target_combo.currentData()
        self.read_button.setEnabled(
            len(refs) >= 2 and self._last_source != self._last_target)

    def clear(self) -> None:
        for combo in (self.source_combo, self.target_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.setEnabled(False)
            combo.blockSignals(False)
        self.read_button.setEnabled(False)
        self.run_button.setEnabled(False)
        self.plan_table.setRowCount(0)
        self._boxes = []
        self._last_source = None
        self._last_target = None

    def _on_source_changed(self, _text: str) -> None:
        if self._syncing:
            return
        ref = self.source_ref()
        previous = self._last_source
        self._last_source = ref
        if ref and previous and ref == self.target_ref() and previous != ref:
            self._swap_target(previous)

    def _on_target_changed(self, _text: str) -> None:
        if self._syncing:
            return
        ref = self.target_ref()
        previous = self._last_target
        self._last_target = ref
        if ref and previous and ref == self.source_ref() and previous != ref:
            self._swap_source(previous)

    def _swap_target(self, ref: DomainRef) -> None:
        self._syncing = True
        try:
            index = next((i for i in range(self.target_combo.count())
                          if self.target_combo.itemData(i) == ref), -1)
            if index >= 0:
                self.target_combo.setCurrentIndex(index)
            self._last_target = ref
        finally:
            self._syncing = False
        self.window.statusBar().showMessage(
            t("源域名和目标域名不能相同，已自动互换：源 {source} → 目标 {target}",
              source=self.source_text(), target=ref.domain), 6000)

    def _swap_source(self, ref: DomainRef) -> None:
        self._syncing = True
        try:
            index = next((i for i in range(self.source_combo.count())
                          if self.source_combo.itemData(i) == ref), -1)
            if index >= 0:
                self.source_combo.setCurrentIndex(index)
            self._last_source = ref
        finally:
            self._syncing = False
        self.window.statusBar().showMessage(
            t("源域名和目标域名不能相同，已自动互换：源 {source} → 目标 {target}",
              source=ref.domain, target=self.target_text()), 6000)

    # -- 计划表 ------------------------------------------------------------
    def fill_plan_table(self, plan: list[PlanItem]) -> None:
        """整表重建；勾选框收集到 _boxes 里，之后不再遍历控件树找它们。"""
        table = self.plan_table
        table.blockSignals(True)
        table.setRowCount(len(plan))
        boxes: list[QCheckBox] = []
        for row, item in enumerate(plan):
            # 用真的勾选框控件而不是单元格的可勾选状态：默认那个勾画在单元格最左，
            # 46px 宽的列里贴着边，和居中的表头对不齐。
            holder = QWidget()
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            checkbox = QCheckBox()
            checkbox.setObjectName("plan_check")
            checkbox.plan_item = item
            if is_pending(item):
                checkbox.setChecked(True)
            else:
                checkbox.setEnabled(False)
            checkbox.toggled.connect(self._on_check_toggled)
            holder_layout.addWidget(checkbox)
            table.setCellWidget(row, 0, holder)
            boxes.append(checkbox)

            record = item.record
            color = {"add": COLOR_ADD, "update": COLOR_UPDATE, "skip": COLOR_SKIP}.get(item.action)
            if item.result == "done":
                color = COLOR_DONE
            elif item.result == "failed":
                color = COLOR_FAIL

            table.setItem(row, 1, cell(record.rr, color))
            table.setItem(row, 2, cell(item.fqdn, color))
            table.setItem(row, 3, cell(record.rtype, color, True))
            table.setItem(row, 4, cell(record.value, color))
            table.setItem(row, 5, cell(fmt_ttl(item.target_ttl), color, True))
            priority = str(record.priority) if record.priority else "-"
            table.setItem(row, 6, cell(priority, color, True))
            table.setItem(row, 7, cell(fmt_line(record.line), color, True))
            table.setItem(row, 8, cell(item.label, color, True))
            result_text = item.message or (t("待执行") if item.action in ("add", "update")
                                           else item.note)
            table.setItem(row, 9, cell(result_text, color))
        table.blockSignals(False)
        self._boxes = boxes

    def _on_check_toggled(self, _checked: bool) -> None:
        self.window.statusBar().showMessage(
            t("已选 {count} 条待执行", count=len(self.selected_items())), 3000)

    def selected_items(self) -> list[PlanItem]:
        selected: list[PlanItem] = []
        for box in self._boxes:
            item = getattr(box, "plan_item", None)
            if not isinstance(item, PlanItem) or not is_pending(item):
                continue
            if box.isChecked() and box.isEnabled():
                selected.append(item)
        return selected

    def set_all_checked(self, checked: bool) -> None:
        for box in self._boxes:
            item = getattr(box, "plan_item", None)
            if not isinstance(item, PlanItem) or not is_pending(item):
                continue
            box.setChecked(checked)
        self.window.statusBar().showMessage(
            t("已选 {count} 条待执行", count=len(self.selected_items())), 3000)
