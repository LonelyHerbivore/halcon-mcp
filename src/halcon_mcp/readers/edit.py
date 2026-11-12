"""HDevelop 源文件的精准、多编辑原子写入。"""

from __future__ import annotations

import codecs
import contextlib
import difflib
import hashlib
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.parsers import expat
from xml.sax.saxutils import escape

from halcon_mcp.readers.cleanup import cleanup_source_paths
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
    self_closing: bool = False
    element_start: int = 0
    element_end: int = 0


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


def _byte_encoding(encoding: str) -> str:
    """去掉 BOM 变体后缀：``utf-16`` 直接编码会在每个片段前写入 BOM。"""
    return encoding.replace("-sig", "")


def _is_ascii_compatible(name: str) -> bool:
    """编辑依赖单字节标签/换行偏移；双字节编码会在字节层错位。"""
    try:
        return "<>".encode(_byte_encoding(name)) == b"<>"
    except (LookupError, UnicodeError):
        return False


def _gt(raw: bytes, index: int, encoding: str) -> int:
    marker = ">".encode(_byte_encoding(encoding))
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
                "element_start": current,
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
                "empty": raw[opening_end - 2:opening_end] == b"/>",
            }
            active[len(stack)] = entry
        stack.append((name, attrs.get("name") if name == "procedure" else None))

    def end(name: str) -> None:
        current = parser.CurrentByteIndex
        depth = len(stack) - 1
        entry = active.pop(depth, None)
        if entry is not None and entry["tag"] == name:
            empty = entry.pop("empty")
            # 空元素（``<c/>``）由 expat 作为一对 start/end 报出，EndElement 的
            # CurrentByteIndex 会落到下一个标签上；边界必须以自身标签为准。
            end = entry["text_start"] if empty else _gt(raw, current, encoding)
            nodes.append({**entry, "text_end": entry["text_start"] if empty else current,
                          "end": end, "indent": _line_indent(raw, entry["start"])})
        body = body_stack.pop(depth, None)
        if body is not None and name == "body":
            # 自闭合 <body/> 在 expat 里先 start 再 end，开闭标签是同一段字节；
            # 记下原始元素区间，插入时才能把它转换为显式开闭标签。
            opening = raw[body["element_start"]:body["content_start"]]
            self_closing = opening.rstrip().endswith(b"/>")
            bodies.append(_Body(body["procedure"], body["content_start"], current,
                                _line_indent(raw, body["content_start"]),
                                self_closing=self_closing,
                                element_start=body["element_start"],
                                element_end=body["content_start"] if self_closing else 0))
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
    for item, (procedure, body_line, kind, text) in zip(ordered, expected, strict=True):
        result.append(_Node(procedure, body_line, kind, text, item["start"],
                            item["text_start"], item["text_end"], item["end"], item["indent"]))
    return result, sorted(bodies, key=lambda body: body.content_start)


def _validate_node_text(kind: str, text: str) -> None:
    if kind not in ("statement", "comment"):
        raise ValueError("kind 必须是 statement 或 comment")
    if "\r" in text or "\n" in text:
        raise ValueError("单个代码节点不能包含换行，请使用 new_lines")
    if kind == "statement" and not text.strip():
        raise ValueError("语句不能为空")
    if kind == "statement" and text.lstrip().startswith("*"):
        raise ValueError("语句不能以 * 开头；注释请使用 kind=comment")
    if kind == "comment" and text.strip() and not text.lstrip().startswith("*"):
        raise ValueError("非空注释必须以 * 开头")


def _node_markup(kind: str, text: str, encoding: str) -> bytes:
    _validate_node_text(kind, text)
    tag = "l" if kind == "statement" else "c"
    return f"<{tag}>{escape(text)}</{tag}>".encode(_byte_encoding(encoding))


def _run_validator(validator: Any, candidate: Path) -> tuple[dict[str, Any], str | None]:
    """执行外部加载校验器，任何异常/非 Mapping 返回值都收敛为结构化失败。

    Worker 不可用（``RuntimeUnavailable``）、临时目录不可写、校验器自己抛错，
    都属于「没有拿到校验结论」。此时必须按失败处理并保持原文件不动，不能让
    异常穿透到 MCP 工具层——那会变成一次没有结构化诊断的 500。
    """
    try:
        outcome = validator(candidate)
    except Exception as exc:  # noqa: BLE001 - 任何校验器失败都等价于「未通过」
        return (
            {"ok": False, "status": "FAIL", "validation_level": "hdevengine_load",
             "executed": False,
             "failure": {"kind": "validator_error", "message": f"{type(exc).__name__}: {exc}"}},
            f"非执行加载校验未能完成（{type(exc).__name__}），原文件保持不变",
        )
    if not isinstance(outcome, dict):
        return (
            {"ok": False, "status": "FAIL", "validation_level": "hdevengine_load",
             "executed": False,
             "failure": {"kind": "validator_error",
                         "message": f"校验器返回了 {type(outcome).__name__}，期望 mapping"}},
            "非执行加载校验返回了无效结果，原文件保持不变",
        )
    return dict(outcome), None


