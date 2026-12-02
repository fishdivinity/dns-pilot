"""多语言表的一致性测试。

这里不测「翻译得好不好」，只测机器能判定的部分：
键和值都非空、占位符两边对得上、语言切换真的生效。占位符不对是这类表最容易出的错，
而且只在跑到那一句时才炸。
"""

import unittest
from string import Formatter

from dnsmanager import i18n


def fields(template: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(template) if name}


class TableTest(unittest.TestCase):
    def test_table_is_not_empty(self):
        self.assertGreater(len(i18n.EN), 100)

    def test_keys_and_values_are_non_empty(self):
        for key, value in i18n.EN.items():
            with self.subTest(key=key):
                self.assertTrue(key.strip(), "empty key")
                self.assertTrue(value.strip(), f"empty translation for {key!r}")

    def test_placeholders_match_between_languages(self):
        for key, value in i18n.EN.items():
            with self.subTest(key=key):
                self.assertEqual(fields(key), fields(value),
                                 f"placeholder mismatch: {key!r} -> {value!r}")

    def test_language_options_are_labelled_in_both_languages(self):
        codes = [code for code, _label in i18n.LANGUAGES]
        self.assertEqual(codes, ["auto", "zh", "en"])


class TranslateTest(unittest.TestCase):
    def setUp(self):
        self._original = i18n.current_language()
        self.addCleanup(i18n.set_language, self._original)

    def test_chinese_returns_the_original(self):
        i18n.set_language("zh")
        self.assertEqual(i18n.t("保存"), "保存")

    def test_english_returns_the_translation(self):
        i18n.set_language("en")
        self.assertEqual(i18n.t("保存"), "Save")

    def test_unknown_string_falls_back_to_the_original(self):
        i18n.set_language("en")
        self.assertEqual(i18n.t("没有这句翻译"), "没有这句翻译")

    def test_named_placeholders_are_formatted(self):
        i18n.set_language("en")
        text = i18n.t("已登录 {accounts}/{total} 个账号", accounts=2, total=3)
        self.assertIn("2/3", text)
        self.assertNotIn("{", text)

    def test_unknown_language_setting_falls_back_to_chinese(self):
        self.assertEqual(i18n.set_language("klingon"), "zh")

    def test_auto_detects_only_the_two_supported_languages(self):
        self.assertIn(i18n.set_language("auto"), ("zh", "en"))


if __name__ == "__main__":
    unittest.main()
