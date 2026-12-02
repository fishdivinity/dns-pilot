<div align="center">

<img src="assets/icon-256.png" width="88" alt="云 DNS 管理器图标">

# 云 DNS 管理器

**阿里云、腾讯云、华为云、Cloudflare 的解析记录，放进一个桌面窗口里管理。**

[![CI](https://img.shields.io/github/actions/workflow/status/fishdivinity/dns-pilot/ci.yml?branch=main&label=CI)](https://github.com/fishdivinity/dns-pilot/actions)
[![release](https://img.shields.io/github/v/release/fishdivinity/dns-pilot)](https://github.com/fishdivinity/dns-pilot/releases/latest)
[![license](https://img.shields.io/github/license/fishdivinity/dns-pilot)](LICENSE)
[![platform](https://img.shields.io/badge/platform-Windows-blue)](#运行要求)
[![python](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/)

[简体中文](README.md) · [English](README.en.md) · [下载](#下载) · [从源码运行](#从源码运行) · [云厂商](#支持的云厂商) · [常见错误](#常见错误)

</div>

## 为什么有这个

给一个域名做解析，本来是一分钟的事：登录控制台、找到域名、点新增、填值、保存。
一旦域名散在几个云厂商、几个账号里，这串动作就要重复一遍，而且要反复确认
「这条记录到底在哪个账号下」。

真正费时间的不是填表，是**在几个控制台之间来回找、搬、核对**。
尤其换服务商时：几十条记录要在另一个控制台里一条条重建，漏一条就是一个不生效的子域名。

这个程序把这部分收进一个窗口：四个服务商的多账号汇总登录、跨账号跨服务商整批迁移、
日常增删改查与批量改 TTL。

## 下载

到 [Releases](https://github.com/fishdivinity/dns-pilot/releases/latest) 下载，不需要安装 Python。
两个产物功能完全一致，按习惯挑一个：

| 下载哪个 | 说明 |
| --- | --- |
| `CloudDnsManager-<版本>-windows-x64.exe` | **单文件版**，双击即用。首次启动会解压到临时目录，冷启动约 2–5 秒 |
| `CloudDnsManager-<版本>-windows-x64.zip` | **目录版**，解压后运行里面的 `CloudDnsManager.exe`。启动更快，Qt 的 DLL 是独立文件，便于替换 |

附件里还有 `SHA256SUMS.txt`，需要核对时用
`Get-FileHash <文件> -Algorithm SHA256` 比对。

- 同一目录会生成 `config.json`（便携模式）；想放别处就用「设置…」换。

### 首次运行提示（SmartScreen）

下载来的 exe 第一次运行，Windows 会弹出「Windows 已保护你的电脑」，标题写着
Microsoft Defender SmartScreen 阻止了无法识别的应用启动。原因是这个文件**没有数字签名**、
刚发布、还没有下载信誉——它既不是程序报错，也不是病毒警告。

放行方式：点「仍要运行」。同一版本只会弹一次。

不想每次都点，可以先右键 exe →「属性」→ 勾选「解除锁定」→「确定」，去掉"来自网络"的标记，
多数情况下就不再触发检查。

要彻底去掉这个弹窗只有一条路：给 exe 买代码签名证书（OV / EV，或 Azure Trusted Signing）。
在那之前，**每个新版本的 exe 都会遇到一次**。

## 运行要求

- Windows 10 / 11。
- 从源码运行时：Python 3.13+，以及 `requirements.txt` 里的依赖。

## 从源码运行

```powershell
python -m pip install -r requirements.txt

python cloud_dns_manager.py        # 带控制台，方便看报错
python "DNS管理器.pyw"              # 双击启动，不弹控制台
```

`DNS管理器.pyw` 只是启动器：它负责把项目目录加进 `sys.path`，并在启动失败时用
Windows 弹窗说明原因——`pythonw` 没有控制台，否则异常会被直接吞掉。

查看版本与作者：

```powershell
python cloud_dns_manager.py --version
```

依赖装好后，界面支持浅色与深色，默认跟随 Windows 的「默认应用模式」。

## 三页怎么用

按 ①②③ 的顺序用一遍就够：

1. **① 账号** —— 添加账号（可加多个、可混合服务商）→「一键登录」。
   登录后显示已登录几个账号、共多少个域名。
2. **② 批量迁移** —— 源 / 目标从汇总下拉框里选（可跨账号、跨服务商），
   「读取源记录」核对计划后「开始迁移」。计划表可以逐条勾选，也可以全选；
   导出 CSV 便于留档或交给别人核对。
3. **③ 解析管理** —— 域名下拉自动加载记录；增删改、启用 / 暂停、
   多选批量改 TTL、点表头排序、按类型筛选、按关键字搜索。

迁移的三条规则：

- NS / SOA 是系统记录，不迁移；
- 目标已存在的同名同类型记录默认覆盖，可取消勾选改为跳过；
- 内容完全一致（值、优先级、TTL 都相同）的记录标为「跳过」，不产生写操作。

单条记录失败不会中断整批：失败原因写回计划表的「结果/说明」列，日志里也有完整记录。

## 支持的云厂商

| 服务商 | 填什么 | 说明 |
| --- | --- | --- |
| 阿里云 | AccessKey ID / Secret | 建议用只授权「云解析 DNS」的 RAM 子账号 |
| 腾讯云 | SecretId / SecretKey | DNSPod 2021-03-23 接口 |
| 华为云 | AccessKey / SecretKey | DNS v2 接口；不支持按线路分流、不支持暂停单条解析 |
| Cloudflare | API Token | 需要 Zone 读取 + DNS 编辑权限；不支持暂停单条解析 |

华为云的一条「记录集」可能含多条记录值。为避免把同组的其它值一起覆盖掉，
编辑这类记录会提示你到控制台改，程序不代劳。

## 密钥与数据

- 密钥用 Windows DPAPI 按**当前用户**加密后存进 `config.json`；
  拷走配置文件到别的机器或别的用户下解不开。
- 配置位置三选一：程序目录（便携，默认）、用户目录（`%APPDATA%\CloudDnsManager`）、自定义目录。
  换位置时会把现有配置复制过去，复制失败则整体放弃，不会留下指向空目录的指针。
- 账号页底部显示当前配置文件的完整路径，「打开配置文件夹」直接跳过去。
- 程序只把你填的密钥发往对应云厂商的接口，没有中间服务器。

## 外观与语言

默认跟随 Windows 的「默认应用模式」（注册表 `AppsUseLightTheme`，
不是控制任务栏的 `SystemUsesLightTheme`）。「设置…」里可以固定浅色 / 深色；
系统切换应用模式时，选「跟随系统」会自动跟着变。

界面语言默认跟随系统：中文系统显示中文，其它显示英文；「设置…」里也可以固定为
简体中文或 English。切换后立即生效，不需要重启（程序会在原地重建窗口，
已登录的账号与当前选中的域名都保留）。

## 常见错误

| 报错 | 处理 |
| --- | --- |
| 阿里云 `InvalidAccessKeyId` / `SignatureDoesNotMatch` | Key 填错或已删除 |
| 阿里云 `Forbidden.RAM` | 给 RAM 用户授权 `AliyunDNSFullAccess` |
| 腾讯云 `AuthFailure.SecretIdNotFound` / `SignatureFailure` | SecretId / SecretKey 填错 |
| 腾讯云 `AuthFailure.SignatureExpire` | 本机时间偏差超过 5 分钟，校准系统时间 |
| 华为云 `APIGW.0301` | AK/SK 或签名不对 |
| Cloudflare `9109` | API Token 无效 |
| 账号下没有域名 `xxx` | 域名要先添加到对应云厂商的同一个账号 |

报错信息里带代码和提示，多数情况照着提示就能改；改完重新「一键登录」。

## 开发

```powershell
python -m pip install -r requirements.txt pyflakes
python -m pyflakes dnsmanager cloud_dns_manager.py    # 查未定义名/未使用的导入
python -m unittest discover -s tests -v                # 47 个用例，不需要装 pytest

# 没有显示器时也能确认界面建得起来
$env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_gui.py

# 本地打产物（两个都打一遍）
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager.spec
python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager-onedir.spec
```

```
cloud_dns_manager.py        界面：三个页签、各对话框、后台线程调度
dnsmanager/
  __init__.py               版本号、作者（界面与 User-Agent 都从这里取）
  config.py                 配置读写、DPAPI 加密、数据位置
  models.py                 记录模型、迁移计划生成与执行
  i18n.py                   中英文案映射（中文原文就是键）
  theme.py                  外观：跟随系统 / 固定浅色深色
  providers/                阿里云 / 腾讯云 / 华为云 / Cloudflare 适配器
  ui/style.qss              在 qdarktheme 之上的少量样式
  ui/form.py                对话框里统一的表单几何（标签列、字段宽度、行距）
assets/                     图标：icon.svg 是源文件，其余由脚本生成
scripts/build_icon.py       从 SVG 生成各尺寸 PNG 与 icon.ico
scripts/smoke_gui.py        离屏建界面，冒烟用
packaging/                  PyInstaller 打包配置（单文件版 / 目录版共用收集规则）
tests/                      单元测试
```

图标改完要重新生成，否则 exe 与窗口还用旧图：

```powershell
python scripts/build_icon.py
```

提交约定与发布流程见 [.github/RELEASING.md](.github/RELEASING.md)；
版本变更见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

以 **GNU GPL v3** 发布，全文见 [LICENSE](LICENSE)。Copyright (C) 2026
[fishdivinity](https://github.com/fishdivinity)。

之所以不是 MIT：本程序用 `PyQt6` 做界面，而 PyQt6 只提供 GPL-3.0 或商业授权两种选择，
以 GPL-3.0 使用它时整个程序就必须按 GPL-3.0 分发。`Qt` 自身是 LGPL-3.0/GPL-3.0 双许可，
不是限制来源。想改用宽松许可，只有换成 `PySide6` 或购买 PyQt6 商业授权两条路。

各第三方组件及其许可见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
