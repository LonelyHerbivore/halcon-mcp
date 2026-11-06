"""HDevelop 源文件的精准、多编辑原子写入。"""

from __future__ import annotations

import codecs
import difflib
import hashlib
import os
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.parsers import expat
from xml.sax.saxutils import escape

from halcon_mcp.readers.source import SourceError, parse_source
from halcon_mcp.security.paths import UnsafePathError, validate_child_path

MAX_SOURCE_BYTES = 4 * 1024 * 1024
_MAX_EDITS = 200
_HEX_SHA = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class _Node:
    procedure: str
    body_line: int
    kind: str
    text: str
    start: int
    text_start: int
    text_end: int
    end: int
    indent: bytes


@dataclass(frozen=True)
class _Body:
    procedure: str
    content_start: int
    content_end: int
    indent: bytes


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": {"code": code, "kind": code, "message": message}}
    payload.update(extra)
    return payload


def _encoding(raw: bytes) -> str:
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    match = re.search(br"encoding\s*=\s*['\"]([^'\"]+)['\"]", raw[:512], re.I)
    name = match.group(1).decode("ascii", errors="ignore") if match else "utf-8"
    try:
        codecs.lookup(name)
    except LookupError as exc:
        raise SourceError(f"不支持的源码编码: {name}") from exc
    return name


def _gt(raw: bytes, index: int, encoding: str) -> int:
    marker = ">".encode(encoding.replace("-sig", ""))
    position = raw.find(marker, index)
    if position < 0:
        raise SourceError("XML 标签未闭合")
    return position + len(marker)


def _line_indent(raw: bytes, index: int) -> bytes:
    line_start = max(raw.rfind(b"\n", 0, index), raw.rfind(b"\r", 0, index)) + 1
    prefix = raw[line_start:index]
    return prefix if prefix.strip() == b"" else b""


def _scan_nodes(raw: bytes, document: Any, encoding: str) -> tuple[list[_Node], list[_Body]]:
    parser = expat.ParserCreate()
    stack: list[tuple[str, str | None]] = []
    nodes: list[dict[str, Any]] = []
    bodies: list[_Body] = []
    active: dict[int, dict[str, Any]] = {}
    body_stack: dict[int, dict[str, Any]] = {}

    def start(name: str, attrs: dict[str, str]) -> None:
        current = parser.CurrentByteIndex
        procedure = next((value for tag, value in reversed(stack) if tag == "procedure"), None)
        if name == "body" and procedure is not None:
            opening_end = _gt(raw, current, encoding)
            body_stack[len(stack)] = {
                "procedure": procedure,
                "content_start": opening_end,
                "indent": _line_indent(raw, current),
            }
        parent = stack[-1][0] if stack else None
        if parent == "body" and name in ("l", "c"):
            opening_end = _gt(raw, current, encoding)
            entry = {
                "procedure": procedure or "",
                "kind": "statement" if name == "l" else "comment",
                "start": current,
                "text_start": opening_end,
                "tag": name,
                "depth": len(stack),
            }
            active[len(stack)] = entry
        stack.append((name, attrs.get("name") if name == "procedure" else None))

    def end(name: str) -> None:
        current = parser.CurrentByteIndex
        depth = len(stack) - 1
        entry = active.pop(depth, None)
        if entry is not None and entry["tag"] == name:
            end = _gt(raw, current, encoding)
            nodes.append({**entry, "text_end": current, "end": end,
                          "indent": _line_indent(raw, entry["start"])})
        body = body_stack.pop(depth, None)
        if body is not None and name == "body":
            bodies.append(_Body(body["procedure"], body["content_start"], current,
                                _line_indent(raw, body["content_start"])))
        if stack:
            stack.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = lambda _text: None
    try:
        parser.Parse(raw, True)
    except expat.ExpatError as exc:
        raise SourceError("HDevelop 源码格式无效", (exc.lineno, exc.offset)) from exc
    expected = [
        (procedure.name, line.body_line, line.kind, line.text)
        for procedure in document.procedures
        for line in procedure.lines
    ]
    ordered = sorted(nodes, key=lambda item: item["start"])
    if len(ordered) != len(expected):
        raise SourceError("代码节点与源码模型不一致")
    result: list[_Node] = []
    for item, (procedure, body_line, kind, text) in zip(ordered, expected):
        result.append(_Node(procedure, body_line, kind, text, item["start"],
                            item["text_start"], item["text_end"], item["end"], item["indent"]))
    return result, sorted(bodies, key=lambda body: body.content_start)


