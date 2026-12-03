# 发布流程

推一个 `vX.Y.Z` 标签，`.github/workflows/release.yml` 会校验、测试、打包并建 Release。
不需要任何密钥：工作流用仓库自带的 `GITHUB_TOKEN`（权限在 yml 里声明为 `contents: write`）。

## 工作流为什么锁在 actions/checkout@v7

本仓库是 **SHA-256 对象格式**（提交 ID 是 64 位十六进制）。`actions/checkout@v4` 及更早的版本
只认 40 位的 SHA-1 对象 ID，检出时会以 `couldn't find remote ref <64 位哈希>` 失败——
2026-12-02 首次发布时就踩到了这一点，只有 `v7` 能正常检出。改动这个版本号前先确认新版本仍然支持。

## 发一版要做的事

1. 改 `dnsmanager/__init__.py` 里的 `__version__`，并在 `CHANGELOG.md`、`CHANGELOG.en.md`
   各加一条同样内容的记录（一节中文、一节英文）。日志里的版本多于 5 个时，
   `python scripts/changelog_archive.py` 把最早的几节挪进 `docs/CHANGELOG-archive*.md`，
   链接钉到那一版的 tag 上；要不要动由脚本判断，CI 的 `--check` 负责提醒。
2. 从 [`docs/releases/TEMPLATE.md`](../../docs/releases/TEMPLATE.md) 复制出
   `docs/releases/vX.Y.Z.md`，填好中文与英文两半。
   缺这个文件工作流会直接失败，Release 正文不会退化成默认的 commit 列表。
3. 本地跑一遍工作流会跑的四件事：

   ```powershell
   python -m ruff check .
   python -m mypy
   python -m unittest discover -s tests -v
   $env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_gui.py
   ```

4. 提交并推送 `main`，然后打标签推送：

   ```powershell
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

工作流按顺序做：版本号与标签比对 → 检查发布说明存在 → 装依赖 → ruff → 类型检查 → 单元测试
→ 打单文件 exe → 打目录版 → 跑一次两个产物的 `--version` 冒烟 → 打 zip 与
`SHA256SUMS.txt` → 把发布说明里的 `../../` 相对链接换成指向本标签的绝对地址 →
创建或更新 Release 并上传三个附件。

## 工具链版本

发布物里带着 runner 上的 Python 运行时，所以「用哪个 Python 打的包」是产物的一部分：

- `python-version: '3.13'` 取 3.13 的最新补丁版（会随 runner 更新，例如 3.13.16 → 3.13.17）。
- `requirements.txt` 写的是版本范围，每次构建都取当时的最新小版本（例如 PyQt6 6.10 → 6.12）。
- `pyinstaller` 单独钉在发布工作流里：它是构建工具，换大版本会改 spec 的接口，
  不适合随手上浮。升级它之后先跑一次标签，确认两个产物都还能构建与启动。

因此**同一份代码在不同时间构建，产物并不完全相同**。每次运行的 `Record the toolchain`
步骤会把当时的 `python -VV` 与 `pip list` 打进日志——要复现某个发布物，以那次运行的日志为准。

## 附件

| 附件 | 内容 |
| --- | --- |
| `CloudDnsManager-<版本>-windows-x64.exe` | 单文件版，双击即用 |
| `CloudDnsManager-<版本>-windows-x64.zip` | 目录版，解压后运行里面的 `CloudDnsManager.exe` |
| `SHA256SUMS.txt` | 上面两个文件的 SHA-256 |

两个产物功能一致，区别只在启动方式与体积：单文件版首次启动要解压到临时目录，
目录版启动更快，且 Qt 的 DLL 是独立文件，便于替换。

## 为什么标签必须等于版本号

程序里的版本号只有一个来源（`dnsmanager/__init__.py`），窗口标题、「关于」、User-Agent
和 Release 标题都从它取值。标签和它不一致时，Release 页写的版本会和用户装上后看到的
版本不一样，工作流因此直接失败而不是继续发布。

## 失败后重跑

- 工作流因为测试或打包失败：修好代码，删掉标签再重推。

  ```powershell
  git tag -d vX.Y.Z
  git push origin :refs/tags/vX.Y.Z
  git tag vX.Y.Z
  git push origin vX.Y.Z
  ```

- Release 已经建好、只想补产物：工作流对已存在的 Release 用 `gh release upload --clobber`
  覆盖同名附件，所以重推标签即可，不会产生重复条目。

## 手动打产物（本地验证打包配置时用）

```powershell
python -m pip install -r requirements.txt pyinstaller

python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager.spec
python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager-onedir.spec
```

产物是 `dist/CloudDnsManager.exe`（单文件）与 `dist/CloudDnsManager/`（目录版）。
它们和 Release 里挂的是同一套配置，可以先用它们确认双击能开、界面正常，再打标签。

打包排除项写在 `packaging/_common.py`：两个 spec 共用同一份收集规则，
所以单文件版和目录版不会出现「一个能跑一个缺模块」。改排除项后务必两个都跑一遍。
