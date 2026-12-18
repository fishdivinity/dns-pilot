"""一次性冒烟测试：在没有显示器的环境下把界面真正建出来。

覆盖五件事：
  1. 启动期的 NameError / 缺导入——这类错误只有真去构造窗口才会暴露；
  2. 中英两种语言都能建完——翻译表漏一条键、占位符对不上会在这里直接炸；
  3. 换语言时「重建窗口 + 搬运状态」这条路能走通；
  4. 三个页面和两张表真的能填一次数据（渲染代码路径被走到）；
  5. 静态检查（翻译表死键、没人引用的模块级定义），见 scripts/static_checks.py。

用法（PowerShell）：
    $env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_gui.py
"""

import contextlib
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import static_checks
from PyQt6.QtWidgets import QApplication

import cloud_dns_manager as app_module
from dnsmanager import i18n
from dnsmanager.dnscheck import RESOLVERS, CheckResult, Report
from dnsmanager.models import DNSRecord, build_plan
from dnsmanager.theme import apply_theme
from dnsmanager.ui.dialogs import (
    AboutDialog,
    AccountDialog,
    RecordDialog,
    SettingsDialog,
    VerifyDialog,
)

# 明确给一份空配置：冒烟不该读写开发机上真实的账号配置
EMPTY_CONFIG = {
    "accounts": [],
    "overwrite": True,
    "source": "",
    "target": "",
    "theme": "auto",
    "language": "auto",
}


def _plan():
    source = [DNSRecord("s1", "src.com", "www", "A", "1.2.3.4"),
              DNSRecord("s2", "src.com", "mail", "MX", "mx1.example.com", priority=10),
              DNSRecord("s3", "src.com", "txt", "TXT", "v=spf1 -all")]
    target = [DNSRecord("t1", "dst.com", "www", "A", "5.6.7.8")]
    return build_plan(source, target, target_domain="dst.com")


def build(app: QApplication, language: str) -> str:
    i18n.set_language(language)
    window = app_module.MainWindow(dict(EMPTY_CONFIG))
    window.show()

    # 顺带把各对话框建一次：它们的构造里最容易漏 import 或漏翻译
    AboutDialog(window)
    AccountDialog(window)
    record = RecordDialog(window, "example.com")
    record.rr_edit.setText("www")
    assert not record.fqdn_copy.icon().isNull(), "copy icon missing"
    record.fqdn_copy.click()
    assert QApplication.clipboard().text() == "www.example.com", "fqdn copy"
    settings = SettingsDialog(window, "C:/tmp/config.json", "auto", language)
    assert settings.resolver_table.rowCount() == len(RESOLVERS), "resolver catalog not listed"
    assert len(settings.chosen_resolvers().active()) == 8, "default resolver set changed"

    # 校验结果对话框：正常 / 不符 / 配置问题三种行各建一次，状态色与追加行都会走到
    checked = DNSRecord("r9", "example.com", "www", "A", "1.2.3.4")
    results = [
        CheckResult(checked, RESOLVERS[0], "ok", ["1.2.3.4"], 60),
        CheckResult(checked, RESOLVERS[1], "mismatch", ["5.6.7.8"], 60),
    ]
    problems = [CheckResult(checked, None, "bad", message="配置检查示例")]
    verify = VerifyDialog(window, [checked],
                          lambda _on_result, _progress, _cancel: Report(
                              [checked], results, rules=problems))
    for result in [*results, *problems]:
        verify._on_row(result)
    verify._on_finished(Report([checked], results, rules=problems))
    assert verify.table.rowCount() == 3, "verify table not filled"
    assert verify.table.rowSpan(0, 0) == 3, "same record rows are not merged"
    verify._on_header_clicked(3)          # 点表头排序：重建后行数不能变
    assert verify.table.rowCount() == 3, "sorting dropped rows"
    assert verify.table.rowSpan(0, 0) == 3, "sorting split the merged record cell"
    verify.deleteLater()

    # 把两张表都填一次：计划表的勾选框、结果列、管理页的渲染都在这里走一遍
    plan = _plan()
    window.plan = plan
    window.migration_page.fill_plan_table(plan)
    assert window.migration_page.selected_items(), "pending plan rows should be selected"
    window.migration_page.set_all_checked(False)
    assert not window.migration_page.selected_items(), "select-none did not clear"
    window.manage_page.set_records(
        [DNSRecord("r1", "example.com", "www", "A", "1.2.3.4", extra={"proxied": True})], None)
    assert window.manage_page.table.rowCount() == 1, "manage table not rendered"
    window.manage_page.search_edit.setText("missing")
    window.manage_page.render()
    assert window.manage_page.table.rowCount() == 0, "search filter did not apply"

    title = window.windowTitle()
    window.close()
    window.deleteLater()
    app.processEvents()
    return title


def switch_language(app: QApplication) -> tuple[str, str]:
    """走一遍「保存语言 → 重建窗口 → 搬运状态」的路径。"""
    i18n.set_language("zh")
    old = app_module.MainWindow(dict(EMPTY_CONFIG))
    old.show()
    old.plan = _plan()
    old.migration_page.fill_plan_table(old.plan)
    i18n.set_language("en")
    fresh = app_module.MainWindow(dict(EMPTY_CONFIG))
    fresh._adopt_state(old)
    fresh.show()
    app.processEvents()
    assert fresh.migration_page.plan_table.rowCount() == len(old.plan), "plan not adopted"
    titles = (old.windowTitle(), fresh.windowTitle())
    old.close()
    fresh.close()
    old.deleteLater()
    fresh.deleteLater()
    app.processEvents()
    return titles


def main() -> int:
    # CI 的控制台可能不是 UTF-8（Windows runner 默认 cp1252），
    # 直接打印中文窗口标题会抛 UnicodeEncodeError，把一次成功的冒烟变成失败。
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # QApplication 必须在整个脚本生命周期内被保持引用：放在 build() 里的话，
    # 函数一返回它就被回收，下一次建控件会直接 "Must construct a QApplication"。
    app = QApplication(sys.argv)
    apply_theme(app, "auto")

    for language in ("zh", "en"):
        print(f"smoke ok [{language}]:", build(app, language))

    before, after = switch_language(app)
    if before == after:
        print(f"language switch did not change the window title: {before!r}", file=sys.stderr)
        return 1
    print("language switch ok:", before, "->", after)

    # 死掉的翻译键、没人引用的模块级定义没有运行时症状，放在冒烟这一步一起拦：
    # 有违规就打印清单并返回 1，不让它悄悄留在仓库里
    return static_checks.main()


if __name__ == "__main__":
    sys.exit(main())
