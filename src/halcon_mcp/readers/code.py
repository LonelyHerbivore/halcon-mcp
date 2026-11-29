"""Runtime/CLI 共用的只读纯代码视图。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceError, parse_source

PASSWORD_DISCLOSURE = (
    "请用户提供本次授权密码；密码可能被对话、终端执行记录及本机进程列表看到。"
    "工具回执省略密码，产品不另存密码；临时明文须在提交或取消时清理。"
)


def error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "kind": code, "message": message}}


def _bounded(result: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")) > 256 * 1024:
        return error("response_too_large", "响应超过 256 KiB，请缩小 limit 或选择更小的源码")
    return result


_RESPONSE_DETAILS = ("compact", "full")


def read_code(
    path: str,
    *,
    procedure: str | None = None,
    start_line: int = 1,
    limit: int = 100,
    search: str | None = None,
    expected_sha256: str | None = None,
    allowed_roots: tuple[Path, ...] = (),
    detail: str = "compact",
) -> dict[str, Any]:
    from halcon_mcp.security.paths import UnsafePathError, validate_child_path

    if not isinstance(detail, str) or detail not in _RESPONSE_DETAILS:
        return error("invalid_argument", f"detail 必须是 {'/'.join(_RESPONSE_DETAILS)}: {detail!r}")
    if (not isinstance(path, str) or not path.strip() or len(path) > 4096
            or type(start_line) is not int or start_line < 1
            or type(limit) is not int or not 1 <= limit <= 500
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
    matches = [line for line in selected.lines
               if line.body_line >= start_line and (search is None or search in line.text)]
    page = matches[:limit]
    truncated = len(matches) > len(page)
    warnings = list(document.semantic_warnings)
    if target.suffix.lower() == ".hdpl" and document.root.find("library") is None:
        warnings.append(".hdpl 缺少原生库标记")
    if any(item.documentation["incomplete_semantic_view"] for item in document.procedures):
        warnings.append("文档含未可靠投影的格式；其状态在 documentation 中披露")
    result = {
        "ok": True,
        "file_sha256": document.file_sha256,
        "procedure": selected.name,
        "procedures": [{"name": item.name, "interface": item.interface,
                        "parameters": list(item.parameters), "visibility": item.visibility,
                        "documentation": item.documentation, "locked": item.locked,
                        "incomplete_semantic_view": bool(item.semantic_warnings)
                        or item.documentation["incomplete_semantic_view"],
                        "semantic_warnings": list(item.semantic_warnings),
                        "total_lines": len(item.lines)} for item in document.procedures],
        "kind": "hdpl" if document.root.find("library") is not None else target.suffix.lower()[1:],
        "locked": selected.locked,
        "body_line_scheme": "procedure_body_node_index",
        "lines": [{"procedure": selected.name, "body_line": line.body_line,
                   "kind": line.kind, "text": line.text} for line in page],
        "total_lines": len(selected.lines),
        "returned": len(page),
        "truncated": truncated,
        "next_line": page[-1].body_line + 1 if truncated else None,
        "incomplete_semantic_view": bool(warnings),
        "semantic_warnings": warnings,
    }
    return _bounded(result)
