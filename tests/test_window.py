"""主窗口的状态与持久化：只有真把窗口建出来才会走到的路径。

两件事曾在窗口层出错、且单元测试完全看不见：删除账号后写盘用的仍是删之前的
列表；换语言重建窗口后部分状态文字停在上一种语言。这里用离屏平台真建窗口，
断言写盘内容与状态文字的最终结果。
"""

import os
import unittest
from unittest import mock

# 必须在导入 PyQt6 之前指定离屏平台：CI 上没有可用的显示器
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox

import cloud_dns_manager as app_module
from dnsmanager import i18n
from dnsmanager.models import Account

# 整个进程只能有一个 QApplication，且必须一直被引用着
APP = QApplication.instance() or QApplication([])


def make_config(*labels):
    """一份完整配置：账号 + 设置（与 load_config() 的返回结构一致）。"""
    accounts = [Account(id=f"a{index}", provider="aliyun", label=label, key_id=f"k{index}")
                for index, label in enumerate(labels)]
    return {"accounts": accounts, "overwrite": True, "source": "", "target": "",
            "theme": "auto", "language": "zh"}


class WindowTestBase(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def open_window(self, config):
        window = app_module.MainWindow(config)
        self.addCleanup(window.deleteLater)
        return window


class PersistConfigTest(WindowTestBase):
    def test_deleted_account_is_not_written_back(self):
        window = self.open_window(make_config("主号", "备用"))
        saved = {}
        with mock.patch.object(app_module, "save_config", lambda data: saved.update(data)), \
                mock.patch.object(app_module.QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.Yes):
            window.accounts_page.table.setCurrentCell(1, 0)
            window.delete_account()

        self.assertEqual([account.label for account in window.accounts], ["主号"])
        self.assertEqual([account.id for account in saved["accounts"]], ["a0"])
        # 账号只有一份真相：配置字典里不该再留一份可能过期的列表
        self.assertNotIn("accounts", window.config)

    def test_renamed_window_keeps_the_remaining_accounts(self):
        # 换语言时新窗口拿的是旧窗口的 config（里面没有 accounts），账号靠 _adopt_state 搬
        old = self.open_window(make_config("主号"))
        fresh = self.open_window({"overwrite": True, "source": "", "target": "",
                                  "theme": "auto", "language": "en"})
        fresh._adopt_state(old)
        self.assertEqual([account.label for account in fresh.accounts], ["主号"])


class StatusLanguageTest(WindowTestBase):
    def test_status_texts_are_rerendered_in_the_new_language(self):
        old = self.open_window(make_config("主号"))
        old.accounts_page.set_status(
            "已登录 {accounts}/{total} 个账号，共 {zones} 个域名",
            {"accounts": 1, "total": 1, "zones": 2}, "ok")
        old.manage_page.set_status(
            "{domain}（{account}）共 {count} 条记录｜正常 {active}，暂停 {disabled}",
            {"domain": "example.com", "account": "main", "count": 3, "active": 3,
             "disabled": 0})

        i18n.set_language("en")
        fresh = self.open_window({"overwrite": True, "source": "", "target": "",
                                  "theme": "auto", "language": "en"})
        fresh._adopt_state(old)

        for status in (fresh.accounts_page.status, fresh.manage_page.status):
            self.assertNotRegex(status.text(), "[\u4e00-\u9fff]", status.text())
        self.assertEqual(fresh.accounts_page.status.property("state"), "ok")

    def test_status_state_survives_the_switch(self):
        old = self.open_window(make_config("主号"))
        old.accounts_page.set_status("登录失败", state="danger")
        fresh = self.open_window(make_config())
        fresh._adopt_state(old)
        self.assertEqual(fresh.accounts_page.status.property("state"), "danger")


if __name__ == "__main__":
    unittest.main()
