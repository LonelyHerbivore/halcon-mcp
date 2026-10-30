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
    # 策编批处理知识（Issue #18）随产品发行：这是项目自己维护的 JSONL 数据，
    # 不是 MVTec 官方受限内容。`index update` / 安装后初始化按
    # halcon_mcp.knowledge.batching.default_batching_root() 在运行时定位它
    # （冻结版命中 sys._MEIPASS/knowledge/batching）。缺失时构建降级为
    # 「没有策编知识」，`get_operator` 照常给签名。
    datas=[(os.path.join(ROOT, "knowledge", "batching"), os.path.join("knowledge", "batching"))],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 开发/测试专用模块不进发行包。
    # `halcon`（mvtec-halcon）**绝不能**冻结进发行包：它属于 MVTec 商业组件，
    # 且执行能力是用户本机的可选 Runtime，M9 只提供代码与契约，不夹带绑定。
    excludes=["pytest", "ruff", "mypy", "tests", "halcon"],
    noarchive=False,
    optimize=0,
)
# External Runtime Python runs -m halcon_mcp.runtime.worker from disk.
# PyInstaller PYZ is private to the frozen EXE; distribute only our
# importable project Python modules (without MVTec binaries or caches).
a.datas += Tree(
    os.path.join(SRC, "halcon_mcp"),
    prefix="halcon_mcp",
    excludes=["__pycache__", "*.pyc", "*.pyo"],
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