def _node_markup(kind: str, text: str, encoding: str) -> bytes:
    if kind not in ("statement", "comment"):
        raise ValueError("kind 必须是 statement 或 comment")
    if "\r" in text or "\n" in text:
        raise ValueError("单个代码节点不能包含换行，请使用 new_lines")
    if kind == "statement" and not text.strip():
        raise ValueError("语句不能为空")
    if kind == "comment" and text.strip() and not text.lstrip().startswith("*"):
        raise ValueError("非空注释必须以 * 开头")
    tag = "l" if kind == "statement" else "c"
    return f"<{tag}>{escape(text)}</{tag}>".encode(encoding.replace("-sig", ""))


def _texts(edit: dict[str, Any]) -> list[str]:
    if "new_lines" in edit:
        values = edit["new_lines"]
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise ValueError("new_lines 必须是字符串数组")
        return list(values)
    value = edit.get("new_text", edit.get("text", ""))
    if not isinstance(value, str):
        raise ValueError("new_text 必须是字符串")
    if "\n" in value or "\r" in value:
        return value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [value]


def _line_ending(raw: bytes) -> bytes:
    return b"\r\n" if b"\r\n" in raw else b"\n"


def _expected_range(nodes: list[_Node]) -> str:
    return "\n".join(node.text for node in nodes)


def _validate_edit_shape(edit: Any) -> dict[str, Any]:
    if not isinstance(edit, dict):
        raise ValueError("edits 的每项必须是对象")
    procedure = edit.get("procedure")
    operation = edit.get("operation")
    if not isinstance(procedure, str) or not procedure:
        raise ValueError("每项 edit 必须指定 procedure")
    if operation not in ("insert", "replace", "delete"):
        raise ValueError("operation 必须是 insert/replace/delete")
    for key in ("start_line", "end_line"):
        if key in edit and (type(edit[key]) is not int or edit[key] < 1):
            raise ValueError(f"{key} 必须是正整数")
    if operation == "insert":
        if "start_line" not in edit:
            raise ValueError("insert 必须指定 start_line")
        position = edit.get("position", "before")
        if position not in ("before", "after"):
            raise ValueError("insert position 必须是 before/after")
    else:
        if "start_line" not in edit:
            raise ValueError(f"{operation} 必须指定 start_line")
        if "end_line" in edit and edit["end_line"] < edit["start_line"]:
            raise ValueError("end_line 必须大于等于 start_line")
    return edit


def _render_insert(raw: bytes, nodes: list[_Node], body: _Body, lines: list[str], kind: str,
                   encoding: str, position: str) -> tuple[int, bytes]:
    newline = _line_ending(raw)
    rendered = [(_node_markup(kind, text, encoding)) for text in lines]
    if nodes:
        target = nodes[0] if position == "before" else nodes[-1]
        indent = target.indent
        if position == "before":
            insertion = newline.join(rendered) + newline + indent
            return target.start, insertion
        insertion = newline + indent + newline.join(rendered)
        return target.end, insertion
    indent = body.indent + b"  "
    insertion = indent + newline.join(rendered)
    return body.content_end, insertion


def _build_diff(old: bytes, new: bytes, encoding: str) -> str:
    old_text = old.decode(encoding, errors="replace").splitlines(keepends=True)
    new_text = new.decode(encoding, errors="replace").splitlines(keepends=True)
    return "".join(difflib.unified_diff(old_text, new_text, fromfile="before", tofile="after"))


