"""从纯 HDevelop 源码创建文件；复用 M7 序列化与 Runtime 路径策略。"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from halcon_mcp.config import load_config
from halcon_mcp.readers.cleanup import cleanup_source_paths
from halcon_mcp.readers.edit import MAX_SOURCE_BYTES, _document_markup, _run_validator
from halcon_mcp.readers.source import SourceError, parse_source
from halcon_mcp.security.paths import UnsafePathError, validate_child_path
from halcon_mcp.writers.hdevelop import (
    HDevelopWriteError,
    ProcedureSpec,
    procedure_from_code,
    render,
    resolve_halcon_version,
)


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "kind": code, "message": message}, **extra}


class _SourceTooLarge(ValueError):
    pass


class _InvalidArgument(ValueError):
    pass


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


def _procedure(path: Path, name: str | None, parameters: Any, code: str) -> ProcedureSpec:
    if path.suffix.lower() == ".hdev":
        if name not in (None, "main") or parameters is not None:
            raise _InvalidArgument(".hdev 使用无接口的 main；库接口请使用 .hdvp")
        name = "main"
    elif not isinstance(name, str) or name == "main" or name != path.stem:
        raise _InvalidArgument(".hdvp 须显式提供与文件主名一致、且异于 main 的 procedure")
    return procedure_from_code(name, code, parameters)


def _library_metadata(candidate: bytes, definitions: list[dict[str, Any]]) -> bytes:
    from halcon_mcp.readers.source import parse_source

    document = parse_source(candidate)
    by_name = {item["name"]: item for item in definitions}
    patches: list[tuple[int, int, bytes]] = []
    for element in document.root.findall("procedure"):
        definition = by_name[element.get("name", "")]
        start, opening_end, _closing, _end = document.element_spans[id(element)]
        if definition["visibility"] == "private":
            opening = candidate[start:opening_end]
            patches.append((start, opening_end, opening[:-1] + b' access="local">'))
        documentation = definition.get("documentation")
        if documentation is not None:
            if isinstance(documentation, str):
                documentation = {
                    "fields": [{"field": "short", "text": documentation}],
                    "parameters": [
                        {"name": parameter["name"], "fields": []}
                        for parameter in definition.get("parameters", []) or []
                    ],
                }
            docu = element.find("docu")
            if docu is None:
                raise HDevelopWriteError(f"Procedure 缺少 docu 节点: {definition['name']}")
            docu_start, _docu_open, _docu_close, docu_end = document.element_spans[id(docu)]
            try:
                markup = _document_markup(definition["name"], documentation).encode("utf-8")
            except ValueError as exc:
                raise _InvalidArgument(str(exc)) from exc
            patches.append((docu_start, docu_end, markup))
    result = candidate
    for start, end, replacement in sorted(patches, key=lambda patch: patch[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def _specifications(
    path: Path,
    code: str | None,
    procedure: str | None,
    parameters: Any,
    procedures: Any,
) -> tuple[tuple[ProcedureSpec, ...], list[dict[str, Any]], bool]:
    suffix = path.suffix.lower()
    if code is not None and procedures is not None:
        raise _InvalidArgument("code 与 procedures 不能同时提供")
    if suffix in (".hdev", ".hdvp"):
        if procedures is not None:
            raise _InvalidArgument(f"{suffix} 不支持 procedures 参数")
        if not isinstance(code, str):
            raise _InvalidArgument("code 须为字符串")
        if not code.strip():
            raise HDevelopWriteError("code 不能为空")
        if len(code.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise _SourceTooLarge("源码超过 4 MiB 写入限额")
        if suffix == ".hdev" and (procedure is not None or parameters is not None):
            raise _InvalidArgument(".hdev 仅接受 code，入口固定为 main")
        if suffix == ".hdvp":
            if not isinstance(procedure, str):
                raise _InvalidArgument(".hdvp 须提供 procedure 字符串")
            ProcedureSpec(procedure)
            if procedure == "main":
                raise HDevelopWriteError(".hdvp Procedure 名不能是 main")
            if procedure != path.stem:
                raise _InvalidArgument(".hdvp procedure 须与文件主名一致")
            try:
                procedure_from_code(procedure, "", parameters)
            except HDevelopWriteError as exc:
                raise _InvalidArgument(str(exc)) from exc
        spec = _procedure(path, procedure, parameters, code)
        definition = {"name": spec.name, "code": code, "parameters": parameters}
        return (spec,), [definition], False
    if suffix != ".hdpl":
        raise _InvalidArgument("请选择 .hdev、.hdvp 或 .hdpl 文件")
    if code is not None or procedure is not None or parameters is not None:
        raise _InvalidArgument(".hdpl 仅接受 procedures，须省略 code、procedure 和 parameters")
    if not isinstance(procedures, list) or not procedures:
        raise _InvalidArgument(".hdpl 须提供至少一个 Procedure")

    specs: list[ProcedureSpec] = []
    definitions: list[dict[str, Any]] = []
    total_code_bytes = 0
    allowed = {"name", "code", "parameters", "visibility", "documentation"}
    for item in procedures:
        if not isinstance(item, dict) or set(item) - allowed:
            raise _InvalidArgument("Procedure 字段仅支持 name/code/parameters/visibility/documentation")
        if not isinstance(item.get("name"), str) or not isinstance(item.get("code"), str):
            raise _InvalidArgument("每个 Procedure 都须提供字符串 name 和 code")
        name, body = item["name"], item["code"]
        if name == "main":
            raise HDevelopWriteError(".hdpl Procedure 名不能是 main")
        ProcedureSpec(name)
        if not body.strip():
            raise HDevelopWriteError(f"Procedure {name!r} 的 code 不能为空")
        visibility = item.get("visibility", "public")
        if visibility not in ("public", "private"):
            raise _InvalidArgument("visibility 须为 public 或 private")
        documentation = item.get("documentation")
        if documentation is not None and not isinstance(documentation, (str, dict)):
            raise _InvalidArgument("documentation 须为字符串或 fields/parameters 结构")
        try:
            procedure_from_code(name, "", item.get("parameters"))
        except HDevelopWriteError as exc:
            raise _InvalidArgument(str(exc)) from exc
        total_code_bytes += len(body.encode("utf-8"))
        if total_code_bytes > MAX_SOURCE_BYTES:
            raise _SourceTooLarge("源码超过 4 MiB 写入限额")
        spec = procedure_from_code(name, body, item.get("parameters"))
        specs.append(spec)
        definitions.append({**item, "name": name, "code": body, "visibility": visibility})
    return tuple(specs), definitions, True


def _library_preview(document: Any, definitions: list[dict[str, Any]]) -> dict[str, Any]:
    definitions_by_name = {item["name"]: item for item in definitions}
    remaining = 8000
    previews = []
    for item in document.procedures:
        definition = definitions_by_name[item.name]
        code = definition["code"]
        excerpt = code[: min(2000, remaining)]
        remaining -= len(excerpt)
        interface = {key: value for key, value in item.interface.items() if value}
        previews.append({
            "name": item.name,
            "interface": interface,
            "body_lines": len(item.lines),
            "code": excerpt,
            "truncated": len(excerpt) < len(code),
        })
    return {"procedures": previews, "truncated": any(item["truncated"] for item in previews)}


_RESPONSE_DETAILS = ("compact", "full")


def create_hdevelop_source(
    path: str,
    code: str | None,
    *,
    procedure: str | None = None,
    parameters: list[dict[str, Any]] | None = None,
    procedures: list[dict[str, Any]] | None = None,
    dry_run: bool = False,
    allowed_roots: tuple[Path, ...] = (),
    validator: Any = None,
    home: Path | None = None,
    halcon_version: str | None = None,
    detail: str = "compact",
) -> dict[str, Any]:
    """先校验候选，再以硬链接原子发布；已有目标始终保留。"""
    if not isinstance(detail, str) or detail not in _RESPONSE_DETAILS:
        return _error("invalid_argument", f"detail 必须是 {'/'.join(_RESPONSE_DETAILS)}: {detail!r}")
    if not isinstance(path, str) or not path.strip() or len(path) > 4096 or type(dry_run) is not bool:
        return _error("invalid_argument", "创建须提供 path 与布尔 dry_run")
    try:
        target = _guard(allowed_roots, Path(path).expanduser(), home)
    except (OSError, ValueError, UnsafePathError):
        return _error("path_not_allowed", "无法访问目标路径；请检查当前 Windows 用户权限")
    if target.suffix.lower() not in (".hdev", ".hdvp", ".hdpl"):
        return _error("invalid_argument", "请选择 .hdev、.hdvp 或 .hdpl 文件")
    if target.exists():
        return _error("target_exists", "目标已存在，请另选路径")
    try:
        specs, definitions, is_library = _specifications(
            target, code, procedure, parameters, procedures,
        )
        version = resolve_halcon_version(halcon_version, home=home)
        candidate = render(
            specs, halcon_version=version, preserve_source=True, library=is_library, home=home
        ).encode("utf-8")
        if is_library:
            candidate = _library_metadata(candidate, definitions)
        if len(candidate) > MAX_SOURCE_BYTES:
            return _error("source_too_large", "生成文件超过 4 MiB 写入限额")
        document = parse_source(candidate)
        if document.semantic_warnings:
            return _error("unsupported_semantics", "候选含尚未可靠解释的语义", semantic_warnings=list(document.semantic_warnings))
    except _SourceTooLarge as exc:
        return _error("source_too_large", str(exc))
    except _InvalidArgument as exc:
        return _error("invalid_argument", str(exc))
    except HDevelopWriteError as exc:
        code = "halcon_version_unavailable" if "版本" in str(exc) or "配置" in str(exc) else "invalid_source"
        return _error(code, str(exc), location=exc.location)
    except SourceError as exc:
        return _error("structural_validation_failed", str(exc))
    except (UnicodeError, ValueError) as exc:
        return _error("invalid_source", str(exc))
    candidate_sha = hashlib.sha256(candidate).hexdigest()
    validation: dict[str, Any] = {
        "status": "UNVERIFIED", "validation_level": "structure", "executed": False,
        "note": "已完成 XML 结构校验；尚未进行 HALCON 非执行加载或算法执行。",
    }
    if is_library:
        preview = _library_preview(document, definitions)
    else:
        assert isinstance(code, str)
        preview = {"code": code[:8000], "truncated": len(code) > 8000}
    result: dict[str, Any] = {
        "ok": True, "mode": "create", "path": str(target), "dry_run": dry_run,
        "committed": False, "created": False, "new_file_sha256": candidate_sha,
        "predicted_sha256": candidate_sha, "validation": validation,
        "procedures": [{"name": item.name, "interface": item.interface,
                        "body_lines": len(item.lines)} for item in document.procedures],
        "preview": preview,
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
            elif target.suffix.lower() == ".hdpl":
                validation["scope"] = "library_import_only"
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
