# -*- mode: python ; coding: utf-8 -*-
"""目录版（解压即用）：DLL 与 Python 运行时是独立文件，启动更快，也便于替换 Qt 库。

在仓库根目录执行：

    python -m PyInstaller --noconfirm --clean packaging/CloudDnsManager-onedir.spec

产物是 ``dist/CloudDnsManager/`` 目录，里面的 ``CloudDnsManager.exe`` 是入口；
发布时整个目录打成 zip，解压后双击 exe 即可运行。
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
    [],
    exclude_binaries=True,
    name="CloudDnsManager",
    icon=ICON,
    version=VERSION_FILE,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CloudDnsManager",
)
