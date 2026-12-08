"""打包与发行元数据（M5/M6）。

本模块只做**可离线验证**的工作：给出构建元数据、审计 PyInstaller 产物是否夹带
HALCON 受限内容、汇总运行时依赖许可证，以及生成可核对的发行清单与哈希。
它不运行 Setup.exe、不安装软件、不修改任何客户端配置。

用法::

    python -m halcon_mcp.packaging audit build/pyinstaller/dist/halcon-mcp
    python -m halcon_mcp.packaging metadata --json
    python -m halcon_mcp.packaging licenses --json
    python -m halcon_mcp.packaging manifest --frozen <dir> --installer <exe> \\
        --out dist/release-manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import json
import platform
import subprocess
import sys
from pathlib import Path

from halcon_mcp import __version__

PRODUCT_NAME = "HALCON Knowledge MCP"
EXECUTABLE_NAME = "halcon-mcp.exe"
INSTALLER_BASENAME = f"HALCON-MCP-{__version__}-Setup"
# 升级识别用的稳定 AppId（GUID 必须跨版本不变）。
APP_ID = "{{7C1B4F52-9E3B-4A6E-9F1D-2B6C8A5D4E30}}"

# 不得进入发行包的官方/受限内容：示例源码、PDF 手册、HALCON 运行库。
FORBIDDEN_SUFFIXES = (".hdev", ".hdvp", ".hdpl", ".pdf", ".dvp")
FORBIDDEN_NAME_PREFIXES = (
    "halcon.dll",
    "halconc.dll",
    "halconcpp.dll",
    "halcondotnet.dll",
    "hdevengine",
    "halconxl",
    "hcanvas",
)
# 冻结产物必须存在的条目（onedir 布局）。
REQUIRED_ENTRIES = (EXECUTABLE_NAME, "_internal")
# 冻结主程序通过独立 Runtime Python 启动 Worker；外部 Python 无法访问 PYZ。
# 这些项目自身的 .py 必须在 _internal 内可读，且不包括官方 halcon 绑定。
REQUIRED_WORKER_SOURCES = (
    "_internal/worker_source/halcon_mcp/__init__.py",
    "_internal/worker_source/halcon_mcp/config.py",
    "_internal/worker_source/halcon_mcp/versioning.py",
    "_internal/worker_source/halcon_mcp/discovery/__init__.py",
    "_internal/worker_source/halcon_mcp/knowledge/__init__.py",
    "_internal/worker_source/halcon_mcp/knowledge/schema.py",
    "_internal/worker_source/halcon_mcp/knowledge/query.py",
    "_internal/worker_source/halcon_mcp/knowledge/publish.py",
    "_internal/worker_source/halcon_mcp/writers/__init__.py",
    "_internal/worker_source/halcon_mcp/writers/hdevelop.py",
    "_internal/worker_source/halcon_mcp/readers/__init__.py",
    "_internal/worker_source/halcon_mcp/readers/source.py",
    "_internal/worker_source/halcon_mcp/runtime/__init__.py",
    "_internal/worker_source/halcon_mcp/runtime/worker.py",
    "_internal/worker_source/halcon_mcp/runtime/contract.py",
    "_internal/worker_source/halcon_mcp/runtime/inspector.py",
    "_internal/worker_source/halcon_mcp/runtime/viewport.py",
    "_internal/worker_source/halcon_mcp/runtime/viewport_contract.py",
    "_internal/worker_source/halcon_mcp/runtime/experiment.py",
    "_internal/worker_source/halcon_mcp/runtime/experiment_contract.py",
)
# 运行期由安装器/初始化创建的可写目录，不得来自构建产物。
DATA_DIRECTORIES = ("config", "data", "users", "logs")


def build_metadata(*, python_version: str | None = None) -> dict[str, object]:
    """发行元数据；不含任何开发机固定盘符。"""
    return {
        "product": PRODUCT_NAME,
        "version": __version__,
        "app_id": APP_ID,
        "executable": EXECUTABLE_NAME,
        "installer": f"{INSTALLER_BASENAME}.exe",
        "python_version": python_version or "",
        "requires_python": ">=3.11",
        "bundled_python": True,
        "bundles_halcon_content": False,
        "modifies_client_config": True,
    }


def audit_worker_imports(root: Path, runtime_python: Path) -> list[str]:
    """用独立解释器验证发行 Worker 导入；隔离 site、PYTHONPATH 和开发 CWD。"""
    source = (root / "_internal/worker_source").resolve()
    modules = [
        entry.split("worker_source/", 1)[1]
        .removesuffix("/__init__.py").removesuffix(".py").replace("/", ".")
        for entry in REQUIRED_WORKER_SOURCES
    ]
    code = """
