# -*- mode: python ; coding: utf-8 -*-
"""两个 spec 共用的收集规则：要带上的数据、版本资源、必须显式声明的隐藏导入、要剔掉的模块。

放在单独文件里，是因为「单文件版」和「目录版」除了产物形态之外，
收集规则必须完全一致——否则两个发布物的行为会出现差异。
"""

import ast
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# 主题样式是运行时按 __file__ 相对路径读的，必须随包带上；
# qdarktheme 的 .qss 同理，漏了深色模式会静默失效（不报错，只是不生效）。
# 图标也在运行时按路径读，缺了只是没有窗口图标，同样不报错。
datas = [
    (os.path.join(ROOT, "dnsmanager", "ui", "style.qss"), "dnsmanager/ui"),
    (os.path.join(ROOT, "assets", "icon.ico"), "assets"),
    (os.path.join(ROOT, "assets", "icon-256.png"), "assets"),
]
try:
    datas += collect_data_files("qdarktheme")
except Exception:
    pass

# exe 文件属性里显示的那个图标（资源管理器/任务栏）
ICON = os.path.join(ROOT, "assets", "icon.ico")


def _read_version() -> str:
    """从 dnsmanager/__init__.py 里读 __version__，不 import 包本身。"""
    path = os.path.join(ROOT, "dnsmanager", "__init__.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__version__":
                    return str(ast.literal_eval(node.value))
    raise SystemExit("cannot find __version__ in dnsmanager/__init__.py")


def _write_version_file(version: str) -> str:
    """生成 exe 的版本资源：文件属性里能看到产品名、版本、版权。

    没有这些信息时，任务管理器与「属性 → 详细信息」里全是空白，
    SmartScreen 弹窗也只能显示「未知发布者」。它不能消除弹窗
    （那需要代码签名），但至少让文件看起来是个正经软件。
    """
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    numbers = [int(part) for part in version.split(".")] + [0, 0, 0]
    four = tuple(numbers[:4])
    build_dir = os.path.join(ROOT, "build")
    os.makedirs(build_dir, exist_ok=True)
    path = os.path.join(build_dir, "version_info.txt")

    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=four, prodvers=four, mask=0x3F, flags=0x0,
                          OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([
                StringTable("080404b0", [
                    StringStruct("CompanyName", "fishdivinity"),
                    StringStruct("FileDescription", "云 DNS 管理器"),
                    StringStruct("FileVersion", version),
                    StringStruct("InternalName", "CloudDnsManager"),
                    StringStruct("LegalCopyright",
                                 "Copyright (C) 2026 fishdivinity · GNU GPL v3"),
                    StringStruct("OriginalFilename", "CloudDnsManager.exe"),
                    StringStruct("ProductName", "云 DNS 管理器"),
                    StringStruct("ProductVersion", version),
                ]),
            ]),
            VarFileInfo([VarStruct("Translation", [2052, 1200])]),
        ],
    )
    info.tofile(path)
    return path


# exe 的版本资源文件，PyInstaller 通过 EXE(..., version=VERSION_FILE) 使用
VERSION_FILE = _write_version_file(_read_version())

# 四个云厂商是在 make_provider 里按需 import 的，静态分析不一定跟得到；
# 全部显式收进来，避免打出来的程序在选择华为云 / Cloudflare 时缺模块。
hiddenimports = collect_submodules("dnsmanager.providers") + ["qdarktheme"]

# 只用到 QtCore / QtGui / QtWidgets 三个 Qt 模块，其余整块剔掉。
# 这一串同时覆盖「模块没被导入」和「PyQt6 的 hook 已收进来」两种情况。
excludes = [
    "tkinter",
    "unittest",
    "pydoc_data",
    "test",
    "PyQt6.QtBluetooth",
    "PyQt6.QtDBus",
    "PyQt6.QtDesigner",
    "PyQt6.QtHelp",
    "PyQt6.QtMultimedia",
    "PyQt6.QtMultimediaWidgets",
    "PyQt6.QtNetworkAuth",
    "PyQt6.QtNfc",
    "PyQt6.QtOpenGL",
    "PyQt6.QtOpenGLWidgets",
    "PyQt6.QtPdf",
    "PyQt6.QtPdfWidgets",
    "PyQt6.QtPositioning",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
    "PyQt6.QtQuick3D",
    "PyQt6.QtQuickWidgets",
    "PyQt6.QtRemoteObjects",
    "PyQt6.QtScxml",
    "PyQt6.QtSensors",
    "PyQt6.QtSerialPort",
    "PyQt6.QtSpatialAudio",
    "PyQt6.QtSql",
    "PyQt6.QtStateMachine",
    "PyQt6.QtSvg",
    "PyQt6.QtSvgWidgets",
    "PyQt6.QtTest",
    "PyQt6.QtTextToSpeech",
    "PyQt6.QtWebChannel",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineQuick",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebSockets",
    "PyQt6.QtXml",
]
