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

# 外部 HALCON Python 要通过 -m halcon_mcp.runtime.worker 启动独立子进程。
# PyInstaller 的 PYZ 仅供冻结主进程 import：外部 Python 无法读取。
# 随发行包显式携带本项目的纯 Python Worker 包，不打包官方 halcon 绑定。
# Avoid putting the frozen Python 3.13 extension modules on the external
# HALCON Python 3.12 PYTHONPATH. They live next to worker_source, not inside it.
RUNTIME_SOURCE_DIR = os.path.join(SRC, "halcon_mcp", "runtime")
WORKER_IMPORT_SOURCES = [
    *[
        (os.path.join(SRC, "halcon_mcp", filename), "worker_source/halcon_mcp")
        for filename in ("__init__.py", "config.py", "versioning.py")
    ],
    (os.path.join(SRC, "halcon_mcp", "discovery", "__init__.py"), "worker_source/halcon_mcp/discovery"),
    *[
        (os.path.join(SRC, "halcon_mcp", "knowledge", filename), "worker_source/halcon_mcp/knowledge")
        for filename in ("__init__.py", "schema.py", "query.py", "publish.py")
    ],
    *[
        (os.path.join(SRC, "halcon_mcp", "security", filename), "worker_source/halcon_mcp/security")
        for filename in ("__init__.py", "paths.py")
    ],
    *[
        (os.path.join(SRC, "halcon_mcp", "readers", filename), "worker_source/halcon_mcp/readers")
        for filename in ("__init__.py", "cleanup.py", "code.py", "edit.py", "source.py")
    ],
    *[
        (os.path.join(SRC, "halcon_mcp", "writers", filename), "worker_source/halcon_mcp/writers")
        for filename in ("__init__.py", "create.py", "hdevelop.py")
    ],
    *[
        (os.path.join(RUNTIME_SOURCE_DIR, filename), "worker_source/halcon_mcp/runtime")
        for filename in sorted(os.listdir(RUNTIME_SOURCE_DIR))
        if filename.endswith(".py")
    ],
]

ASSET_DIR = os.path.join(SRC, "halcon_mcp", "assets")
ASSET_DATAS = []
for current, dirs, files in os.walk(ASSET_DIR):
    dirs[:] = sorted(name for name in dirs if name != "__pycache__")
    relative = os.path.relpath(current, ASSET_DIR)
    destination = "halcon_mcp/assets"
    if relative != ".":
        destination = os.path.join(destination, relative)
    ASSET_DATAS.extend(
        (os.path.join(current, name), destination)
        for name in sorted(files)
        if not name.endswith((".pyc", ".pyo"))
    )

a = Analysis(
    [os.path.join(ROOT, "packaging", "entry_halcon_mcp.py")],
    pathex=[SRC],
    binaries=[],
    datas=[*WORKER_IMPORT_SOURCES, *ASSET_DATAS, (os.path.join(ROOT, "LICENSE"), ".")],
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
