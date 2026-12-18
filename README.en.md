<div align="center">

<img src="assets/icon-256.png" width="88" alt="Cloud DNS Manager icon">

# Cloud DNS Manager

**Alibaba Cloud, Tencent Cloud, Huawei Cloud and Cloudflare DNS records — in one desktop window.**

[![CI](https://img.shields.io/github/actions/workflow/status/fishdivinity/dns-pilot/ci.yml?branch=main&label=CI)](https://github.com/fishdivinity/dns-pilot/actions)
[![release](https://img.shields.io/github/v/release/fishdivinity/dns-pilot)](https://github.com/fishdivinity/dns-pilot/releases/latest)
[![license](https://img.shields.io/github/license/fishdivinity/dns-pilot)](LICENSE)
[![platform](https://img.shields.io/badge/platform-Windows-blue)](#requirements)
[![python](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/)

[简体中文](README.md) · [Download](#download) · [From source](#run-from-source) · [Providers](#supported-providers) · [Common errors](#common-errors)

</div>

## Why this exists

Publishing one DNS record is a one-minute job: open the console, find the zone, click add,
fill the value, save. With zones spread across several providers and several accounts,
that minute repeats — and every repeat starts with "which account owns this record?".

The expensive part is not the form. It is **walking between consoles to find, copy and
re-check**, especially when switching providers: dozens of records rebuilt by hand,
and one you miss is a hostname that silently stops resolving.

This program puts that in one window: multi-account login across four providers,
whole-zone migration across accounts and providers, and everyday editing with bulk TTL changes.

## Download

Get it from [Releases](https://github.com/fishdivinity/dns-pilot/releases/latest) — no Python
needed. Both builds behave identically; pick by habit:

| Asset | Notes |
| --- | --- |
| `CloudDnsManager-<version>-windows-x64.exe` | **Single file**, double-click to run. Unpacks to a temp folder on first start; a cold start takes about 2–5 s |
| `CloudDnsManager-<version>-windows-x64.zip` | **Folder build**: unzip and run `CloudDnsManager.exe` inside. Starts faster, and Qt's DLLs stay separate and replaceable |

`SHA256SUMS.txt` is attached; verify with `Get-FileHash <file> -Algorithm SHA256`.

- `config.json` is created next to the program (portable mode); **Settings…** moves it.

### First run: the SmartScreen prompt

The first time you run the downloaded exe, Windows shows "Windows protected your PC"
(Microsoft Defender SmartScreen). It is the routine check Windows applies to a program
downloaded from the internet — every unsigned program gets it — not a crash and not a virus
warning.

Click **Run anyway**; a given build only asks once.

To open it without the prompt next time: right-click the exe → **Properties** → tick
**Unblock** → **OK**.

## Requirements

- Windows 10 / 11.
- From source: Python 3.13+ and the packages in `requirements.txt`.

## Run from source

```powershell
python -m pip install -r requirements.txt

python cloud_dns_manager.py        # keeps a console, easier to read errors
python "DNS管理器.pyw"              # double-click launcher, no console window
```

The `.pyw` file is only a launcher: it puts the project folder on `sys.path` and reports a
startup failure in a Windows message box — `pythonw` has no console, so the traceback
would otherwise be lost.

```powershell
python cloud_dns_manager.py --version
```

## The three pages

Use them in order ①②③:

1. **Accounts** — add accounts (any number, any mix of providers) → **One-click sign in**.
   A new account must pass **Test connection** before it can be saved, and editing the key or
   the endpoint means testing again. The line underneath then reports how many accounts signed
   in and how many zones were found.
2. **Batch migration** — pick source and target from the combined dropdowns (across accounts
   and providers), **Read source records**, review the plan, then **Start migration**.
   Rows are individually checkable, and the plan exports to CSV.
3. **Record manager** — the zone dropdown loads records; add, edit, delete, enable/disable,
   multi-select TTL change, click a header to sort, filter by type, search by keyword.
   With records selected, **Verify DNS** queries public resolvers and shows whether each record
   resolves; it also checks CNAME on the apex, CNAME conflicts, malformed values and missing
   default lines. Manage enabled resolvers, custom resolvers and lines in **Settings…**.

Three migration rules:

- NS and SOA are system records and are never migrated;
- records are matched on host + type + value, so multiple MX or round-robin A records that share
  a name are each judged on their own;
- when the target already holds that value (and, for MX, the same priority), an identical TTL
  means **skip**; a different value or TTL is overwritten by default — untick that to skip instead.

One failing record does not stop the batch: the reason lands in the plan's result column
and in the log.

## Supported providers

| Provider | Credentials | Notes |
| --- | --- | --- |
| Alibaba Cloud | AccessKey ID / Secret | Prefer a RAM user limited to AliyunDNSFullAccess |
| Tencent Cloud | SecretId / SecretKey | DNSPod API 2021-03-23 |
| Huawei Cloud | AccessKey / SecretKey | DNS v2; no line-based routing, no per-record pause |
| Cloudflare | API Token | Needs Zone read + DNS edit; no per-record pause |

A Huawei Cloud "record set" can hold several values. Editing such a record is refused
with a pointer to the console, so the other values in the set are never overwritten by accident.

## Secrets and data

- Secrets are encrypted with Windows DPAPI for the **current user** before being written to
  `config.json`; copying that file to another machine or user makes them unreadable.
- The config lives in one of three places: the program folder (portable, default),
  `%APPDATA%\CloudDnsManager`, or a folder you pick. Moving it copies the existing file first
  and aborts as a whole on failure, so no pointer is left aimed at an empty folder.
- The config path is shown in the About dialog and can be selected in one go; the accounts page
  has a button that opens the folder.
- Credentials go only to the provider's own API. There is no middle server.

## Appearance and language

Follows the Windows app mode by default (registry `AppsUseLightTheme`, which is the app
theme — not `SystemUsesLightTheme`, which drives the taskbar). **Settings…** pins light or
dark, and the "follow system" option tracks live changes.

The UI language follows the system by default: a Chinese system gets Chinese, anything else
gets English. **Settings…** can also pin it to 简体中文 or English, and the switch applies
immediately — the program rebuilds its own window in place and keeps the signed-in accounts
and the selected zone.

## Common errors

| Message | Fix |
| --- | --- |
| Alibaba Cloud `InvalidAccessKeyId` / `SignatureDoesNotMatch` | Wrong or deleted key |
| Alibaba Cloud `Forbidden.RAM` | Grant `AliyunDNSFullAccess` to the RAM user |
| Tencent Cloud `AuthFailure.SecretIdNotFound` / `SignatureFailure` | Wrong SecretId / SecretKey |
| Tencent Cloud `AuthFailure.SignatureExpire` | System clock is off by more than 5 minutes |
| Huawei Cloud `APIGW.0301` | Wrong AK/SK or signature |
| Cloudflare `9109` | Invalid API Token |
| The zone is not in this account (`账号下没有域名 xxx` for Huawei Cloud / Cloudflare) | Add the zone to that same provider account first |

An error summary is one line; **Details** holds the provider's own text (code, HTTP status,
RequestId). Fix it and sign in again.

## Development

```powershell
python -m pip install -r requirements.txt ruff mypy
python -m ruff check .                                 # style and undefined names, rules in pyproject.toml
python -m mypy                                         # type check: models / providers / config
python -m unittest discover -s tests -v                # model / adapters / config / strings / static checks
python scripts/static_checks.py                        # static checks only: dead strings, unused definitions

# build the window without a display (it ends by running the static checks again)
$env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_gui.py

# build both artifacts
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager.spec
python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager-onedir.spec
```

```
cloud_dns_manager.py        main window: tab assembly, task plumbing, config persistence
dnsmanager/
  __init__.py               version and author (window title, User-Agent)
  config.py                 config read/write, DPAPI, data location
  models.py                 record model, migration plan build + execute
  i18n.py                   Chinese/English strings (the Chinese original is the key)
  theme.py                  appearance and semantic colours: follow system or pin light/dark
  dnscheck.py               DNS verification: packets, UDP/TCP/DoH queries and verdicts
  checkrules.py             resolver catalogue, enabled set and extra-test suggestions
  providers/                Alibaba / Tencent / Huawei / Cloudflare adapters
  ui/style.qss              small overrides on top of qdarktheme
  ui/form.py                form geometry, and which kind of text a label is
  ui/widgets.py             icons, tables, cells, log pane, state colours
  ui/worker.py              background thread
  ui/dialogs.py             account / record / settings / about / error dialogs
  ui/pages/                 accounts, migration and records pages
assets/                     icon source (icon.svg) plus generated sizes
scripts/build_icon.py       renders the icon sizes and icon.ico from the SVG
scripts/smoke_gui.py        offscreen UI smoke test
packaging/                  PyInstaller specs (both share one collection rule set)
tests/                      unit tests
```

Regenerate the icon after editing the SVG, or the exe and the window keep the old one:

```powershell
python scripts/build_icon.py
```

Release flow: [.github/RELEASING.md](.github/RELEASING.md) · versions: [CHANGELOG.en.md](CHANGELOG.en.md)

## License

**GNU GPL v3** — full text in [LICENSE](LICENSE). Copyright (C) 2026
[fishdivinity](https://github.com/fishdivinity).

GPL-3.0 rather than MIT: the UI is built on `PyQt6`, which is dual-licensed under GPL-3.0 or a
commercial licence from Riverbank — using it under GPL-3.0 makes the whole program GPL-3.0.
`Qt` itself is LGPL-3.0/GPL-3.0 dual-licensed and is not the constraint.

Every third-party component and its licence: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
