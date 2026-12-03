"""记录对话框的输入校验。

校验只是「填错就弹一句话」，没有界面就不该需要人盯着看——这里在离屏平台真建对话框，
断言每种错误都被挡住、该顺手规范化的字段（完整域名折成 @、CNAME 去掉结尾点）确实被改掉。
"""

import os
import unittest

# 必须在导入 PyQt6 之前指定离屏平台：CI 上没有可用的显示器
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from dnsmanager import i18n
from dnsmanager.ui.dialogs import RecordDialog

# 整个进程只能有一个 QApplication，且必须一直被引用着
APP = QApplication.instance() or QApplication([])


class RecordDialogTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def open(self, rtype="A", rr="@", value="1.2.3.4", ttl="600", priority="10"):
        dialog = RecordDialog(None, "example.com")
        self.addCleanup(dialog.deleteLater)
        dialog.type_combo.setCurrentText(rtype)
        dialog.rr_edit.setText(rr)
        dialog.value_edit.setText(value)
        dialog.ttl_combo.setCurrentText(ttl)
        dialog.priority_combo.setCurrentText(priority)
        return dialog

    def assert_rejected(self, dialog, expected_hint):
        with self.assertRaises(ValueError) as caught:
            dialog._validate()
        self.assertIn(expected_hint, str(caught.exception))

    def test_valid_a_record_passes(self):
        self.open()._validate()

    def test_empty_rr_is_rejected(self):
        self.assert_rejected(self.open(rr=""), "@")

    def test_full_domain_is_folded_to_root(self):
        dialog = self.open(rr="example.com")
        dialog._validate()
        self.assertEqual(dialog.rr_edit.text(), "@")

    def test_bad_ipv4_is_rejected(self):
        self.assert_rejected(self.open(value="1.2.3"), "IPv4")

    def test_cname_target_loses_the_trailing_dot(self):
        dialog = self.open(rtype="CNAME", value="target.example.net.")
        dialog._validate()
        self.assertEqual(dialog.value_edit.text(), "target.example.net")

    def test_cname_with_a_slash_is_rejected(self):
        self.assert_rejected(self.open(rtype="CNAME", value="https://a.example.net"), "CNAME")

    def test_ttl_out_of_range_is_rejected(self):
        self.assert_rejected(self.open(ttl="99999"), "TTL")

    def test_mx_priority_must_be_in_range(self):
        dialog = self.open(rtype="MX", value="mail.example.net", priority="0")
        self.assert_rejected(dialog, "MX")


if __name__ == "__main__":
    unittest.main()
