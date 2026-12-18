"""记录对话框的输入校验与校验结果表的排序。

校验只是「填错就弹一句话」，没有界面就不该需要人盯着看——这里在离屏平台真建对话框，
断言每种错误都被挡住、该顺手规范化的字段（完整域名折成 @、CNAME 去掉结尾点）确实被改掉。
"""

import os
import threading
import unittest
from unittest import mock

# 必须在导入 PyQt6 之前指定离屏平台：CI 上没有可用的显示器
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QCheckBox

from dnsmanager import i18n
from dnsmanager.checkrules import BUILTIN_RESOLVERS, RESOLVERS, Resolver, ResolverSettings
from dnsmanager.dnscheck import CheckResult, Report
from dnsmanager.models import DNSRecord
from dnsmanager.ui.dialogs import (
    CustomResolverDialog,
    RecordDialog,
    SettingsDialog,
    VerifyDialog,
)
from dnsmanager.ui.widgets import COLOR_SKIP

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

    def test_null_mx_with_priority_zero_passes(self):
        dialog = self.open(rtype="MX", value=".", priority="0")
        dialog._validate()
        self.assertEqual(dialog.result_data()["priority"], 0)

    def test_null_mx_requires_priority_zero(self):
        dialog = self.open(rtype="MX", value=".", priority="10")
        self.assert_rejected(dialog, "Null MX")

    def test_existing_null_mx_keeps_its_priority_zero(self):
        existing = DNSRecord("1", "example.com", "@", "MX", ".", priority=0)
        dialog = RecordDialog(None, "example.com", existing)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.priority_combo.currentText(), "0")


class VerifyDialogSortTest(unittest.TestCase):
    """表头点一下排序：数据在 slot 列表里，表格只是投影，换顺序不该丢数据。"""

    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")
        self.records = [
            DNSRecord("1", "example.com", "www", "A", "1.2.3.4"),
            DNSRecord("2", "example.com", "mail", "A", "5.6.7.8"),
        ]
        self.resolvers = RESOLVERS[:2]
        self.results = [CheckResult(record, resolver, "ok", [record.value], 60)
                        for record in self.records for resolver in self.resolvers]

    def open(self):
        # 不调 start()：这里不需要真起线程，直接把结果喂进去
        dialog = VerifyDialog(None, self.records, lambda _on_result, _progress, _cancel: Report(
            self.records, self.results), self.resolvers)
        self.addCleanup(dialog.deleteLater)
        for item in self.results:
            dialog._on_row(item)
        dialog._on_finished(Report(self.records, self.results))
        return dialog

    def column(self, dialog, column=0):
        """合并列只有每块第一行有文字，其余行跳过。"""
        table = dialog.table
        return [table.item(row, column).text()
                for row in range(table.rowCount())
                if table.item(row, column) is not None]

    def test_default_order_keeps_records_together(self):
        dialog = self.open()
        self.assertEqual(self.column(dialog),
                         ["www.example.com", "mail.example.com"])

    def test_clicking_a_header_sorts_and_flips(self):
        dialog = self.open()
        dialog._on_header_clicked(0)
        self.assertEqual(self.column(dialog),
                         ["mail.example.com", "www.example.com"])
        dialog._on_header_clicked(0)
        self.assertEqual(self.column(dialog),
                         ["www.example.com", "mail.example.com"])

    def test_same_record_rows_share_one_merged_cell(self):
        dialog = self.open()
        table = dialog.table
        self.assertEqual(table.rowCount(), 4)
        # 两个解析器 = 两行并成一格；记录名只在块首出现
        self.assertEqual(table.rowSpan(0, 0), len(self.resolvers))
        self.assertIsNone(table.item(1, 0))
        self.assertEqual(table.item(0, 2).text(), "阿里云公共 DNS")
        self.assertEqual(table.item(1, 2).text(), "腾讯云公共 DNS")

    def test_reference_resolver_is_grey_and_explained(self):
        resolver = Resolver("202.96.128.86", "广东电信 DNS", reference=True)
        record = self.records[0]
        result = CheckResult(record, resolver, "ok", ["1.2.3.4"], 60)
        dialog = VerifyDialog(None, [record], lambda _on_result, _progress, _cancel: None,
                              [resolver])
        self.addCleanup(dialog.deleteLater)
        dialog._on_row(result)
        dialog._on_finished(Report([record], [result]))
        item = dialog.table.item(0, 2)
        self.assertEqual(item.text(), "广东电信 DNS")
        self.assertEqual(item.foreground().color(), COLOR_SKIP)
        self.assertIn("灰字", dialog.note.text())

    def test_status_column_sorts_by_severity_not_by_text(self):
        dialog = VerifyDialog(None, self.records, lambda _on_result, _progress, _cancel: None,
                             self.resolvers)
        self.addCleanup(dialog.deleteLater)
        results = [
            CheckResult(self.records[0], self.resolvers[0], "ok", ["1.2.3.4"], 60),
            CheckResult(self.records[0], self.resolvers[1], "mismatch", ["9.9.9.9"], 60),
            CheckResult(self.records[1], self.resolvers[0], "error", message="超时"),
        ]
        for item in results:
            dialog._on_row(item)
        dialog._on_finished(Report(self.records, results))
        dialog._on_header_clicked(3)
        # 升序 = 越严重越靠前；「查询失败」比「不符」严重，排在第一位
        self.assertEqual(self.column(dialog, 3)[0], "查询失败")
        self.assertEqual(self.column(dialog, 3)[-1], "生效")


class VerifyDialogSuggestionTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def test_telecom_record_suggests_new_province_resolvers(self):
        record = DNSRecord("1", "example.com", "www", "A", "1.2.3.4", line="电信")
        dialog = VerifyDialog(None, [record],
                              lambda _on_result, _progress, _cancel: Report([record], []),
                              ResolverSettings().active())
        self.addCleanup(dialog.deleteLater)
        dialog._on_finished(Report([record], []))
        self.assertIn("山东电信 DNS", dialog.suggest_label.text())
        self.assertIn("山西电信 DNS", dialog.suggest_label.text())
        self.assertFalse(dialog.suggest_bar.isHidden())
        self.assertIn("219.146.1.66", {item.address for item in dialog._suggested})

    def test_add_suggested_extends_only_this_dialog(self):
        record = DNSRecord("1", "example.com", "www", "A", "1.2.3.4", line="电信")
        dialog = VerifyDialog(None, [record],
                              lambda _on_result, _progress, _cancel: Report([record], []),
                              ResolverSettings().active())
        self.addCleanup(dialog.deleteLater)
        dialog._on_finished(Report([record], []))
        before = len(dialog.resolvers)
        with mock.patch.object(dialog, "start") as start:
            dialog._add_suggested()
        start.assert_called_once()
        self.assertEqual(len(dialog.resolvers), before + 2)
        self.assertTrue({"219.146.1.66", "219.135.149.188"}
                        <= {resolver.address for resolver in dialog.resolvers})
        # 只是本次补测，不改用户保存的默认启用集
        self.assertNotIn("219.146.1.66", ResolverSettings().enabled)

    def test_default_record_with_full_baseline_has_no_suggestion(self):
        record = DNSRecord("1", "example.com", "www", "A", "1.2.3.4")
        dialog = VerifyDialog(None, [record],
                              lambda _on_result, _progress, _cancel: Report([record], []),
                              ResolverSettings().active())
        self.addCleanup(dialog.deleteLater)
        dialog._on_finished(Report([record], []))
        self.assertEqual(dialog.suggest_label.text(), "")
        self.assertTrue(dialog.suggest_bar.isHidden())


class VerifyDialogVerdictTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")
        self.active = DNSRecord("1", "example.com", "www", "A", "1.2.3.4")
        self.paused = DNSRecord("2", "example.com", "mail", "A", "5.6.7.8",
                                status="Disable")
        self.base = RESOLVERS[0]

    def dialog(self, report):
        dialog = VerifyDialog(None, report.records, lambda _on_result, _progress, _cancel: report,
                              [self.base])
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_ok_with_paused_record_is_not_a_cache_warning(self):
        report = Report([self.active, self.paused], [
            CheckResult(self.active, self.base, "ok", ["1.2.3.4"], 60),
            CheckResult(self.paused, self.base, "paused", message="记录已暂停"),
        ])
        text, state = self.dialog(report)._summary(report)
        self.assertEqual(state, "ok")
        self.assertIn("1 条记录查到了期望的值", text)
        self.assertIn("1 条已暂停", text)
        self.assertNotIn("旧缓存", text)

    def test_paused_with_failed_record_is_reported_as_failure(self):
        report = Report([self.active, self.paused], [
            CheckResult(self.active, self.base, "error", message="查询超时"),
            CheckResult(self.paused, self.base, "paused", message="记录已暂停"),
        ])
        text, state = self.dialog(report)._summary(report)
        self.assertEqual(state, "danger")
        self.assertIn("1 条记录没拿到回答", text)
        self.assertNotIn("旧缓存", text)

    def test_proxied_record_is_reported_as_proxied_not_mismatch(self):
        proxied = DNSRecord("3", "example.com", "www", "A", "192.0.2.10",
                            extra={"proxied": True})
        report = Report([proxied], [
            CheckResult(proxied, self.base, "proxied", ["104.21.1.1"], 60),
        ])
        dialog = self.dialog(report)
        text, state = dialog._summary(report)
        self.assertEqual(state, "ok")
        self.assertIn("已代理", text)
        self.assertNotIn("同名", text)
        self.assertIn("Cloudflare", dialog._note_text(report, state))


class VerifyDialogCancelTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def test_closing_dialog_cancels_the_background_run(self):
        record = DNSRecord("1", "example.com", "www", "A", "1.2.3.4")
        started = threading.Event()
        seen: list[threading.Event] = []

        def run(_on_result, _progress, cancel):
            seen.append(cancel)
            started.set()
            cancel.wait(2)
            return Report([record], [])

        dialog = VerifyDialog(None, [record], run, [RESOLVERS[0]])
        self.addCleanup(dialog.deleteLater)
        dialog.start()
        self.assertTrue(started.wait(2))
        worker = dialog._worker
        dialog.reject()
        self.assertTrue(dialog._cancel.is_set())
        self.assertTrue(seen and seen[0].is_set())
        if worker is not None:
            self.assertTrue(worker.wait(2000))


class CustomResolverDialogTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def open(self, taken=None):
        dialog = CustomResolverDialog(None, taken=taken)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_valid_custom_resolver_is_built(self):
        dialog = self.open()
        dialog.name_edit.setText("家里宽带的 DNS")
        dialog.address_edit.setText("10.0.0.53")
        dialog.doh_edit.setText("https://dns.example/dns-query")
        dialog.reference_check.setChecked(True)
        index = dialog.line_combo.findData("电信")
        self.assertGreaterEqual(index, 0)
        dialog.line_combo.setCurrentIndex(index)
        resolver = dialog.accept_data()
        self.assertEqual(resolver.address, "10.0.0.53")
        self.assertEqual(resolver.label, "家里宽带的 DNS")
        self.assertEqual(resolver.doh, "https://dns.example/dns-query")
        self.assertTrue(resolver.reference)
        self.assertEqual(resolver.line, "电信")
        self.assertTrue(resolver.custom)

    def test_invalid_address_is_rejected(self):
        dialog = self.open()
        dialog.name_edit.setText("坏地址")
        dialog.address_edit.setText("not-an-ip")
        with self.assertRaises(ValueError) as caught:
            dialog.accept_data()
        self.assertIn("IPv4", str(caught.exception))

    def test_plain_http_doh_is_rejected(self):
        dialog = self.open()
        dialog.name_edit.setText("明文 DoH")
        dialog.address_edit.setText("10.0.0.53")
        dialog.doh_edit.setText("http://dns.example/dns-query")
        with self.assertRaises(ValueError) as caught:
            dialog.accept_data()
        self.assertIn("https://", str(caught.exception))

    def test_duplicate_address_is_rejected(self):
        dialog = self.open(taken={"10.0.0.53"})
        dialog.name_edit.setText("重复")
        dialog.address_edit.setText("10.0.0.53")
        with self.assertRaises(ValueError):
            dialog.accept_data()


class SettingsResolverListTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def open(self, settings=None):
        dialog = SettingsDialog(None, "C:/tmp/config.json", "auto", "auto", settings)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def row_of(self, dialog, address):
        for row, resolver in enumerate(dialog._all_resolvers):
            if resolver.address == address:
                return row
        self.fail(f"resolver {address} not listed")

    def checkbox(self, dialog, address):
        row = self.row_of(dialog, address)
        holder = dialog.resolver_table.cellWidget(row, 0)
        self.assertIsNotNone(holder)
        box = holder.findChild(QCheckBox)
        self.assertIsNotNone(box)
        return box

    def test_checks_roundtrip_to_resolver_settings(self):
        dialog = self.open()
        self.checkbox(dialog, "180.76.76.76").setChecked(True)
        self.checkbox(dialog, "223.5.5.5").setChecked(False)
        settings = dialog.chosen_resolvers()
        self.assertIn("180.76.76.76", settings.enabled)
        self.assertNotIn("223.5.5.5", settings.enabled)
        self.assertEqual(len(settings.custom), 0)

    def test_custom_resolver_rows_are_shown_and_restored(self):
        custom = Resolver("10.0.0.53", "家里宽带的 DNS", reference=True, line="电信",
                          custom=True, default_on=False)
        dialog = self.open(ResolverSettings(enabled={"223.5.5.5", custom.address},
                                            custom=[custom]))
        self.assertEqual(dialog.resolver_table.rowCount(), len(BUILTIN_RESOLVERS) + 1)
        row = self.row_of(dialog, custom.address)
        self.assertEqual(dialog.resolver_table.item(row, 1).text(), "家里宽带的 DNS")
        self.assertTrue(self.checkbox(dialog, custom.address).isChecked())
        self.assertEqual(dialog.chosen_resolvers().custom[0].address, custom.address)


if __name__ == "__main__":
    unittest.main()
