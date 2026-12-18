"""界面语言：根据系统语言在简体中文与英文之间切换。

做法刻意保持简单——中文原文就是键。代码里写 t("保存")，
中文环境原样返回，英文环境查表换成 "Save"。这样：

  · 界面文案只有一处定义，不会出现「改了中文忘了英文」；
  · 漏翻时退回中文原文，而不是显示未翻译的占位符；
  · 不用维护 key 与文案两套东西。

带变量的句子用 str.format 命名占位符，例如
t("已登录 {accounts}/{total} 个账号").format(accounts=1, total=2)，
这样两种语言的语序差异由翻译表承担，而不是在代码里拼字符串。
"""

from __future__ import annotations

LANGUAGES = [("auto", "跟随系统"), ("zh", "简体中文"), ("en", "English")]

_language = "zh"


def _qt_language_name() -> str:
    """Qt 读到的系统语言名，例如 `zh_CN`；Qt 不可用时是空串。

    单独一个函数是给类型检查看的：`name` 在 `detect_language` 里要跨两条回退路径
    赋值，mypy 2 不再从 try/except 的分支推断它的类型，而这里的返回值就是类型。
    """
    try:
        from PyQt6.QtCore import QLocale
        return str(QLocale.system().name() or "")
    except Exception:
        return ""


def detect_language() -> str:
    """跟随系统语言：中文（含 zh-CN / zh-TW / zh-HK）用中文，其余用英文。

    优先问 Qt——它读的是 Windows 的显示语言列表，比环境变量更贴近
    「用户实际看到什么」；取不到时退回标准库的 locale。
    """
    name = _qt_language_name()
    if not name:
        import locale
        try:
            name = locale.getlocale()[0] or ""
        except Exception:
            name = ""
    return "zh" if name.lower().startswith("zh") else "en"


def set_language(setting: str = "auto") -> str:
    """设置当前语言，返回实际使用的 zh / en。"""
    global _language
    _language = detect_language() if setting in ("", "auto", None) else str(setting)
    if _language not in ("zh", "en"):
        _language = "zh"
    return _language


def current_language() -> str:
    return _language


def t(text: str, **kwargs) -> str:
    """把中文原文换成当前语言的文案；找不到翻译时原样返回。

    kwargs 非空时按命名占位符格式化，等价于 .format(**kwargs)。
    """
    translated = text if _language != "en" else EN.get(text, text)
    return translated.format(**kwargs) if kwargs else translated


