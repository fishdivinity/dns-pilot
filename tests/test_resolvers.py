"""解析器目录、设置持久化与「建议补测」的纯逻辑测试。"""

import os
import unittest

# 纯逻辑不需要窗口；这里只是为了导入 models / i18n 时环境一致
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dnsmanager import i18n
from dnsmanager.checkrules import (
    BUILTIN_RESOLVERS,
    Resolver,
    ResolverSettings,
    canonical_line,
    default_enabled_addresses,
    load_resolver_settings,
    recommend_resolvers,
)
from dnsmanager.models import LINE_LABELS

ADDRESSES = {resolver.address for resolver in BUILTIN_RESOLVERS}


class BuiltinCatalogTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("zh")
        self.addCleanup(i18n.set_language, "zh")

    def test_default_enabled_is_the_original_eight(self):
        enabled = default_enabled_addresses()
        self.assertEqual(len(enabled), 8)
        self.assertIn("223.5.5.5", enabled)
        self.assertIn("202.96.128.86", enabled)
        # 新加的候选默认都不启用，免得每次校验的耗时跟着涨
        for address in ("180.76.76.76", "1.2.4.8", "180.184.1.1",
                        "219.146.1.66", "219.135.149.188"):
            self.assertIn(address, ADDRESSES)
            self.assertNotIn(address, enabled)

    def test_labels_are_translated_and_lines_are_known(self):
        for resolver in BUILTIN_RESOLVERS:
            self.assertTrue(i18n.t(resolver.label))
            self.assertIn(resolver.line, LINE_LABELS)

    def test_new_builtins_cite_official_sources(self):
        for resolver in BUILTIN_RESOLVERS:
            if resolver.address in ("202.96.128.86", "202.106.0.20"):
                continue  # 早期保留的两个，暂时没找到运营商官网页面
            self.assertTrue(resolver.source.startswith(("http://", "https://")),
                            resolver.label)

    def test_canonical_line_folds_vendor_codes(self):
        self.assertEqual(canonical_line("telecom"), "电信")
        self.assertEqual(canonical_line(""), "默认")
        self.assertEqual(canonical_line("教育网"), "教育网")


class ResolverSettingsTest(unittest.TestCase):
    def test_settings_roundtrip_keeps_enabled_and_custom(self):
        custom = Resolver("10.0.0.53", "家里宽带的 DNS", "https://dns.example/dns-query",
                          reference=True, line="电信", custom=True, default_on=False)
        settings = ResolverSettings(enabled={"223.5.5.5", "10.0.0.53"},
                                    custom=[custom])
        loaded = load_resolver_settings(settings.to_config())
        self.assertEqual([item.address for item in loaded.active()],
                         ["223.5.5.5", "10.0.0.53"])
        self.assertEqual(loaded.custom[0].label, "家里宽带的 DNS")
        self.assertEqual(loaded.custom[0].doh, "https://dns.example/dns-query")
        self.assertTrue(loaded.custom[0].reference)
        self.assertEqual(loaded.custom[0].line, "电信")
        self.assertTrue(loaded.custom[0].custom)

    def test_old_config_without_resolvers_uses_defaults(self):
        self.assertEqual(load_resolver_settings(None).enabled,
                         set(default_enabled_addresses()))
        self.assertEqual(load_resolver_settings({}).enabled,
                         set(default_enabled_addresses()))

    def test_only_reference_enabled_falls_back_to_default_baselines(self):
        raw = {"enabled": ["202.96.128.86", "202.106.0.20"]}
        loaded = load_resolver_settings(raw)
        self.assertTrue(any(not resolver.reference for resolver in loaded.active()))

    def test_bad_custom_entries_are_dropped_or_sanitized(self):
        raw = {"enabled": ["10.0.0.53", "10.0.0.54", "10.0.0.55"],
               "custom": [
                   {"label": "坏地址", "address": "not-an-ip"},
                   {"label": "明文 DoH", "address": "10.0.0.53",
                    "doh": "http://dns.example/dns-query"},
                   {"label": "重复内置", "address": "223.5.5.5"},
               ]}
        loaded = load_resolver_settings(raw)
        self.assertEqual([resolver.address for resolver in loaded.custom], ["10.0.0.53"])
        self.assertEqual(loaded.custom[0].doh, "")

    def test_unknown_enabled_addresses_are_ignored(self):
        loaded = load_resolver_settings({"enabled": ["223.5.5.5", "203.0.113.9"]})
        self.assertEqual([resolver.address for resolver in loaded.active()],
                         ["223.5.5.5"])


class RecommendResolversTest(unittest.TestCase):
    def setUp(self):
        self.active = ResolverSettings().active()

    def labels(self, lines, active=None):
        return [resolver.label for resolver in
                recommend_resolvers(lines, self.active if active is None else active)]

    def test_default_line_fully_covered_needs_nothing(self):
        self.assertEqual(self.labels(["默认"]), [])

    def test_telecom_line_suggests_new_province_nodes(self):
        # 广东电信已在默认清单里，不会再被推荐；新加入的山东、山西会被建议
        self.assertEqual(self.labels(["电信"]), ["山东电信 DNS", "山西电信 DNS"])

    def test_already_active_suggestion_is_not_repeated(self):
        active = list(self.active) + [
            resolver for resolver in BUILTIN_RESOLVERS
            if resolver.address == "219.146.1.66"]
        self.assertEqual(self.labels(["电信"], active), ["山西电信 DNS"])

    def test_unicom_and_mobile_coverage_is_complete(self):
        self.assertEqual(self.labels(["联通"]), [])
        self.assertEqual(self.labels(["移动"]), [])

    def test_missing_overseas_baseline_is_suggested_for_default_records(self):
        active = [resolver for resolver in self.active if resolver.line != "海外"]
        self.assertEqual(self.labels(["默认"], active), ["Google DNS"])

    def test_missing_domestic_baseline_is_suggested_for_default_records(self):
        active = [resolver for resolver in self.active
                  if resolver.reference or resolver.line == "海外"]
        self.assertEqual(self.labels(["默认"], active), ["阿里云公共 DNS"])

    def test_overseas_line_suggests_missing_public_resolver(self):
        active = [resolver for resolver in self.active
                  if resolver.address != "1.1.1.1"]
        self.assertEqual(self.labels(["海外"], active), ["Cloudflare DNS"])

    def test_education_line_has_no_builtin_suggestion(self):
        self.assertEqual(self.labels(["教育网"]), [])

    def test_suggestions_are_deduplicated_across_lines(self):
        self.assertEqual(self.labels(["电信", "电信"]),
                         ["山东电信 DNS", "山西电信 DNS"])


if __name__ == "__main__":
    unittest.main()
