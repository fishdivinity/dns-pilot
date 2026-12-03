#!/usr/bin/env python3
"""把 CHANGELOG 里超过 KEEP 个的旧版本挪进 docs/ 的归档文件。

根目录的更新日志会一直长下去：两三年后想看当前版本要先滚过几十节，而「该裁了」
这种判断交给人的结果通常是拖到想不起来。这里把它变成一条可复现的规则——
版本多于 KEEP 个，就把最旧的挪进归档，一次到位，不需要谁来决定。

挪过去的时候把条目里的相对链接钉到那一版的 tag 上：`THIRD-PARTY-NOTICES.md`
这类目标今天还指得到，明年换名字就 404，归档要能一直读。

用法：
    python scripts/changelog_archive.py           # 归档（幂等；不超过 KEEP 个就什么都不做）
    python scripts/changelog_archive.py --check   # 只判断：需要归档就退出 1，CI 用这个
"""

from __future__ import annotations

import argparse
import posixpath
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dnsmanager import __url__  # noqa: E402

# 根目录留几个版本；再多就归档。改这个数字要顺手把归档头部重跑一遍，
# 头部里的数字是按它渲染的，不会自己变。
KEEP = 5

RELEASED = re.compile(r"^## \[(?P<version>\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-+]+)?)\]")
UNRELEASED = re.compile(r"^## \[(?:未发布|Unreleased)\]")
LINK = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)(\))")
ABSOLUTE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#)", re.IGNORECASE)


@dataclass(frozen=True)
class Target:
    """一份更新日志和它对应的归档文件。"""

    source: Path
    archive: Path
    header: tuple[str, ...]
    pointer: str


TARGETS: tuple[Target, ...] = (
    Target(
        source=Path("CHANGELOG.md"),
        archive=Path("docs/CHANGELOG-archive.md"),
        header=(
            "# CHANGELOG 归档",
            "",
            "根目录的 [CHANGELOG.md](../CHANGELOG.md) 只保留最近 {keep} 个版本；更早的条目在这里，"
            "按发布时的内容保存，链接钉在对应版本的 tag 上。",
        ),
        pointer="更早的版本见 [CHANGELOG-archive.md](docs/CHANGELOG-archive.md)。",
    ),
    Target(
        source=Path("CHANGELOG.en.md"),
        archive=Path("docs/CHANGELOG-archive.en.md"),
        header=(
            "# Changelog archive",
            "",
            "The root [CHANGELOG.en.md](../CHANGELOG.en.md) keeps only the newest {keep} releases; "
            "older entries live here as they shipped, with links pinned to their own tag.",
        ),
        pointer="Earlier releases are in the ",
    ),
)


@dataclass
class Outcome:
    """一次处理的结果，只用来决定退出码和打印什么。"""

    target: Target
    released: int = 0
    moved: list[str] = field(default_factory=list)
    pinned_links: int = 0
    pointer_added: bool = False
    written: bool = False


def repository_slug() -> str:
    """从 `__url__` 取出 `owner/repo`：仓库地址只有这一处定义。"""
    match = re.search(r"github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", __url__)
    if match is None:
        raise ValueError(f"not a GitHub repository URL: {__url__}")
    return match.group(1)


def split(text: str) -> tuple[list[str], list[list[str]]]:
    """拆成「第一个版本节之前的部分」和「每个 `## [...]` 开头的一节」。"""
    head: list[str] = []
    sections: list[list[str]] = []
    for line in text.splitlines():
        if RELEASED.match(line) or UNRELEASED.match(line):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            head.append(line)
    return head, sections


def _trim(lines: list[str]) -> list[str]:
    """去掉末尾空行；节的文字自带开头空行，拼接时统一由 `_render` 补。"""
    while len(lines) > 1 and not lines[-1].strip():
        lines.pop()
    return lines


def _render(preamble: list[str], sections: list[list[str]]) -> str:
    """块与块之间恒定一个空行；节内部的空行原样保留。"""
    blocks = [_trim(list(block)) for block in [preamble, *sections]]
    return "\n\n".join("\n".join(block) for block in blocks if block) + "\n"


