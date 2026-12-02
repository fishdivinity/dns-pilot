# -*- mode: python ; coding: utf-8 -*-
"""单文件版：一个 exe，双击即用，首次启动解压到临时目录。

在仓库根目录执行：

    python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager.spec

产物是 ``dist/CloudDnsManager.exe``。
"""

import os
import sys

sys.path.insert(0, SPECPATH)

from _common import ICON, ROOT, VERSION_FILE, datas, excludes, hiddenimports  # noqa: E402

a = Analysis(
    [os.path.join(ROOT, "cloud_dns_manager.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CloudDnsManager",
    icon=ICON,
    version=VERSION_FILE,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
