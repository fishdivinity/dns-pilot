"""静态检查的断言：翻译表没有死键、没有漏翻的字面量、没有没人用的模块级定义。

检查逻辑在 scripts/static_checks.py 里（离屏冒烟也跑同一份），这里把它接到
unittest 上，让 `python -m unittest discover -s tests` 一并覆盖——这类问题没有
运行时症状，只能靠静态断言拦住。
"""

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import static_checks  # noqa: E402


class TranslationTableTest(unittest.TestCase):
    def test_no_dead_keys(self):
        dead = static_checks.dead_translation_keys()
        self.assertEqual(dead, [], "以下文案没有任何调用点：\n" + "\n".join(dead))

    def test_every_literal_is_translated(self):
        missing = static_checks.missing_translations()
        self.assertEqual(
            missing, [],
            "以下 t() 字面量缺英文翻译：\n"
            + "\n".join(f"{rel}:{line} {text!r}" for rel, line, text in missing))


class DeadCodeTest(unittest.TestCase):
    def test_module_level_definitions_are_used(self):
        unused = static_checks.unused_module_symbols()
        self.assertEqual(
            unused, [],
            "以下模块级定义没有任何引用：\n"
            + "\n".join(f"{rel}:{line} {name}" for rel, name, line in unused))


if __name__ == "__main__":
    unittest.main()
