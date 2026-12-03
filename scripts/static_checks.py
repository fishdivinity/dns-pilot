"""静态检查：翻译表里没人用的死键、代码里没人引用的模块级定义。

为什么要单独一个脚本：`ruff` 查不出「翻译表里多了一条没人调的文案」或「一个常量
定义了却没人用」——`PROVIDER_ORDER`、`THEME_LABELS`、`hint_label` 当初就是这么
烂在仓库里的。这里把它们变成可复现的断言：单元测试（tests/test_static_checks.py）
与离屏冒烟（scripts/smoke_gui.py）都会跑到，有违规就退出码 1 并逐条列出。

规则都是「静态可达」层面的判断，不执行界面：
  1. EN 表里每一条都必须在代码里作为字符串常量出现过（隐式拼接、转义都算，
     因为看的是 AST 常量而不是源码文本）。动态取键只允许来自 i18n.LANGUAGES——
     语言名是 t(label) 的键，就定义在表旁边。
  2. 每个 t("字面量") 都要在 EN 表里有翻译；t(变量) 无法静态判断，跳过。
     占位符是否对得上由 tests/test_i18n.py 管。
  3. dnsmanager/ 与入口文件里的模块级定义（函数/类/常量）至少被引用一次。
     只查模块级：Qt 回调（closeEvent、Worker.run）由框架调用，静态看永远「没人用」。

用法：
    python scripts/static_checks.py
"""

from __future__ import annotations

import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dnsmanager import i18n  # noqa: E402

# 运行期数据、构建产物、虚拟环境都不算源码
SKIP_DIRS = {".git", ".tmp", ".tmp-tests", "__pycache__", "build", "dist", "venv", ".venv"}
# 只检查应用本身的模块级定义；scripts/ 是带 main() 的入口型脚本，tests/ 是测试
CHECKED_PREFIXES = ("dnsmanager/",)
CHECKED_FILES = {"cloud_dns_manager.py"}
# 「被使用」的判定包含测试与脚本：它们也是真实的调用方
TRANSLATION_TABLE = "dnsmanager/i18n.py"


def _sources() -> list[tuple[str, ast.Module]]:
    """仓库里所有 Python 源码（含 .pyw 启动器）连同它的相对路径。"""
    paths = sorted(ROOT.rglob("*.py")) + sorted(ROOT.rglob("*.pyw"))
    sources = []
    for path in paths:
        rel = path.relative_to(ROOT).as_posix()
        if any(part in SKIP_DIRS for part in rel.split("/")):
            continue
        sources.append((rel, ast.parse(path.read_text(encoding="utf-8"), filename=rel)))
    return sources


def _string_constants(sources: list[tuple[str, ast.Module]]) -> set[str]:
    """所有字符串字面量的值；翻译表自身不算「使用」。"""
    values: set[str] = set()
    for rel, tree in sources:
        if rel == TRANSLATION_TABLE:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                values.add(node.value)
    return values


def _t_call_literals(sources: list[tuple[str, ast.Module]]) -> list[tuple[str, int, str]]:
    """t("字面量") 的调用点。t(变量) 无法静态求值，忽略。"""
    calls: list[tuple[str, int, str]] = []
    for rel, tree in sources:
        if rel.startswith("tests/"):
            continue        # 用例会故意用不存在的键验证「回退到原文」
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                continue
            if name != "t":
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                calls.append((rel, node.lineno, first.value))
    return calls


def _module_definitions(sources: list[tuple[str, ast.Module]]) -> list[tuple[str, str, int]]:
    """被检查范围内的模块级定义：函数、类、常量赋值。"""
    found: list[tuple[str, str, int]] = []
    for rel, tree in sources:
        if not (rel.startswith(CHECKED_PREFIXES) or rel in CHECKED_FILES):
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.append((rel, node.name, node.lineno))
            elif isinstance(node, ast.Assign):
                found.extend((rel, target.id, node.lineno) for target in node.targets
                             if isinstance(target, ast.Name))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                found.append((rel, node.target.id, node.lineno))
    return [(rel, name, line) for rel, name, line in found if not name.startswith("__")]


def _referenced_names(sources: list[tuple[str, ast.Module]]) -> set[str]:
    """出现过一次就算引用：读变量、取属性、import 都算。

    不把 `__all__` 里的名字算作引用——`PROVIDER_ORDER` 当初就只出现在那里，
    而它并没有任何真实调用方。
    """
    names: set[str] = set()
    for _rel, tree in sources:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.ImportFrom):
                names.update(alias.asname or alias.name for alias in node.names)
            elif isinstance(node, ast.Import):
                names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
    return names


def dead_translation_keys() -> list[str]:
    """EN 表里没有任何字符串常量与之对应的键。"""
    literals = _string_constants(_sources())
    # 语言名是动态取键的产物（t(label)），键就是 LANGUAGES 里的那两串
    dynamic = {label for _code, label in i18n.LANGUAGES}
    return sorted(key for key in i18n.EN if key not in literals and key not in dynamic)


def missing_translations() -> list[tuple[str, int, str]]:
    """t("字面量") 里没有英文翻译的那些。"""
    return [(rel, line, text) for rel, line, text in _t_call_literals(_sources())
            if text not in i18n.EN]


def unused_module_symbols() -> list[tuple[str, str, int]]:
    """定义了却没有任何引用的模块级符号。"""
    sources = _sources()
    referenced = _referenced_names(sources)
    return [(rel, name, line) for rel, name, line in _module_definitions(sources)
            if name not in referenced]


def main() -> int:
    problems: list[str] = []

    dead = dead_translation_keys()
    if dead:
        problems.append(f"翻译表里有 {len(dead)} 条没有任何调用点（删掉，或补上使用处）：")
        problems.extend(f"  - {key}" for key in dead)

    missing = missing_translations()
    if missing:
        problems.append(f"有 {len(missing)} 个 t() 字面量缺英文翻译：")
        problems.extend(f"  - {rel}:{line} {text!r}" for rel, line, text in missing)

    unused = unused_module_symbols()
    if unused:
        problems.append(f"有 {len(unused)} 个模块级定义没有任何引用（删掉，或补上使用处）：")
        problems.extend(f"  - {rel}:{line} {name}" for rel, name, line in unused)

    if problems:
        print("\n".join(problems))
        return 1
    print("static checks ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