def _apply(
    raw: bytes, document: Any, edits: list[dict[str, Any]], encoding: str
) -> tuple[bytes, list[dict[str, Any]]]:
    nodes, bodies = _scan_nodes(raw, document, encoding)
    by_proc: dict[str, list[_Node]] = {}
    for node in nodes:
        by_proc.setdefault(node.procedure, []).append(node)
    body_by_proc = {body.procedure: body for body in bodies}
    patches: list[tuple[int, int, bytes, dict[str, Any]]] = []
    for edit in edits:
        _validate_edit_shape(edit)
        procedure = edit["procedure"]
        proc_nodes = by_proc.get(procedure)
        if proc_nodes is None:
            raise ValueError(f"Procedure 不存在: {procedure}")
        operation = edit["operation"]
        start = edit["start_line"]
        end = edit.get("end_line", start)
        if operation == "insert":
            if start > len(proc_nodes) + 1:
                raise ValueError(f"insert 行号超出范围: {procedure}:{start}")
            kind = edit.get("kind", "statement")
            if start <= len(proc_nodes):
                selected = proc_nodes[start - 1:start]
            else:
                selected = []
            body = body_by_proc.get(procedure)
            if body is None:
                raise ValueError(f"Procedure 缺少 body: {procedure}")
            payload = _render_insert(raw, selected, body, _texts(edit), kind, encoding,
                                     edit.get("position", "before"))
            patches.append((payload[0], payload[0], payload[1], edit))
            continue
        if end > len(proc_nodes):
            raise ValueError(f"代码行超出范围: {procedure}:{end}")
        selected = proc_nodes[start - 1:end]
        expected = edit.get("expected_text", edit.get("old_text"))
        if expected is not None and expected != _expected_range(selected):
            raise RuntimeError(
                f"expected_text 与 {procedure}:{start}-{end} 当前代码不匹配"
            )
        if operation == "delete":
            delete_end = selected[-1].end
            # 节点起止偏移不包含其行尾；删除时一并移除该节点后面的换行，
            # 避免留下无意义的空代码行，同时保留 body 之后的原始字节。
            newline = _line_ending(raw)
            line_start = raw.rfind(newline, 0, selected[0].start) + len(newline)
            next_newline = raw.find(newline, delete_end)
            if next_newline >= 0:
                delete_end = next_newline + len(newline)
            patches.append((line_start, delete_end, b"", edit))
            continue
        values = _texts(edit)
        kind = edit.get("kind", selected[0].kind)
        if len(selected) == 1 and len(values) == 1 and "\n" not in values[0]:
            payload = escape(values[0]).encode(encoding.replace("-sig", ""))
            patches.append((selected[0].text_start, selected[0].text_end, payload,
                            edit))
        else:
            newline = _line_ending(raw)
            rendered = newline.join(
                escape(value).encode(encoding.replace("-sig", "")) for value in values
            )
            indent = selected[0].indent
            rendered = indent + rendered.replace(newline, newline + indent)
            patches.append((selected[0].start, selected[-1].end, rendered, edit))
    intervals = sorted((start, end, edit) for start, end, _payload, edit in patches)
    for left, right in zip(intervals, intervals[1:]):
        if left[1] > right[0] or (left[0] == left[1] == right[0] == right[1]):
            raise ValueError("edits 存在重叠或重复位置")
    result = raw
    for start, end, payload, _edit in sorted(patches, key=lambda item: item[0], reverse=True):
        result = result[:start] + payload + result[end:]
    return result, [edit for _start, _end, _payload, edit in patches]


