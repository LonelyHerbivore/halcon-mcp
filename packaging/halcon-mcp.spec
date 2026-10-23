# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 规格文件（M5 发行构建，onedir）。

构建（由 packaging/build_installer.sh 调用）::

    pyinstaller --distpath build/pyinstaller/dist \\
                --workpath build/pyinstaller/work \\
                --specpath build/pyinstaller \\
                packaging/halcon-mcp.spec

约束：不收集 HALCON 的任何文件或运行库；产物只含本项目 Python 代码与运行时。
路径全部相对 SPECPATH 推导，不写死开发机盘符。
"""

import os

# SPECPATH 是 spec 文件所在目录（packaging/），项目根是它的上一级。
ROOT = os.path.dirname(os.path.abspath(SPECPATH))
SRC = os.path.join(ROOT, "src")

a = Analysis(
    [os.path.join(ROOT, "packaging", "entry_halcon_mcp.py")],
    pathex=[SRC],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 开发/测试专用模块不进发行包。
    excludes=["pytest", "ruff", "mypy", "tests"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="halcon-mcp",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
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
    name="halcon-mcp",
)
