"""归档脚本的断言：几个版本开始裁、裁出去的那节长什么样。

归档是「一次改两个文件」的动作（根目录日志 + docs 里的归档），手工核对最容易漏的
是最后一条链接还指着今天的文件、或者第二次跑又把同一节搬一遍。这里两种都钉住。
"""

import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import changelog_archive  # noqa: E402

TARGET = changelog_archive.TARGETS[0]
LINK_ENTRY = ("### 许可\n\n- 详见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。")


def _version(version: str, date: str, body: str) -> list[str]:
    """一节更新日志，形状跟真文件一致。"""
    return [f"## [{version}] - {date}", "", *body.splitlines(), ""]


def _changelog(versions: list[str]) -> str:
    """带未发布一节、以及一条相对链接的更新日志；版本从新到旧。"""
    blocks = [["# 更新日志", ""], ["## [未发布]", "", "### 新增", "", "- 还没发的东西", ""]]
    for index, version in enumerate(versions):
        body = LINK_ENTRY if version == "1.0.0" else f"- {version} 做了什么"
        blocks.append(_version(version, f"2026-12-{index + 1:02d}", body))
    return "\n".join(line for block in blocks for line in block)


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent.parent / ".tmp-tests" / (
            f"archive-{self.id().rsplit('.', 1)[-1]}")
        self.root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.root, True)
        self.source = self.root / TARGET.source
        self.archive = self.root / TARGET.archive
        self.patch = mock.patch.object(changelog_archive, "ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _run(self, *, write: bool = True):
        return changelog_archive.process(TARGET, write=write)

    def _write_version(self, versions: list[str]) -> None:
        self.source.parent.mkdir(parents=True, exist_ok=True)
        self.source.write_text(_changelog(versions), encoding="utf-8")

    def test_keeps_five_and_moves_the_oldest(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        outcome = self._run()

        self.assertEqual(outcome.moved, ["1.0.0"])
        kept = self.source.read_text(encoding="utf-8")
        self.assertNotIn("## [1.0.0]", kept)
        for version in ("1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1"):
            self.assertIn(f"## [{version}]", kept)
        # 未发布还在最上面，位置没被搬动过
        self.assertLess(kept.index("## [未发布]"), kept.index("## [1.0.5]"))

    def test_archived_section_pins_links_to_its_tag(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        outcome = self._run()

        archived = self.archive.read_text(encoding="utf-8")
        self.assertEqual(outcome.pinned_links, 1)
        self.assertIn("## [1.0.0] - 2026-12-06", archived)
        self.assertIn(
            f"https://github.com/{changelog_archive.repository_slug()}/blob/v1.0.0/"
            "THIRD-PARTY-NOTICES.md", archived)
        self.assertNotIn("](THIRD-PARTY-NOTICES.md)", archived)

    def test_root_changelog_points_at_the_archive_once(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        self._run()
        first = self.source.read_text(encoding="utf-8")
        self.assertEqual(first.count(TARGET.pointer), 1)

        # 再跑一次：该说的已经说了，不再补第二行
        self._run()
        self.assertEqual(self.source.read_text(encoding="utf-8"), first)

    def test_second_round_prepends_above_the_older_entries(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        self._run()

        self._write_version(["1.0.6", "1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1"])
        self.assertEqual(self._run().moved, ["1.0.1"])

        archived = self.archive.read_text(encoding="utf-8")
        self.assertLess(archived.index("## [1.0.1]"), archived.index("## [1.0.0]"))

    def test_check_only_reports_and_changes_nothing(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        before = self.source.read_text(encoding="utf-8")

        with mock.patch.object(changelog_archive, "TARGETS", (TARGET,)):
            self.assertEqual(changelog_archive.main(["--check"]), 1)
        self.assertEqual(self.source.read_text(encoding="utf-8"), before)
        self.assertFalse(self.archive.exists())

    def test_five_or_fewer_is_a_no_op(self):
        self._write_version(["1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        before = self.source.read_text(encoding="utf-8")

        with mock.patch.object(changelog_archive, "TARGETS", (TARGET,)):
            self.assertEqual(changelog_archive.main([]), 0)
        self.assertEqual(self.source.read_text(encoding="utf-8"), before)
        self.assertFalse(self.archive.exists())

    def test_link_escaping_the_repository_is_refused(self):
        self._write_version(["1.0.5", "1.0.4", "1.0.3", "1.0.2", "1.0.1", "1.0.0"])
        text = self.source.read_text(encoding="utf-8")
        self.source.write_text(
            text.replace("](THIRD-PARTY-NOTICES.md)", "](../secret.md)"), encoding="utf-8")

        with self.assertRaises(ValueError):
            self._run()


if __name__ == "__main__":
    unittest.main()