# ---------------------------------------------------------------------------
# 英文文案
# ---------------------------------------------------------------------------
EN: dict[str, str] = {
    # 程序与通用
    "云 DNS 管理器": "Cloud DNS Manager",
    "云 DNS 管理器 - 运行出错": "Cloud DNS Manager - Runtime error",
    "云 DNS 管理器 - 启动失败": "Cloud DNS Manager - Startup failed",
    "作者：{author}": "Author: {author}",
    "许可证：{license}": "License: {license}",
    "项目地址：{url}": "Project: {url}",
    "作者 {author} · v{version}": "Author {author} · v{version}",
    "保存": "Save",
    "取消": "Cancel",
    "关闭": "Close",
    "详情": "Details",
    "收起详情": "Hide details",
    "复制详情": "Copy details",
    "已复制": "Copied",
    "编辑": "Edit",
    "删除": "Delete",
    "名称": "Name",
    "密钥": "Key",
    "密钥 ID": "Key ID",
    "密钥 Secret": "Key Secret",
    "密钥不能为空": "The key cannot be empty",
    "密钥 Secret 不能为空": "The key secret cannot be empty",
    "类型": "Type",
    "状态": "Status",
    "操作": "Action",
    "结果": "Result",
    "说明": "Notes",
    "结果/说明": "Result / notes",
    "选择": "Select",
    "全部": "All",
    "优先级": "Priority",
    "线路": "Line",
    "主机记录": "Host",
    "主机记录 / 记录值": "Host / value",
    "完整域名": "Full name",
    "记录值": "Value",
    "记录类型": "Type",
    "域名": "Zone",
    "搜索": "Search",
    "设置": "Settings",
    "设置…": "Settings…",
    "关于": "About",
    "显示": "Show",
    "服务商": "Provider",
    "外观": "Appearance",
    "平台": "Provider",
    "就绪": "Ready",
    "处理中…": "Working…",
    "请稍候": "Please wait",
    "上一个任务仍在执行，请等待完成。": "The previous task is still running. Please wait.",
    "任务执行中，请等待完成后再关闭。":
        "A task is still running; wait for it to finish before closing.",
    "操作失败": "Operation failed",
    "错误：{message}": "Error: {message}",

    # 三页
    "① 账号": "① Accounts",
    "② 批量迁移": "② Batch migration",
    "③ 解析管理": "③ Records",

    # 账号页
    "账号": "Account",
    "添加账号": "Add account",
    "编辑账号": "Edit account",
    "一键登录": "Sign in",
    "打开配置文件夹": "Open config folder",
    "支持阿里云、腾讯云、华为云、Cloudflare，可加多个账号；"
    "点「一键登录」汇总管理所有域名。密钥只保存在本机，只发往对应云厂商的接口。":
        "Alibaba Cloud, Tencent Cloud, Huawei Cloud and Cloudflare, with as many "
        "accounts as you like. Sign in to gather every zone; keys stay on this "
        "machine and go only to that provider's API.",
    "登录后所有域名会合并到「批量迁移」和「解析管理」的下拉框里。":
        "After signing in, every zone appears in the dropdowns on the migration and records pages.",
    "未登录": "Not signed in",
    "登录中…": "Signing in…",
    "登录失败": "Sign-in failed",
    "正在登录各账号…": "Signing in to each account…",
    "部分账号登录失败": "Some accounts failed to sign in",
    "还没有账号，点「添加账号」开始": 'No accounts yet — start with "Add account"',
    "账号已添加，点「一键登录」连接": 'Account added — click "Sign in" to connect',
    "账号已更新，请重新「一键登录」": 'Account updated — sign in again',
    "账号已删除": "Account deleted",
    "请选择账号": "Select an account",
    "请先在列表里选中一个账号。": "Select an account in the list first.",
    "没有账号": "No accounts",
    "请先点「添加账号」。": 'Click "Add account" first.',
    "删除账号": "Delete account",
    "确定删除账号「{label}」（{provider}）吗？\n只删除本机保存的密钥，不会影响云上的解析记录。":
        'Delete the account "{label}" ({provider})?\n'
        "This only removes the key stored on this machine; records in the cloud are untouched.",
    "起个名字，例如「阿里云-主号」": 'A name, for example "Alibaba Cloud - main"',
    "一般留空，使用官方接口地址": "Leave empty to use the official API endpoint",
    "API 地址": "API endpoint",
    "已登录 {accounts}/{total} 个账号，共 {zones} 个域名":
        "Signed in to {accounts}/{total} accounts, {zones} zones",
    "测试连接": "Test connection",
    "测通后才能保存。": "Pass the test to save.",
    "请重新测试。": "Test again.",
    "正在测试连接…": "Testing the connection…",
    "测试通过。": "Passed.",
    "测试失败。": "Failed.",
    "共 {count} 个域名": "{count} zones",
    "连接失败": "Connection failed",
    "{label}（{provider}）：{message}": "{label} ({provider}): {message}",
    "{label}：{detail}": "{label}: {detail}",
    "配置已保存到：{path}": "Config saved to: {path}",
    "配置保存失败：{error}": "Could not save the config: {error}",
    "保存位置失败": "Could not change the config location",
    "外观已跟随系统变化": "Appearance now follows the system",

    # 设置
    "程序目录：{path}": "Program folder: {path}",
    "用户目录：{path}": "User folder: {path}",
    "自定义目录：": "Custom folder:",
    "选择或输入一个文件夹": "Pick or type a folder",
    "浏览…": "Browse…",
    "打开所在文件夹": "Open containing folder",
    "选择配置保存目录": "Choose the config folder",
    "打开失败": "Could not open",
    "路径为空": "Empty path",
    "请选择保存目录。": "Choose a folder to save the config in.",
    "语言": "Language",
    "跟随系统": "Follow system",
    "简体中文": "简体中文",
    "外观与语言": "Appearance and language",
    "数据位置": "Data location",
    "作者": "Author",
    "许可证": "License",
    "项目地址": "Project",
    "配置文件": "Config file",

    # 记录对话框
    "新增解析记录": "Add a DNS record",
    "编辑解析记录": "Edit DNS record",
    "如 www、@（根域名）或 aa；也可直接粘贴完整域名":
        "e.g. www, @ for the zone apex, or aa; a full name can be pasted too",
    "TTL(秒)": "TTL (s)",
    "MX 优先级": "MX priority",
    "解析线路": "Line",
    "按访问者所用运营商分流；一般保持「默认」即可，只有做多线分流时才需要选":
        "Splits answers by the visitor's ISP; keep Default unless you really "
        "do multi-line routing",
    "当前服务商不支持按线路分流，只能使用默认线路":
        "This provider cannot split by line; only the default line is available",
    "完整域名：{name}": "Full name: {name}",
    "复制完整域名": "Copy the full name",
    "让域名指向一台服务器的 IPv4 地址，例如 1.2.3.4":
        "Points the name at a server's IPv4 address, e.g. 1.2.3.4",
    "让域名指向一台服务器的 IPv6 地址，例如 2400:3200::1":
        "Points the name at a server's IPv6 address, e.g. 2400:3200::1",
    "让域名指向另一个域名，访问时自动跟过去（不要带 http://）":
        "Points the name at another name it follows (no http://)",
    "收邮件用的服务器；优先级数字越小越先尝试":
        "Mail servers; the lower the priority number, the earlier it is tried",
    "给域名加一段文字说明，常用于验证所有权、防伪造邮件":
        "Free-form text, commonly used for ownership checks and mail anti-spoofing",
    "指定由哪个服务器解析这个子域名，一般不用手动改":
        "Delegates a subdomain to a name server; rarely edited by hand",
    "服务地址，格式：优先级 权重 端口 目标域名":
        "Service locator: priority weight port target",
    "规定哪些证书机构可以给这个域名签发证书":
        "Restricts which CAs may issue certificates for this name",
    "参数有误": "Invalid input",
    "主机记录不能为空；根域名请填 @": "The host cannot be empty; use @ for the zone apex",
    "记录值不能为空": "The value cannot be empty",
    "{value} 不是合法的 IPv4 地址": "{value} is not a valid IPv4 address",
    "{value} 不是合法的 IPv6 地址": "{value} is not a valid IPv6 address",
    "CNAME 目标只能填域名，不能带协议、斜杠或空格":
        "A CNAME target is a name only: no scheme, slash or space",
    "TTL 必须是整数秒": "TTL must be a whole number of seconds",
    "TTL 取值范围为 1-86400 秒（免费版实际最小 600）":
        "TTL must be 1–86400 seconds (free plans allow 600 at the smallest)",
    "MX 优先级需为 1-65535 的整数": "MX priority must be a whole number from 1 to 65535",
    "Null MX（记录值为 .）的优先级必须为 0": "A Null MX (value .) must use priority 0",

    # 关于
    "支持阿里云、腾讯云、华为云、Cloudflare 的跨账号、跨服务商解析管理。":
        "Cross-account, cross-provider DNS records for Alibaba Cloud, "
        "Tencent Cloud, Huawei Cloud and Cloudflare.",

    # 迁移页
    "源域名": "Source zone",
    "目标域名": "Target zone",
    "目标": "target",
    "读取源记录": "Read source records",
    "登录后自动加载": "Loads after signing in",
    "覆盖目标已存在的同名同类型记录": "Overwrite an existing record of the same name and type",
    "TTL 策略": "TTL policy",
    "沿用源记录": "Keep the source TTL",
    "统一 600": "Set 600",
    "统一 3600": "Set 3600",
    "（NS/SOA 系统记录自动跳过）": "(NS/SOA system records are skipped)",
    "迁移日志会显示在这里": "The migration log appears here",
    "全选": "Select all",
    "全不选": "Select none",
    "导出计划 CSV": "Export plan as CSV",
    "开始迁移": "Start migration",
    "待执行": "Pending",
    "没有可执行记录": "Nothing to run",
    "请先读取源记录，并勾选要迁移的记录。":
        "Read the source records first, then tick the rows to migrate.",
    "请先读取源记录。": "Read the source records first.",
    "请先在「账号」页点「一键登录」。": 'Sign in first on the "Accounts" page.',
    "请先在「账号」页点「一键登录」": 'Sign in first on the "Accounts" page',
    "请先登录并选择源域名和目标域名。": "Sign in and pick a source and a target zone.",
    "账号未登录": "Account not signed in",
    "所选域名所属账号还没登录成功，请重新「一键登录」。":
        "The account owning those zones did not sign in; sign in again.",
    "缺少域名": "No zone selected",
    "域名相同": "Same zone",
    "源域名和目标域名不能相同。": "The source and target zones must differ.",
    "目标未就绪": "Target not ready",
    "目标域名所属账号还没登录成功。": "The account owning the target zone is not signed in.",
    "确认迁移": "Confirm migration",
    "将向 {domain}（{account}）写入 {total} 条记录（新建 {adds} 条，覆盖 {updates} 条）。"
    "\n源域名：{source}\n\n确定继续吗？":
        "This writes {total} records to {domain} ({account}) — {adds} new, "
        "{updates} overwritten.\n"
        "Source zone: {source}\n\nContinue?",
    "迁移完成": "Migration finished",
    "迁移完成：成功 {ok}，失败 {bad}": "Migration finished: {ok} succeeded, {bad} failed",
    "成功 {ok} 条，失败 {bad} 条。\n详情见日志。":
        "{ok} succeeded, {bad} failed.\nSee the log for details.",
    "源记录读取完成": "Source records loaded",
    "正在读取解析记录…": "Reading DNS records…",
    "正在写入目标域名…": "Writing to the target zone…",
    "没有数据": "No data",
    "导出迁移计划": "Export migration plan",
    "迁移计划_{name}.csv": "migration-plan_{name}.csv",
    "CSV 文件 (*.csv)": "CSV files (*.csv)",
    "导出失败": "Export failed",
    "已导出 {path}": "Exported to {path}",
    "已选 {count} 条待执行": "{count} rows selected",
    "源域名和目标域名不能相同，已自动互换：源 {source} → 目标 {target}":
        "Source and target must differ — swapped automatically: source {source} → target {target}",
    "读取源域名 {domain}（{account}）的解析记录…":
        "Reading records of {domain} ({account})…",
    "源域名共 {count} 条记录": "{count} records in the source zone",
    "读取目标域名 {domain}（{account}）的现有记录…":
        "Reading existing records of {domain} ({account})…",
    "目标域名现有 {count} 条记录": "{count} records already in the target zone",
    "计划：新建 {add} 条，覆盖 {update} 条，跳过 {skip} 条":
        "Plan: {add} new, {update} overwritten, {skip} skipped",
    "已新建": "Added",
    "已覆盖": "Overwritten",
    "✘ [{index}/{total}] {label} {fqdn} {type} 失败：{message}":
        "✘ [{index}/{total}] {label} {fqdn} {type} failed: {message}",
    "迁移结束：成功 {done} / 共 {total} 条可执行":
        "Migration finished: {done} of {total} runnable records succeeded",
    "{account}（{provider}）：{count} 个域名":
        "{account} ({provider}): {count} zones",
    "{domain}（{account}）": "{domain} ({account})",
    "（未填）": "(empty)",

    # 解析管理页
    "刷新记录": "Refresh",
    "新增解析": "Add record",
    "启用解析": "Enable",
    "暂停解析": "Disable",
    "暂停": "Disable",
    "批量改 TTL": "Change TTL",
    "点击列标题排序，再点一次切换升序/降序":
        "Click a header to sort; click again to reverse",
    "正常": "Active",
    "请先选择要管理的域名。": "Pick a zone to manage first.",
    "该域名所属账号还没登录成功。": "The account owning this zone is not signed in.",
    "该域名所属账号还没登录成功，请重新「一键登录」。":
        "The account owning this zone did not sign in; sign in again.",
    "请先登录并选择域名。": "Sign in and pick a zone first.",
    "正在读取 {domain}（{account}）的记录…": "Reading records of {domain} ({account})…",
    "正在读取 {domain} 的记录…": "Reading records of {domain}…",
    "{domain}（{account}）共 {count} 条记录｜正常 {active}，暂停 {disabled}":
        "{domain} ({account}): {count} records — {active} active, {disabled} disabled",
    "读取失败，请检查域名或网络": "Could not read the records; check the zone or the network",
    "已新增": "Record added",
    "正在新增解析…": "Adding the record…",
    "新增 {host}.{domain} {type} → {value}": "Added {host}.{domain} {type} → {value}",
    "更新 {fqdn} {type} {old} → {new}": "Updated {fqdn} {type} {old} → {new}",
    "请选择一条": "Select exactly one",
    "编辑前请选中恰好一条记录。": "Select exactly one record before editing.",
    "修改已生效": "Change applied",
    "正在保存修改…": "Saving the change…",
    "没有选中记录": "No record selected",
    "请先在表格中选中要删除的记录（可多选）。":
        "Select the records to delete in the table (multi-select works).",
    "请先选中记录（可多选）。": "Select the records first (multi-select works).",
    "确认删除": "Confirm deletion",
    "将永久删除以下 {count} 条解析记录，删除后无法恢复：\n\n{preview}{more}\n\n确定删除吗？":
        "These {count} records will be deleted permanently:\n\n{preview}{more}\n\nDelete them?",
    "\n  …等共 {count} 条": "\n  … {count} in total",
    "部分记录删除失败": "Some records could not be deleted",
    "{fqdn} {type}：{message}": "{fqdn} {type}: {message}",
    "{fqdn}：{message}": "{fqdn}: {message}",
    "正在删除…": "Deleting…",
    "已删除 {ok}/{total} 条": "Deleted {ok}/{total}",
    "已启用 {ok}/{total} 条": "Enabled {ok}/{total}",
    "已暂停 {ok}/{total} 条": "Disabled {ok}/{total}",
    "部分记录启用失败": "Some records could not be enabled",
    "部分记录暂停失败": "Some records could not be disabled",
    "正在启用…": "Enabling…",
    "正在暂停…": "Disabling…",
    "请先选中要修改的记录（可多选，Ctrl+A 全选）。":
        "Select the records to change (multi-select; Ctrl+A selects all).",
    "批量修改 TTL": "Change TTL in bulk",
    "把选中的 {count} 条记录的 TTL 统一改成（秒）：\n600 = 10 分钟，3600 = 1 小时":
        "Set the TTL of the {count} selected records, in seconds:\n600 = 10 minutes, 3600 = 1 hour",
    "部分记录修改失败": "Some records could not be changed",
    "已将 {changed}/{total} 条记录的 TTL 改为 {ttl} 秒":
        "TTL of {changed}/{total} records set to {ttl} s",
    "正在把 {count} 条记录的 TTL 改为 {ttl} 秒…":
        "Setting the TTL of {count} records to {ttl} s…",

    # 解析校验
    "校验解析": "Verify DNS",
    "解析校验": "DNS verification",
    "请先选中要校验的记录（可多选）。":
        "Select the records to verify first (multi-select works).",
    "正在查询…（{done}/{total}）": "Checking… ({done}/{total})",
    "校验失败": "Verification failed",
    "重新校验": "Check again",
    "复制结果": "Copy result",
    "记录": "Record",
    "解析器": "Resolver",
    "返回的值": "Answer",
    "生效": "Resolves",
    "已代理": "Proxied",
    "不符": "Mismatch",
    "无记录": "No record",
    "已暂停": "Disabled",
    "等待查询": "Pending",
    "提示": "Note",
    "问题": "Problem",
    "配置检查": "Config check",
    "另有 {count} 处配置问题，见表格「配置检查」行。":
        "{count} more config problems — see the \"Config check\" rows.",
    "根域名不能用 CNAME，多数解析商会忽略这条记录":
        "A CNAME on the zone apex is ignored by most providers",
    "同一主机记录上还有 {types}，CNAME 不能与其它类型共存":
        "This name also has {types}; a CNAME cannot coexist with other types",
    "记录值是空的": "The value is empty",
    "记录值 {value} 不是合法的 IP 地址": "The value {value} is not a valid IP address",
    "记录值 {value} 不像一个域名": "The value {value} does not look like a hostname",
    "已代理，不直接比对源站值": "Proxied; not compared directly with the origin value",
    "校验已取消": "Verification cancelled",
    "「{host}」只配了 {lines} 线路，没有默认线路，其它网络会解析不到":
        "\"{host}\" only has the {lines} line and no default line; other networks "
        "will not resolve it",
    "解析正常：{total} 条记录都查到了期望的值。":
        "All {total} records resolve to the expected values.",
    "解析正常：{total} 条记录都查到了期望的值（{failed} 次查询没响应）。":
        "All {total} records resolve to the expected values ({failed} queries got no reply).",
    "解析正常：{ok} 条记录查到了期望的值，另有 {paused} 条已暂停。":
        "Resolves OK: {ok} records returned the expected values; {paused} more are disabled.",
    "解析正常：{ok} 条记录查到了期望的值，另有 {paused} 条已暂停"
    "（{failed} 次查询没响应）。":
        "Resolves OK: {ok} records returned the expected values; {paused} more are disabled "
        "({failed} queries got no reply).",
    "解析正常：{total} 条记录都能解析（其中 {proxied} 条解析器结果来自已代理记录，未比对源站值）。":
        "Resolves OK: all {total} records resolve ({proxied} resolver results come from "
        "proxied records and were not compared with origin values).",
    "解析正常：{total} 条记录都能解析（其中 {proxied} 条解析器结果来自已代理记录，未比对源站值；"
    "{failed} 次查询没响应）。":
        "Resolves OK: all {total} records resolve ({proxied} resolver results come from "
        "proxied records and were not compared with origin values; {failed} queries got no reply).",
    "解析正常：{ok} 条记录通过校验，另有 {paused} 条已暂停（其中 {proxied} 条解析器结果"
    "来自已代理记录，未比对源站值）。":
        "Resolves OK: {ok} records passed verification; {paused} more are disabled "
        "({proxied} resolver results come from proxied records and were not compared with "
        "origin values).",
    "解析正常：{ok} 条记录通过校验，另有 {paused} 条已暂停（其中 {proxied} 条解析器结果"
    "来自已代理记录，未比对源站值；{failed} 次查询没响应）。":
        "Resolves OK: {ok} records passed verification; {paused} more are disabled "
        "({proxied} resolver results come from proxied records and were not compared with "
        "origin values; {failed} queries got no reply).",
    "查询失败：{total} 条记录都没拿到回答或可用结果，请展开表格查看原因。":
        "Verification failed: none of the {total} records returned an answer or usable "
        "result — expand the table to see why.",
    "有 {count} 条记录没拿到回答或可用结果，请展开表格查看原因。":
        "{count} records got no answer or usable result — expand the table to see why.",
    "选中的记录都已暂停，解析不出来是正常的。":
        "All selected records are disabled, so nothing resolving is expected.",
    "有 {count} 条记录查不到。若域名 NS 不在这个服务商，写入不会生效。":
        "{count} records cannot be found. If the zone's NS is not at this provider, "
        "writes will never take effect.",
    "有 {count} 条记录的返回值与记录不一致，常被同名的其它记录或线路覆盖。":
        "{count} records resolve to a different value — often another record with the "
        "same name, or a routing line overriding it.",
    "部分解析器已返回新值，其余结果还不一致（多为旧缓存），等旧 TTL 过期后再校验。":
        "Some resolvers already return the new value while others still differ "
        "(usually a stale cache) — check again after the old TTL expires.",
    "域名 NS：{servers}。若这些 NS 不属于该服务商，改记录不会生效。":
        "Zone NS: {servers}. If these NS are not the provider's, record changes never "
        "take effect.",
    "「已代理」的记录开启了 Cloudflare 代理，返回的是边缘地址，不与记录里填的源站值比对。":
        "Records marked \"Proxied\" use Cloudflare's proxy and return edge addresses, so "
        "they are not compared with the origin value in the record.",
    "阿里云公共 DNS": "AliDNS",
    "腾讯云公共 DNS": "DNSPod",
    "114 DNS": "114 DNS",
    "Google DNS": "Google DNS",
    "Cloudflare DNS": "Cloudflare DNS",
    "广东电信 DNS": "Guangdong Telecom DNS",
    "北京联通 DNS": "Beijing Unicom DNS",
    "江苏移动 DNS": "Jiangsu Mobile DNS",
    "百度公共 DNS": "Baidu Public DNS",
    "CNNIC SDNS": "CNNIC SDNS",
    "火山引擎公共 DNS": "Volcano Engine Public DNS",
    "山东电信 DNS": "Shandong Telecom DNS",
    "山西电信 DNS": "Shanxi Telecom DNS",
    "启用": "On",
    "地址": "Address",
    "角色": "Role",
    "参考": "Reference",
    "基准": "Baseline",
    "补测这些": "Test these too",
    "建议补测：{names}": "Suggested additional resolvers: {names}",
    "所选记录的「{lines}」线路没有对应解析器，可在设置里添加自定义解析器。":
        "No resolver matches the {lines} line(s) of the selected records; "
        "add a custom resolver in Settings.",
    "添加自定义解析器": "Add custom resolver",
    "编辑自定义解析器": "Edit custom resolver",
    "如：家里宽带的 DNS": "e.g. Home broadband DNS",
    "如：202.96.128.86": "e.g. 202.96.128.86",
    "留空则只走 UDP 查询": "Leave empty to use UDP only",
    "只作参考（不计入上面的结论）": "Reference only (do not count towards the verdict)",
    "线路用于「建议补测」：测哪条线路的记录，就会优先推荐对应线路的解析器。"
    "DoH 可以留空，留空只走 UDP 查询。":
        "The line drives \"Suggested additional resolvers\": records tested on a line "
        "suggest resolvers for that line. DoH can be left empty to use UDP only.",
    "IPv4 地址": "IPv4 address",
    "DoH 地址（可选）": "DoH URL (optional)",
    "添加自定义…": "Add custom…",
    "编辑所选…": "Edit selected…",
    "删除所选": "Delete selected",
    "勾选的解析器会用于解析校验，至少要保留一个「基准」解析器。":
        "Checked resolvers are used for DNS verification; keep at least one Baseline resolver.",
    "删除自定义解析器": "Delete custom resolver",
    "确定删除自定义解析器「{name}」吗？": "Delete the custom resolver \"{name}\"?",
    "名称不能为空": "Name cannot be empty",
    "该地址已在解析器列表中": "That address is already in the resolver list",
    "需要保留基准解析器": "Keep a baseline resolver",
    "至少要启用一个「基准」解析器，否则无法判断解析是否正常。":
        "Enable at least one Baseline resolver, otherwise the verdict cannot be determined.",
    "请输入合法的 IPv4 地址，例如 1.2.3.4": "Enter a valid IPv4 address, e.g. 1.2.3.4",
    "DoH 地址需为 https:// 开头的完整地址":
        "The DoH URL must be a full address starting with https://",
    "DoH：{url}": "DoH: {url}",
    "官方来源：{url}": "Official source: {url}",
    "灰字的解析器是运营商 DNS（省级部署、会劫持不存在的域名），结果只作参考，不计入上面的结论。":
        "Grey resolvers are ISP DNS servers (deployed per province, and they hijack "
        "nonexistent names); their results are reference only and do not count towards "
        "the verdict above.",
    "域名格式不对：{name}": "Malformed domain name: {name}",
    "不支持校验 {type} 类型": "Cannot verify records of type {type}",
    "响应内容无法解析": "The DNS response could not be parsed",
    "查询超时（{address}）": "Timed out ({address})",
    "系统代理 {proxy} 连不上，HTTPS 查询无法进行":
        "Cannot reach the system proxy {proxy}; the HTTPS query cannot run",
    "HTTPS 查询超时（{label}）": "HTTPS query timed out ({label})",
    "HTTPS 查询繁忙（{label}），请稍后重试":
        "HTTPS checking is busy ({label}); try again shortly",
    "HTTPS 握手失败（{label}），代理规则可能把它走了直连":
        "HTTPS handshake failed ({label}); the proxy rules may be sending it direct",
    "HTTPS 查询失败（{label}）：{message}": "HTTPS query failed ({label}): {message}",
    "HTTPS 查询失败（{label}）：HTTP {status}": "HTTPS query failed ({label}): HTTP {status}",
    "连不上解析器 {address}：{message}": "Cannot reach the resolver {address}: {message}",
    "查询失败（rcode {rcode}）": "Query failed (rcode {rcode})",
    "域名不存在（NXDOMAIN）": "Domain does not exist (NXDOMAIN)",
    "没有该类型的记录": "No record of this type",
    "记录已暂停": "The record is disabled",
    "格式错误（FORMERR）": "Format error (FORMERR)",
    "服务器故障（SERVFAIL）": "Server failure (SERVFAIL)",
    "不支持的操作（NOTIMP）": "Not implemented (NOTIMP)",
    "解析器拒绝（REFUSED）": "Refused by the resolver (REFUSED)",
    "用法：python cloud_dns_manager.py [--version] [--help]":
        "Usage: python cloud_dns_manager.py [--version] [--help]",
    "不带参数时打开图形界面。": "With no arguments, opens the graphical interface.",

    # 线路与主题（models / theme 里的展示值）
    "默认": "Default",
    "电信": "Telecom",
    "联通": "Unicom",
    "移动": "Mobile",
    "海外": "Overseas",
    "教育网": "CERNET",
    "自动": "Auto",
    "新建": "New",
    "覆盖": "Overwrite",
    "跳过": "Skip",
    "NS/SOA 为系统记录，不迁移": "NS/SOA are system records and are not migrated",
    "目标域名无同名同类型记录": "No record of the same name and type in the target zone",
    "目标已有相同记录": "The target already has an identical record",
    "覆盖目标已有记录": "Overwrites the record already in the target",
    "目标已存在（已选择不覆盖）": "Already in the target (overwrite is off)",
    "目标同键记录已被本次计划占用，改为新建":
        "The same-named record is taken by this plan; adding a new one instead",
    "记录集含 {count} 条值，为避免只迁走一条，请到控制台处理":
        "This record set holds {count} values; edit it in the console "
        "so only one of them is not migrated",
    "目标记录集含 {count} 条值，覆盖会丢掉其它值，请到控制台处理":
        "The target record set holds {count} values; overwriting it would drop the "
        "others, so edit it in the console",
    "跟随系统（默认应用模式）": "Follow system (app mode)",
    "浅色": "Light",
    "深色": "Dark",

    # 云厂商
    "阿里云": "Alibaba Cloud",
    "腾讯云": "Tencent Cloud",
    "华为云": "Huawei Cloud",
    "Cloudflare": "Cloudflare",
    "云厂商": "Cloud provider",
    "{vendor}错误 {code}：{message}": "{vendor} error {code}: {message}",
    "{hint}（{vendor} · {code}）": "{hint} ({vendor} · {code})",
    "{provider}不支持暂停单条解析": "{provider} cannot disable a single record",
    "Cloudflare 不支持暂停单条解析，只能删除或改记录值":
        "Cloudflare cannot disable a single record; delete it or change its value",
    "华为云不支持暂停单条解析，只能删除或改记录值":
        "Huawei Cloud cannot disable a single record; delete it or change its value",
    "该记录集里有多条值，为避免覆盖其它值，请到华为云控制台修改":
        "This record set holds several values; edit it in the Huawei Cloud console "
        "so the other values are not overwritten",
    "AccessKey ID 不存在，请确认没有填错或被删除":
        "AccessKey ID not found — check it is correct and still exists",
    "签名不匹配：AccessKey Secret 填错了":
        "Signature mismatch — the AccessKey Secret is wrong",
    "该 AccessKey 无云解析权限，请给 RAM 用户授予 AliyunDNSFullAccess":
        "This AccessKey lacks DNS permissions — grant AliyunDNSFullAccess to the RAM user",
    "该 AccessKey 无权限执行此操作": "This AccessKey may not perform this operation",
    "域名不存在或不在当前账号下，请检查拼写":
        "The zone does not exist or is not in this account — check the spelling",
    "域名不在当前账号下，请先在控制台添加该域名":
        "The zone is not in this account — add it in the console first",
    "已存在完全相同的解析记录": "An identical record already exists",
    "记录已被锁定，请先在阿里云控制台解锁":
        "The record is locked — unlock it in the Alibaba Cloud console first",
    "请求过于频繁被限流，稍后自动重试":
        "Rate limited — this retries automatically in a moment",
    "主机记录格式不合法": "The host part is malformed",
    "记录值格式不合法": "The value is malformed",
    "TTL 不合法（免费版最小 600 秒）": "Invalid TTL (600 s minimum on free plans)",
    "SecretId 不存在或已被禁用": "SecretId not found or disabled",
    "SecretId 格式不对，不是腾讯云 API 密钥":
        "SecretId is not shaped like a Tencent Cloud API key",
    "签名不匹配：SecretKey 填错了": "Signature mismatch — the SecretKey is wrong",
    "本机时间与标准时间相差超过 5 分钟，请校准系统时间":
        "The system clock is more than 5 minutes off — sync it",
    "鉴权失败：检查密钥是否正确、是否已开通 DNSPod":
        "Authentication failed — check the key and that DNSPod is enabled",
    "请求过于频繁，稍后自动重试": "Rate limited — this retries automatically in a moment",
    "域名格式不正确": "The zone name is malformed",
    "域名不在当前账号下": "The zone is not in this account",
    "该域名不属于当前账号": "This zone belongs to another account",
    "没有该域名的操作权限": "No permission to operate this zone",
    "解析线路不被支持": "Unsupported line",
    "记录值不合法": "Invalid value",
    "MX 优先级不合法": "Invalid MX priority",
    "记录类型不合法": "Invalid record type",
    "AK/SK 不正确，或签名校验失败": "Wrong AK/SK, or the signature check failed",
    "AK/SK 不正确": "Wrong AK/SK",
    "请求签名已过期，请校准系统时间": "The request signature expired — sync the system clock",
    "AccessKey 不存在或已被禁用": "AccessKey not found or disabled",
    "域名不存在或不在当前账号下": "The zone does not exist or is not in this account",
    "解析记录不存在": "The record does not exist",
    "没有操作该域名的权限": "No permission to operate this zone",
    "API Token 无效，或没有 Zone/DNS 的读取权限":
        "Invalid API Token, or it cannot read Zones/DNS",
    "API Token 无效": "Invalid API Token",
    "已存在相同的解析记录": "An identical record already exists",
    "记录不存在，可能已被删除": "The record does not exist; it may have been deleted",
    "记录类型不允许修改": "This record type cannot be modified",
    "连不上阿里云接口，请检查网络、代理或 API 地址":
        "Cannot reach the Alibaba Cloud API — check the network, proxy or endpoint",
    "连不上腾讯云接口，请检查网络、代理或 API 地址":
        "Cannot reach the Tencent Cloud API — check the network, proxy or endpoint",
    "连不上华为云接口，请检查网络、代理或 API 地址":
        "Cannot reach the Huawei Cloud API — check the network, proxy or endpoint",
    "连不上 Cloudflare 接口，请检查网络、代理或 API 地址":
        "Cannot reach the Cloudflare API — check the network, proxy or endpoint",
    "阿里云（云解析 DNS）": "Alibaba Cloud (DNS)",
    "腾讯云（DNSPod）": "Tencent Cloud (DNSPod)",
    "华为云（DNS）": "Huawei Cloud (DNS)",
    "Cloudflare（API Token）": "Cloudflare (API Token)",
    "建议用只授权「云解析 DNS」的 RAM 子账号。":
        'Prefer a RAM sub-account limited to "Alibaba Cloud DNS".',
    "建议用只授权 DNSPod 的子账号。": "Prefer a sub-account limited to DNSPod.",
    "建议用只授权 DNS 的 IAM 用户。": "Prefer an IAM user limited to DNS.",
    "在 Cloudflare 后台创建带 Zone 读取 / DNS 编辑权限的 API Token。":
        "Create an API Token in Cloudflare with Zone read and DNS edit permissions.",
    "（无需 Secret）": "(no secret needed)",
    "服务端错误": "server error",
    "无法解析响应": "cannot parse the response",
    "未知错误": "unknown error",
    "网络请求失败：{error}": "Network request failed: {error}",
    "Cloudflare 账号里没有域名 {domain}": "This Cloudflare account has no zone {domain}",
    "华为云账号里没有域名 {domain}": "This Huawei Cloud account has no zone {domain}",
    "不支持的服务商：{provider}": "Unsupported provider: {provider}",
}
