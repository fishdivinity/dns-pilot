# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。
完整变更看 git 历史，这里只记用户能感知的部分。

## [1.0.0] - 2026-12-02

首个公开版本。

### 新增

- 三页式界面：① 账号 ② 批量迁移 ③ 解析管理。
- 阿里云、腾讯云、华为云、Cloudflare 四个服务商接入，可同时管理多个账号。
- 跨账号、跨服务商迁移：读源域名记录 → 生成可勾选的迁移计划 → 逐条写入目标域名，单条失败不影响其余。
- 迁移计划可导出 CSV（UTF-8 BOM，Excel 直接打开不乱码）。
- 解析管理支持搜索、按类型筛选、点表头排序、多选批量改 TTL、批量启停。
- 界面支持简体中文与英文：默认跟随系统语言，「设置…」里可以固定，切换后立即生效。
- 应用图标：`assets/icon.svg` 是源文件，`scripts/build_icon.py` 生成各尺寸 PNG 与
  多尺寸 `icon.ico`，窗口、任务栏与 exe 文件都用它。
- 各对话框统一表单排版：标签列右对齐、字段定宽不拉伸、长说明单独占一行。
- 密钥用 Windows DPAPI 按当前用户加密保存。
- 配置文件位置可选：程序目录（便携）/ 用户目录 / 自定义目录。
- 外观跟随 Windows「默认应用模式」，也可固定浅色 / 深色。
- 运行时显示版本：窗口标题、状态栏、账号页「关于」、`--version`。
- 两种发布产物：单文件 exe（双击即用）与目录 zip（启动更快、Qt 库可替换）。

### 修复

- 新增或编辑 A / AAAA 记录时校验 IPv4 / IPv6 会抛 `NameError`（`ipaddress` 未导入）。
- 云厂商报错时抛 `NameError`（`AliyunError` / `TencentError` 未导入），真实错误被掩盖成 `NameError`。
- Cloudflare 网络异常重试路径抛 `NameError`（`time` 未导入）。
- `requirements.txt` 缺少 `pyqtdarktheme`，按文档安装后深色模式不生效。
- 「关于」里的配置文件路径会被从中间折断；换成整行只读输入框，可横向滚动与整段复制。

### 许可

- 以 GNU GPL v3 发布。原因是 `PyQt6` 只提供 GPL-3.0 或商业授权，
  详见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
