"""云厂商适配层里与网络无关的部分：签名、线路名转换、记录值编解码。

这些函数最容易在重构中被改坏却不会立刻报错，所以单独测。
"""

import unittest
from typing import ClassVar
from unittest import mock

from dnsmanager.models import Account
from dnsmanager.providers.aliyun import _pe, line_from_label, line_to_label
from dnsmanager.providers.base import ErrorText, ProviderError, UnsupportedError
from dnsmanager.providers.cloudflare import CloudflareDNS, CloudflareProvider
from dnsmanager.providers.huawei import HuaweiProvider, split_value, to_huawei_value
from dnsmanager.providers.tencent import TencentDNS
from dnsmanager.providers.tencent import line_from_label as tencent_line_from_label


class AliyunSigningTest(unittest.TestCase):
    def test_percent_encoding_matches_its_rule(self):
        # 阿里云 RPC 签名要求：空格是 %20（不是 +），~ 不编码
        self.assertEqual(_pe("a b"), "a%20b")
        self.assertEqual(_pe("a+b"), "a%2Bb")
        self.assertEqual(_pe("~"), "~")
        self.assertEqual(_pe("/"), "%2F")

    def test_line_labels_roundtrip(self):
        self.assertEqual(line_from_label("电信"), "telecom")
        self.assertEqual(line_to_label("telecom"), "电信")
        # 未知值原样返回，避免控制台新增线路后直接把数据丢掉
        self.assertEqual(line_from_label("bgp"), "bgp")
        self.assertEqual(line_to_label("bgp"), "bgp")


class TencentTest(unittest.TestCase):
    def test_line_labels_collapse_default(self):
        self.assertEqual(tencent_line_from_label("默认"), "默认")
        self.assertEqual(tencent_line_from_label("Default"), "默认")
        self.assertEqual(tencent_line_from_label("广东"), "广东")

    def test_authorization_is_stable_for_a_fixed_timestamp(self):
        client = TencentDNS("AKIDtest", "secretkey")
        auth = client._authorization('{"Domain":"example.com"}', 1700000000)
        self.assertTrue(
            auth.startswith("TC3-HMAC-SHA256 Credential=AKIDtest/2023-11-14/dnspod/tc3_request"))
        self.assertIn("SignedHeaders=content-type;host", auth)
        # 同一时间戳必须得到同一签名，否则重试会全部失败
        self.assertEqual(auth, client._authorization('{"Domain":"example.com"}', 1700000000))


class HuaweiValueTest(unittest.TestCase):
    def test_mx_priority_is_inside_the_value(self):
        self.assertEqual(split_value("MX", "10 mail.example.com."), (10, "mail.example.com"))
        self.assertEqual(to_huawei_value("MX", "mail.example.com", 20), "20 mail.example.com.")

    def test_cname_gets_a_trailing_dot(self):
        self.assertEqual(to_huawei_value("CNAME", "target.example.com", None),
                         "target.example.com.")
        self.assertEqual(split_value("CNAME", "target.example.com."), (None, "target.example.com"))

    def test_plain_types_are_untouched(self):
        self.assertEqual(to_huawei_value("A", "1.2.3.4", None), "1.2.3.4")
        self.assertEqual(split_value("A", "1.2.3.4"), (None, "1.2.3.4"))


class CloudflarePayloadTest(unittest.TestCase):
    def test_ttl_one_means_automatic(self):
        payload = CloudflareDNS("token")._payload("@", "A", "1.2.3.4", 1, None, False)
        self.assertEqual(payload["ttl"], 1)
        self.assertNotIn("priority", payload)

    def test_mx_payload_carries_priority(self):
        payload = CloudflareDNS("token")._payload("@", "MX", "mail.example.com", 600, 10, False)
        self.assertEqual(payload["priority"], 10)
        self.assertEqual(payload["ttl"], 600)


