"""从纯 HDevelop 源码创建文件；复用 M7 序列化与 Runtime 路径策略。"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from halcon_mcp.config import load_config
from halcon_mcp.readers.cleanup import cleanup_source_paths
from halcon_mcp.readers.edit import MAX_SOURCE_BYTES, _run_validator
from halcon_mcp.readers.source import SourceError, parse_source
from halcon_mcp.security.paths import UnsafePathError, validate_child_path
from halcon_mcp.writers.hdevelop import (
    BodyItem,
    HDevelopWriteError,
    Parameter,
    ProcedureSpec,
    render,
)


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "kind": code, "message": message}, **extra}


def _guard(allowed_roots: tuple[Path, ...], path: Path, home: Path | None) -> Path:
    # 全局 Runtime MCP 不配置白名单时，直接由当前 Windows 用户权限决定访问能力。
    # 显式传入旧版 allow-root 的调用方仍保留原有兼容行为。
    if not allowed_roots:
        return Path(os.path.abspath(path))
    target = validate_child_path(allowed_roots, path, require_file=False)
    configured = load_config(home)
    protected = [configured.halcon_root, configured.examples_root]
    protected.extend(Path(value) for key in ("HALCONROOT", "HALCONEXAMPLES", "HALCONIMAGES")
                     if (value := os.environ.get(key)))
    for root in protected:
        if root is not None and target.is_relative_to(root.expanduser().resolve()):
            raise UnsafePathError("官方 HALCON 安装与示例目录为只读资源")
    return target


def _body(code: str) -> tuple[BodyItem, ...]:
    items: list[BodyItem] = []
    for number, line in enumerate(code.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        location = f"code 第 {number} 行"
        if not line.strip() or line.lstrip().startswith("*"):
            items.append(BodyItem("comment", line))
            continue
        quote: str | None = None
        brackets: list[str] = []
        escaped = False
        for char in line:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif quote:
                if char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char in "([":
                brackets.append(char)
            elif char in ")]" and (not brackets or brackets.pop() != {")": "(", "]": "["}[char]):
                raise HDevelopWriteError("括号未配对", location=location)
        # |Tuple| 可在行尾闭合长度表达式；其语义留给 HDevEngine 加载验证。
        if quote or brackets or escaped or line.rstrip().endswith((":=", ",", "\\", "+", "-", "*", "/", "=", "<", ">", "&")):
            raise HDevelopWriteError("请将完整语句写在同一物理行；多行或续行结构暂未支持", location=location)
        if line.lstrip().startswith("<") or re.match(r"\s*(?:procedure|endproc)\b", line):
            raise HDevelopWriteError("code 只接受单个 Procedure 的纯 HDevelop body", location=location)
        items.append(BodyItem("statement", line))
    return tuple(items)


def _procedure(path: Path, name: str | None, parameters: Any, code: str) -> ProcedureSpec:
    if path.suffix.lower() == ".hdev":
        if name not in (None, "main") or parameters is not None:
            raise HDevelopWriteError(".hdev 使用无接口的 main；库接口请使用 .hdvp")
        name = "main"
    elif not isinstance(name, str) or name == "main" or name != path.stem:
        raise HDevelopWriteError(".hdvp 须显式提供与文件主名一致、且异于 main 的 procedure")
    if parameters is not None and (not isinstance(parameters, list) or len(parameters) > 200):
        raise HDevelopWriteError("parameters 须为最多 200 项的接口列表")
    parsed: list[Parameter] = []
    for item in parameters or []:
        if not isinstance(item, dict) or set(item) - {"name", "base_type", "direction", "dimension"}:
            raise HDevelopWriteError("接口字段支持 name/base_type/direction/dimension")
        if not isinstance(item.get("name"), str):
            raise HDevelopWriteError("接口须提供字符串 name")
        if type(item.get("dimension", 0)) is not int:
            raise HDevelopWriteError("dimension 须为整数")
        if not isinstance(item.get("base_type", "ctrl"), str) or not isinstance(item.get("direction", "in"), str):
            raise HDevelopWriteError("base_type 与 direction 须为字符串")
        parsed.append(Parameter(**item))
    return ProcedureSpec(name=name, parameters=tuple(parsed), body=_body(code))


def create_hdevelop_source(
    path: str,
    code: str | None,
    *,
    procedure: str | None = None,
    parameters: list[dict[str, Any]] | None = None,
    dry_run: bool = False,
    allowed_roots: tuple[Path, ...] = (),
    validator: Any = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """先校验候选，再以硬链接原子发布；已有目标始终保留。"""
    if (not isinstance(path, str) or not path.strip() or len(path) > 4096
            or not isinstance(code, str) or type(dry_run) is not bool):
        return _error("invalid_argument", "创建须提供 path 与字符串 code，以及布尔 dry_run")
    try:
        if len(code.encode("utf-8")) > MAX_SOURCE_BYTES:
            return _error("source_too_large", "源码超过 4 MiB 写入限额")
        target = _guard(allowed_roots, Path(path).expanduser(), home)
    except (OSError, ValueError, UnsafePathError):
        return _error("path_not_allowed", "无法访问目标路径；请检查当前 Windows 用户权限")
    if target.suffix.lower() not in (".hdev", ".hdvp"):
        return _error("invalid_argument", "请选择 .hdev 或 .hdvp 文件")
    if target.exists():
        return _error("target_exists", "目标已存在，请另选路径")
    try:
        spec = _procedure(target, procedure, parameters, code)
        candidate = render((spec,), preserve_source=True).encode("utf-8")
        if len(candidate) > MAX_SOURCE_BYTES:
            return _error("source_too_large", "生成文件超过 4 MiB 写入限额")
        document = parse_source(candidate)
        if document.semantic_warnings:
            return _error("unsupported_semantics", "候选含尚未可靠解释的语义", semantic_warnings=list(document.semantic_warnings))
    except HDevelopWriteError as exc:
        return _error("invalid_source", str(exc), location=exc.location)
    except (SourceError, UnicodeError) as exc:
        return _error("structural_validation_failed", str(exc))
    candidate_sha = hashlib.sha256(candidate).hexdigest()
    validation: dict[str, Any] = {
        "status": "UNVERIFIED", "validation_level": "structure", "executed": False,
        "note": "已完成 XML 结构校验；尚未进行 HALCON 非执行加载或算法执行。",
    }
    result: dict[str, Any] = {
        "ok": True, "mode": "create", "path": str(target), "dry_run": dry_run,
        "committed": False, "created": False, "new_file_sha256": candidate_sha,
        "predicted_sha256": candidate_sha, "validation": validation,
        "procedures": [{"name": item.name, "interface": item.interface,
                        "body_lines": len(item.lines)} for item in document.procedures],
        "preview": {"code": code[:8000], "truncated": len(code) > 8000},
    }
    if dry_run:
        return result
    return _commit(target, candidate, result, allowed_roots, validator, home)


def _commit(
    target: Path, candidate: bytes, result: dict[str, Any],
    allowed_roots: tuple[Path, ...], validator: Any, home: Path | None,
) -> dict[str, Any]:
    temporary: Path | None = None
    created_parents: list[Path] = []
    committed = False
    try:
        missing: list[Path] = []
        parent = target.parent
        while not parent.exists():
            missing.append(parent)
            parent = parent.parent
        for parent in reversed(missing):
            _guard(allowed_roots, target, home)
            try:
                parent.mkdir()
                created_parents.append(parent)
            except FileExistsError:
                pass
        _guard(allowed_roots, target, home)
        temporary = Path(tempfile.mkdtemp(prefix=".hdevelop-create-", dir=target.parent))
        staged = temporary / target.name
        with staged.open("xb") as handle:
            handle.write(candidate)
            handle.flush()
            os.fsync(handle.fileno())
        if validator is not None:
            validation, failure = _run_validator(validator, staged)
            validation.setdefault("validation_level", "hdevengine_load")
            validation.setdefault("executed", False)
            validation["candidate_sha256"] = result["new_file_sha256"]
            if target.suffix.lower() == ".hdvp":
                validation["scope"] = "external_procedure_import_only"
                validation["body_verified"] = False
            result["validation"] = validation
            if failure is not None or not validation.get("ok", False):
                result = _error("validation_failed", failure or "候选源码未通过非执行加载校验",
                                validation=validation, new_file_sha256=result["new_file_sha256"])
                return result
        _guard(allowed_roots, target, home)
        # 同卷硬链接一次性发布完整文件；目标若被并发创建，link 原子失败并保留原文件。
        os.link(staged, target)
        committed = True
        result.update(committed=True, created=True, file_sha256=result["new_file_sha256"])
        return result
    except FileExistsError:
        result = _error("target_exists", "目标已被其他创建者写入，请重新读取")
        return result
    except (UnsafePathError, ValueError) as exc:
        result = _error("path_not_allowed", str(exc))
        return result
    except OSError as exc:
        result = _error("write_failed", f"创建失败，目标未覆盖: {type(exc).__name__}: {exc}")
        return result
    finally:
        paths = [(temporary, "tree")] if temporary is not None else []
        if not committed:
            paths.extend((parent, "directory") for parent in reversed(created_parents))
        cleanup_source_paths(paths, result, committed=committed)
