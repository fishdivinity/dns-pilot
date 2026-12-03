# 第三方组件与许可

本程序自身以 GNU GPL v3 发布（见 [LICENSE](LICENSE)）。它依赖下面这些第三方作品，
各自按其原有许可分发。列出版本是为了让人能对应到具体的二进制。

## 运行时组件

| 组件 | 版本 | 许可 | 主页 |
| --- | --- | --- | --- |
| PyQt6 | 6.10.0 | **GPL-3.0-only**（或 Riverbank 商业许可） | <https://riverbankcomputing.com/software/pyqt/> |
| Qt | 6.10.1 | LGPL-3.0 / GPL-3.0 / 商业许可（三选一） | <https://www.qt.io/qt-framework/> |
| PyQt6-sip | 13.10.2 | BSD-2-Clause | <https://riverbankcomputing.com/software/sip/> |
| qdarktheme（pyqtdarktheme） | 0.1.7 | MIT | <https://github.com/5yutan5/PyQtDarkTheme> |
| requests | 2.32.5 | Apache-2.0 | <https://requests.readthedocs.io/> |
| urllib3 | 2.5.0 | MIT | <https://urllib3.readthedocs.io/> |
| certifi | 2025.8.3 | MPL-2.0 | <https://certifi.io/> |
| idna | 3.10 | BSD-3-Clause | <https://github.com/kjd/idna> |
| charset-normalizer | 3.4.4 | MIT | <https://github.com/jawah/charset_normalizer> |
| Python | 3.13 | PSF-2.0 | <https://www.python.org/> |

## 构建期组件（不进产物）

| 组件 | 许可 | 说明 |
| --- | --- | --- |
| PyInstaller | GPL-2.0 **附例外条款** | 其 bootloader 的例外条款明确允许把打包出来的程序按任意许可分发，因此不影响本程序的 GPL-3.0 授权 |

## 图标

记录对话框复制按钮的两个图标（copy / copy-check）取自
[lucide](https://lucide.dev/)，按 ISC 许可分发，Copyright (c) Lucide Contributors。
源文件在 [assets/icons/](assets/icons/)，由 `scripts/build_icon.py` 生成界面用的 PNG。

## 为什么本程序是 GPL-3.0

`PyQt6` 只提供两种授权：GPL-3.0，或向 Riverbank 购买商业许可。以 GPL-3.0 使用它，
整个程序（包括本仓库自己的代码）就必须按 GPL-3.0 分发——不能再用 MIT 之类的宽松许可。
`Qt` 本身是 LGPL-3.0/GPL-3.0 双许可，不是限制来源。

想摆脱这个约束只有两条路：换成 `PySide6`（Qt 官方的 LGPL-3.0 绑定），
或购买 PyQt6 商业许可。

## GPL-3.0 与 LGPL-3.0 的义务如何满足

- **完整源代码**：本仓库即全部源码，构建脚本（`packaging/CloudDnsManager.spec`）与
  工作流（`.github/workflows/release.yml`）都在里面，任何人都能原样重建发布产物。
- **Qt 的 LGPL-3.0 部分**：程序以动态链接方式使用 Qt，未修改 Qt 源码。
  Release 提供两种产物：
  - `CloudDnsManager-<版本>-windows-x64.zip`（目录版，推荐用于需要替换 Qt 库的场景）：
    Qt 的 DLL 是独立文件，可以直接替换成自己编译的版本；
  - `CloudDnsManager-<版本>-windows-x64.exe`（单文件版，方便）：运行时把文件解压到
    临时目录，同样可以替换其中的 Qt DLL。
- **无附加限制**：本程序不对 GPL-3.0 赋予你的权利追加任何限制。

## 商标

阿里云、腾讯云、华为云、Cloudflare、Qt、PyQt 等名称与标识归各自所有者所有，
本项目仅在说明兼容性时使用，不代表任何形式的背书或关联。
