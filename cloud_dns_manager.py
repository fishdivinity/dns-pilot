# -*- coding: utf-8 -*-
"""云 DNS 管理器：桌面界面入口（PyQt6）。

界面分三页，对应一次典型的使用顺序：
  ① 账号     保存各云厂商的密钥，「一键登录」后汇总所有账号下的域名
  ② 批量迁移 读源域名记录、生成迁移计划、逐条写入目标域名
  ③ 解析管理 单域名的增删改查、启停、批量改 TTL

所有网络请求都在 Worker(QThread) 里跑，界面通过信号拿结果：云厂商接口
一次列表请求可能几百毫秒到数秒，放在主线程会卡住窗口。

业务逻辑不在这个文件里，分在 dnsmanager 包：
  config.py      配置读写、密钥加密（DPAPI）、数据保存位置
  models.py      记录模型、迁移计划生成与执行
  providers/     阿里云 / 腾讯云 / 华为云 / Cloudflare 四个适配器
"""

from __future__ import annotations

import csv
import ipaddress
import os
import sys
import time
import uuid
from typing import Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QIcon
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from dnsmanager import __author__, __license__, __url__, __version__
from dnsmanager.config import (
    APP_NAME,
    APP_TITLE,
    app_dir,
    appdata_dir,
    config_path,
    load_config,
    move_config,
    save_config,
    set_data_dir,
)
from dnsmanager.i18n import LANGUAGES, set_language, t
from dnsmanager.ui.form import (
    COMBO_WIDTH,
    DIALOG_MARGIN,
    FIELD_WIDTH,
    SECTION_SPACING,
    TOTAL_WIDTH,
    fixed,
    make_form,
    section_label,
)
from dnsmanager.models import (
    LINE_LABELS,
    RECORD_TYPES,
    TTL_CHOICES,
    Account,
    DNSRecord,
    DomainRef,
    PlanItem,
    build_plan,
    execute_plan,
    fmt_line,
    fmt_status,
    fmt_ttl,
    is_enabled,
    is_pending,
)
from dnsmanager.providers import PROVIDER_LABELS, make_provider
from dnsmanager.providers.base import DnsProvider, ProviderError
from dnsmanager.theme import THEME_OPTIONS, apply_theme

COLOR_ADD = QColor("#1f9d55")
COLOR_UPDATE = QColor("#b7791f")
COLOR_SKIP = QColor("#8a8f98")
COLOR_DONE = QColor("#0b7285")
COLOR_FAIL = QColor("#c92a2a")


def _asset_path(name: str) -> str:
    """附带资源（图标）的位置：打包后从 _MEIPASS 读，源码运行从仓库根读。"""
    packed = getattr(sys, "_MEIPASS", None)
    base = packed or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "assets", name)


def app_icon() -> QIcon:
    """窗口与任务栏图标；资源缺失时返回空图标，不影响启动。"""
    for name in ("icon.ico", "icon-256.png"):
        path = _asset_path(name)
        if os.path.exists(path):
            return QIcon(path)
    return QIcon()