def edit_hdevelop_code(
    path: str,
    expected_sha256: str,
    edits: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    allowed_roots: tuple[Path, ...] = (),
    validator: Any = None,
) -> dict[str, Any]:
    """在已保存 HDevelop 源码上执行多编辑；默认原子写入，绝不执行程序。"""
    if (not isinstance(path, str) or not path.strip() or len(path) > 4096
            or not isinstance(expected_sha256, str) or _HEX_SHA.fullmatch(expected_sha256) is None
            or not isinstance(edits, list) or len(edits) > _MAX_EDITS
            or type(dry_run) is not bool):
        return _error("invalid_argument", "编辑参数超出支持范围")
    try:
        target = validate_child_path(allowed_roots, Path(path).expanduser())
    except (OSError, ValueError, UnsafePathError):
        return _error("path_not_allowed", "路径须为授权工作目录内的普通 HDevelop 文件")
    if target.suffix.lower() not in (".hdev", ".hdvp"):
        return _error("invalid_argument", "请选择 .hdev 或 .hdvp 文件")
    try:
        raw = target.read_bytes()
    except OSError:
        return _error("source_unavailable", "无法读取 HDevelop 源码")
    if len(raw) > MAX_SOURCE_BYTES:
        return _error("source_too_large", "源码超过 4 MiB 写入限额")
    source_sha = hashlib.sha256(raw).hexdigest()
    if source_sha != expected_sha256:
        return _error("file_changed", "源文件已变化，请重新读取后再编辑", file_sha256=source_sha)
    try:
        document = parse_source(raw)
        if document.semantic_warnings:
            return _error("incomplete_semantic_view", "源码含尚未可靠解释的语义状态，已拒绝编辑",
                          semantic_warnings=list(document.semantic_warnings))
        encoding = _encoding(raw)
        candidate, applied = _apply(raw, document, edits, encoding)
        parse_source(candidate)
    except RuntimeError as exc:
        return _error("expected_text_mismatch", str(exc))
    except (SourceError, ValueError, UnicodeError) as exc:
        return _error("invalid_edit", str(exc))
    candidate_sha = hashlib.sha256(candidate).hexdigest()
    changed = candidate != raw
    validation: dict[str, Any] = {
        "status": "UNVERIFIED",
        "validation_level": "structure",
        "executed": False,
        "note": "仅完成 HDevelop XML 结构校验；未启动 HDevEngine。",
    }
    temp_path: Path | None = None
    try:
        if validator is not None and changed:
            fd, temp_name = tempfile.mkstemp(prefix=".hdevelop-edit-", suffix=target.suffix,
                                              dir=target.parent)
            os.close(fd)
            temp_path = Path(temp_name)
            temp_path.write_bytes(candidate)
            validation = dict(validator(temp_path))
            validation.setdefault("validation_level", "hdevengine_load")
            validation.setdefault("executed", False)
            if not validation.get("ok", False):
                return _error("validation_failed", "候选源码未通过非执行加载校验",
                              validation=validation)
        result: dict[str, Any] = {
            "ok": True,
            "path": str(target),
            "source_sha256": source_sha,
            "file_sha256": source_sha if not changed else candidate_sha,
            "new_file_sha256": candidate_sha,
            "changed": changed,
            "dry_run": dry_run,
            "edits_applied": len(applied),
            "diff": _build_diff(raw, candidate, encoding),
            "validation": validation,
        }
        if dry_run or not changed:
            return result
        try:
            current = target.read_bytes()
            if hashlib.sha256(current).hexdigest() != expected_sha256:
                return _error("file_changed", "写入前源文件已变化，原文件保持不变")
            validate_child_path(allowed_roots, target)
            mode = stat.S_IMODE(target.stat().st_mode)
            if temp_path is None:
                fd, temp_name = tempfile.mkstemp(prefix=".hdevelop-edit-", suffix=target.suffix,
                                                  dir=target.parent)
                os.close(fd)
                temp_path = Path(temp_name)
                temp_path.write_bytes(candidate)
            os.chmod(temp_path, mode)
            with temp_path.open("r+b") as handle:
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, target)
            temp_path = None
        except OSError as exc:
            return _error("write_failed", f"原子替换失败，原文件保持不变: {exc}")
        return result
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
