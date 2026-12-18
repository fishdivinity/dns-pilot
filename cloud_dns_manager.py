"""云 DNS 管理器：桌面界面入口（PyQt6）。

界面分三页，对应一次典型的使用顺序：
  ① 账号     保存各云厂商的密钥，「一键登录」后汇总所有账号下的域名
  ② 批量迁移 读源域名记录、生成迁移计划、逐条写入目标域名
  ③ 解析管理 单域名的增删改查、启停、批量改 TTL

界面代码拆在 dnsmanager/ui 下：
  worker.py   后台线程
  widgets.py  图标、表格、单元格、状态色
  form.py     表单几何与文字分类
  dialogs.py  账号 / 记录 / 设置 / 关于 / 错误对话框
  pages/      账号页、批量迁移页、解析管理页

这个文件只留主窗口的「编排」：谁调用谁、任务丢给线程后怎么收尾、配置写到哪里。
每个动作的具体界面都在对应页面里，改一页不必翻整个窗口。
"""

from __future__ import annotations

import contextlib
import csv
import os
import sys
import uuid

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QTabWidget,
)

from dnsmanager import __author__, __license__, __url__, __version__
from dnsmanager.checkrules import load_resolver_settings
from dnsmanager.config import (
    APP_NAME,
    APP_TITLE,
    config_path,
    load_config,
    move_config,
    save_config,
    set_data_dir,
)
from dnsmanager.dnscheck import check_records
from dnsmanager.i18n import set_language, t
from dnsmanager.models import (
    Account,
    DomainRef,
    PlanItem,
    build_plan,
    execute_plan,
    fmt_line,
    fmt_ttl,
    is_enabled,
    is_pending,
)
from dnsmanager.providers import make_provider
from dnsmanager.providers.base import DnsProvider, ProviderError
from dnsmanager.theme import apply_theme
from dnsmanager.ui.dialogs import (
    AboutDialog,
    AccountDialog,
    RecordDialog,
    SettingsDialog,
    VerifyDialog,
    show_error,
)
from dnsmanager.ui.pages.accounts_page import AccountsPage
from dnsmanager.ui.pages.manage_page import ManagePage
from dnsmanager.ui.pages.migration_page import MigrationPage
from dnsmanager.ui.widgets import app_icon, append_log
from dnsmanager.ui.worker import Worker


