# -*- mode: python ; coding: utf-8 -*-
"""两个 spec 共用的收集规则：要带上的数据、必须显式声明的隐藏导入、要剔掉的模块。

放在单独文件里，是因为「单文件版」和「目录版」除了产物形态之外，
收集规则必须完全一致——否则两个发布物的行为会出现差异。
"""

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
