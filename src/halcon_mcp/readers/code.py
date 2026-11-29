"""Runtime/CLI 共用的只读纯代码视图。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceError, SourceLine, SourceProcedure, parse_source

PASSWORD_DISCLOSURE = (
    "请用户提供本次授权密码；密码可能被对话、终端执行记录及本机进程列表看到。"
    "工具回执省略密码，产品不另存密码；临时明文须在提交或取消时清理。"
)

_RESPONSE_DETAILS = ("compact", "full")

CODE_FORMAT_TEXT = "text"
CODE_FORMAT_JSON = "json"
CODE_FORMATS = (CODE_FORMAT_TEXT, CODE_FORMAT_JSON)
COMPACT_LINE_FORMAT = "<body_line>:<l|c>|<text>"

MAX_LIMIT = 1000
ADAPTIVE_MAX_LINES_TEXT = 1000
ADAPTIVE_MAX_LINES_JSON = 500
ADAPTIVE_MAX_BYTES = 128 * 1024
_MAX_RESPONSE_BYTES = 256 * 1024


def error(
    code: str,
    message: str,
    *,
    field: str | None = None,
    expected: Any = None,
    actual: Any = None,
    has_actual: bool = False,
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "kind": code, "message": message}
    if field is not None:
        err["field"] = field
    if expected is not None:
        err["expected"] = expected
    if has_actual:
        err["actual"] = actual
    return {"ok": False, "error": err}


def _dumps(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)


def _utf8_len(result: dict[str, Any]) -> int:
    return len(_dumps(result).encode("utf-8"))


def _bounded(result: dict[str, Any]) -> dict[str, Any]:
    if _utf8_len(result) > _MAX_RESPONSE_BYTES:
        return error("response_too_large", "响应超过 256 KiB，请缩小 limit 或选择更小的源码")
    return result


def format_compact_line(line: SourceLine) -> str:
    """将单行源码投影为紧凑行文本：``<body_line>:<l|c>|<text>``。

    ``l`` 表示语句节点（``<l>``），``c`` 表示注释节点（``<c>``）；
    首个 ``|`` 之后原样保留 ``line.text``（含前导缩进与空行）。
    """
    tag = "c" if line.kind == "comment" else "l"
    return f"{line.body_line}:{tag}|{line.text}"


def _procedure_entry(item: SourceProcedure, *, compact: bool) -> dict[str, Any]:
    incomplete = bool(item.semantic_warnings) or bool(
        item.documentation["incomplete_semantic_view"]
    )
    if not compact:
        return {
            "name": item.name,
            "interface": item.interface,
            "parameters": list(item.parameters),
            "visibility": item.visibility,
            "documentation": item.documentation,
            "locked": item.locked,
            "incomplete_semantic_view": incomplete,
            "semantic_warnings": list(item.semantic_warnings),
            "total_lines": len(item.lines),
        }
    entry: dict[str, Any] = {
        "name": item.name,
        "visibility": item.visibility,
        "locked": item.locked,
        "total_lines": len(item.lines),
    }
    non_empty_interface = {key: value for key, value in item.interface.items() if value}
    if non_empty_interface:
        entry["interface"] = non_empty_interface
    if item.parameters:
        entry["parameters"] = list(item.parameters)
    if (
        item.documentation["fields"]
        or item.documentation["parameters"]
        or item.documentation["incomplete_semantic_view"]
    ):
        entry["documentation"] = item.documentation
    if incomplete:
        entry["incomplete_semantic_view"] = True
    if item.semantic_warnings:
        entry["semantic_warnings"] = list(item.semantic_warnings)
    return entry


def _build_result(
    *,
    file_sha256: str,
    selected: SourceProcedure,
    procedures_meta: list[dict[str, Any]],
    kind: str,
    page: list[SourceLine],
    truncated: bool,
    warnings: list[str],
    effective_format: str,
) -> dict[str, Any]:
    next_line = page[-1].body_line + 1 if truncated and page else None
    if effective_format == CODE_FORMAT_JSON:
        return {
            "ok": True,
            "file_sha256": file_sha256,
            "procedure": selected.name,
            "procedures": procedures_meta,
            "kind": kind,
            "locked": selected.locked,
            "body_line_scheme": "procedure_body_node_index",
            "lines": [
                {
                    "procedure": selected.name,
                    "body_line": line.body_line,
                    "kind": line.kind,
                    "text": line.text,
                }
                for line in page
            ],
            "total_lines": len(selected.lines),
            "returned": len(page),
            "truncated": truncated,
            "next_line": next_line,
            "incomplete_semantic_view": bool(warnings),
            "semantic_warnings": warnings,
        }
    return {
        "ok": True,
        "file_sha256": file_sha256,
        "procedure": selected.name,
        "procedures": procedures_meta,
        "kind": kind,
        "locked": selected.locked,
        "body_line_scheme": "procedure_body_node_index",
        "format": CODE_FORMAT_TEXT,
        "line_format": COMPACT_LINE_FORMAT,
        "code": "\n".join(format_compact_line(line) for line in page),
        "total_lines": len(selected.lines),
        "returned": len(page),
        "truncated": truncated,
        "next_line": next_line,
        "incomplete_semantic_view": bool(warnings),
        "semantic_warnings": warnings,
    }


def _select_adaptive_page(
    *,
    matches: list[SourceLine],
    file_sha256: str,
    selected: SourceProcedure,
    procedures_meta: list[dict[str, Any]],
    kind: str,
    warnings: list[str],
    effective_format: str,
) -> list[SourceLine]:
    max_lines = (
        ADAPTIVE_MAX_LINES_TEXT
        if effective_format == CODE_FORMAT_TEXT
        else ADAPTIVE_MAX_LINES_JSON
    )
    candidate = matches[:max_lines]
    if not candidate:
        return []
    skeleton = _build_result(
        file_sha256=file_sha256,
        selected=selected,
        procedures_meta=procedures_meta,
        kind=kind,
        page=[],
        truncated=len(matches) > len(candidate),
        warnings=warnings,
        effective_format=effective_format,
    )
    running = _utf8_len(skeleton) + 32
    page: list[SourceLine] = []
    for index, line in enumerate(candidate):
        if effective_format == CODE_FORMAT_TEXT:
            encoded = json.dumps(
                format_compact_line(line), ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
            delta = (len(encoded) - 2) + (2 if index > 0 else 0)
        else:
            item = {
                "procedure": selected.name,
                "body_line": line.body_line,
                "kind": line.kind,
                "text": line.text,
            }
            encoded = json.dumps(
                item, ensure_ascii=False, indent=2, allow_nan=False
            ).encode("utf-8")
            delta = len(encoded) + 4 * 6 + 2
        if page and running + delta > ADAPTIVE_MAX_BYTES:
            break
        page.append(line)
        running += delta
    while len(page) > 1:
        trial = _build_result(
            file_sha256=file_sha256,
            selected=selected,
            procedures_meta=procedures_meta,
            kind=kind,
            page=page,
            truncated=len(matches) > len(page),
            warnings=warnings,
            effective_format=effective_format,
        )
        if _utf8_len(trial) <= ADAPTIVE_MAX_BYTES:
            break
        page.pop()
    return page


def read_code(
    path: str,
    *,
    procedure: str | None = None,
    start_line: int = 1,
    limit: int | None = None,
    search: str | None = None,
    expected_sha256: str | None = None,
    allowed_roots: tuple[Path, ...] = (),
    detail: str = "compact",
    format: str | None = None,
) -> dict[str, Any]:
    from halcon_mcp.security.paths import UnsafePathError, validate_child_path

    if not isinstance(detail, str) or detail not in _RESPONSE_DETAILS:
        return error(
            "invalid_argument",
            f"detail 必须是 {'/'.join(_RESPONSE_DETAILS)}: {detail!r}",
            field="detail",
            expected="/".join(_RESPONSE_DETAILS),
            actual=detail,
            has_actual=True,
        )
    if format is not None and (not isinstance(format, str) or format not in CODE_FORMATS):
        return error(
            "invalid_argument",
            f"format 必须是 {'/'.join(CODE_FORMATS)}: {format!r}",
            field="format",
            expected="/".join(CODE_FORMATS),
            actual=format,
            has_actual=True,
        )
    if (not isinstance(path, str) or not path.strip() or len(path) > 4096
            or type(start_line) is not int or start_line < 1
            or (limit is not None and (type(limit) is not int or not 1 <= limit <= MAX_LIMIT))
            or (procedure is not None and (not isinstance(procedure, str) or len(procedure) > 256))
            or (search is not None and (not isinstance(search, str) or len(search) > 1024))
            or (expected_sha256 is not None and (not isinstance(expected_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None))):
        return error("invalid_argument", "读取参数超出支持范围")
    try:
        source = Path(path).expanduser()
        target = (validate_child_path(allowed_roots, source) if allowed_roots
                  else Path(os.path.abspath(source)))
    except (OSError, ValueError, UnsafePathError):
        return error("path_not_allowed", "无法解析 HDevelop 源码路径")
    if not target.is_file():
        return error("source_unavailable", "HDevelop 源文件不存在或不是普通文件")
    if target.suffix.lower() not in (".hdev", ".hdvp", ".hdpl"):
        return error("invalid_argument", "请选择 .hdev、.hdvp 或 .hdpl 文件")
    if start_line > 1 and expected_sha256 is None:
        return error("version_required", "后续页面请携带首屏返回的 expected_sha256")
    try:
        with target.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            return error("source_too_large", "源码超过 4 MiB 读取限额")
    except OSError:
        return error("source_unavailable", "无法读取 HDevelop 源码")
    if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
        return error("file_changed", "源文件已变化，请从首屏重新读取")
    try:
        document = parse_source(raw)
    except SourceError:
        return error("source_unavailable", "无法读取 HDevelop 源码")
    candidates = [item for item in document.procedures if procedure is None or item.name == procedure]
    if not candidates or (procedure is not None and len(candidates) != 1):
        return error("procedure_not_found", "请选择唯一存在的 Procedure")
    selected = candidates[0]
    protected = [item.name for item in document.procedures if item.locked]
    if protected:
        return _bounded({
            **error("password_required", "源码受密码保护，请取得用户本次授权后使用 convert_hdevelop_source"),
            "file_sha256": document.file_sha256, "locked": True,
            "protection_scope": protected,
            "procedures": [{"name": item.name, "locked": item.locked,
                            "interface": item.interface} for item in document.procedures],
            "password_disclosure": PASSWORD_DISCLOSURE,
        })
    effective_format = (
        format if format is not None else (CODE_FORMAT_TEXT if detail == "compact" else CODE_FORMAT_JSON)
    )
    compact_meta = effective_format == CODE_FORMAT_TEXT and detail == "compact"
    procedures_meta = [_procedure_entry(item, compact=compact_meta) for item in document.procedures]
    warnings = list(document.semantic_warnings)
    if target.suffix.lower() == ".hdpl" and document.root.find("library") is None:
        warnings.append(".hdpl 缺少原生库标记")
    if any(item.documentation["incomplete_semantic_view"] for item in document.procedures):
        warnings.append("文档含未可靠投影的格式；其状态在 documentation 中披露")
    kind = "hdpl" if document.root.find("library") is not None else target.suffix.lower()[1:]
    matches = [line for line in selected.lines
               if line.body_line >= start_line and (search is None or search in line.text)]
    if limit is not None:
        page = matches[:limit]
    else:
        page = _select_adaptive_page(
            matches=matches,
            file_sha256=document.file_sha256,
            selected=selected,
            procedures_meta=procedures_meta,
            kind=kind,
            warnings=warnings,
            effective_format=effective_format,
        )
    truncated = len(matches) > len(page)
    result = _build_result(
        file_sha256=document.file_sha256,
        selected=selected,
        procedures_meta=procedures_meta,
        kind=kind,
        page=page,
        truncated=truncated,
        warnings=warnings,
        effective_format=effective_format,
    )
    return _bounded(result)
