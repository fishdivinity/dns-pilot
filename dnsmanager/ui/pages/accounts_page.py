"""① 账号页：账号表格、一键登录、设置与关于入口。"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ...i18n import t
from ...models import Account
from ..form import hint_label, title_label
from ..widgets import StatusLabel, cell, make_table


class AccountsPage(QWidget):
    """账号列表 + 登录入口。

    只负责「这一页长什么样」和表格的重画；真正的增删改、登录、换目录都交给
    主窗口，因为那些动作要动全局状态（providers / domains / 配置文件）。
    """

    def __init__(self, window):
        super().__init__()
        self.window = window

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        self.table = make_table([t("名称"), t("平台"), t("密钥")], [220, 110, 320], stretch_col=2)
        self.table.doubleClicked.connect(lambda _: window.edit_account())

        self.login_button = QPushButton(t("一键登录"))
        self.login_button.setObjectName("primary")
        self.login_button.clicked.connect(window.login_all)
        self.add_button = QPushButton(t("添加账号"))
        self.add_button.clicked.connect(window.add_account)
        self.edit_button = QPushButton(t("编辑"))
        self.edit_button.clicked.connect(window.edit_account)
        self.delete_button = QPushButton(t("删除"))
        self.delete_button.clicked.connect(window.delete_account)
        open_dir_button = QPushButton(t("打开配置文件夹"))
        open_dir_button.clicked.connect(window.open_config_dir)
        settings_button = QPushButton(t("设置…"))
        settings_button.clicked.connect(window.open_settings)
        about_button = QPushButton(t("关于"))
        about_button.clicked.connect(window.show_about)

        buttons = QHBoxLayout()
        buttons.addWidget(self.login_button)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        buttons.addWidget(open_dir_button)
        buttons.addWidget(settings_button)
        buttons.addWidget(about_button)

        self.status = StatusLabel("未登录")
        self.status.setObjectName("login_status")

        desc = hint_label(t("支持阿里云、腾讯云、华为云、Cloudflare，可加多个账号；"
                            "点「一键登录」汇总管理所有域名。"
                            "密钥只保存在本机，只发往对应云厂商的接口。"))
        tip = hint_label(t("登录后所有域名会合并到「批量迁移」和「解析管理」的下拉框里。"))

        layout.addWidget(title_label(t("账号")))
        layout.addWidget(desc)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(tip)

    # -- 状态 -------------------------------------------------------------
    def refresh(self) -> None:
        """重画账号表，并按「有没有账号」开关那三个按钮。"""
        table = self.table
        table.setRowCount(len(self.window.accounts))
        for row, account in enumerate(self.window.accounts):
            name = cell(t(account.label))
            name.setData(Qt.ItemDataRole.UserRole, account.id)
            table.setItem(row, 0, name)
            table.setItem(row, 1, cell(t(account.provider_label), center=True))
            table.setItem(row, 2, cell(account.masked_key))
        has_accounts = bool(self.window.accounts)
        self.login_button.setEnabled(has_accounts)
        self.edit_button.setEnabled(has_accounts)
        self.delete_button.setEnabled(has_accounts)
        if not has_accounts:
            self.set_status("还没有账号，点「添加账号」开始")

    def set_status(self, key: str, params: dict | None = None, state: str = "") -> None:
        """State 为空表示普通文字，其余是 muted / ok / warn / danger。

        传「翻译键 + 参数」而不是翻译好的句子：换语言时状态栏要能重算。
        """
        self.status.set_status(key, params, state)

    def selected_account(self) -> Account | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        account_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((a for a in self.window.accounts if a.id == account_id), None)