class MainWindow(QMainWindow):
    """三页窗口：账号 → 批量迁移 → 解析管理。

    数据（accounts / providers / domains / plan）都在这里，页面只管显示与收集
    用户意图；网络请求统一走 _run()，一次只允许一个任务。
    """

    def __init__(self, config: dict | None = None):
        super().__init__()
        # 版本写进标题：用户报问题时截图就能带上版本号
        self.setWindowTitle(f"{t(APP_TITLE)} {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1240, 840)

        # 启动时读到的配置由 main() 传进来：配置要读两次（语言、窗口）而磁盘只有一份。
        # 账号取出来单独持有，config 里只留设置：同一份列表存两处的话，删账号时
        # 更新了 self.accounts、config 里那份还是旧的，写盘时就会把删掉的账号写回去。
        settings = dict(config) if config is not None else load_config()
        self.accounts: list[Account] = settings.pop("accounts", [])
        self.config = settings
        self.theme = self.config.get("theme", "auto")
        self.language = self.config.get("language", "auto")
        self.resolver_settings = load_resolver_settings(self.config.get("resolvers"))
        self.providers: dict[str, DnsProvider] = {}
        self.domains: list[DomainRef] = []
        self.plan: list[PlanItem] = []
        self._worker: Worker | None = None
        self._busy_kind = ""

        self.tabs = QTabWidget()
        self.accounts_page = AccountsPage(self)
        self.migration_page = MigrationPage(self)
        self.manage_page = ManagePage(self)
        self.tabs.addTab(self.accounts_page, t("① 账号"))
        self.tabs.addTab(self.migration_page, t("② 批量迁移"))
        self.tabs.addTab(self.manage_page, t("③ 解析管理"))
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage(t("就绪"))
        # 常驻在状态栏右侧：临时提示会在几秒后消失，作者与版本不该跟着消失
        author_label = QLabel(t("作者 {author} · v{version}",
                                author=__author__, version=__version__))
        author_label.setObjectName("status_author")
        self.statusBar().addPermanentWidget(author_label)
        self.accounts_page.refresh()
        # 系统主题变化信号在旧版 Qt 上不存在，连不上就不跟随，不影响启动
        with contextlib.suppress(Exception):
            self.styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)

    @property
    def resolvers(self) -> list:
        """解析校验当前启用的解析器：每次从设置算出来，改完设置立刻生效。"""
        return self.resolver_settings.active()

    # ------------------------------------------------------------------
    # 账号页
    # ------------------------------------------------------------------
    def open_config_dir(self) -> None:
        folder = os.path.dirname(os.path.abspath(config_path()))
        try:
            os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.warning(self, t("打开失败"), str(exc))

    def show_about(self) -> None:
        AboutDialog(self).exec()

    def open_settings(self) -> None:
        # 换目录时先复制配置再写指针：复制失败就整体放弃，不留下「指针指向空目录」
        dialog = SettingsDialog(self, config_path(), self.theme, self.language,
                                self.resolver_settings)
        if not dialog.exec():
            return
        new_dir = dialog.chosen_dir()
        old_dir = os.path.dirname(os.path.abspath(config_path()))
        if os.path.abspath(new_dir) != os.path.abspath(old_dir):
            try:
                move_config(new_dir)
                set_data_dir(new_dir)
            except Exception as exc:
                QMessageBox.critical(self, t("保存位置失败"), str(exc))
                return
        self.resolver_settings = dialog.chosen_resolvers()
        new_theme = dialog.chosen_theme()
        if new_theme != self.theme:
            self.theme = new_theme
            apply_theme(QApplication.instance(), self.theme)
        new_language = dialog.chosen_language()
        language_changed = new_language != self.language
        self.language = new_language
        self._persist_config()
        if language_changed:
            self._switch_language(new_language)
            return
        self.statusBar().showMessage(t("配置已保存到：{path}", path=config_path()), 8000)

    def _switch_language(self, language: str) -> None:
        """换语言就地重建窗口，不要求用户重启程序。

        界面文字是在控件构造时一次性填好的，热改文本要遍历上百个控件、
        还容易漏，所以直接换一整套窗口；已登录的账号、域名、迁移计划、
        当前记录一起搬过去，用户不需要重新登录。
        """
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, t("请稍候"), t("上一个任务仍在执行，请等待完成。"))
            return
        set_language(language)
        fresh = MainWindow(self.config)
        fresh._adopt_state(self)
        fresh.show()
        self.close()
        self.deleteLater()

    def _adopt_state(self, old: MainWindow) -> None:
        """把旧窗口的内存状态搬到新窗口（仅用于换语言重建）。"""
        self.accounts = old.accounts
        self.providers = old.providers
        self.domains = old.domains
        self.plan = old.plan
        self.accounts_page.refresh()
        # 状态文字带的是「翻译键 + 参数」，让新窗口按新语言重算一遍，
        # 而不是把旧窗口渲染好的句子抄过来（那样会停在上一种语言）
        self.accounts_page.status.adopt(old.accounts_page.status)
        self._fill_domain_selectors()
        if self.plan:
            self.migration_page.fill_plan_table(self.plan)
            self.migration_page.run_button.setEnabled(
                any(is_pending(item) for item in self.plan))
        if old.manage_page.records:
            ref = self.manage_page.current_ref()
            provider = self.providers.get(ref.account_id) if ref else None
            self.manage_page.set_records(old.manage_page.records, provider)
        self.manage_page.status.adopt(old.manage_page.status)

    def _on_system_theme_changed(self, _scheme=None) -> None:
        if self.theme == "auto":
            apply_theme(QApplication.instance(), "auto")
            self.statusBar().showMessage(t("外观已跟随系统变化"), 3000)

    def _persist_config(self) -> None:
        # 账号页先于迁移页构建，但保存配置只会在窗口建好之后（点按钮）发生，
        # 所以这里直接读控件，不再用 hasattr 猜「控件建出来没有」。
        source = self.migration_page.source_ref()
        target = self.migration_page.target_ref()
        # 内存里的 config 也要跟着更新：换语言时用它重建窗口，留着旧值会让
        # 新窗口的 language 与界面对不上，下次保存又把旧语言写回磁盘。
        self.config.update({
            "overwrite": self.migration_page.overwrite_enabled(),
            "source": source.domain if source else self.config.get("source", ""),
            "target": target.domain if target else self.config.get("target", ""),
            "theme": self.theme,
            "language": self.language,
            "resolvers": self.resolver_settings.to_config(),
        })
        data = {**self.config, "accounts": self.accounts}
        try:
            save_config(data)
        except Exception as exc:
            self.statusBar().showMessage(
                t("配置保存失败：{error}", error=f"{type(exc).__name__}: {exc}"), 8000)

    def add_account(self) -> None:
        dialog = AccountDialog(self)
        if not dialog.exec():
            return
        data = dialog.accept_data()
        self.accounts.append(Account(id=uuid.uuid4().hex, **data))
        self._persist_config()
        self.accounts_page.refresh()
        self.statusBar().showMessage(t("账号已添加，点「一键登录」连接"), 6000)

    def edit_account(self) -> None:
        account = self.accounts_page.selected_account()
        if account is None:
            QMessageBox.information(self, t("请选择账号"), t("请先在列表里选中一个账号。"))
            return
        dialog = AccountDialog(self, account)
        if not dialog.exec():
            return
        data = dialog.accept_data()
        account.provider = data["provider"]
        account.label = data["label"]
        account.key_id = data["key_id"]
        account.secret = data["secret"]
        account.endpoint = data["endpoint"]
        self._persist_config()
        self.accounts_page.refresh()
        self._reset_login()
        self.statusBar().showMessage(t("账号已更新，请重新「一键登录」"), 6000)

    def delete_account(self) -> None:
        account = self.accounts_page.selected_account()
        if account is None:
            QMessageBox.information(self, t("请选择账号"), t("请先在列表里选中一个账号。"))
            return
        answer = QMessageBox.question(
            self, t("删除账号"),
            t("确定删除账号「{label}」（{provider}）吗？\n"
              "只删除本机保存的密钥，不会影响云上的解析记录。",
              label=account.label, provider=t(account.provider_label)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.accounts = [a for a in self.accounts if a.id != account.id]
        self._persist_config()
        self.accounts_page.refresh()
        self._reset_login()
        self.statusBar().showMessage(t("账号已删除"), 5000)

    def _reset_login(self) -> None:
        """账号变了，登录结果就全部作废：域名下拉、计划、记录表一起清掉。"""
        self.providers.clear()
        self.domains = []
        self.plan = []
        self.migration_page.clear()
        self.manage_page.clear()
        self.accounts_page.set_status("未登录")

    def login_all(self) -> None:
        if not self.accounts:
            QMessageBox.information(self, t("没有账号"), t("请先点「添加账号」。"))
            return
        accounts = list(self.accounts)
        self.accounts_page.set_status("登录中…", state="warn")

        def job(log, progress):
            providers: dict[str, DnsProvider] = {}
            domains: list[DomainRef] = []
            errors: list[str] = []
            for index, account in enumerate(accounts, 1):
                try:
                    provider = make_provider(account)
                    names = provider.list_domains()
                except ProviderError as exc:
                    errors.append(t("{label}（{provider}）：{message}", label=account.label,
                                    provider=t(account.provider_label), message=exc.friendly()))
                except Exception as exc:
                    errors.append(t("{label}：{detail}", label=account.label,
                                    detail=f"{type(exc).__name__}: {exc}"))
                else:
                    providers[account.id] = provider
                    domains.extend(DomainRef(account.id, account.label, account.provider, name)
                                   for name in names)
                    log(t("{account}（{provider}）：{count} 个域名", account=account.label,
                          provider=t(account.provider_label), count=len(names)))
                progress(index, len(accounts))
            return providers, domains, errors

        def done(result):
            providers, domains, errors = result
            self.providers = providers
            self.domains = sorted(domains, key=lambda ref: (ref.domain, ref.account_label))
            self._fill_domain_selectors()
            if providers:
                self.accounts_page.set_status(
                    "已登录 {accounts}/{total} 个账号，共 {zones} 个域名",
                    {"accounts": len(providers), "total": len(accounts), "zones": len(domains)},
                    "ok")
                self._persist_config()
                if self.manage_page.current_ref() is not None:
                    self.refresh_manage()
            else:
                self.accounts_page.set_status("登录失败", state="danger")
            if errors:
                QMessageBox.warning(self, t("部分账号登录失败"), "\n".join(errors))

        self._run(job, done, busy_text=t("正在登录各账号…"), busy_kind="login")

    def _fill_domain_selectors(self) -> None:
        """登录或刷新后重填三个域名下拉框，并尽量保留用户原来的选择。

        源和目标必须不同：同账号同域名的选择没有意义（规则在迁移页里）。
        解析管理页尽量沿用自己原来的选择，失效了就退回目标域名。
        """
        refs = list(self.domains)
        if not refs:
            self.migration_page.clear()
            self.manage_page.clear()
            return
        self.migration_page.set_refs(refs, self.config.get("source") or "",
                                     self.config.get("target") or "")
        manage = self.manage_page.current_ref()
        if manage not in refs:
            manage = self.migration_page.target_ref()
        self.manage_page.set_refs(refs, manage)

    # ------------------------------------------------------------------
    # 迁移页
    # ------------------------------------------------------------------
    def load_source(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        source_ref = self.migration_page.source_ref()
        target_ref = self.migration_page.target_ref()
        if source_ref is None or target_ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先登录并选择源域名和目标域名。"))
            return
        if source_ref == target_ref:
            QMessageBox.warning(self, t("域名相同"), t("源域名和目标域名不能相同。"))
            return
        source_provider = self.providers.get(source_ref.account_id)
        target_provider = self.providers.get(target_ref.account_id)
        if source_provider is None or target_provider is None:
            QMessageBox.warning(self, t("账号未登录"),
                                t("所选域名所属账号还没登录成功，请重新「一键登录」。"))
            return

        overwrite = self.migration_page.overwrite_enabled()
        ttl_override = self.migration_page.ttl_override()

        def job(log, _progress):
            log(t("读取源域名 {domain}（{account}）的解析记录…", domain=source_ref.domain,
                  account=source_ref.account_label))
            src = source_provider.list_records(source_ref.domain)
            log(t("源域名共 {count} 条记录", count=len(src)))
            log(t("读取目标域名 {domain}（{account}）的现有记录…", domain=target_ref.domain,
                  account=target_ref.account_label))
            tgt = target_provider.list_records(target_ref.domain)
            log(t("目标域名现有 {count} 条记录", count=len(tgt)))
            plan = build_plan(src, tgt, overwrite=overwrite, ttl_override=ttl_override,
                              target_domain=target_ref.domain)
            add = sum(1 for i in plan if i.action == "add")
            upd = sum(1 for i in plan if i.action == "update")
            skip = len(plan) - add - upd
            log(t("计划：新建 {add} 条，覆盖 {update} 条，跳过 {skip} 条",
                  add=add, update=upd, skip=skip))
            return plan

        def done(plan):
            self.plan = plan
            self.migration_page.fill_plan_table(plan)
            self.migration_page.run_button.setEnabled(any(is_pending(i) for i in plan))
            self.statusBar().showMessage(t("源记录读取完成"), 5000)

        page = self.migration_page
        page.progress.setVisible(False)
        page.log.clear()
        self._run(job, done, log_pane=page.log, busy_text=t("正在读取解析记录…"))

    def start_migration(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        items = self.migration_page.selected_items()
        if not items:
            QMessageBox.information(self, t("没有可执行记录"),
                                    t("请先读取源记录，并勾选要迁移的记录。"))
            return
        target_ref = self.migration_page.target_ref()
        target_provider = self.providers.get(target_ref.account_id) if target_ref else None
        if target_ref is None or target_provider is None:
            QMessageBox.warning(self, t("目标未就绪"), t("目标域名所属账号还没登录成功。"))
            return
        adds = sum(1 for i in items if i.action == "add")
        updates = len(items) - adds
        answer = QMessageBox.question(
            self, t("确认迁移"),
            t("将向 {domain}（{account}）写入 {total} 条记录（新建 {adds} 条，覆盖 {updates} 条）。"
              "\n源域名：{source}\n\n确定继续吗？",
              domain=target_ref.domain, account=target_ref.account_label, total=len(items),
              adds=adds, updates=updates, source=self.migration_page.source_text()),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        page = self.migration_page
        page.progress.setVisible(True)
        page.progress.setRange(0, max(len(items), 1))
        page.progress.setValue(0)

        def job(log, progress):
            return execute_plan(target_provider, target_ref.domain, items, log, progress)

        def done(result_items):
            self.plan = result_items
            self.migration_page.fill_plan_table(result_items)
            self.migration_page.run_button.setEnabled(
                any(is_pending(i) for i in result_items))
            ok = sum(1 for i in result_items if i.result == "done")
            bad = sum(1 for i in result_items if i.result == "failed")
            summary = t("迁移完成：成功 {ok}，失败 {bad}", ok=ok, bad=bad)
            self.statusBar().showMessage(summary, 8000)
            append_log(self.migration_page.log, summary)
            current = self.manage_page.current_ref()
            if current is not None and current.domain == target_ref.domain:
                self.refresh_manage()
            QMessageBox.information(
                self, t("迁移完成"),
                t("成功 {ok} 条，失败 {bad} 条。\n详情见日志。", ok=ok, bad=bad))

        self._run(job, done, log_pane=page.log, busy_text=t("正在写入目标域名…"),
                  progress_bar=page.progress)

    def export_plan(self) -> None:
        if not self.plan:
            QMessageBox.information(self, t("没有数据"), t("请先读取源记录。"))
            return
        target_ref = self.migration_page.target_ref()
        name = target_ref.domain if target_ref else t("目标")
        path, _ = QFileDialog.getSaveFileName(
            self, t("导出迁移计划"), t("迁移计划_{name}.csv", name=name), t("CSV 文件 (*.csv)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow([t("主机记录"), t("完整域名"), t("类型"), t("记录值"), "TTL",
                                 t("优先级"), t("线路"), t("操作"), t("结果"), t("说明")])
                for item in self.plan:
                    record = item.record
                    writer.writerow([record.rr, item.fqdn, record.rtype, record.value,
                                     fmt_ttl(item.target_ttl), record.priority or "",
                                     fmt_line(record.line),
                                     item.label, item.result or t("待执行"),
                                     item.message or item.note])
        except OSError as exc:
            QMessageBox.critical(self, t("导出失败"), str(exc))
            return
        self.statusBar().showMessage(t("已导出 {path}", path=path), 6000)

    # ------------------------------------------------------------------
    # 解析管理页
    # ------------------------------------------------------------------
    def _current_ref(self) -> DomainRef | None:
        ref = self.manage_page.current_ref()
        if ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先登录并选择域名。"))
        return ref

    def _provider_for(self, ref: DomainRef | None) -> DnsProvider | None:
        if ref is None:
            return None
        provider = self.providers.get(ref.account_id)
        if provider is None:
            QMessageBox.warning(self, t("账号未登录"),
                                t("该域名所属账号还没登录成功，请重新「一键登录」。"))
        return provider

    def refresh_manage(self) -> None:
        if not self.providers:
            QMessageBox.warning(self, t("未登录"), t("请先在「账号」页点「一键登录」。"))
            return
        ref = self.manage_page.current_ref()
        if ref is None:
            QMessageBox.warning(self, t("缺少域名"), t("请先选择要管理的域名。"))
            return
        provider = self.providers.get(ref.account_id)
        if provider is None:
            QMessageBox.warning(self, t("账号未登录"), t("该域名所属账号还没登录成功。"))
            return
        self.manage_page.set_status(
            "正在读取 {domain}（{account}）的记录…",
            {"domain": ref.domain, "account": ref.account_label}, "muted")

        def job(_log, _progress):
            return provider.list_records(ref.domain)

        def done(records):
            self.manage_page.set_records(records, provider)
            self.manage_page.set_status(
                "{domain}（{account}）共 {count} 条记录｜正常 {active}，暂停 {disabled}",
                {"domain": ref.domain, "account": ref.account_label, "count": len(records),
                 "active": sum(1 for r in records if is_enabled(r.status)),
                 "disabled": sum(1 for r in records if not is_enabled(r.status))})

        self._run(job, done, busy_text=t("正在读取 {domain} 的记录…", domain=ref.domain),
                  busy_kind="manage")

    def add_record(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        dialog = RecordDialog(self, ref.domain, line_enabled=provider.supports_line)
        if not dialog.exec():
            return
        data = dialog.result_data()

        def job(log, _progress):
            record_id = provider.create_record(
                ref.domain, data["rr"], data["rtype"], data["value"],
                ttl=data["ttl"], priority=data["priority"], line=data["line"])
            log(t("新增 {host}.{domain} {type} → {value}", host=data["rr"], domain=ref.domain,
                  type=data["rtype"], value=data["value"]))
            return record_id

        def done(_record_id):
            QMessageBox.information(self, t("已新增"),
                                    f"{data['rr']}.{ref.domain}  {data['rtype']}  {data['value']}")
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在新增解析…"))

    def edit_record(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self.manage_page.selected_records()
        if len(records) != 1:
            QMessageBox.information(self, t("请选择一条"), t("编辑前请选中恰好一条记录。"))
            return
        record = records[0]
        dialog = RecordDialog(self, ref.domain, record, line_enabled=provider.supports_line)
        if not dialog.exec():
            return
        data = dialog.result_data()

        def job(log, _progress):
            provider.modify_record(record.record_id, ref.domain, data["rr"], data["rtype"],
                                   data["value"], ttl=data["ttl"], priority=data["priority"],
                                   line=data["line"], extra=record.extra)
            log(t("更新 {fqdn} {type} {old} → {new}", fqdn=record.fqdn, type=record.rtype,
                  old=record.value, new=data["value"]))
            return True

        def done(_ok):
            self.statusBar().showMessage(t("修改已生效"), 5000)
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在保存修改…"))

    def delete_records(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self.manage_page.selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"),
                                    t("请先在表格中选中要删除的记录（可多选）。"))
            return
        preview = "\n".join(f"  {r.rr}  {r.rtype}  {r.value}" for r in records[:6])
        more = "" if len(records) <= 6 else t("\n  …等共 {count} 条", count=len(records))
        answer = QMessageBox.question(
            self, t("确认删除"),
            t("将永久删除以下 {count} 条解析记录，删除后无法恢复："
              "\n\n{preview}{more}\n\n确定删除吗？",
              count=len(records), preview=preview, more=more),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        def job(_log, _progress):
            ok, errors = 0, []
            for record in records:
                try:
                    provider.remove_record(record.record_id, ref.domain)
                    ok += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn} {type}：{message}", fqdn=record.fqdn,
                                    type=record.rtype, message=exc.friendly()))
            return ok, errors

        def done(result):
            ok, errors = result
            self.statusBar().showMessage(
                t("已删除 {ok}/{total} 条", ok=ok, total=len(records)), 5000)
            if errors:
                QMessageBox.warning(self, t("部分记录删除失败"), "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done, busy_text=t("正在删除…"))

    def set_selected_status(self, enable: bool) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self.manage_page.selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"), t("请先选中记录（可多选）。"))
            return
        # 两种操作各用自己的句子，而不是把动词塞进 "已{action}…" 里拼：
        # 英文的启用/暂停不是加个后缀就能变形的。
        if enable:
            done_text, failed_title, busy_text = (
                t("已启用 {ok}/{total} 条"), t("部分记录启用失败"), t("正在启用…"))
        else:
            done_text, failed_title, busy_text = (
                t("已暂停 {ok}/{total} 条"), t("部分记录暂停失败"), t("正在暂停…"))

        def job(_log, _progress):
            ok, errors = 0, []
            for record in records:
                try:
                    provider.set_enabled(record.record_id, ref.domain, enable)
                    ok += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn}：{message}", fqdn=record.fqdn,
                                    message=exc.friendly()))
            return ok, errors

        def done(result):
            ok, errors = result
            self.statusBar().showMessage(done_text.format(ok=ok, total=len(records)), 5000)
            if errors:
                QMessageBox.warning(self, failed_title, "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done, busy_text=busy_text)

    def batch_update_ttl(self) -> None:
        ref = self._current_ref()
        provider = self._provider_for(ref)
        if ref is None or provider is None:
            return
        records = self.manage_page.selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"),
                                    t("请先选中要修改的记录（可多选，Ctrl+A 全选）。"))
            return
        ttl, accepted = QInputDialog.getInt(
            self, t("批量修改 TTL"),
            t("把选中的 {count} 条记录的 TTL 统一改成（秒）：\n600 = 10 分钟，3600 = 1 小时",
              count=len(records)),
            600, 600, 86400, 600)
        if not accepted:
            return

        def job(_log, _progress):
            changed, errors = 0, []
            for record in records:
                try:
                    provider.modify_record(record.record_id, ref.domain, record.rr, record.rtype,
                                           record.value, ttl=ttl, priority=record.priority,
                                           line=record.line, extra=record.extra)
                    changed += 1
                except ProviderError as exc:
                    errors.append(t("{fqdn} {type}：{message}", fqdn=record.fqdn,
                                    type=record.rtype, message=exc.friendly()))
            return changed, errors

        def done(result):
            changed, errors = result
            self.statusBar().showMessage(
                t("已将 {changed}/{total} 条记录的 TTL 改为 {ttl} 秒", changed=changed,
                  total=len(records), ttl=ttl), 6000)
            if errors:
                QMessageBox.warning(self, t("部分记录修改失败"), "\n".join(errors[:10]))
            self.refresh_manage()

        self._run(job, done,
                  busy_text=t("正在把 {count} 条记录的 TTL 改为 {ttl} 秒…",
                              count=len(records), ttl=ttl))

    def verify_records(self) -> None:
        """查选中的记录在公共解析器上实际解析出什么。

        只读动作：不碰云厂商接口，所以改没改过、有没有登录过都能随时跑一次。
        窗口先弹出来再开查，结果是查到一条填一条——批量时不用干等十几秒。
        """
        if self._current_ref() is None:
            return
        records = self.manage_page.selected_records()
        if not records:
            QMessageBox.information(self, t("没有选中记录"),
                                    t("请先选中要校验的记录（可多选）。"))
            return
        # 同名冲突、缺默认线路这类判断要看整个域名有什么记录，不能只看选中的几条
        domain_records = list(self.manage_page.records)
        resolvers = self.resolvers
        # 用 dialog.resolvers 而不是外层这份：对话框里点「补测这些」会换一份清单重新查
        dialog = VerifyDialog(
            self, records,
            lambda on_result, progress, cancel: check_records(
                records, resolvers=list(dialog.resolvers), domain_records=domain_records,
                progress=progress, on_result=on_result, cancel=cancel),
            resolvers)
        dialog.start()
        dialog.exec()

    # ------------------------------------------------------------------
    # 线程辅助
    # ------------------------------------------------------------------
    def _run(self, func, on_done, log_pane: QPlainTextEdit | None = None,
             busy_text: str = "", progress_bar: QProgressBar | None = None,
             busy_kind: str = "") -> None:
        """把 func 丢到后台线程，完成后调 on_done(result)。

        同一时刻只允许一个任务：上一个没结束时直接提示，而不是排队——
        队列里的第二个任务往往已经基于过期的数据了。

        busy_kind 说明这次是哪类任务（"login" / "manage"），失败时据此把对应
        标签从「正在…」改成「失败」。
        """
        busy_text = busy_text or t("处理中…")
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, t("请稍候"), t("上一个任务仍在执行，请等待完成。"))
            return
        self.statusBar().showMessage(busy_text)
        self._busy_kind = busy_kind
        worker = Worker(func, self)
        if log_pane is not None:
            worker.log.connect(lambda text: append_log(log_pane, text))
        if progress_bar is not None:
            progress_bar.setVisible(True)
            progress_bar.setRange(0, 0)
            progress_bar.setFormat("%v/%m")
            worker.progress.connect(lambda cur, total: self._on_progress(progress_bar, cur, total))

        def finish(result):
            self._worker = None
            self._busy_kind = ""
            if progress_bar is not None:
                progress_bar.setVisible(False)
            on_done(result)
            if self.statusBar().currentMessage() == busy_text:
                self.statusBar().showMessage(t("就绪"), 3000)

        def fail(message):
            self._worker = None
            if progress_bar is not None:
                progress_bar.setVisible(False)
            self._on_task_failed(message, log_pane)

        worker.done.connect(finish)
        worker.failed.connect(fail)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_progress(self, bar: QProgressBar, current: int, total: int) -> None:
        bar.setRange(0, max(total, 1))
        bar.setValue(current)
        bar.setFormat(f"{current}/{total}")

    def _on_task_failed(self, message, log_pane: QPlainTextEdit | None) -> None:
        detail = getattr(message, "detail", "")
        if log_pane is not None:
            append_log(log_pane, t("错误：{message}", message=message))
            if detail:
                append_log(log_pane, detail)
        self.statusBar().showMessage(t("操作失败"), 6000)
        # 按任务类型收尾，而不是比对标签上的文字：文案会随语言变，状态不该跟着变
        if self._busy_kind == "login":
            self.accounts_page.set_status("登录失败", state="danger")
        elif self._busy_kind == "manage":
            self.manage_page.set_status("读取失败，请检查域名或网络")
        self._busy_kind = ""
        show_error(self, t("操作失败"), str(message), detail)

    def closeEvent(self, event) -> None:  # 遵循 Qt 的命名
        """任务跑着时不允许关窗：QThread 还在跑，窗口先被销毁会让 Qt 直接 abort。"""
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, t("请稍候"), t("任务执行中，请等待完成后再关闭。"))
            event.ignore()
            return
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def _print_version() -> None:
    print(f"{t(APP_TITLE)} {__version__}")
    print(t("作者：{author}", author=__author__))
    print(t("许可证：{license}", license=__license__))
    print(t("项目地址：{url}", url=__url__))


def main() -> int:
    # 语言要在任何界面文案被取用之前定下来：按钮、表头都是建窗口时一次性填好的，
    # 之后再改语言不会回头刷新已经建好的控件。
    config = load_config()
    set_language(config.get("language", "auto"))

    # --version / --help 在创建 QApplication 之前处理：命令行下不该为了打印一行
    # 版本号去初始化整个 GUI 栈（无显示环境时 QApplication 会直接失败）。
    argv = sys.argv[1:]
    if any(arg in ("-v", "--version") for arg in argv):
        _print_version()
        return 0
    if any(arg in ("-h", "--help") for arg in argv):
        print(t("用法：python cloud_dns_manager.py [--version] [--help]"))
        print(t("不带参数时打开图形界面。"))
        return 0

    if sys.platform == "win32":
        # 高分屏下不声明 DPI 感知，整个界面会被系统位图拉伸成糊的
        with contextlib.suppress(Exception):
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    app.setFont(QFont("Microsoft YaHei UI", 9))
    apply_theme(app, config.get("theme", "auto"))

    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
