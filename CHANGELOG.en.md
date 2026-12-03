# Changelog

## [1.1.0] - 2026-12-04

### Added

- A new account must pass **Test connection** before it can be saved, and any change to the
  key or the API endpoint invalidates that result. The test sends a single request with a
  shorter timeout, so a wrong endpoint fails fast instead of waiting out three retries.
- Errors now show a one-line summary, with the provider's own text — code, HTTP status,
  RequestId, message — folded into **Details**, which expands, collapses and copies.
- The record dialog can copy the full domain name in one click.
- An unreachable endpoint says so: "Cannot reach the X API — check the network, proxy or endpoint".

### Changed

- When a provider error has a known remedy, the dialog shows that sentence and the error code
  instead of the provider's raw text.

### Fixed

- Several records of the same name and type (multiple MX, round-robin A, multi-value TXT)
  are no longer collapsed into one: the same target record used to be overwritten again and
  again while the plan still reported every row as overwritten.
- TXT values are compared case-sensitively: a TXT differing only in case is no longer taken
  for "the target already has an identical record" and skipped.
- When a Huawei Cloud record set holds several values, the plan now skips it with an
  explanation instead of quietly migrating only the first value, and it no longer promises to
  overwrite a multi-value record set on the target side either.
- Operations the adapter refuses itself (such as Cloudflare refusing to disable a single
  record) state the reason once, instead of nesting it under a "provider error Unsupported:".
- Links are readable in dark mode: the link colour now follows the theme instead of the
  near-invisible dark blue.
- A record that fails with a non-provider error no longer aborts the batch; it is reported as
  failed and the remaining records still run.
- Closing the window while a task is running now asks you to wait, instead of tearing down a
  live thread and risking an abort on exit.
- Typing in the Records search box no longer rebuilds the whole table on every keystroke.
- Changing TTL in bulk no longer re-reads the entire Huawei Cloud record list per record, and
  Cloudflare zone IDs are looked up once — noticeably fewer requests on a 100-record run.

## [1.0.1] - 2026-12-03

### Added

- The exe now carries a full version resource: product name, version, author and licence
  show up in the file's properties and in Task Manager instead of blank fields.

### Changed

- The README gained a "First run" section: what the Windows SmartScreen prompt is, why it
  appears and how to get past it. Only code signing removes it; 1.0.1 is still unsigned.

## [1.0.0] - 2026-12-02

First public release.

### Added

- Three-page UI: Accounts, Batch migration, Records.
- Alibaba Cloud, Tencent Cloud, Huawei Cloud and Cloudflare in one program, with any number of accounts.
- Cross-account and cross-provider migration: read the source records, review a checklist plan, write it to the target — one failed record does not stop the rest.
- Export the plan as CSV (UTF-8 with BOM, opens cleanly in Excel).
- Record manager with search, type filter, click-to-sort headers, multi-select TTL change and enable/disable.
- Simplified Chinese and English UI: follows the system language by default, can be pinned in Settings, and applies immediately.
- Application icon: `assets/icon.svg` is the source, `scripts/build_icon.py` renders the PNG sizes
  and a multi-size `icon.ico`; the window, the taskbar and the exe all use it.
- One shared form layout across dialogs: right-aligned labels, fields at a fixed width, long
  hints on their own line.
- Secrets encrypted with Windows DPAPI for the current user.
- Config location is selectable: program folder (portable), `%APPDATA%`, or a custom folder.
- Appearance follows the Windows app mode, or can be pinned to light / dark.
- Version visible at runtime: window title, status bar, the About dialog, and `--version`.
- Two builds: a single-file exe, and a folder zip that starts faster and keeps Qt replaceable.

### Fixed

- Adding or editing an A / AAAA record crashed with `NameError` while validating the address (`ipaddress` was never imported).
- Any provider error crashed with `NameError` (`AliyunError` / `TencentError` were never imported), hiding the real message.
- Cloudflare's network-retry path crashed with `NameError` (`time` was never imported).
- `requirements.txt` was missing `pyqtdarktheme`, so dark mode silently never applied on a clean install.
- The config path in the About dialog was broken in the middle of the string; it is now a
  read-only field on its own line, horizontally scrollable and selectable in one go.

### License

- Released under the GNU GPL v3, because `PyQt6` is only available under GPL-3.0 or a commercial licence.
  See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
