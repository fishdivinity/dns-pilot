"""云厂商适配层里与网络无关的部分：签名、线路名转换、记录值编解码。

这些函数最容易在重构中被改坏却不会立刻报错，所以单独测。
"""

import unittest

from dnsmanager.providers.aliyun import _pe, line_from_label, line_to_label
from dnsmanager.providers.base import ProviderError
from dnsmanager.providers.cloudflare import CloudflareDNS
from dnsmanager.providers.huawei import split_value, to_huawei_value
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


class ProviderErrorTest(unittest.TestCase):
    def test_friendly_text_uses_hints(self):
        class Demo(ProviderError):
            vendor = "演示云"
            HINTS = {"Demo.Code": "换个密钥试试"}

        error = Demo("Demo.Code", "原始消息")
        self.assertIn("演示云错误 Demo.Code：原始消息", error.friendly())
        self.assertIn("换个密钥试试", error.friendly())
        self.assertEqual(str(error), error.friendly())

    def test_retryable_follows_http_status(self):
        self.assertTrue(ProviderError("x", "y", http_status=503).retryable)
        self.assertFalse(ProviderError("x", "y", http_status=400).retryable)


if __name__ == "__main__":
    unittest.main()