def _is_self_closing(raw: bytes, node: _Node) -> bool:
    """``<c/>`` 没有文本区；写入必须改写整个元素，否则文本会落到 ``/>`` 之后。"""
    return raw[node.start:node.text_start].rstrip().endswith(b"/>")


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


def _render_insert(raw: bytes, selected: list[_Node], siblings: list[_Node], body: _Body,
                   lines: list[str], kind: str, encoding: str,
                   position: str) -> tuple[int, int, bytes]:
    """返回 ``(start, end, payload)``：普通插入 ``start == end``，空 body 会重建元素。"""
    newline = _line_ending(raw)
    rendered = [(_node_markup(kind, text, encoding)) for text in lines]
    if selected:
        target = selected[0] if position == "before" else selected[-1]
        indent = target.indent
        block = newline.join(indent + item for item in rendered)
        if position == "before":
            # 插入点已经在目标行缩进之后，payload 不再重复缩进，只补上一行的缩进。
            return target.start, target.start, block[len(indent):] + newline + indent
        return target.end, target.end, newline + block
    closing_indent = _closing_indent(raw, body, newline)
    sibling_indent = siblings[-1].indent if siblings else closing_indent + b"  "
    block = newline.join(sibling_indent + item for item in rendered)
    if body.self_closing:
        # <body/> 没有内容区：把整个元素替换成显式开闭标签，再放入新行。
        opening = raw[body.element_start:body.content_start]
        opening_markup = opening.rstrip()[:-2].rstrip() + b">"
        return (body.element_start, body.element_end,
                opening_markup + newline + block + newline + closing_indent + b"</body>")
    # body 为空的两种形状：``<body></body>`` 与 ``<body>\n    </body>``。
    tail_start = body.content_end
    while tail_start > body.content_start and raw[tail_start - 1:tail_start] in b" \t":
        tail_start -= 1
    if tail_start > body.content_start and raw[tail_start - 1:tail_start] in b"\r\n":
        return tail_start, body.content_end, block + newline + raw[tail_start:body.content_end]
    return body.content_end, body.content_end, newline + block + newline + closing_indent


def _closing_indent(raw: bytes, body: _Body, newline: bytes) -> bytes:
    """取 body 自身所在行的缩进，作为新行缩进的基准（空 body 时退回 0）。"""
    # rfind 返回换行符本身的偏移，行首在它之后；漏掉这一步会把换行带进缩进，
    # 空 body 插入就会多出空行。
    index = raw.rfind(newline, 0, body.element_start)
    line_start = index + len(newline) if index >= 0 else 0
    prefix = raw[line_start:body.element_start]
    return prefix if prefix.strip() == b"" else b""