def _pin(line: str, prefix: str) -> tuple[str, int]:
    """把一行里的相对链接改写成 `blob/<tag>` 绝对地址，返回改写后的行与改写条数。"""
    changed = 0

    def rewrite(match: re.Match[str]) -> str:
        nonlocal changed
        opening, target, closing = match.groups()
        if ABSOLUTE.match(target):
            return match.group(0)
        path, _sep, fragment = target.partition("#")
        resolved = posixpath.normpath(path)
        if resolved.startswith(".."):
            raise ValueError(f"link escapes the repository: {target}")
        changed += 1
        suffix = "" if not fragment else f"#{fragment}"
        return f"{opening}{prefix}{resolved}{suffix}{closing}"

    return LINK.sub(rewrite, line), changed


def _pin_section(section: list[str], version: str, slug: str) -> tuple[list[str], int]:
    prefix = f"https://github.com/{slug}/blob/v{version}/"
    lines: list[str] = []
    pinned = 0
    for line in section:
        rewritten, count = _pin(line, prefix)
        lines.append(rewritten)
        pinned += count
    return lines, pinned


def _with_pointer(head: list[str], pointer: str) -> tuple[list[str], bool]:
    """在标题下面补一行指向归档的说明；已经有了就不动。"""
    if any(line.strip() == pointer for line in head):
        return head, False
    out = _trim(list(head))
    if out and out[0].startswith("# "):
        out[1:1] = ["", pointer]
    else:
        out.append(pointer)
    return out, True


def process(target: Target, *, write: bool) -> Outcome:
    """按 KEEP 判断并归档一份更新日志。`write=False` 时只算结果，不落盘。"""
    outcome = Outcome(target)
    source = ROOT / target.source
    archive = ROOT / target.archive
    head, sections = split(source.read_text(encoding="utf-8"))

    released = [section for section in sections if RELEASED.match(section[0])]
    outcome.released = len(released)
    moved = released[KEEP:]
    if moved:
        outcome.moved = [RELEASED.match(section[0]).group("version") for section in moved]

    existing: list[list[str]] = []
    if archive.is_file():
        _, existing = split(archive.read_text(encoding="utf-8"))

    if moved or existing:
        head, outcome.pointer_added = _with_pointer(head, target.pointer)
    if not moved and not outcome.pointer_added:
        return outcome

    kept = [section for section in sections
            if not any(section is item for item in moved)]
    if write:
        source.write_text(_render(head, kept), encoding="utf-8", newline="\n")

    pinned: list[list[str]] = []
    for section in moved:
        version = RELEASED.match(section[0]).group("version")
        lines, count = _pin_section(section, version, repository_slug())
        outcome.pinned_links += count
        pinned.append(lines)
    if write and (pinned or not archive.is_file()):
        header = [line.format(keep=KEEP) for line in target.header]
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_text(_render(header, pinned + existing), encoding="utf-8", newline="\n")
    outcome.written = write
    return outcome


def report(outcome: Outcome, *, check: bool) -> None:
    """每份日志一行，说清「几个版本、动了什么」或「要动什么」。"""
    rel = outcome.target.archive.as_posix()
    name = outcome.target.source.as_posix()
    if outcome.moved:
        moved = "、".join(outcome.moved)
        if check:
            print(f"{name}: {outcome.released} 个版本，需归档 {moved} → {rel}")
        else:
            pinned = (f"，{outcome.pinned_links} 条链接钉到各自的 tag"
                      if outcome.pinned_links else "")
            print(f"{name}: {outcome.released} 个版本，已归档 {moved} → {rel}{pinned}")
    elif outcome.pointer_added:
        print(f"{rel} 已有内容，{name} 补上指向它的说明")
    else:
        print(f"{name}: {outcome.released} 个版本，无需归档（上限 {KEEP}）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="按 KEEP 把过旧的 CHANGELOG 条目移入归档文件",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true",
                        help="只判断是否需要归档：需要就退出 1，不改文件")
    args = parser.parse_args(argv)

    outcomes = [process(target, write=not args.check) for target in TARGETS]
    for outcome in outcomes:
        report(outcome, check=args.check)

    if args.check and any(item.moved or item.pointer_added for item in outcomes):
        print("\n运行 python scripts/changelog_archive.py 完成归档。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
