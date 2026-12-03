"""各个对话框：错误提示、解析记录、账号、设置与关于。

从主程序拆出来后只负责收集输入、展示结果：网络请求交给 worker，配置读写交给
config。颜色不在这里写死——灰色说明用 form.hint_label，状态文字用
widgets.set_state 挂 state，图标按钮用 widgets.icon_button，其余交给
style.qss 按 objectName / state 决定。
"""

from __future__ import annotations

import ipaddress
import os
from typing import ClassVar

from PyQt6.QtCore import QSize, Qt, QTimer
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
from ..config import APP_TITLE, app_dir, appdata_dir, config_path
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
from .widgets import break_long_words, icon_button, set_state, ui_icon
from .worker import Worker

# 账号「测试连接」用的超时：只试一次，比正式操作的 20 秒 × 3 次短得多
TEST_TIMEOUT = 8

# 账号对话框的「测试连接」可能在对话框关掉之后才返回，这里拿住线程引用，
# 等它自己结束再放手，避免半路被回收。
_TEST_WORKERS: set[Worker] = set()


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
        worker.finished.connect(worker.deleteLater)
        _TEST_WORKERS.add(worker)
        worker.finished.connect(lambda: _TEST_WORKERS.discard(worker))
        self._test_worker = worker
        worker.start()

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
        path_edit.setToolTip(config_path())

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