import importlib
import json
import sys
from pathlib import Path
source = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(source))
loaded = []
for name in json.loads(sys.argv[2]):
    module = importlib.import_module(name)
    Path(module.__file__).resolve().relative_to(source)
    loaded.append(name)
print(json.dumps(loaded))
"""
    try:
        checked = subprocess.run(
            [str(runtime_python.resolve()), "-I", "-S", "-B", "-c", code, str(source), json.dumps(modules)],
            cwd=root.resolve(), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"Worker 导入预检失败: {type(exc).__name__}: {str(exc)[:1000]}"]
    if checked.returncode:
        return [f"Worker 导入预检失败 ({checked.returncode}): {checked.stderr[-4000:]}"]
    if checked.stdout.strip() != json.dumps(modules):
        return ["Worker 导入预检未完成: 未取得全部必需模块的导入确认"]
    return []


def audit_staging(root: Path, *, runtime_python: Path | None = None) -> list[str]:
    """审计冻结产物目录，返回违规项（空列表表示通过）。

    拒绝：HALCON 示例/手册/受限文件、HALCON 运行库、构建期可写数据目录、
    以及缺少 ``halcon-mcp.exe``/``_internal`` 的不完整产物。
    """
    problems: list[str] = []
    if not root.is_dir():
        return [f"产物目录不存在: {root}"]
    for entry in REQUIRED_ENTRIES:
        if not (root / entry).exists():
            problems.append(f"产物缺少必需条目: {entry}")
    for entry in REQUIRED_WORKER_SOURCES:
        if not (root / entry).is_file():
            problems.append(f"发行包缺少独立 Worker 模块: {entry}")
    for path in root.rglob("*"):
        if path.is_dir():
            continue
        name = path.name.lower()
        relative = path.relative_to(root).as_posix()
        if name.endswith(FORBIDDEN_SUFFIXES):
            problems.append(f"夹带受限官方内容: {relative}")
        elif name.startswith(FORBIDDEN_NAME_PREFIXES):
            problems.append(f"夹带 HALCON 运行库: {relative}")
    for directory in DATA_DIRECTORIES:
        if (root / directory).exists():
            problems.append(f"构建产物不应包含运行期数据目录: {directory}/")
    if runtime_python is not None:
        problems.extend(audit_worker_imports(root, runtime_python))
    return problems


# 运行时依赖许可证审计：发行包内**必须**允许再分发。GPL/AGPL 等强著佐权许可证
# 只有在明确的人工评估后才能进入发行包，这里一律判为违规并交由人决策。
COPYLEFT_MARKERS = ("GPL-3", "GPLv3", "AGPL", "GPL-2", "GPLv2", "GNU General Public")
RUNTIME_ROOTS = ("mcp", "pypdf")


def _license_expression(dist: metadata.Distribution) -> str:
    """取许可证表达式；新版元数据用 ``License-Expression``，旧包退回 free text。

    用 ``get_all``（缺失返回 ``None``）而不是 ``meta[key]``：后者在缺失时会发
    DeprecationWarning，而本项目把 halcon_mcp 的 DeprecationWarning 当错误处理。
    """
    meta = dist.metadata

    def first(key: str) -> str:
        values = meta.get_all(key) or []
        return (values[0] if values else "").strip()

    expression = first("License-Expression")
    if expression:
        return expression
    text = first("License")
    if text:
        return text.splitlines()[0].strip()
    classifiers = [
        item.split("::")[-1].strip()
        for item in (meta.get_all("Classifier") or [])
        if item.startswith("License ::")
    ]
    return classifiers[0] if classifiers else "UNKNOWN"


def _requirement_name(spec: str) -> str | None:
    """从 PEP 508 依赖串里取包名；带 extra 标记的依赖不计入运行时闭包。"""
    try:
        from packaging.requirements import Requirement

        requirement = Requirement(spec)
    except Exception:  # pragma: no cover - 依赖串损坏时保守跳过
        return spec.split(";")[0].split("[")[0].split()[0] or None
    if requirement.marker is not None and "extra" in str(requirement.marker):
        return None
    return requirement.name


def runtime_licenses() -> list[dict[str, object]]:
    """枚举运行时依赖闭包的许可证（不联网，只读已安装元数据）。

    开发/构建专用依赖（pytest、ruff、mypy、PyInstaller）**不在**闭包内：
    它们不进发行包。找不到的包跳过而不是猜测许可证。
    """
    seen: set[str] = set()
    pending = list(RUNTIME_ROOTS)
    rows: list[dict[str, object]] = []
    while pending:
        name = pending.pop()
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        seen.add(key)
        for spec in dist.requires or []:
            requirement_name = _requirement_name(spec)
            if requirement_name:
                pending.append(requirement_name)
        rows.append(
            {
                "name": dist.metadata["Name"],
                "version": dist.version,
                "license": _license_expression(dist),
            }
        )
    return sorted(rows, key=lambda row: str(row["name"]).lower())


def audit_licenses(rows: list[dict[str, object]] | None = None) -> list[str]:
    """返回许可证问题（空表示无阻塞项）。未知许可证同样视为阻塞项。"""
    problems: list[str] = []
    for row in rows if rows is not None else runtime_licenses():
        expression = str(row["license"])
        upper = expression.upper()
        if expression == "UNKNOWN" or not expression:
            problems.append(f"运行时依赖缺少许可证信息: {row['name']} {row['version']}")
            continue
        if any(marker.upper() in upper for marker in COPYLEFT_MARKERS):
            problems.append(
                f"运行时依赖使用强著佐权许可证（需人工决策）: "
                f"{row['name']} {row['version']} — {expression}"
            )
    return problems


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_manifest(frozen_root: Path, installer: Path) -> dict[str, object]:
    """生成发行清单：版本元数据 + 冻结产物逐文件哈希 + 安装包哈希。

    清单只描述**本机实际构建出来的字节**，不含任何开发机盘符（外层调用者决定
    清单落盘位置；这里只记录相对路径）。
    """
    files: list[dict[str, object]] = []
    total_bytes = 0
    if frozen_root.is_dir():
        for path in sorted(frozen_root.rglob("*")):
            if path.is_file():
                size = path.stat().st_size
                total_bytes += size
                files.append(
                    {
                        "path": path.relative_to(frozen_root).as_posix(),
                        "bytes": size,
                        "sha256": _sha256(path),
                    }
                )
    digest = _sha256(installer) if installer.is_file() else None
    return {
        "metadata": build_metadata(python_version=platform.python_version()),
        "frozen_root_files": files,
        "frozen_root_bytes": total_bytes,
        "installer": {
            "name": installer.name,
            "bytes": installer.stat().st_size if installer.is_file() else None,
            "sha256": digest,
            "signed": _pe_has_signature(installer) if installer.is_file() else None,
        },
    }


def _pe_has_signature(path: Path) -> bool:
    """读 PE 可选头的证书表目录项判断是否内嵌 Authenticode 签名。

    不调用 PowerShell（本机 Get-AuthenticodeSignature 模块可能不可用），也不
    联网校验证书链——这里只回答「文件里有没有签名块」。
    """
    try:
        with path.open("rb") as handle:
            header = handle.read(0x40)
            if header[:2] != b"MZ":
                return False
            offset = int.from_bytes(header[0x3C:0x40], "little")
            handle.seek(offset)
            pe = handle.read(0x18)
            if pe[:4] != b"PE\0\0":
                return False
            optional_size = int.from_bytes(pe[0x14:0x16], "little")
            optional = handle.read(optional_size)
    except OSError:
        return False
    if len(optional) < 2:
        return False
    magic = int.from_bytes(optional[0:2], "little")
    # PE32 的数据目录从可选头偏移 96 开始，PE32+ 从 112 开始；证书表是第 5 项。
    directory_offset = 96 if magic == 0x10B else 112
    entry = directory_offset + 4 * 8
    if len(optional) < entry + 8:
        return False
    size = int.from_bytes(optional[entry + 4 : entry + 8], "little")
    return size > 0


def _cmd_licenses(args: argparse.Namespace) -> int:
    rows = runtime_licenses()
    problems = audit_licenses(rows)
    if args.json:
        print(
            json.dumps(
                {"ok": not problems, "licenses": rows, "problems": problems},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for row in rows:
            print(f"{row['name']}=={row['version']}\t{row['license']}")
        for problem in problems:
            print(f"[packaging] {problem}", file=sys.stderr)
        print("LICENSE_AUDIT:", "PASS" if not problems else "FAIL")
    return 0 if not problems else 1


def _cmd_manifest(args: argparse.Namespace) -> int:
    manifest = release_manifest(Path(args.frozen), Path(args.installer))
    problems = audit_staging(Path(args.frozen))
    manifest["audit_problems"] = problems
    installer_entry = manifest["installer"]
    assert isinstance(installer_entry, dict)
    manifest["ok"] = not problems and installer_entry["sha256"] is not None
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if manifest["ok"] else 1


def _cmd_audit(args: argparse.Namespace) -> int:
    runtime_python = Path(args.runtime_python) if args.runtime_python else None
    problems = audit_staging(Path(args.root), runtime_python=runtime_python)
    if args.json:
        print(json.dumps({"ok": not problems, "problems": problems}, ensure_ascii=False, indent=2))
    else:
        for problem in problems:
            print(f"[packaging] {problem}", file=sys.stderr)
        print("PACKAGING_AUDIT:", "PASS" if not problems else "FAIL")
    return 0 if not problems else 1


def _cmd_metadata(args: argparse.Namespace) -> int:
    metadata = build_metadata(python_version=f"{sys.version_info.major}.{sys.version_info.minor}")
    if args.json:
        print(json.dumps(metadata, ensure_ascii=False, indent=2))
    else:
        for key, value in metadata.items():
            print(f"{key}={value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="halcon_mcp.packaging", description="打包审计工具")
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="审计冻结产物目录")
    audit.add_argument("root", help="冻结产物根目录")
    audit.add_argument("--runtime-python", help="用此独立 Python 验证 Worker 依赖可导入")
    audit.add_argument("--json", action="store_true")
    audit.set_defaults(func=_cmd_audit)
    # 注意：局部名不能叫 metadata —— 模块顶部 import 的就是标准库同名模块。
    metadata_parser = sub.add_parser("metadata", help="输出发行元数据")
    metadata_parser.add_argument("--json", action="store_true")
    metadata_parser.set_defaults(func=_cmd_metadata)
    licenses = sub.add_parser("licenses", help="审计运行时依赖许可证")
    licenses.add_argument("--json", action="store_true")
    licenses.set_defaults(func=_cmd_licenses)
    manifest = sub.add_parser("manifest", help="生成发行清单（含逐文件 SHA-256）")
    manifest.add_argument("--frozen", required=True, help="冻结产物根目录")
    manifest.add_argument("--installer", required=True, help="Setup.exe 路径")
    manifest.add_argument("--out", default=None, help="清单输出路径（可省略）")
    manifest.set_defaults(func=_cmd_manifest)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "APP_ID",
    "COPYLEFT_MARKERS",
    "DATA_DIRECTORIES",
    "EXECUTABLE_NAME",
    "FORBIDDEN_NAME_PREFIXES",
    "FORBIDDEN_SUFFIXES",
    "INSTALLER_BASENAME",
    "PRODUCT_NAME",
    "REQUIRED_ENTRIES",
    "RUNTIME_ROOTS",
    "audit_licenses",
    "audit_staging",
    "build_metadata",
    "main",
    "release_manifest",
    "runtime_licenses",
]
