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
    execute_plan,
    fmt_line,
    fmt_status,
    fmt_ttl,
    is_enabled,
    is_pending,
    norm_value,
    same_value,
)


def rec(rr="www", rtype="A", value="1.2.3.4", ttl=600, priority=None, **kw):
    return DNSRecord(record_id=kw.pop("record_id", "r1"), domain="src.com", rr=rr,
                     rtype=rtype, value=value, ttl=ttl, priority=priority, **kw)


class ValueHelperTest(unittest.TestCase):
    def test_norm_value_ignores_case_and_trailing_dot(self):
        self.assertEqual(norm_value("Mail.Example.COM."), "mail.example.com")
        self.assertEqual(norm_value(None), "")

    def test_txt_values_are_case_sensitive(self):
        # TXT 是自由文本，"ABC" 与 "abc" 是两条不同的记录；其余类型大小写不敏感
        self.assertFalse(same_value("TXT", "v=SPF1 -all", "v=spf1 -all"))
        self.assertTrue(same_value("CNAME", "Mail.Example.com.", "mail.example.com"))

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


class MultiValueRecordTest(unittest.TestCase):
    """同名同类型的多条记录：多 MX、轮询 A 不能被压成一条。"""

    def test_multi_mx_records_are_all_migrated(self):
        source = [rec(rtype="MX", value="mx1.example.com", priority=10),
                  rec(rtype="MX", value="mx2.example.com", priority=20)]
        plan = build_plan(source, [], target_domain="dst.com")
        self.assertEqual([item.action for item in plan], ["add", "add"])
        self.assertEqual({item.record.value for item in plan},
                         {"mx1.example.com", "mx2.example.com"})

    def test_two_source_values_never_write_the_same_target_twice(self):
        source = [rec(value="1.1.1.1"), rec(value="2.2.2.2")]
        target = [rec(record_id="t1", value="5.6.7.8")]
        plan = build_plan(source, target, target_domain="dst.com")
        actions = [item.action for item in plan]
        self.assertEqual(sorted(actions), ["add", "update"])
        written = [item.target_id for item in plan if item.action == "update"]
        self.assertEqual(written, ["t1"])  # 同一个 target_id 只写一次

    def test_existing_value_is_kept_when_source_has_it_too(self):
        # 目标已有 1.1.1.1，源里有 1.1.1.1 和 2.2.2.2：前者跳过、后者新建，
        # 不能把目标那条 1.1.1.1 覆盖成 2.2.2.2
        source = [rec(value="1.1.1.1"), rec(value="2.2.2.2")]
        target = [rec(record_id="t1", value="1.1.1.1")]
        plan = build_plan(source, target, target_domain="dst.com")
        by_value = {item.record.value: item for item in plan}
        self.assertEqual(by_value["1.1.1.1"].action, "skip")
        self.assertEqual(by_value["1.1.1.1"].target_id, "t1")
        self.assertEqual(by_value["2.2.2.2"].action, "add")

    def test_target_match_is_by_value_not_by_position(self):
        target = [rec(record_id="t1", value="1.1.1.1"),
                  rec(record_id="t2", value="2.2.2.2")]
        plan = build_plan([rec(value="2.2.2.2")], target, target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertEqual(plan[0].target_id, "t2")

    def test_multi_value_recordset_is_skipped_with_a_reason(self):
        # 华为云一条记录集多个值：一行只代表第一条，写回会冲掉其它值，宁可不迁
        record = rec(value="1.1.1.1", extra={"values": ["1.1.1.1", "2.2.2.2"]})
        plan = build_plan([record], [], target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertIn("2", plan[0].note)

    def test_target_multi_value_recordset_is_never_overwritten(self):
        # 目标那条是多值记录集：适配器读到多个值会拒绝写入，计划里就不该承诺「覆盖」
        target = [rec(record_id="t1", value="1.1.1.1",
                      extra={"values": ["1.1.1.1", "2.2.2.2"]})]
        plan = build_plan([rec(value="3.3.3.3")], target, target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertEqual(plan[0].target_id, "t1")
        self.assertIn("控制台", plan[0].note)

    def test_target_multi_value_holding_the_same_value_is_skipped_too(self):
        # 值虽然一样，但那条记录集里还有别的值，TTL 不一致时也不能改成「覆盖」
        target = [rec(record_id="t1", value="1.1.1.1", ttl=60,
                      extra={"values": ["1.1.1.1", "2.2.2.2"]})]
        plan = build_plan([rec(value="1.1.1.1")], target, target_domain="dst.com")
        self.assertEqual(plan[0].action, "skip")
        self.assertIn("控制台", plan[0].note)

    def test_multi_value_target_does_not_get_a_new_record_added(self):
        # 同键目标全是多值记录集时连新建也不做：往同一个记录集里塞值同样会冲掉其它值
        target = [rec(record_id="t1", value="1.1.1.1",
                      extra={"values": ["1.1.1.1", "2.2.2.2"]})]
        plan = build_plan([rec(value="1.1.1.1"), rec(value="3.3.3.3")], target,
                          target_domain="dst.com")
        self.assertEqual([item.action for item in plan], ["skip", "skip"])

    def test_update_carries_the_target_extra(self):
        # Cloudflare 的橙色云、华为云记录集的值都在目标记录的 extra 里，
        # 覆盖时必须带回去，否则写回的是默认值
        target = [rec(record_id="t1", value="5.6.7.8", extra={"proxied": True})]
        plan = build_plan([rec(value="1.1.1.1")], target, target_domain="dst.com")
        self.assertEqual(plan[0].action, "update")
        self.assertTrue(plan[0].target_extra["proxied"])

    def test_txt_differing_only_in_case_is_updated(self):
        source = [rec(rtype="TXT", value="v=SPF1 -all")]
        target = [rec(record_id="t1", rtype="TXT", value="v=spf1 -all")]
        plan = build_plan(source, target, target_domain="dst.com")
        self.assertEqual(plan[0].action, "update")


class FlakyProvider:
    """值为 bad 的那条抛非 ProviderError，模拟适配层里的意外。"""

    def __init__(self):
        self.created = []

    def create_record(self, domain, rr, rtype, value, ttl=600, priority=None,
                      line="默认"):
        if value == "bad":
            raise ValueError("boom")
        self.created.append(value)
        return "new-id"

    def modify_record(self, *args, **kwargs):
        raise AssertionError("这里不该走 modify")


class ExecutePlanTest(unittest.TestCase):
    def test_one_failure_does_not_stop_the_batch(self):
        provider = FlakyProvider()
        items = [PlanItem(rec(value="bad"), "add"), PlanItem(rec(value="ok"), "add")]
        execute_plan(provider, "dst.com", items, log=lambda _text: None,
                     progress=lambda _current, _total: None)
        self.assertEqual([item.result for item in items], ["failed", "done"])
        self.assertIn("ValueError", items[0].message)
        self.assertEqual(provider.created, ["ok"])


if __name__ == "__main__":
    unittest.main()
