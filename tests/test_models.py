"""迁移计划与记录模型的单元测试（不联网、不启动界面）。

用标准库 unittest 编写：跑 `python -m unittest discover -s tests` 即可，
不需要额外安装 pytest（pytest 也能直接收集这些用例）。
"""

import unittest

from dnsmanager.models import (
    Account,
    DNSRecord,
    PlanItem,
    build_plan,
    fmt_line,
    fmt_status,
    fmt_ttl,
    is_enabled,
    is_pending,
    norm_value,
)


def rec(rr="www", rtype="A", value="1.2.3.4", ttl=600, priority=None, **kw):
    return DNSRecord(record_id=kw.pop("record_id", "r1"), domain="src.com", rr=rr,
                     rtype=rtype, value=value, ttl=ttl, priority=priority, **kw)


class ValueHelperTest(unittest.TestCase):
    def test_norm_value_ignores_case_and_trailing_dot(self):
        self.assertEqual(norm_value("Mail.Example.COM."), "mail.example.com")
        self.assertEqual(norm_value(None), "")

    def test_fmt_ttl_shows_auto_for_one(self):
        self.assertEqual(fmt_ttl(1), "自动")
        self.assertEqual(fmt_ttl(600), "600")

    def test_fmt_line_translates_aliyun_codes(self):
        self.assertEqual(fmt_line("telecom"), "电信")
        self.assertEqual(fmt_line("默认"), "默认")

    def test_status_helpers(self):
        self.assertTrue(is_enabled("ENABLE"))
        self.assertFalse(is_enabled("Disable"))
        self.assertEqual(fmt_status("enable"), "正常")
        self.assertEqual(fmt_status("disable"), "暂停")

    def test_fqdn_handles_root_record(self):
        self.assertEqual(rec(rr="@").fqdn, "src.com")
        self.assertEqual(rec(rr="www").fqdn, "www.src.com")


class BuildPlanTest(unittest.TestCase):
    def test_missing_record_is_added(self):
        plan = build_plan([rec()], [], target_domain="dst.com")
        self.assertEqual([item.action for item in plan], ["add"])
        self.assertEqual(plan[0].fqdn, "www.dst.com")
        self.assertTrue(is_pending(plan[0]))

    def test_identical_record_is_skipped(self):
        plan = build_plan([rec()], [rec(record_id="t1")], target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertEqual(plan[0].note, "目标已有相同记录")

    def test_different_value_becomes_update_and_keeps_target_id(self):
        plan = build_plan([rec(value="1.2.3.4")],
                          [rec(record_id="t9", value="5.6.7.8")], target_domain="dst.com")
        self.assertEqual(plan[0].action, "update")
        self.assertEqual(plan[0].target_id, "t9")

    def test_overwrite_disabled_turns_update_into_skip(self):
        plan = build_plan([rec(value="1.2.3.4")], [rec(value="5.6.7.8")],
                          overwrite=False, target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertIn("不覆盖", plan[0].note)

    def test_ns_and_soa_are_never_migrated(self):
        plan = build_plan([rec(rtype="NS", value="ns1.example.com"),
                           rec(rtype="SOA", value="ns1.example.com")], [])
        self.assertEqual([item.action for item in plan], ["skip", "skip"])

    def test_ttl_override_applies_to_added_records(self):
        plan = build_plan([rec(ttl=60)], [], ttl_override=3600, target_domain="dst.com")
        self.assertEqual(plan[0].target_ttl, 3600)

    def test_mx_priority_participates_in_equality(self):
        same = build_plan([rec(rtype="MX", value="mail.com", priority=10)],
                          [rec(rtype="MX", value="mail.com", priority=10)])
        self.assertEqual(same[0].action, "skip")
        changed = build_plan([rec(rtype="MX", value="mail.com", priority=10)],
                             [rec(rtype="MX", value="mail.com", priority=20)])
        self.assertEqual(changed[0].action, "update")

    def test_is_pending_allows_retry_after_failure(self):
        item = PlanItem(rec(), "add")
        self.assertTrue(is_pending(item))
        item.result = "failed"
        self.assertTrue(is_pending(item))
        item.result = "done"
        self.assertFalse(is_pending(item))

    def test_account_labels_and_masking(self):
        account = Account(id="a1", provider="tencent", label="主号",
                          key_id="AKIDabcdefghijklmn")
        self.assertEqual(account.provider_label, "腾讯云")
        self.assertEqual(account.masked_key, "AKIDabcd…klmn")
        short = Account(id="a2", provider="aliyun", label="x", key_id="short")
        self.assertEqual(short.masked_key, "short")


if __name__ == "__main__":
    unittest.main()