class CloudflareProviderTest(unittest.TestCase):
    def test_proxied_comes_from_the_record_not_a_side_cache(self):
        provider = CloudflareProvider(Account(id="a1", provider="cloudflare",
                                              label="CF", key_id="token"))
        with mock.patch.object(provider.client, "modify_record") as modify:
            provider.modify_record("r1", "example.com", "www", "A", "1.1.1.1",
                                   extra={"proxied": True})
        self.assertTrue(modify.call_args.kwargs["proxied"])
        # 不带 extra 时是明确的默认值（灰色云），而不是从别处的缓存里猜
        with mock.patch.object(provider.client, "modify_record") as modify:
            provider.modify_record("r1", "example.com", "www", "A", "1.1.1.1")
        self.assertFalse(modify.call_args.kwargs["proxied"])


class HuaweiProviderTest(unittest.TestCase):
    """改一条记录不该先拉整个 zone 的分页（那会让批量改 TTL 变成 O(n²) 请求）。"""

    def setUp(self):
        self.provider = HuaweiProvider(Account(id="a1", provider="huawei", label="华为",
                                               key_id="ak", secret="sk"))

    def test_multi_value_recordset_is_refused(self):
        with mock.patch.object(self.provider.client, "record_values") as record_values, \
                mock.patch.object(self.provider.client, "modify_record") as modify, \
                self.assertRaises(UnsupportedError):
            self.provider.modify_record("r1", "example.com", "www", "A", "1.1.1.1",
                                        extra={"values": ["1.1.1.1", "2.2.2.2"]})
        record_values.assert_not_called()
        modify.assert_not_called()

    def test_extra_avoids_an_extra_request(self):
        with mock.patch.object(self.provider.client, "record_values") as record_values, \
                mock.patch.object(self.provider.client, "modify_record") as modify:
            self.provider.modify_record("r1", "example.com", "www", "A", "1.1.1.1",
                                        extra={"values": ["1.1.1.1"]})
        record_values.assert_not_called()
        modify.assert_called_once()

    def test_without_extra_only_that_recordset_is_read(self):
        with mock.patch.object(self.provider.client, "record_values",
                               return_value=["1.1.1.1"]) as record_values, \
                mock.patch.object(self.provider.client, "modify_record"):
            self.provider.modify_record("r1", "example.com", "www", "A", "1.1.1.1")
        record_values.assert_called_once_with("example.com", "r1", cache=self.provider._zones)


class ProviderErrorTest(unittest.TestCase):
    def test_hint_replaces_the_raw_vendor_message(self):
        class Demo(ProviderError):
            vendor = "演示云"
            HINTS: ClassVar[dict[str, str]] = {"Demo.Code": "换个密钥试试"}

        # 厂商原文可能是几百字符的签名串，有处理办法时不该再把它摊给用户
        error = Demo("Demo.Code", "原始消息" * 100)
        text = error.friendly()
        self.assertIn("换个密钥试试", text)
        self.assertIn("Demo.Code", text)
        self.assertNotIn("原始消息", text)
        self.assertEqual(str(error), text)

    def test_unknown_code_keeps_the_short_message(self):
        error = ProviderError("Unknown", "原始消息")
        self.assertIn("原始消息", error.friendly())

    def test_long_unknown_message_is_clipped(self):
        error = ProviderError("Unknown", "很长的原文" * 200)
        text = error.friendly()
        self.assertLess(len(text), 300)
        self.assertTrue(text.endswith("…"))

    def test_detail_keeps_the_full_vendor_text(self):
        error = ProviderError("Some.Code", "完整原文" * 50,
                              request_id="req-1", http_status=400)
        detail = error.detail()
        self.assertIn("完整原文", detail)
        self.assertIn("Some.Code", detail)
        self.assertIn("RequestId: req-1", detail)
        self.assertIn("HTTP 400", detail)

    def test_error_text_carries_its_detail(self):
        text = ErrorText("摘要", "原文")
        self.assertEqual(text, "摘要")
        self.assertEqual(text.detail, "原文")

    def test_retryable_follows_http_status(self):
        self.assertTrue(ProviderError("x", "y", http_status=503).retryable)
        self.assertFalse(ProviderError("x", "y", http_status=400).retryable)


if __name__ == "__main__":
    unittest.main()