def _replacement_kind(selected: list[_Node], edit: dict[str, Any]) -> str:
    """多节点替换沿用统一节点类型；选中的节点类型不一致时要求显式声明。"""
    declared = edit.get("kind")
    if declared is not None:
        return str(declared)
    kinds = {node.kind for node in selected}
    if len(kinds) != 1:
        raise ValueError("选中的节点类型不一致，替换时须显式指定 kind")
    return selected[0].kind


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
        if procedure not in by_proc and procedure not in body_by_proc:
            raise ValueError(f"Procedure 不存在: {procedure}")
        proc_nodes = by_proc.get(procedure, [])
        operation = edit["operation"]
        start = edit["start_line"]
        end = edit.get("end_line", start)
        if operation == "insert":
            if start > len(proc_nodes) + 1:
                raise ValueError(f"insert 行号超出范围: {procedure}:{start}")
            kind = edit.get("kind", "statement")
            selected = proc_nodes[start - 1:start] if start <= len(proc_nodes) else []
            body = body_by_proc.get(procedure)
            if body is None:
                raise ValueError(f"Procedure 缺少 body: {procedure}")
            start_at, end_at, payload = _render_insert(
                raw, selected, proc_nodes, body, _texts(edit), kind, encoding,
                edit.get("position", "before"),
            )
            patches.append((start_at, end_at, payload, edit))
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
            # 只有整行都是被删节点时才移除行尾换行，避免留下空代码行；
            # 同一物理行上还有别的节点时只删节点本身，绝不连带删掉兄弟节点。
            newline = _line_ending(raw)
            line_start = raw.rfind(newline, 0, selected[0].start) + len(newline)
            next_newline = raw.find(newline, selected[-1].end)
            line_end = len(raw) if next_newline < 0 else next_newline
            if (raw[line_start:selected[0].start].strip() == b""
                    and raw[selected[-1].end:line_end].strip() == b""):
                delete_end = len(raw) if next_newline < 0 else next_newline + len(newline)
                patches.append((line_start, delete_end, b"", edit))
            else:
                patches.append((selected[0].start, selected[-1].end, b"", edit))
            continue
        values = _texts(edit)
        kind = _replacement_kind(selected, edit)
        if len(selected) == 1 and len(values) == 1 and "\n" not in values[0]:
            if kind != selected[0].kind:
                raise ValueError(
                    f"{procedure}:{start} 的节点类型是 {selected[0].kind}，"
                    f"改写为 {kind} 请改用 delete + insert"
                )
            _validate_node_text(kind, values[0])
            if _is_self_closing(raw, selected[0]):
                # ``<c/>`` 没有文本区：写入文本区会得到 ``<c/>text``，必须重建整个元素。
                patches.append((selected[0].start, selected[0].end,
                                _node_markup(kind, values[0], encoding), edit))
            else:
                payload = escape(values[0]).encode(_byte_encoding(encoding))
                patches.append((selected[0].text_start, selected[0].text_end, payload,
                                edit))
        else:
            newline = _line_ending(raw)
            indent = selected[0].indent
            # 替换区间从原节点标签开始，行首缩进留在原文里；首行不能重复前缀。
            rendered = newline.join(
                indent + _node_markup(kind, value, encoding) for value in values
            )[len(indent):]
            patches.append((selected[0].start, selected[-1].end, rendered, edit))
    intervals = sorted(((start, end) for start, end, _payload, _edit in patches))
    for left, right in zip(intervals, intervals[1:], strict=False):
        if left[1] > right[0] or (
            left[0] == left[1] and right[0] == right[1] and left[0] == right[0]
        ):
            raise ValueError("edits 存在重叠或重复位置")
    result = raw
    for start, end, payload, _edit in sorted(
        patches, key=lambda item: (item[0], item[1]), reverse=True
    ):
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
        source = Path(path).expanduser()
        target = (validate_child_path(allowed_roots, source) if allowed_roots
                  else Path(os.path.abspath(source)))
    except (OSError, ValueError, UnsafePathError):
        return _error("path_not_allowed", "无法解析 HDevelop 源码路径")
    if not target.is_file():
        return _error("source_unavailable", "HDevelop 源文件不存在或不是普通文件")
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
        if not _is_ascii_compatible(encoding):
            return _error(
                "unsupported_encoding",
                f"字节级保真编辑仅支持单字节兼容编码，当前源码声明为 {encoding}",
            )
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
    temp_dir: Path | None = None
    temp_path: Path | None = None
    committed = False
    try:
        if dry_run:
            # dry_run 是「先看 diff」的只读路径：不启动 Worker、不落临时文件。
            return result
        if validator is not None and changed:
            # 候选必须保留原文件名：HDevelop 按文件主名解析 .hdvp 的 procedure 名，
            # 换成随机名会让加载报「No external procedure ... found」而不是语法错误。
            try:
                temp_dir = Path(tempfile.mkdtemp(prefix=".hdevelop-edit-", dir=target.parent))
                temp_path = temp_dir / target.name
                temp_path.write_bytes(candidate)
            except OSError as exc:
                validation = {
                    "ok": False,
                    "status": "FAIL",
                    "validation_level": "hdevengine_load",
                    "executed": False,
                    "failure": {
                        "kind": "candidate_preparation_error",
                        "message": f"{type(exc).__name__}: {exc}",
                    },
                    "candidate_sha256": candidate_sha,
                }
                result = _error(
                    "validation_failed",
                    f"非执行加载校验的候选准备失败（{type(exc).__name__}），原文件保持不变",
                    validation=validation, new_file_sha256=candidate_sha,
                )
                return result
            validation, failure = _run_validator(validator, temp_path)
            validation.setdefault("validation_level", "hdevengine_load")
            validation.setdefault("executed", False)
            validation["candidate_sha256"] = candidate_sha
            if failure is not None or not validation.get("ok", False):
                result = _error(
                    "validation_failed",
                    failure or "候选源码未通过非执行加载校验",
                    validation=validation, new_file_sha256=candidate_sha,
                )
                return result
            result["validation"] = validation
        if not changed:
            return result
        try:
            current = target.read_bytes()
            if hashlib.sha256(current).hexdigest() != expected_sha256:
                result = _error("file_changed", "写入前源文件已变化，原文件保持不变")
                return result
            if allowed_roots:
                validate_child_path(allowed_roots, target)
            mode = stat.S_IMODE(target.stat().st_mode)
            if temp_path is None:
                fd, temp_name = tempfile.mkstemp(prefix=".hdevelop-edit-", suffix=target.suffix,
                                                  dir=target.parent)
                temp_path = Path(temp_name)
                try:
                    os.close(fd)
                except OSError:
                    # 某些平台/注入故障可能在 close 失败时仍保留 fd；通过 file
                    # object 再关闭一次，避免 Windows 下临时文件无法清理。
                    with contextlib.suppress(OSError):
                        os.fdopen(fd, "rb", closefd=True).close()
                    raise
                temp_path.write_bytes(candidate)
            os.chmod(temp_path, mode)
            with temp_path.open("r+b") as handle:
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, target)
            committed = True
            temp_path = None
        except UnsafePathError as exc:
            result = _error("path_not_allowed", f"写入目标路径校验失败，原文件保持不变: {exc}")
        except OSError as exc:
            result = _error("write_failed", f"原子替换失败，原文件保持不变: {exc}")
        return result
    finally:
        paths = ([(temp_dir, "tree")] if temp_dir is not None else
                 [(temp_path, "file")] if temp_path is not None else [])
        cleanup_source_paths(paths, result, committed=committed)