# ---------------------------------------------------------------------------
# 后台线程
# ---------------------------------------------------------------------------
class Worker(QThread):
    """把一段耗时函数挪到子线程执行，用信号把结果交回主线程。

    func 的签名固定为 func(log, progress)：log(str) 追加一行日志，
    progress(当前, 总数) 推进进度条。界面侧只连四个信号，不直接碰线程对象，
    这样所有窗口操作都留在主线程，避免跨线程改控件。
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    log = pyqtSignal(str)
    progress = pyqtSignal(int, int)

    def __init__(self, func, parent=None):
        super().__init__(parent)
        self._func = func

    def run(self) -> None:  # noqa: D401
        # 子线程里抛出的异常不会自动冒到界面上，必须先转成信号；否则线程静默退出，
        # 用户只看到按钮变灰却没有任何提示。
        try:
            result = self._func(self.log.emit, self.progress.emit)
        except ProviderError as exc:
            # 云厂商错误已经翻成人话，直接显示，不再加类名噪音
            self.failed.emit(exc.friendly())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.done.emit(result)


# ---------------------------------------------------------------------------
# 记录编辑对话框
# ---------------------------------------------------------------------------
class RecordDialog(QDialog):
    """新增或编辑一条解析记录。

    填主机记录时会实时算并显示完整域名，用户能立刻确认「www」最终落在哪个域名上；
    记录类型决定哪些字段有意义（只有 MX 用优先级），输入时顺便提示这个类型是干什么的。
    """

    def __init__(self, parent, domain: str, record: Optional[DNSRecord] = None,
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
            str(record.priority) if record and record.priority else "10")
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

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setFixedWidth(TOTAL_WIDTH)
        self.hint.setStyleSheet("color:#8a8f98;")

        self.fqdn_label = QLabel()
        self.fqdn_label.setStyleSheet("color:#8a8f98;")

        form = make_form()
        form.addRow(t("主机记录"), fixed(self.rr_edit, FIELD_WIDTH))
        form.addRow("", self.fqdn_label)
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
        if not rr or rr == "@":
            name = self.domain
        elif rr.lower() == self.domain.lower():
            name = self.domain
        else:
            name = f"{rr}.{self.domain}"
        self.fqdn_label.setText(t("完整域名：{name}", name=name))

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
        rr = self.rr_edit.text().strip()
        if not rr:
            raise ValueError(t("主机记录不能为空；根域名请填 @"))
        if rr.lower().endswith("." + self.domain.lower()):
            rr = rr[: -(len(self.domain) + 1)]
            self.rr_edit.setText(rr)
        if rr.lower() == self.domain.lower():
            self.rr_edit.setText("@")

        rtype = self.type_combo.currentText().upper()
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
                value = value.rstrip(".")
                self.value_edit.setText(value)
        try:
            ttl = int(self.ttl_combo.currentText().strip())
        except ValueError:
            raise ValueError(t("TTL 必须是整数秒")) from None
        if ttl < 1 or ttl > 86400:
            raise ValueError(t("TTL 取值范围为 1-86400 秒（免费版实际最小 600）"))

        if rtype == "MX":
            try:
                priority = int(self.priority_combo.currentText().strip())
            except ValueError:
                raise ValueError(t("MX 优先级需为 1-65535 的整数")) from None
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
# 主窗口
# ---------------------------------------------------------------------------
def _make_table(headers: list[str], widths: list[int], stretch_col: int = -1) -> QTableWidget:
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


def _cell(text: str, color: Optional[QColor] = None, center: bool = False) -> QTableWidgetItem:
    """造一个不可编辑的单元格；color 用来区分新增/覆盖/跳过与成功/失败。"""
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if color is not None:
        item.setForeground(QBrush(color))
    if center:
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def append_log(pane: QPlainTextEdit, text: str) -> None:
    """往日志面板追加一行（带时间戳）并滚到底部；面板还没建好时静默跳过。"""
    if pane is None:
        return
    pane.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")
    pane.verticalScrollBar().setValue(pane.verticalScrollBar().maximum())


# ---------------------------------------------------------------------------
# 账号对话框
# ---------------------------------------------------------------------------
class AccountDialog(QDialog):
    """添加或编辑一个账号。

    四个服务商的密钥叫法不同（AccessKey / SecretId / API Token），
    所以字段名、是否显示 Secret 都由 PROVIDER_UI 这张表驱动，切换服务商时整表重排。
    Cloudflare 只有 Token，Secret 行直接隐藏，避免用户以为少填了什么。
    """

    PROVIDER_UI = {
        "aliyun": ("阿里云（云解析 DNS）", "AccessKey ID", "AccessKey Secret",
                   "建议用只授权「云解析 DNS」的 RAM 子账号。"),
        "tencent": ("腾讯云（DNSPod）", "SecretId", "SecretKey",
                    "建议用只授权 DNSPod 的子账号。"),
        "huawei": ("华为云（DNS）", "AccessKey", "SecretKey",
                   "建议用只授权 DNS 的 IAM 用户。"),
        "cloudflare": ("Cloudflare（API Token）", "API Token", "（无需 Secret）",
                       "在 Cloudflare 后台创建带 Zone 读取 / DNS 编辑权限的 API Token。"),
    }

    def __init__(self, parent, account: Optional[Account] = None):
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
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setFixedWidth(TOTAL_WIDTH)
        self.hint.setStyleSheet("color:#8a8f98;")

        form = make_form()
        form.addRow(t("服务商"), fixed(self.provider_combo, FIELD_WIDTH))
        form.addRow(t("名称"), fixed(self.label_edit, FIELD_WIDTH))
        form.addRow(self.key_label, fixed(self.key_edit, FIELD_WIDTH))
        form.addRow(self.secret_label, self.secret_widget)
        form.addRow(t("API 地址"), fixed(self.endpoint_edit, FIELD_WIDTH))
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

        self.provider_combo.currentTextChanged.connect(lambda _: self._apply_provider())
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


# ---------------------------------------------------------------------------
# 设置对话框（数据保存位置）
# ---------------------------------------------------------------------------
class SettingsDialog(QDialog):
    """设置数据保存位置与外观。

    这里只负责收集选择；真正搬配置由主窗口做，失败时整个设置不生效，
    避免出现「界面说换好了、配置其实还在旧目录」。
    """

    def __init__(self, parent, current_file: str, current_theme: str = "auto",
                 current_language: str = "auto"):
        super().__init__(parent)
        self.setWindowTitle(t("设置"))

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
        path_edit.setFixedWidth(TOTAL_WIDTH)
        path_edit.setCursorPosition(0)
        path_edit.setToolTip(current_file)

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
        layout.addWidget(section_label(t("数据位置")))
        layout.addLayout(location)
        layout.addSpacing(SECTION_SPACING)
        layout.addWidget(buttons)

        for radio in (self.radio_app, self.radio_user, self.radio_custom):
            radio.toggled.connect(self._sync_custom)
        self._sync_custom()

    def _sync_custom(self) -> None:
        enabled = self.radio_custom.isChecked()
        self.custom_edit.setEnabled(enabled)
        self.custom_widget.setEnabled(True)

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
        except Exception as exc:  # noqa: BLE001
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

        title = QLabel(f"{t(APP_TITLE)} {__version__}")
        title.setStyleSheet("font-size:16px;font-weight:600;")

        # 路径是一整串，塞在整段文字里换行会被从中间折断；单独一个只读输入框：
        # 宽度固定、可横向滚动、可整段选中复制，长路径也不会把对话框撑变形。
        path_edit = QLineEdit(config_path())
        path_edit.setReadOnly(True)
        path_edit.setFixedWidth(TOTAL_WIDTH)
        path_edit.setCursorPosition(0)
        path_edit.setToolTip(config_path())

        def value(text: str) -> QLabel:
            label = QLabel(text)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            return label

        form = make_form()
        form.addRow(t("作者"), value(__author__))
        form.addRow(t("许可证"), value(__license__))
        form.addRow(t("项目地址"), value(__url__))
        form.addRow(t("配置文件"), path_edit)

        hint = QLabel(t("支持阿里云、腾讯云、华为云、Cloudflare 的跨账号、跨服务商解析管理。"))
        hint.setWordWrap(True)
        hint.setFixedWidth(TOTAL_WIDTH)
        hint.setStyleSheet("color:#8a8f98;")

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


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # 版本写进标题：用户报问题时截图就能带上版本号
        self.setWindowTitle(f"{t(APP_TITLE)} {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1240, 840)

        self.config = load_config()
        self.theme = self.config.get("theme", "auto")
        self.language = self.config.get("language", "auto")
        self.accounts: list[Account] = self.config.get("accounts", [])
        self.providers: dict[str, DnsProvider] = {}
        self.domains: list[DomainRef] = []
        self.plan: list[PlanItem] = []
        self.manage_records: list[DNSRecord] = []
        self.thread: Optional[Worker] = None
        self._busy_kind = ""
        # 源/目标下拉互斥还要能自动互换，这里三个字段是配套的：
        # _syncing_domains  程序自己在改下拉时置真，回调里据此跳过，避免来回触发
        # _last_source/_last_target  记上一次的选择，用户选了和对方重复的那项时才知道该换回哪个
        self._syncing_domains = False
        self._last_source: Optional[DomainRef] = None
        self._last_target: Optional[DomainRef] = None
        self._manage_sort_col = 0
        self._manage_sort_asc = True

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_accounts_tab(), t("① 账号"))
        self.tabs.addTab(self._build_migration_tab(), t("② 批量迁移"))
        self.tabs.addTab(self._build_manage_tab(), t("③ 解析管理"))
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage(t("就绪"))
        # 常驻在状态栏右侧：临时提示会在几秒后消失，作者与版本不该跟着消失
        author_label = QLabel(t("作者 {author} · v{version}",
                                author=__author__, version=__version__))
        author_label.setStyleSheet("color:#8a8f98;padding-right:8px;")
        self.statusBar().addPermanentWidget(author_label)
        self._refresh_account_table()
        try:
            self.styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 账号页
    # ------------------------------------------------------------------
    def _build_accounts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel(t("账号"))
        title.setStyleSheet("font-size:16px;font-weight:600;")
        desc = QLabel(t("支持阿里云、腾讯云、华为云、Cloudflare，可加多个账号；"
                        "点「一键登录」汇总管理所有域名。密钥只保存在本机，只发往对应云厂商的接口。"))
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#8a8f98;")

        self.account_table = _make_table([t("名称"), t("平台"), t("密钥")], [220, 110, 320],
                                        stretch_col=2)
        self.account_table.doubleClicked.connect(lambda _: self.edit_account())

        buttons = QHBoxLayout()
        self.login_button = QPushButton(t("一键登录"))
        self.login_button.setObjectName("primary")
        self.login_button.clicked.connect(self.login_all)
        self.add_account_button = QPushButton(t("添加账号"))
        self.add_account_button.clicked.connect(self.add_account)
        self.edit_account_button = QPushButton(t("编辑"))
        self.edit_account_button.clicked.connect(self.edit_account)
        self.delete_account_button = QPushButton(t("删除"))
        self.delete_account_button.clicked.connect(self.delete_account)
        open_dir = QPushButton(t("打开配置文件夹"))
        open_dir.clicked.connect(self._open_config_dir)
        settings = QPushButton(t("设置…"))
        settings.clicked.connect(self.open_settings)
        about = QPushButton(t("关于"))
        about.clicked.connect(self.show_about)
        buttons.addWidget(self.login_button)
        buttons.addWidget(self.add_account_button)
        buttons.addWidget(self.edit_account_button)
        buttons.addWidget(self.delete_account_button)
        buttons.addStretch(1)
        buttons.addWidget(open_dir)
        buttons.addWidget(settings)
        buttons.addWidget(about)

        self.login_status = QLabel(t("未登录"))
        self.login_status.setStyleSheet("font-weight:600;")

        tip = QLabel(t("登录后所有域名会合并到「批量迁移」和「解析管理」的下拉框里。"))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8a8f98;")

        layout.addWidget(title)
        layout.addWidget(desc)
        layout.addWidget(self.account_table, 1)
        layout.addLayout(buttons)
        layout.addWidget(self.login_status)
        layout.addWidget(tip)
        return page

    def _open_config_dir(self) -> None:
        folder = os.path.dirname(os.path.abspath(config_path()))
        try:
            os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, t("打开失败"), str(exc))

    def show_about(self) -> None:
        AboutDialog(self).exec()

    def open_settings(self) -> None:
        # 换目录时先复制配置再写指针：复制失败就整体放弃，不留下「指针指向空目录」
        dialog = SettingsDialog(self, config_path(), self.theme, self.language)
        if not dialog.exec():
            return
        new_dir = dialog.chosen_dir()
        old_dir = os.path.dirname(os.path.abspath(config_path()))
        if os.path.abspath(new_dir) != os.path.abspath(old_dir):
            try:
                move_config(new_dir)
                set_data_dir(new_dir)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.critical(self, t("保存位置失败"), str(exc))
                return
        new_theme = dialog.chosen_theme()
        if new_theme != self.theme:
            self.theme = new_theme
            apply_theme(QApplication.instance(), self.theme)
        new_language = dialog.chosen_language()
        language_changed = new_language != self.language
        self.language = new_language
        self._persist_config()
        if language_changed:
            self._switch_language(new_language)
            return
        self.statusBar().showMessage(t("配置已保存到：{path}", path=config_path()), 8000)

    def _switch_language(self, language: str) -> None:
        """换语言就地重建窗口，不要求用户重启程序。

        界面文字是在控件构造时一次性填好的，热改文本要遍历上百个控件、
        还容易漏，所以直接换一整套窗口；已登录的账号、域名、迁移计划、
        当前记录一起搬过去，用户不需要重新登录。
        """
        if self.thread is not None and self.thread.isRunning():
            QMessageBox.information(self, t("请稍候"), t("上一个任务仍在执行，请等待完成。"))
            return
        set_language(language)
        fresh = MainWindow()
        fresh._adopt_state(self)
        fresh.show()
        self.close()
        self.deleteLater()

    def _adopt_state(self, old: "MainWindow") -> None:
        """把旧窗口的内存状态搬到新窗口（仅用于换语言重建）。"""
        self.accounts = old.accounts
        self.providers = old.providers
        self.domains = old.domains
        self.plan = old.plan
        self.manage_records = old.manage_records
        self._refresh_account_table()
        if old.providers:
            self.login_status.setText(old.login_status.text())
            self.login_status.setStyleSheet(old.login_status.styleSheet())
        self._fill_domain_selectors()
        if self.plan:
            self._fill_plan_table()
            self.run_button.setEnabled(any(is_pending(item) for item in self.plan))
        if self.manage_records:
            self._render_manage_table()
            self.manage_status.setText(old.manage_status.text())

    def _on_system_theme_changed(self, _scheme=None) -> None:
        if self.theme == "auto":
            apply_theme(QApplication.instance(), "auto")
            self.statusBar().showMessage(t("外观已跟随系统变化"), 3000)

    def _refresh_account_table(self) -> None:
        table = self.account_table
        table.setRowCount(0)
        for account in self.accounts:
            row = table.rowCount()
            table.insertRow(row)
            name = _cell(t(account.label))
            name.setData(Qt.ItemDataRole.UserRole, account.id)
            table.setItem(row, 0, name)
            table.setItem(row, 1, _cell(t(account.provider_label), center=True))
            table.setItem(row, 2, _cell(account.masked_key))
        has_accounts = bool(self.accounts)
        self.login_button.setEnabled(has_accounts)
        self.edit_account_button.setEnabled(has_accounts)
        self.delete_account_button.setEnabled(has_accounts)
        if not has_accounts:
            self.login_status.setText(t("还没有账号，点「添加账号」开始"))

    def _selected_account(self) -> Optional[Account]:
        row = self.account_table.currentRow()
        if row < 0:
            return None
        cell = self.account_table.item(row, 0)
        account_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        return next((a for a in self.accounts if a.id == account_id), None)

    def _persist_config(self) -> None:
        # 账号页先于迁移页构建，保存配置可能发生在 source_combo 还不存在的时候，
        # 所以这里用 hasattr 兜底，而不是假定所有控件都已就绪。
        source = self.source_combo.currentData() if hasattr(self, "source_combo") else None
        target = self.target_combo.currentData() if hasattr(self, "target_combo") else None
        data = {
            "accounts": self.accounts,
            "overwrite": self.overwrite_check.isChecked() if hasattr(self, "overwrite_check") else True,
            "source": source.domain if source else self.config.get("source", ""),
            "target": target.domain if target else self.config.get("target", ""),
            "theme": self.theme,
            "language": self.language,
        }
        try:
            save_config(data)
        except Exception as exc:  # noqa: BLE001
            self.statusBar().showMessage(
                t("配置保存失败：{error}", error=f"{type(exc).__name__}: {exc}"), 8000)

    def add_account(self) -> None:
        dialog = AccountDialog(self)
        if not dialog.exec():
            return
        data = dialog.accept_data()
        self.accounts.append(Account(id=uuid.uuid4().hex, **data))
        self._persist_config()
        self._refresh_account_table()
        self.statusBar().showMessage(t("账号已添加，点「一键登录」连接"), 6000)

    def edit_account(self) -> None:
        account = self._selected_account()
        if account is None:
            QMessageBox.information(self, t("请选择账号"), t("请先在列表里选中一个账号。"))
            return
        dialog = AccountDialog(self, account)
        if not dialog.exec():
            return
        data = dialog.accept_data()
        account.provider = data["provider"]
        account.label = data["label"]
        account.key_id = data["key_id"]
        account.secret = data["secret"]
        account.endpoint = data["endpoint"]
        self._persist_config()
        self._refresh_account_table()
        self._reset_login()
        self.statusBar().showMessage(t("账号已更新，请重新「一键登录」"), 6000)

    def delete_account(self) -> None:
        account = self._selected_account()
        if account is None:
            QMessageBox.information(self, t("请选择账号"), t("请先在列表里选中一个账号。"))
            return
        answer = QMessageBox.question(
            self, t("删除账号"),
            t("确定删除账号「{label}」（{provider}）吗？\n只删除本机保存的密钥，不会影响云上的解析记录。",
              label=account.label, provider=t(account.provider_label)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.accounts = [a for a in self.accounts if a.id != account.id]
        self._persist_config()
        self._refresh_account_table()
        self._reset_login()
        self.statusBar().showMessage(t("账号已删除"), 5000)

    def _reset_login(self) -> None:
        self.providers.clear()
        self.domains = []
        self.plan = []
        self.manage_records = []
        for combo in (self.source_combo, self.target_combo, self.domain_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.setEnabled(False)
            combo.blockSignals(False)
        self.read_button.setEnabled(False)
        self.run_button.setEnabled(False)
        self.refresh_manage_button.setEnabled(False)
        for button in self.manage_buttons:
            button.setEnabled(False)
        self.plan_table.setRowCount(0)
        self.manage_table.setRowCount(0)
        self.login_status.setText(t("未登录"))
        self.login_status.setStyleSheet("font-weight:600;")

    def login_all(self) -> None:
        if not self.accounts:
            QMessageBox.information(self, t("没有账号"), t("请先点「添加账号」。"))
            return
        accounts = list(self.accounts)
        self.login_status.setText(t("登录中…"))
        self.login_status.setStyleSheet("font-weight:600;color:#b7791f;")

        def job(log, progress):
            providers: dict[str, DnsProvider] = {}
            domains: list[DomainRef] = []
            errors: list[str] = []
            for index, account in enumerate(accounts, 1):
                try:
                    provider = make_provider(account)
                    names = provider.list_domains()
                except ProviderError as exc:
                    errors.append(t("{label}（{provider}）：{message}", label=account.label,
                                    provider=t(account.provider_label), message=exc.friendly()))
                except Exception as exc:  # noqa: BLE001
                    errors.append(t("{label}：{detail}", label=account.label,
                                    detail=f"{type(exc).__name__}: {exc}"))
                else:
                    providers[account.id] = provider
                    domains.extend(DomainRef(account.id, account.label, account.provider, name)
                                   for name in names)
                    log(t("{account}（{provider}）：{count} 个域名", account=account.label,
                          provider=t(account.provider_label), count=len(names)))
                progress(index, len(accounts))
            return providers, domains, errors

        def done(result):
            providers, domains, errors = result
            self.providers = providers
            self.domains = sorted(domains, key=lambda ref: (ref.domain, ref.account_label))
            self._fill_domain_selectors()
            if providers:
                self.login_status.setText(
                    t("已登录 {accounts}/{total} 个账号，共 {zones} 个域名",
                      accounts=len(providers), total=len(accounts), zones=len(domains)))
                self.login_status.setStyleSheet("font-weight:600;color:#1f9d55;")
                self._persist_config()
                if self.domain_combo.currentData() is not None:
                    self.refresh_manage()
            else:
                self.login_status.setText(t("登录失败"))
                self.login_status.setStyleSheet("font-weight:600;color:#c92a2a;")
            if errors:
                QMessageBox.warning(self, t("部分账号登录失败"), "\n".join(errors))

        self._run(job, done, busy_text=t("正在登录各账号…"), busy_kind="login")

    # ------------------------------------------------------------------
    # 域名下拉
    # ------------------------------------------------------------------
    def _ref_text(self, ref: DomainRef) -> str:
        same_domain = [r for r in self.domains if r.domain == ref.domain]
        if len(same_domain) > 1:
            # 同名域名出现在多个账号下时必须带上账号名，否则下拉框里两条一模一样
            return t("{domain}（{account}）", domain=ref.domain, account=t(ref.account_label))
        return ref.domain

    def _ref_index(self, combo: QComboBox, ref: Optional[DomainRef]) -> int:
        if ref is None:
            return -1
        for index in range(combo.count()):
            if combo.itemData(index) == ref:
                return index
        return -1

    def _fill_ref_combo(self, combo: QComboBox, refs: list[DomainRef],
                        selected: Optional[DomainRef]) -> None:
        combo.blockSignals(True)
        combo.clear()
        for ref in refs:
            combo.addItem(self._ref_text(ref), ref)
        index = self._ref_index(combo, selected)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.setEnabled(bool(refs))
        combo.blockSignals(False)

    def _fill_domain_selectors(self) -> None:
        """登录或刷新后重填三个域名下拉框，并尽量保留用户原来的选择。

        源和目标必须不同：同账号同域名的选择没有意义。优先挑另一个账号下的
        同名域名（最常见的迁移场景），实在没有就挑任意一个不同域名。
        """
        refs = list(self.domains)
        if not refs:
            for combo in (self.source_combo, self.target_combo, self.domain_combo):
                combo.blockSignals(True)
                combo.clear()
                combo.setEnabled(False)
                combo.blockSignals(False)
            self.read_button.setEnabled(False)
            self.refresh_manage_button.setEnabled(False)
            self._last_source = None
            self._last_target = None
            return

        source = self._preferred_ref(self.source_combo.currentData(),
                                     self.config.get("source") or "", refs)
        target = self._preferred_ref(self.target_combo.currentData(),
                                     self.config.get("target") or "", refs)
        if target == source:
            target = next((ref for ref in refs if ref != source), source)
        if target == source and len({ref.domain for ref in refs}) > 1:
            target = next(ref for ref in refs if ref.domain != source.domain)

        manage = self.domain_combo.currentData()
        if manage not in refs:
            manage = target

        self._fill_ref_combo(self.source_combo, refs, source)
        self._fill_ref_combo(self.target_combo, refs, target)
        self._fill_ref_combo(self.domain_combo, refs, manage)
        self._last_source = self.source_combo.currentData()
        self._last_target = self.target_combo.currentData()
        self.read_button.setEnabled(len(refs) >= 2 and self.source_combo.currentData() != self.target_combo.currentData())
        self.refresh_manage_button.setEnabled(True)

    @staticmethod
    def _preferred_ref(current: Optional[DomainRef], domain: str,
                       refs: list[DomainRef]) -> Optional[DomainRef]:
        if current in refs:
            return current
        if domain:
            match = next((ref for ref in refs if ref.domain == domain), None)
            if match is not None:
                return match
        return refs[0]

    def _on_source_changed(self, _text: str) -> None:
        if self._syncing_domains:
            return
        ref = self.source_combo.currentData()
        previous = self._last_source
        self._last_source = ref
        if ref and previous and ref == self.target_combo.currentData() and previous != ref:
            self._swap_target(previous)

    def _on_target_changed(self, _text: str) -> None:
        if self._syncing_domains:
            return
        ref = self.target_combo.currentData()
        previous = self._last_target
        self._last_target = ref
        if ref and previous and ref == self.source_combo.currentData() and previous != ref:
            self._swap_source(previous)

    def _swap_target(self, ref: DomainRef) -> None:
        self._syncing_domains = True
        try:
            index = self._ref_index(self.target_combo, ref)
            if index >= 0:
                self.target_combo.setCurrentIndex(index)
            self._last_target = ref
        finally:
            self._syncing_domains = False
        self.statusBar().showMessage(
            t("源域名和目标域名不能相同，已自动互换：源 {source} → 目标 {target}",
              source=self._source_text(), target=ref.domain), 6000)

    def _swap_source(self, ref: DomainRef) -> None:
        self._syncing_domains = True
        try:
            index = self._ref_index(self.source_combo, ref)
            if index >= 0:
                self.source_combo.setCurrentIndex(index)
            self._last_source = ref
        finally:
            self._syncing_domains = False
        self.statusBar().showMessage(
            t("源域名和目标域名不能相同，已自动互换：源 {source} → 目标 {target}",
              source=ref.domain, target=self._target_text()), 6000)

    def _source_text(self) -> str:
        ref = self.source_combo.currentData()
        return self._ref_text(ref) if ref else "-"

    def _target_text(self) -> str:
        ref = self.target_combo.currentData()
        return self._ref_text(ref) if ref else "-"

    # ------------------------------------------------------------------
    # 迁移页
    # ------------------------------------------------------------------
    def _build_migration_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel(t("源域名")))
        self.source_combo = QComboBox()
        self.source_combo.setPlaceholderText(t("登录后自动加载"))
        self.source_combo.setMinimumWidth(230)
        self.source_combo.setMaximumWidth(420)
        self.source_combo.setEnabled(False)
        self.source_combo.currentTextChanged.connect(self._on_source_changed)
        row1.addWidget(self.source_combo)
        row1.addWidget(QLabel(t("目标域名")))
        self.target_combo = QComboBox()
        self.target_combo.setPlaceholderText(t("登录后自动加载"))
        self.target_combo.setMinimumWidth(230)
        self.target_combo.setMaximumWidth(420)
        self.target_combo.setEnabled(False)
        self.target_combo.currentTextChanged.connect(self._on_target_changed)
        row1.addWidget(self.target_combo)
        self.read_button = QPushButton(t("读取源记录"))
        self.read_button.clicked.connect(self.load_source)
        self.read_button.setEnabled(False)
        row1.addWidget(self.read_button)
        row1.addStretch(1)

        row2 = QHBoxLayout()
        self.overwrite_check = QCheckBox(t("覆盖目标已存在的同名同类型记录"))
        self.overwrite_check.setChecked(bool(self.config.get("overwrite", True)))
        row2.addWidget(self.overwrite_check)
        row2.addWidget(QLabel(t("TTL 策略")))
        self.ttl_policy = QComboBox()
        for policy in ("沿用源记录", "统一 600", "统一 3600"):
            self.ttl_policy.addItem(t(policy), policy)
        row2.addWidget(self.ttl_policy)
        row2.addWidget(QLabel(t("（NS/SOA 系统记录自动跳过）")))
        row2.addStretch(1)

        self.plan_table = _make_table(
            [t("选择"), t("主机记录"), t("完整域名"), t("类型"), t("记录值"), "TTL",
             t("优先级"), t("线路"), t("操作"), t("结果/说明")],
            [46, 110, 230, 70, 320, 70, 70, 80, 70, 320], stretch_col=9)
        self.plan_table.itemChanged.connect(self._on_plan_item_changed)

        self.migrate_log = QPlainTextEdit()
        self.migrate_log.setReadOnly(True)
        self.migrate_log.setMaximumBlockCount(3000)
        self.migrate_log.setPlaceholderText(t("迁移日志会显示在这里"))

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.plan_table)
        splitter.addWidget(self.migrate_log)
        splitter.setSizes([430, 200])

        actions = QHBoxLayout()
        select_all = QPushButton(t("全选"))
        select_all.clicked.connect(lambda: self._set_all_checked(True))
        select_none = QPushButton(t("全不选"))
        select_none.clicked.connect(lambda: self._set_all_checked(False))
        export_button = QPushButton(t("导出计划 CSV"))
        export_button.clicked.connect(self.export_plan)
        self.run_button = QPushButton(t("开始迁移"))
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self.start_migration)
        actions.addWidget(select_all)
        actions.addWidget(select_none)
        actions.addWidget(export_button)
        actions.addStretch(1)
        actions.addWidget(self.run_button)

        self.migrate_progress = QProgressBar()
        self.migrate_progress.setVisible(False)
        self.migrate_progress.setTextVisible(True)

        layout.addLayout(row1)
        layout.addLayout(row2)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.migrate_progress)
        layout.addLayout(actions)
        return page

    def load_source(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        source_ref = self.source_combo.currentData()
        target_ref = self.target_combo.currentData()
        if source_ref is None or target_ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先登录并选择源域名和目标域名。"))
            return
        if source_ref == target_ref:
            QMessageBox.warning(self, t("域名相同"), t("源域名和目标域名不能相同。"))
            return
        source_provider = self.providers.get(source_ref.account_id)
        target_provider = self.providers.get(target_ref.account_id)
        if source_provider is None or target_provider is None:
            QMessageBox.warning(self, t("账号未登录"),
                                t("所选域名所属账号还没登录成功，请重新「一键登录」。"))
            return

        overwrite = self.overwrite_check.isChecked()
        policy = self.ttl_policy.currentData()
        ttl_override = 600 if policy == "统一 600" else 3600 if policy == "统一 3600" else None

        def job(log, _progress):
            log(t("读取源域名 {domain}（{account}）的解析记录…", domain=source_ref.domain,
                  account=source_ref.account_label))
            src = source_provider.list_records(source_ref.domain)
            log(t("源域名共 {count} 条记录", count=len(src)))
            log(t("读取目标域名 {domain}（{account}）的现有记录…", domain=target_ref.domain,
                  account=target_ref.account_label))
            tgt = target_provider.list_records(target_ref.domain)
            log(t("目标域名现有 {count} 条记录", count=len(tgt)))
            plan = build_plan(src, tgt, overwrite=overwrite, ttl_override=ttl_override,
                              target_domain=target_ref.domain)
            add = sum(1 for i in plan if i.action == "add")
            upd = sum(1 for i in plan if i.action == "update")
            skip = len(plan) - add - upd
            log(t("计划：新建 {add} 条，覆盖 {update} 条，跳过 {skip} 条",
                  add=add, update=upd, skip=skip))
            return plan

        def done(plan):
            self.plan = plan
            self._fill_plan_table()
            self.run_button.setEnabled(any(is_pending(i) for i in plan))
            self.statusBar().showMessage(t("源记录读取完成"), 5000)

        self.migrate_progress.setVisible(False)
        self.migrate_log.clear()
        self._run(job, done, log_pane=self.migrate_log, busy_text=t("正在读取解析记录…"))

    def _fill_plan_table(self) -> None:
        table = self.plan_table
        table.blockSignals(True)
        table.setRowCount(0)
        for row, item in enumerate(self.plan):
            table.insertRow(row)
            record = item.record
            checkbox = QTableWidgetItem()
            checkbox.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            if is_pending(item):
                checkbox.setFlags(checkbox.flags() | Qt.ItemFlag.ItemIsEnabled)
                checkbox.setCheckState(Qt.CheckState.Checked)
            else:
                checkbox.setCheckState(Qt.CheckState.Unchecked)
                checkbox.setForeground(QBrush(COLOR_SKIP))
            checkbox.setData(Qt.ItemDataRole.UserRole, item)
            table.setItem(row, 0, checkbox)

            color = {"add": COLOR_ADD, "update": COLOR_UPDATE, "skip": COLOR_SKIP}.get(item.action)
            if item.result == "done":
                color = COLOR_DONE
            elif item.result == "failed":
                color = COLOR_FAIL

            table.setItem(row, 1, _cell(record.rr, color))
            table.setItem(row, 2, _cell(item.fqdn, color))
            table.setItem(row, 3, _cell(record.rtype, color, True))
            table.setItem(row, 4, _cell(record.value, color))
            table.setItem(row, 5, _cell(fmt_ttl(item.target_ttl), color, True))
            table.setItem(row, 6, _cell(str(record.priority) if record.priority else "-", color, True))
            table.setItem(row, 7, _cell(fmt_line(record.line), color, True))
            table.setItem(row, 8, _cell(item.label, color, True))
            result_text = item.message or (t("待执行") if item.action in ("add", "update") else item.note)
            table.setItem(row, 9, _cell(result_text, color))
        table.blockSignals(False)

    def _on_plan_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            self.statusBar().showMessage(t("已选 {count} 条待执行", count=len(self._selected_items())), 3000)

    def _selected_items(self) -> list[PlanItem]:
        selected: list[PlanItem] = []
        for row in range(self.plan_table.rowCount()):
            cell = self.plan_table.item(row, 0)
            if cell is None or cell.checkState() != Qt.CheckState.Checked:
                continue
            item = cell.data(Qt.ItemDataRole.UserRole)
            if isinstance(item, PlanItem) and is_pending(item):
                selected.append(item)
        return selected

    def _set_all_checked(self, checked: bool) -> None:
        table = self.plan_table
        table.blockSignals(True)
        for row in range(table.rowCount()):
            cell = table.item(row, 0)
            data = cell.data(Qt.ItemDataRole.UserRole) if cell else None
            if not isinstance(data, PlanItem) or not is_pending(data):
                continue
            cell.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        table.blockSignals(False)
        self.statusBar().showMessage(t("已选 {count} 条待执行", count=len(self._selected_items())), 3000)

    def start_migration(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        items = self._selected_items()
        if not items:
            QMessageBox.information(self, t("没有可执行记录"), t("请先读取源记录，并勾选要迁移的记录。"))
            return
        target_ref = self.target_combo.currentData()
        target_provider = self.providers.get(target_ref.account_id) if target_ref else None
        if target_ref is None or target_provider is None:
            QMessageBox.warning(self, t("目标未就绪"), t("目标域名所属账号还没登录成功。"))
            return
        adds = sum(1 for i in items if i.action == "add")
        updates = len(items) - adds
        answer = QMessageBox.question(
            self, t("确认迁移"),
            t("将向 {domain}（{account}）写入 {total} 条记录（新建 {adds} 条，覆盖 {updates} 条）。"
              "\n源域名：{source}\n\n确定继续吗？",
              domain=target_ref.domain, account=target_ref.account_label, total=len(items),
              adds=adds, updates=updates, source=self._source_text()),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.migrate_progress.setVisible(True)
        self.migrate_progress.setRange(0, max(len(items), 1))
        self.migrate_progress.setValue(0)

        def job(log, progress):
            return execute_plan(target_provider, target_ref.domain, items, log, progress)

        def done(result_items):
            self.plan = result_items
            self._fill_plan_table()
            self.run_button.setEnabled(any(is_pending(i) for i in result_items))
            ok = sum(1 for i in result_items if i.result == "done")
            bad = sum(1 for i in result_items if i.result == "failed")
            self.statusBar().showMessage(t("迁移完成：成功 {ok}，失败 {bad}", ok=ok, bad=bad), 8000)
            append_log(self.migrate_log, t("迁移完成：成功 {ok}，失败 {bad}", ok=ok, bad=bad))
            current = self.domain_combo.currentData()
            if current is not None and current.domain == target_ref.domain:
                self.refresh_manage()
            QMessageBox.information(self, t("迁移完成"),
                                    t("成功 {ok} 条，失败 {bad} 条。\n详情见日志。", ok=ok, bad=bad))

        self._run(job, done, log_pane=self.migrate_log, busy_text=t("正在写入目标域名…"),
                  progress_bar=self.migrate_progress)

    def export_plan(self) -> None:
        if not self.plan:
            QMessageBox.information(self, t("没有数据"), t("请先读取源记录。"))
            return
        target_ref = self.target_combo.currentData()
        name = target_ref.domain if target_ref else t("目标")
        path, _ = QFileDialog.getSaveFileName(
            self, t("导出迁移计划"), t("迁移计划_{name}.csv", name=name), t("CSV 文件 (*.csv)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow([t("主机记录"), t("完整域名"), t("类型"), t("记录值"), "TTL",
                                 t("优先级"), t("线路"), t("操作"), t("结果"), t("说明")])
                for item in self.plan:
                    record = item.record
                    writer.writerow([record.rr, item.fqdn, record.rtype, record.value,
                                     fmt_ttl(item.target_ttl), record.priority or "",
                                     fmt_line(record.line),
                                     item.label, item.result or t("待执行"),
                                     item.message or item.note])
        except OSError as exc:
            QMessageBox.critical(self, t("导出失败"), str(exc))
            return
        self.statusBar().showMessage(t("已导出 {path}", path=path), 6000)

    # ------------------------------------------------------------------
    # 解析管理页
    # ------------------------------------------------------------------
    def _build_manage_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.addWidget(QLabel(t("域名")))
        self.domain_combo = QComboBox()
        self.domain_combo.setEditable(False)
        self.domain_combo.setPlaceholderText(t("登录后自动加载"))
        self.domain_combo.setMinimumWidth(240)
        self.domain_combo.setMaximumWidth(420)
        self.domain_combo.setEnabled(False)
        self.domain_combo.currentTextChanged.connect(self._on_manage_domain_changed)
        row.addWidget(self.domain_combo)
        self.refresh_manage_button = QPushButton(t("刷新记录"))
        self.refresh_manage_button.clicked.connect(self.refresh_manage)
        self.refresh_manage_button.setEnabled(False)
        row.addWidget(self.refresh_manage_button)
        row.addSpacing(20)
        row.addWidget(QLabel(t("搜索")))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(t("主机记录 / 记录值"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._render_manage_table)
        row.addWidget(self.search_edit, 1)
        row.addWidget(QLabel(t("类型")))
        self.type_filter = QComboBox()
        self.type_filter.addItem(t("全部"), "全部")
        for rtype in RECORD_TYPES:
            self.type_filter.addItem(rtype, rtype)
        self.type_filter.currentTextChanged.connect(lambda _: self._render_manage_table())
        row.addWidget(self.type_filter)

        self.manage_table = _make_table(
            [t("主机记录"), t("类型"), t("记录值"), "TTL", t("优先级"), t("线路"), t("状态")],
            [130, 80, 380, 70, 70, 90, 80], stretch_col=2)
        self.manage_table.doubleClicked.connect(lambda _: self.edit_record())
        header = self.manage_table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._manage_sort_col, Qt.SortOrder.AscendingOrder)
        header.setToolTip(t("点击列标题排序，再点一次切换升序/降序"))
        header.sectionClicked.connect(self._on_manage_header_clicked)

        buttons = QHBoxLayout()
        add_button = QPushButton(t("新增解析"))
        add_button.clicked.connect(self.add_record)
        edit_button = QPushButton(t("编辑"))
        edit_button.clicked.connect(self.edit_record)
        delete_button = QPushButton(t("删除"))
        delete_button.clicked.connect(self.delete_records)
        enable_button = QPushButton(t("启用解析"))
        enable_button.clicked.connect(lambda: self.set_selected_status(True))
        disable_button = QPushButton(t("暂停解析"))
        disable_button.clicked.connect(lambda: self.set_selected_status(False))
        batch_ttl_button = QPushButton(t("批量改 TTL"))
        batch_ttl_button.clicked.connect(self.batch_update_ttl)
        self.enable_button = enable_button
        self.disable_button = disable_button
        self.manage_buttons = [edit_button, delete_button, enable_button, disable_button, batch_ttl_button]
        for button in self.manage_buttons:
            button.setEnabled(False)
        buttons.addWidget(add_button)
        buttons.addWidget(edit_button)
        buttons.addWidget(delete_button)
        buttons.addSpacing(16)
        buttons.addWidget(enable_button)
        buttons.addWidget(disable_button)
        buttons.addSpacing(16)
        buttons.addWidget(batch_ttl_button)
        buttons.addStretch(1)

        self.manage_status = QLabel(t("请先在「账号」页点「一键登录」"))
        self.manage_status.setStyleSheet("color:#8a8f98;")

        layout.addLayout(row)
        layout.addWidget(self.manage_table, 1)
        layout.addLayout(buttons)
        layout.addWidget(self.manage_status)
        return page

    def _on_manage_domain_changed(self, _text: str) -> None:
        if self.providers and self.domain_combo.currentData() is not None:
            self.refresh_manage()

    def refresh_manage(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        ref = self.domain_combo.currentData()
        if ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先选择要管理的域名。"))
            return
        provider = self.providers.get(ref.account_id)
        if provider is None:
            QMessageBox.warning(self, t("账号未登录"), t("该域名所属账号还没登录成功。"))
            return
        self.manage_status.setText(
            t("正在读取 {domain}（{account}）的记录…", domain=ref.domain,
              account=ref.account_label))

        def job(_log, _progress):
            return provider.list_records(ref.domain)

        def done(records):
            self.manage_records = records
            self._render_manage_table()
            self.manage_status.setText(
                t("{domain}（{account}）共 {count} 条记录｜正常 {active}，暂停 {disabled}",
                  domain=ref.domain, account=ref.account_label, count=len(records),
                  active=sum(1 for r in records if is_enabled(r.status)),
                  disabled=sum(1 for r in records if not is_enabled(r.status))))

        self._run(job, done, busy_text=t("正在读取 {domain} 的记录…", domain=ref.domain),
                  busy_kind="manage")

    def _render_manage_table(self) -> None:
        keyword = self.search_edit.text().strip().lower()
        type_filter = self.type_filter.currentData()
        rows = []
        for record in self.manage_records:
            if type_filter != "全部" and record.rtype != type_filter:
                continue
            if keyword and keyword not in record.rr.lower() and keyword not in record.value.lower():
                continue
            rows.append(record)

        table = self.manage_table
        rows.sort(key=self._manage_sort_key, reverse=not self._manage_sort_asc)
        table.setRowCount(0)
        for row, record in enumerate(rows):
            table.insertRow(row)
            anchor = _cell(record.rr)
            anchor.setData(Qt.ItemDataRole.UserRole, record)
            table.setItem(row, 0, anchor)
            table.setItem(row, 1, _cell(record.rtype, center=True))
            table.setItem(row, 2, _cell(record.value))
            table.setItem(row, 3, _cell(fmt_ttl(record.ttl), center=True))
            table.setItem(row, 4, _cell(str(record.priority) if record.priority else "-", center=True))
            table.setItem(row, 5, _cell(fmt_line(record.line), center=True))
            status_item = _cell(fmt_status(record.status), center=True)
            status_item.setForeground(COLOR_ADD if is_enabled(record.status) else COLOR_FAIL)
            table.setItem(row, 6, status_item)
        for button in self.manage_buttons:
            button.setEnabled(bool(self.manage_records))
        ref = self.domain_combo.currentData()
        provider = self.providers.get(ref.account_id) if ref else None
        if provider is not None and not provider.supports_disable:
            self.enable_button.setEnabled(False)
            self.disable_button.setEnabled(False)

    def _manage_sort_key(self, record: DNSRecord):
        base = (record.rr != "@", record.rr.lower(), record.rtype.lower(), record.value.lower())
        column = self._manage_sort_col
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

    def _on_manage_header_clicked(self, column: int) -> None:
        if column == self._manage_sort_col:
            self._manage_sort_asc = not self._manage_sort_asc
        else:
            self._manage_sort_col = column
            self._manage_sort_asc = True
        self.manage_table.horizontalHeader().setSortIndicator(
            column,
            Qt.SortOrder.AscendingOrder if self._manage_sort_asc else Qt.SortOrder.DescendingOrder)
        self._render_manage_table()

    def _selected_records(self) -> list[DNSRecord]:
        rows = sorted({index.row() for index in self.manage_table.selectionModel().selectedRows()})
        records: list[DNSRecord] = []
        for row in rows:
            cell = self.manage_table.item(row, 0)
            record = cell.data(Qt.ItemDataRole.UserRole) if cell else None
            if record is not None:
                records.append(record)
        return records

    def _current_ref(self) -> Optional[DomainRef]:
        ref = self.domain_combo.currentData()
        if ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先登录并选择域名。"))
        return ref

    def _provider_for(self, ref: Optional[DomainRef]) -> Optional[DnsProvider]:
        if ref is None:
            return None
        provider = self.providers.get(ref.account_id)
        if provider is None:
            QMessageBox.warning(self, t("账号未登录"),
                                t("该域名所属账号还没登录成功，请重新「一键登录」。"))
        return provider

    def add_record(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        dialog = RecordDialog(self, ref.domain, line_enabled=provider.supports_line)
        if not dialog.exec():
            return
        data = dialog.result_data()

        def job(log, _progress):
            record_id = provider.create_record(
                ref.domain, data["rr"], data["rtype"], data["value"],
                ttl=data["ttl"], priority=data["priority"], line=data["line"])
            log(t("新增 {host}.{domain} {type} → {value}", host=data["rr"], domain=ref.domain,
                  type=data["rtype"], value=data["value"]))
            return record_id

        def done(_record_id):
            QMessageBox.information(self, t("已新增"),
                                    f"{data['rr']}.{ref.domain}  {data['rtype']}  {data['value']}")
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在新增解析…"))

    def edit_record(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self._selected_records()
        if len(records) != 1:
            QMessageBox.information(self, t("请选择一条"), t("编辑前请选中恰好一条记录。"))
            return
        record = records[0]
        dialog = RecordDialog(self, ref.domain, record, line_enabled=provider.supports_line)
        if not dialog.exec():
            return
        data = dialog.result_data()

        def job(log, _progress):
            provider.modify_record(record.record_id, ref.domain, data["rr"], data["rtype"],
                                   data["value"], ttl=data["ttl"], priority=data["priority"],
                                   line=data["line"])
            log(t("更新 {fqdn} {type} {old} → {new}", fqdn=record.fqdn, type=record.rtype,
                  old=record.value, new=data["value"]))
            return True

        def done(_ok):
            self.statusBar().showMessage(t("修改已生效"), 5000)
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在保存修改…"))

    def delete_records(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self._selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"), t("请先在表格中选中要删除的记录（可多选）。"))
            return
        preview = "\n".join(f"  {r.rr}  {r.rtype}  {r.value}" for r in records[:6])
        more = "" if len(records) <= 6 else t("\n  …等共 {count} 条", count=len(records))
        answer = QMessageBox.question(
            self, t("确认删除"),
            t("将永久删除以下 {count} 条解析记录，删除后无法恢复：\n\n{preview}{more}\n\n确定删除吗？",
              count=len(records), preview=preview, more=more),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        def job(_log, _progress):
            ok, errors = 0, []
            for record in records:
                try:
                    provider.remove_record(record.record_id, ref.domain)
                    ok += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn} {type}：{message}", fqdn=record.fqdn,
                                    type=record.rtype, message=exc.friendly()))
            return ok, errors

        def done(result):
            ok, errors = result
            self.statusBar().showMessage(t("已删除 {ok}/{total} 条", ok=ok, total=len(records)), 5000)
            if errors:
                QMessageBox.warning(self, t("部分记录删除失败"), "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在删除…"))

    def set_selected_status(self, enable: bool) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self._selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"), t("请先选中记录（可多选）。"))
            return
        # 两种操作各用自己的句子，而不是把动词塞进 "已{action}…" 里拼：
        # 英文的启用/暂停不是加个后缀就能变形的。
        if enable:
            done_text, failed_title, busy_text = (
                t("已启用 {ok}/{total} 条"), t("部分记录启用失败"), t("正在启用…"))
        else:
            done_text, failed_title, busy_text = (
                t("已暂停 {ok}/{total} 条"), t("部分记录暂停失败"), t("正在暂停…"))

        def job(_log, _progress):
            ok, errors = 0, []
            for record in records:
                try:
                    provider.set_enabled(record.record_id, ref.domain, enable)
                    ok += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn}：{message}", fqdn=record.fqdn,
                                    message=exc.friendly()))
            return ok, errors

        def done(result):
            ok, errors = result
            self.statusBar().showMessage(done_text.format(ok=ok, total=len(records)), 5000)
            if errors:
                QMessageBox.warning(self, failed_title, "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done, busy_text=busy_text)

    def batch_update_ttl(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self._selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"),
                                    t("请先选中要修改的记录（可多选，Ctrl+A 全选）。"))
            return
        ttl, accepted = QInputDialog.getInt(
            self, t("批量修改 TTL"),
            t("把选中的 {count} 条记录的 TTL 统一改成（秒）：\n600 = 10 分钟，3600 = 1 小时",
              count=len(records)),
            600, 600, 86400, 600)
        if not accepted:
            return

        def job(_log, _progress):
            changed, errors = 0, []
            for record in records:
                try:
                    provider.modify_record(record.record_id, ref.domain, record.rr, record.rtype,
                                           record.value, ttl=ttl, priority=record.priority,
                                           line=record.line)
                    changed += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn} {type}：{message}", fqdn=record.fqdn,
                                    type=record.rtype, message=exc.friendly()))
            return changed, errors

        def done(result):
            changed, errors = result
            self.statusBar().showMessage(
                t("已将 {changed}/{total} 条记录的 TTL 改为 {ttl} 秒", changed=changed,
                  total=len(records), ttl=ttl), 6000)
            if errors:
                QMessageBox.warning(self, t("部分记录修改失败"), "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done,
                  busy_text=t("正在把 {count} 条记录的 TTL 改为 {ttl} 秒…",
                              count=len(records), ttl=ttl))

    # ------------------------------------------------------------------
    # 线程辅助
    # ------------------------------------------------------------------
    def _run(self, func, on_done, log_pane: Optional[QPlainTextEdit] = None,
             busy_text: str = "", progress_bar: Optional[QProgressBar] = None,
             busy_kind: str = "") -> None:
        """把 func 丢到后台线程，完成后调 on_done(result)。

        同一时刻只允许一个任务：上一个没结束时直接提示，而不是排队——
        队列里的第二个任务往往已经基于过期的数据了。

        busy_kind 说明这次是哪类任务（"login" / "manage"），失败时据此把对应
        标签从「正在…」改成「失败」。
        """
        busy_text = busy_text or t("处理中…")
        if self.thread is not None and self.thread.isRunning():
            QMessageBox.information(self, t("请稍候"), t("上一个任务仍在执行，请等待完成。"))
            return
        self.statusBar().showMessage(busy_text)
        self._busy_kind = busy_kind
        worker = Worker(func, self)
        if log_pane is not None:
            worker.log.connect(lambda text: append_log(log_pane, text))
        if progress_bar is not None:
            progress_bar.setVisible(True)
            progress_bar.setRange(0, 0)
            progress_bar.setFormat("%v/%m")
            worker.progress.connect(lambda cur, total: self._on_progress(progress_bar, cur, total))

        def finish(result):
            self.thread = None
            self._busy_kind = ""
            if progress_bar is not None:
                progress_bar.setVisible(False)
            on_done(result)
            if self.statusBar().currentMessage() == busy_text:
                self.statusBar().showMessage(t("就绪"), 3000)

        def fail(message):
            self.thread = None
            if progress_bar is not None:
                progress_bar.setVisible(False)
            self._on_task_failed(message, log_pane)

        worker.done.connect(finish)
        worker.failed.connect(fail)
        worker.finished.connect(worker.deleteLater)
        self.thread = worker
        worker.start()

    def _on_progress(self, bar: QProgressBar, current: int, total: int) -> None:
        bar.setRange(0, max(total, 1))
        bar.setValue(current)
        bar.setFormat(f"{current}/{total}")

    def _on_task_failed(self, message: str, log_pane: Optional[QPlainTextEdit]) -> None:
        if log_pane is not None:
            append_log(log_pane, t("错误：{message}", message=message))
        self.statusBar().showMessage(t("操作失败"), 6000)
        # 按任务类型收尾，而不是比对标签上的文字：文案会随语言变，状态不该跟着变
        if self._busy_kind == "login":
            self.login_status.setText(t("登录失败"))
            self.login_status.setStyleSheet("font-weight:600;color:#c92a2a;")
        elif self._busy_kind == "manage":
            self.manage_status.setText(t("读取失败，请检查域名或网络"))
        self._busy_kind = ""
        QMessageBox.critical(self, t("操作失败"), message)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def _print_version() -> None:
    print(f"{t(APP_TITLE)} {__version__}")
    print(t("作者：{author}", author=__author__))
    print(t("许可证：{license}", license=__license__))
    print(t("项目地址：{url}", url=__url__))


def main() -> int:
    # 语言要在任何界面文案被取用之前定下来：按钮、表头都是建窗口时一次性填好的，
    # 之后再改语言不会回头刷新已经建好的控件。
    config = load_config()
    set_language(config.get("language", "auto"))

    # --version / --help 在创建 QApplication 之前处理：命令行下不该为了打印一行
    # 版本号去初始化整个 GUI 栈（无显示环境时 QApplication 会直接失败）。
    argv = sys.argv[1:]
    if any(arg in ("-v", "--version") for arg in argv):
        _print_version()
        return 0
    if any(arg in ("-h", "--help") for arg in argv):
        print(t("用法：python cloud_dns_manager.py [--version] [--help]"))
        print(t("不带参数时打开图形界面。"))
        return 0

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    app.setFont(QFont("Microsoft YaHei UI", 9))
    apply_theme(app, config.get("theme", "auto"))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
