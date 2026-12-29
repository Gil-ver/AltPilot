# -*- mode: python ; coding: utf-8 -*-
"""AltPilot 打包配置（onedir / windowed / ffmpeg 由 build.ps1 复制到 exe 同级）。

构建：python -m PyInstaller --noconfirm --clean AltPilot.spec
产物：dist\\AltPilot\\
        ├─ AltPilot.exe   启动器
        ├─ ffmpeg.exe     内置 ffmpeg（build.ps1 负责复制，可被设置覆盖）
        ├─ bin\\           Python/Qt/qfluentwidgets 运行时
        └─ data\\          运行期数据（首次运行自动创建）
"""
from PyInstaller.utils.hooks import collect_all

datas = [("界面设计/ICON.svg", "界面设计")]
binaries = []
hiddenimports = ["win32com.client", "pythoncom", "pywintypes"]

# qfluentwidgets 带 qss/svg/字体等资源，纯 import 分析会漏，整包收集
for pkg in ("qfluentwidgets", "qframelesswindow"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 用不到的 Tk
        "tkinter", "_tkinter", "tkinterdnd2", "PIL.ImageTk",
        # 用不到的大件
        "numpy", "matplotlib", "pandas", "scipy",
        # 用不到的 Qt 模块（QtSvg 保留，图标渲染要用）
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel", "PySide6.QtWebSockets",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
        "PySide6.QtQuickWidgets", "PySide6.QtQmlModels",
        "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput",
        "PySide6.QtPdf", "PySide6.QtPdfWidgets",
        "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "PySide6.QtVirtualKeyboard", "PySide6.QtDesigner", "PySide6.QtHelp",
        "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtBluetooth",
        "PySide6.QtNetworkAuth", "PySide6.QtPositioning", "PySide6.QtLocation",
        "PySide6.QtSensors", "PySide6.QtSerialPort",
        "PySide6.QtPrintSupport", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
        # 注意：QtSvg / QtSvgWidgets / QtXml 不能排——
        # qfluentwidgets 顶层 __init__ 经 setting_card 立即导入 QtSvgWidgets
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AltPilot",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon="app.ico",
    contents_directory="bin",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AltPilot",
)
