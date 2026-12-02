# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow Semantic Versioning.
The git history is the full record — this file keeps only what a user can notice.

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
