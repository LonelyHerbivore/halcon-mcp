"""CLI 风格统计与全局 profile 复制；仅依赖纯 Python 源码 reader。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path, PureWindowsPath
from typing import Any

from halcon_mcp.readers.source import SourceError, SourceProcedure, parse_source
from halcon_mcp.security.paths import is_reparse_point

_SUFFIXES = {".hdev", ".hdpl", ".hdvp"}
_SKIPPED_DIRS = {".git", "__pycache__", "tmp"}
_MAX_SOURCE_BYTES = 4 * 1024 * 1024
_STRINGS = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_CALLS = re.compile(r"\b((?:dev|tuple)_[a-z0-9_]+)\s*\(")
_VARIABLES = re.compile(r"\b[A-Z_][A-Za-z0-9_]*\b")
_MAIN_DOCUMENT = "HALCON_CODING_STANDARDS.md"


def _prefix(name: str) -> str:
    first = name.lstrip("_").split("_", 1)[0]
    match = re.match(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[A-Z]+", first)
    return match[0] if match else first


def _top(names: list[str]) -> list[dict[str, Any]]:
    counts = Counter(_prefix(name) for name in names if name.strip("_"))
    return [{"prefix": name, "count": count}
            for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:10]]


def _procedure_stats(item: SourceProcedure, *, has_docu: bool) -> tuple[dict[str, Any], list[str]]:
    depth = maximum = loops = tuple_count = 0
    has_try_catch = False
    calls: set[str] = set()
    variables = {parameter["name"] for parameter in item.parameters}
    # ponytail: 单行词法启发式；需要精确控制流或类型分析时再接入完整解析器。
    for line in item.lines:
        if line.kind != "statement" or line.text.lstrip().startswith("*"):
            continue
        text = _STRINGS.sub("", line.text)
        if re.match(r"\s*for\b", text):
            loops += 1
            depth += 1
            maximum = max(maximum, depth)
        elif re.match(r"\s*endfor\b", text):
            depth = max(0, depth - 1)
        has_try_catch |= bool(re.match(r"\s*(?:try|catch)\b", text))
        found = _CALLS.findall(text)
        calls.update(found)
        tuple_count += sum(name.startswith("tuple_") for name in found)
        variables.update(_VARIABLES.findall(text))
    return {
        "name": item.name, "visibility": item.visibility,
        "lines": len(item.lines), "comments": sum(line.kind == "comment" for line in item.lines),
        "interface_counts": dict(zip(
            ("iconic_in", "iconic_out", "ctrl_in", "ctrl_out"),
            (len(item.interface[key]) for key in (
                "iconic_inputs", "iconic_outputs", "control_inputs", "control_outputs")),
            strict=True,
        )),
        "has_docu": has_docu, "for_count": loops, "max_for_depth": maximum,
        "has_try_catch": has_try_catch,
        "dev_ops": sorted(name for name in calls if name.startswith("dev_")),
        "tuple_ops": sorted(name for name in calls if name.startswith("tuple_")),
        "tuple_count": tuple_count,
    }, sorted(variables)


def _scan_file(path: Path, relative_path: str, *, limited: bool = False,
               compact: bool = True) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "relative_path": relative_path, "sha256": None,
        "role_hint": {".hdev": "entry", ".hdpl": "library", ".hdvp": "procedure"}[path.suffix.lower()],
        "status": "skipped", "reason": None, "procedures": [],
        "proc_prefixes_top": [], "var_prefixes_top": [],
    }
    if limited or is_reparse_point(path):
        entry["reason"] = "max_files" if limited else "reparse_point"
        return entry
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_SOURCE_BYTES + 1)
        if len(raw) > _MAX_SOURCE_BYTES:
            entry["reason"] = "source_too_large"
            return entry
        entry["sha256"] = hashlib.sha256(raw).hexdigest()
        document = parse_source(raw)
    except SourceError:
        entry.update(status="error", reason="parse_error")
        return entry
    except OSError:
        entry.update(status="error", reason="read_error")
        return entry
    locked = [item for item in document.procedures if item.locked]
    library = document.root.find("library")
    if locked:
        supported = (
            len(locked) == len(document.procedures)
            and len({item.name for item in locked}) == len(locked)
            and all(item.name for item in locked)
            and (path.suffix.lower() != ".hdvp" or len(locked) == 1)
            and ((library is not None and not library.attrib and not len(library)
                  and not (library.text or "").strip())
                 if path.suffix.lower() == ".hdpl" else library is None)
        )
        entry["reason"] = "password_required" if supported else "unsupported_protection_layout"
        return entry
    if not document.procedures:
        entry.update(status="error", reason="parse_error")
        return entry
    if (document.semantic_warnings
            or any(item.documentation["incomplete_semantic_view"] for item in document.procedures)
            or (path.suffix.lower() == ".hdpl" and library is None)
            or (path.suffix.lower() == ".hdvp" and len(document.procedures) != 1)):
        entry["reason"] = "semantic_warnings"
        return entry
    variables: list[str] = []
    elements = document.root.findall("procedure")
    for item, element in zip(document.procedures, elements, strict=True):
        stats, names = _procedure_stats(item, has_docu=element.find("docu") is not None)
        if not compact:
            stats["variables"] = names
        entry["procedures"].append(stats)
        variables.extend(names)
    entry.update(status="ok", proc_prefixes_top=_top([item.name for item in document.procedures]),
                 var_prefixes_top=_top(variables))
    return entry


def scan(path: Path, *, max_files: int = 200, include_skipped_dirs: bool = False,
         compact: bool = True) -> dict[str, Any]:
    if max_files < 1:
        raise ValueError("--max-files 须为正整数")
    root = path.expanduser().resolve(strict=True)
    if root.is_file():
        if root.suffix.lower() not in _SUFFIXES:
            raise ValueError("请选择 .hdev、.hdpl 或 .hdvp 文件")
        candidates = [root]
        base = root.parent
    elif root.is_dir():
        base = root
        candidates = []
        for current, dirs, file_names in os.walk(root, followlinks=False):
            current_path = Path(current)
            dirs[:] = sorted(
                name for name in dirs
                if (include_skipped_dirs or name not in _SKIPPED_DIRS)
                and not is_reparse_point(current_path / name)
            )
            candidates.extend(
                current_path / name for name in sorted(file_names)
                if Path(name).suffix.lower() in _SUFFIXES
            )
    else:
        raise ValueError("扫描路径须为普通文件或目录")
    candidates = sorted(candidates, key=lambda item: item.relative_to(base).as_posix())
    file_reports: list[dict[str, Any]] = [
        _scan_file(candidate, candidate.relative_to(base).as_posix(),
                   limited=index >= max_files, compact=compact)
        for index, candidate in enumerate(candidates)
    ]
    skipped = [
        {"relative_path": item["relative_path"], "reason": item["reason"]}
        for item in file_reports if item["status"] != "ok"
    ]
    return {
        "schema_version": 1, "root": str(root),
        "totals": {
            "files": len(file_reports), "ok": sum(item["status"] == "ok" for item in file_reports),
            "skipped": len(skipped),
            "error": sum(item["status"] == "error" for item in file_reports),
            "procedures": sum(len(item["procedures"]) for item in file_reports),
        },
        "heuristic": True, "files": file_reports, "skipped": skipped,
        "compact": compact,
    }


def style_home() -> Path:
    override = os.environ.get("HALCON_MCP_STYLE_HOME")
    return Path(override).expanduser() if override else Path.home() / ".halcon-mcp" / "style"


def list_profiles() -> list[dict[str, Any]]:
    root = style_home()
    if not root.is_dir():
        raise FileNotFoundError(f"风格库目录不存在: {root}")
    profiles = []
    for metadata_file in sorted(
        root.glob("*/metadata.json"),
        key=lambda item: (item.parent.name.casefold(), item.parent.name),
    ):
        if is_reparse_point(metadata_file) or is_reparse_point(metadata_file.parent):
            raise ValueError(f"拒绝读取风格库重解析路径: {metadata_file}")
        try:
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取 profile metadata: {metadata_file}") from exc
        if not isinstance(metadata, dict):
            raise ValueError(f"profile metadata 须为 JSON 对象: {metadata_file}")
        profiles.append({
            "name": metadata.get("name", metadata_file.parent.name),
            "version": metadata.get("version"), "updated_at": metadata.get("updated_at"),
            "source_summary": metadata.get("source_summary"), "path": str(metadata_file.parent),
        })
    return profiles


def _profile_file(profile: Path, raw_path: str) -> tuple[str, Path]:
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError("metadata.json files 含空文件路径")
    normalized = raw_path.replace("\\", "/")
    windows = PureWindowsPath(normalized)
    parts = normalized.split("/")
    if (windows.is_absolute() or windows.drive or any(part in ("", ".", "..") for part in parts)
            or Path(normalized).is_absolute()):
        raise ValueError(f"metadata.json files 路径必须是 profile 下的相对路径: {raw_path!r}")
    target = profile.joinpath(*parts)
    current = profile
    for part in parts:
        current = current / part
        if is_reparse_point(current):
            raise ValueError(f"拒绝 profile 重解析路径: {raw_path!r}")
    return "/".join(parts), target


def _verify_profile(profile: Path) -> dict[str, Any]:
    for current, dirs, files in os.walk(profile, followlinks=False):
        current_path = Path(current)
        if is_reparse_point(current_path):
            raise ValueError(f"拒绝 profile 重解析路径: {current_path}")
        for name in dirs + files:
            if is_reparse_point(current_path / name):
                raise ValueError(f"拒绝 profile 重解析路径: {current_path / name}")
    metadata_file = profile / "metadata.json"
    if not metadata_file.is_file() or is_reparse_point(metadata_file):
        raise ValueError("profile 缺少普通 metadata.json 文件")
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("schema_version") != 1:
        raise ValueError("metadata.json schema_version 须为 1")
    if not isinstance(metadata.get("files"), dict):
        raise ValueError("metadata.json 缺少 files 哈希映射")
    files = metadata["files"]
    if _MAIN_DOCUMENT not in {str(name).replace("\\", "/") for name in files}:
        raise ValueError(f"metadata.json files 须包含主文档 {_MAIN_DOCUMENT}")
    for raw_path, expected in files.items():
        relative, target = _profile_file(profile, raw_path)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            raise ValueError(f"无效 SHA-256: {relative}")
        if not target.is_file():
            raise ValueError(f"profile 文件缺失: {relative}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual.lower() != expected.lower():
            raise ValueError(f"SHA-256 不符: {relative}")
    return metadata


def use_profile(name: str, dest: Path, *, force: bool = False) -> Path:
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)
            or ".." in name or "/" in name or "\\" in name or Path(name).is_absolute()
            or PureWindowsPath(name).drive):
        raise ValueError(f"非法 profile slug: {name!r}")
    library = style_home()
    if not library.is_dir():
        raise FileNotFoundError(f"风格库目录不存在: {library}")
    profile = library / name
    if is_reparse_point(profile) or not profile.is_dir():
        raise FileNotFoundError(f"风格 profile 不存在或路径无效: {profile}")
    _verify_profile(profile)
    destination = dest.expanduser().resolve() / "halcon-mcp"
    if is_reparse_point(destination):
        raise ValueError(f"拒绝覆盖重解析路径: {destination}")
    if destination.exists() and not force:
        raise FileExistsError(f"目标已存在: {destination}（使用 --force 覆盖）")
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".halcon-mcp-style-", dir=destination.parent))
    backup: Path | None = None
    try:
        shutil.copytree(profile, stage / "profile", dirs_exist_ok=True)
        staged = stage / "profile"
        _verify_profile(staged)
        if destination.exists():
            backup = destination.with_name(destination.name + ".bak")
            if backup.exists():
                raise FileExistsError(f"备份已存在，拒绝覆盖: {backup}")
            destination.rename(backup)
        try:
            staged.rename(destination)
        except OSError:
            if backup is not None and backup.exists() and not destination.exists():
                backup.rename(destination)
                backup = None
            raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return destination
