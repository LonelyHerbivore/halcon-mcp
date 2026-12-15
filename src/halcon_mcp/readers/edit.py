"""HDevelop 源文件的精准、多编辑原子写入。"""

from __future__ import annotations

import codecs
import contextlib
import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.parsers import expat
from xml.sax.saxutils import escape

from halcon_mcp.readers.cleanup import cleanup_source_paths
from halcon_mcp.readers.source import (
    SourceDocument,
    SourceError,
    SourceLine,
    documentation_view,
    parse_source,
    tag_end,
)
from halcon_mcp.security.paths import UnsafePathError, validate_child_path
from halcon_mcp.writers.hdevelop import body_line_kind

MAX_SOURCE_BYTES = 4 * 1024 * 1024
_MAX_EDITS = 200
_HEX_SHA = re.compile(r"[0-9a-f]{64}")
_ERROR_DETAIL_KEYS = (
    "procedure", "start_line", "end_line", "expected_text", "actual_text",
    "context", "closest_match", "lines", "suggestion",
)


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


class _EditError(ValueError):
    """保留编辑拒绝的结构化上下文，供所有工具回执原样返回。"""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


def _error(code: str, message: str, *, details: dict[str, Any] | None = None,
           **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": {"code": code, "kind": code, "message": message}}
    payload["error"].update({key: value for key, value in (details or {}).items()
                             if key in _ERROR_DETAIL_KEYS})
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
    return tag_end(raw, index)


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
    failure = outcome.get("failure") or outcome.get("error") or {}
    if failure.get("kind") in {"dependency_unresolved", "dependency_ambiguous"}:
        return dict(outcome), failure.get("message")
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
    if "new_text" not in edit and "text" not in edit:
        return []
    value = edit.get("new_text", edit.get("text"))
    if not isinstance(value, str):
        raise ValueError("new_text 必须是字符串")
    # 仅消耗一个终止换行；空字符串和连续换行之间的空行都显式占一行。
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.removesuffix("\n").split("\n")


def _line_ending(raw: bytes) -> bytes:
    return b"\r\n" if b"\r\n" in raw else b"\n"


def _expected_range(nodes: Sequence[_Node | SourceLine]) -> str:
    return "\n".join(node.text for node in nodes)


def _line_details(nodes: Sequence[_Node | SourceLine]) -> list[dict[str, Any]]:
    return [{"body_line": node.body_line, "kind": node.kind, "text": node.text} for node in nodes]


def _closest_match(nodes: Sequence[_Node | SourceLine], expected: Any) -> dict[str, Any]:
    """同一 Procedure 内按请求行数查找唯一最佳候选；并列时如实报告歧义。"""
    if not isinstance(expected, str):
        return {"status": "unavailable", "reason": "expected_text 须为字符串才能查找匹配"}
    width = len(expected.split("\n"))
    matcher = difflib.SequenceMatcher(None, b=expected)
    best_score = 0.6
    best: dict[str, Any] | None = None
    ties = 0
    for index in range(len(nodes) - width + 1):
        selected = nodes[index:index + width]
        text = _expected_range(selected)
        matcher.set_seq1(text)
        if matcher.real_quick_ratio() < best_score or matcher.quick_ratio() < best_score:
            continue
        score = matcher.ratio()
        if score < best_score:
            continue
        if best is not None and score == best_score:
            ties += 1
            continue
        best_score, ties = score, 1
        best = {"status": "unique", "start_line": selected[0].body_line,
                "end_line": selected[-1].body_line, "text": text, "similarity": score,
                "method": "exact" if text == expected else "similar"}
    if ties > 1:
        return {"status": "ambiguous", "similarity": best_score, "candidates": ties,
                "reason": "最高相似度有多个候选，请结合 context 确认目标"}
    return best or {"status": "unavailable", "reason": "同一 Procedure 内无相似度至少 0.6 的候选"}


def _text_mismatch(procedure: str, selected: Sequence[_Node | SourceLine],
                   siblings: Sequence[_Node | SourceLine], expected: Any, *,
                   procedure_level: bool = False) -> _EditError:
    start = selected[0].body_line if selected else 1
    end = selected[-1].body_line if selected else 0
    return _EditError(
        "expected_text_mismatch", f"expected_text 与 {procedure}:{start}-{end} 当前代码不匹配",
        procedure=procedure, start_line=start, end_line=end, expected_text=expected,
        actual_text=_expected_range(selected),
        context=[] if procedure_level else _line_details(siblings[max(0, start - 4):end + 3]),
        closest_match=_closest_match(siblings, expected),
        suggestion="结合 actual_text/context 或唯一 closest_match 修正请求，先 dry_run 再提交同一 SHA。",
    )


def _kind_conflict(selected: list[_Node], message: str) -> _EditError:
    return _EditError(
        "invalid_edit", message, procedure=selected[0].procedure,
        start_line=selected[0].body_line, end_line=selected[-1].body_line,
        lines=_line_details(selected),
        suggestion="按 lines 中相同 kind 分段 replace，或显式用 kind=auto 混排或转换类型，先预览删除内容。",
    )


def _validate_edit_shape(edit: Any) -> dict[str, Any]:
    if not isinstance(edit, dict):
        raise ValueError("edits 的每项必须是对象")
    procedure = edit.get("procedure")
    operation = edit.get("operation")
    if not isinstance(procedure, str) or not procedure:
        raise ValueError("每项 edit 必须指定 procedure")
    if operation in ("create_procedure", "update_procedure", "delete_procedure"):
        fields = {"procedure", "operation", "expected_text"}
        if operation != "delete_procedure":
            fields.update(("code", "parameters", "documentation", "visibility"))
        if set(edit) - fields:
            raise ValueError("Procedure 操作含不支持的字段")
        if "parameters" in edit and not isinstance(edit["parameters"], list):
            raise ValueError("parameters 须为列表；清空接口请传 []")
        return edit
    if operation not in ("insert", "replace", "delete"):
        raise ValueError("operation 须为 insert/replace/delete 或 create_procedure/update_procedure/delete_procedure")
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
                   lines: list[tuple[str, str]], encoding: str,
                   position: str) -> tuple[int, int, bytes]:
    """返回 ``(start, end, payload)``：普通插入 ``start == end``，空 body 会重建元素。"""
    newline = _line_ending(raw)
    rendered = [_node_markup(kind, text, encoding) for kind, text in lines]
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


def _edit_lines(edit: dict[str, Any], selected: list[_Node] | None = None) -> list[tuple[str, str]]:
    """插入默认自动分类，只有省略类型的替换才从原选区继承类型。"""
    values = _texts(edit)
    if selected is not None and edit.get("kind") is None:
        kind = selected[0].kind
        if any(node.kind != kind for node in selected):
            raise _kind_conflict(selected, "选中的节点类型不一致，省略 kind 时请按类型分段替换")
    else:
        kind = str(edit.get("kind", "auto"))
    # 保留省略 kind 时的混选诊断。没有输入行与显式输入一条空行不同。
    if not values:
        raise ValueError('insert/replace 必须提供 new_text 或非空的 new_lines，空行请用 [""]')
    return [(body_line_kind(text) if kind == "auto" else kind, text) for text in values]


# 每项为原 Procedure 中从 0 起的半开区间 [start, stop) 和写入行数。
_LineChanges = dict[str, list[tuple[int, int, int]]]


def _build_diff(old: SourceDocument, new: SourceDocument, changes: _LineChanges) -> str:
    # 旧文件可能含无星号的注释。仅当同一文本对应两种节点时标明类型，
    # 避免 auto 把注释变成同文语句却显示空 diff。
    def texts(kind: str) -> set[str]:
        return {line.text for doc in (old, new) for proc in doc.procedures
                for line in proc.lines if line.kind == kind}

    ambiguous = texts("comment") & texts("statement")

    # 未选中行按原行号对齐，选中行只在同一编辑内按内容比对。
    # 从后往前更新候选行号，避免前一项增删行影响原快照的坐标。
    before = {p.name: list(range(len(p.lines))) for p in old.procedures if p.name in changes}
    after = {name: ids.copy() for name, ids in before.items()}
    for name, spans in changes.items():
        for index, (start, stop, count) in enumerate(sorted(spans, reverse=True), 1):
            before[name][start:stop] = [-index] * (stop - start)
            after[name][start:stop] = [-index] * count

    def view(document: SourceDocument, anchors: dict[str, list[int]]) -> list[str]:
        lines: list[str] = []
        for procedure in document.procedures:
            lines.append(f"Procedure {procedure.name} [{procedure.visibility}]\n")
            lines.append("parameters: " + json.dumps(procedure.parameters, ensure_ascii=False) + "\n")
            lines.append("documentation: " + json.dumps(procedure.documentation, ensure_ascii=False) + "\n")
            ids = anchors.get(procedure.name)
            for i, line in enumerate(procedure.lines):
                prefix = f"[{line.kind}] " if line.text in ambiguous else ""
                # NUL 不会出现在 XML 文本中，内部定位标记只参与比对。
                anchor = f"{procedure.name}:{ids[i]}\0" if ids is not None else ""
                lines.append(anchor + prefix + line.text + "\n")
        return lines

    diff = difflib.unified_diff(view(old, before), view(new, after), fromfile="before", tofile="after")
    return "".join(row[0] + row.partition("\0")[2] if "\0" in row else row for row in diff)


def _document_markup(name: str, value: Any) -> str:
    if (not isinstance(value, dict) or set(value) - {"fields", "parameters", "incomplete_semantic_view"}
            or value.get("incomplete_semantic_view", False)):
        raise ValueError("documentation 须提供语义完整的 fields/parameters 文本文档")
    root = ET.Element("docu", {"id": name})

    def fields(parent: ET.Element, entries: Any) -> None:
        if not isinstance(entries, list) or len(entries) > 200:
            raise ValueError("文档 fields 须为最多 200 项列表")
        for entry in entries:
            if (not isinstance(entry, dict) or set(entry) - {"field", "language", "text"}
                    or not isinstance(entry.get("field"), str)
                    or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", entry["field"])
                    or entry["field"] in ("parameters", "parameter")
                    or not isinstance(entry.get("text"), str)):
                raise ValueError("文档项须为 field/language/text")
            language = entry.get("language")
            if language is not None and (not isinstance(language, str) or len(language) > 64):
                raise ValueError("文档 language 须为简短字符串或 null")
            ET.SubElement(parent, entry["field"], {} if language is None else {"lang": language}).text = entry["text"]

    fields(root, value.get("fields", []))
    parameters = value.get("parameters", [])
    if not isinstance(parameters, list) or len(parameters) > 200:
        raise ValueError("文档 parameters 须为最多 200 项列表")
    container = ET.SubElement(root, "parameters")
    seen: set[str] = set()
    for parameter in parameters:
        if (not isinstance(parameter, dict) or set(parameter) - {"name", "fields"}
                or not isinstance(parameter.get("name"), str) or not parameter["name"]
                or parameter["name"] in seen):
            raise ValueError("文档参数须提供唯一 name 及 fields")
        seen.add(parameter["name"])
        fields(ET.SubElement(container, "parameter", {"id": parameter["name"]}), parameter.get("fields", []))
    return ET.tostring(root, encoding="unicode").replace("\r", "&#13;")


def _procedure_patches(
    raw: bytes, document: SourceDocument, edit: dict[str, Any], encoding: str,
) -> list[tuple[int, int, bytes, dict[str, Any]]]:
    """只序列化新建/明确替换的局部区段，其他原始字节原位保留。"""
    from halcon_mcp.writers.hdevelop import procedure_from_code, render

    name, operation = edit["procedure"], edit["operation"]
    matches = [element for element in document.root.findall("procedure") if element.get("name") == name]
    if operation == "create_procedure":
        if matches:
            raise ValueError(f"Procedure 重名: {name}")
        if document.root.find("library") is None:
            raise ValueError("新增 Procedure 须使用原生 .hdpl 库")
        if not isinstance(edit.get("code"), str):
            raise ValueError("create_procedure 须提供字符串 code")
    elif len(matches) != 1:
        raise ValueError(f"请选择唯一存在的 Procedure: {name}")
    element = matches[0] if matches else None
    if element is not None:
        view = next(item for item in document.procedures if item.name == name)
        if view.locked or view.semantic_warnings:
            raise ValueError(f"Procedure 语义不完整，已拒绝修改: {name}")
        if "expected_text" in edit and edit["expected_text"] != _expected_range(view.lines):
            raise _text_mismatch(name, view.lines, view.lines, edit["expected_text"], procedure_level=True)
    if operation == "delete_procedure":
        assert element is not None
        if view.documentation["incomplete_semantic_view"]:
            raise ValueError("目标文档含尚未可靠解释的格式，已拒绝删除 Procedure")
        start, _opening, _closing, end = document.element_spans[id(element)]
        return [(start, end, b"", edit)]
    if "visibility" in edit and edit["visibility"] not in ("public", "private"):
        raise ValueError("visibility 须为 public 或 private")
    if "code" in edit and not isinstance(edit["code"], str):
        raise ValueError("code 须为字符串")
    # 复用现有生成器的接口/纯代码参数验证与序列化。
    spec = procedure_from_code(name, edit.get("code", ""), edit.get("parameters"))
    rendered = parse_source(
        render(
            (spec,), halcon_version=document.root.get("halcon_version"), preserve_source=True
        ).encode("utf-8")
    )
    generated = rendered.root.find("procedure")
    assert generated is not None
    if generated.get("name") != name:
        raise ValueError("生成后 Procedure 身份发生变化，已拒绝编辑")
    newline = _line_ending(raw)

    def markup(node: Any) -> bytes:
        start, _opening, _closing, end = rendered.element_spans[id(node)]
        return rendered.raw[start:end].decode("utf-8").replace("\n", newline.decode()).encode(_byte_encoding(encoding))

    if operation == "create_procedure":
        payload = markup(generated)
        if "documentation" in edit:
            old_doc = generated.find("docu")
            assert old_doc is not None
            document_markup = _document_markup(name, edit["documentation"])
            payload = payload.replace(markup(old_doc), document_markup.encode(_byte_encoding(encoding)), 1)
        if edit.get("visibility") == "private":
            payload = payload.replace(b">", b' access="local">', 1)
        closing = document.element_spans[id(document.root)][2]
        return [(closing, closing, payload + newline, edit)]
    assert element is not None
    patches: list[tuple[int, int, bytes, dict[str, Any]]] = []
    for field, tag in (("code", "body"), ("parameters", "interface")):
        if field not in edit:
            continue
        old, new = element.find(tag), generated.find(tag)
        if old is None or new is None:
            raise ValueError(f"Procedure 缺少 {tag}: {name}")
        start, _opening, _closing, end = document.element_spans[id(old)]
        patches.append((start, end, markup(new), edit))
    if "visibility" in edit:
        start, opening, _closing, _end = document.element_spans[id(element)]
        opening_tag = raw[start:opening]
        if view.visibility != edit["visibility"]:
            access = re.search(br"\s+access\s*=\s*(?:\"[^\"]*\"|'[^']*')", opening_tag)
            if element.get("access") is not None and access is None:
                raise ValueError("无法可靠定位目标可见性属性，已拒绝修改")
            if access:
                opening_tag = opening_tag[:access.start()] + opening_tag[access.end():]
            if edit["visibility"] == "private":
                opening_tag = opening_tag[:-1] + b' access="local">'
        patches.append((start, opening, opening_tag, edit))
    if "documentation" in edit:
        view = next(item for item in document.procedures if item.name == name)
        if view.documentation["incomplete_semantic_view"]:
            raise ValueError("目标文档含尚未可靠解释的格式，已拒绝替换")
        old_doc = element.find("docu")
        document_markup = _document_markup(name, edit["documentation"])
        try:
            same_documentation = documentation_view(ET.fromstring(document_markup)) == view.documentation
        except ET.ParseError as exc:
            raise ValueError(f"文档 XML 无效: {exc}") from exc
        payload = b"" if same_documentation else document_markup.encode(_byte_encoding(encoding))
        if old_doc is None:
            closing = document.element_spans[id(element)][2]
            patches.append((closing, closing, b"" if same_documentation else payload + newline, edit))
        else:
            start, _opening, _closing, end = document.element_spans[id(old_doc)]
            if same_documentation:
                payload = raw[start:end]
            patches.append((start, end, payload, edit))
    if not patches:
        raise ValueError("update_procedure 须指定 code、parameters、documentation 或 visibility")
    return patches


def _apply(
    raw: bytes, document: Any, edits: list[dict[str, Any]], encoding: str
) -> tuple[bytes, _LineChanges]:
    nodes, bodies = _scan_nodes(raw, document, encoding)
    by_proc: dict[str, list[_Node]] = {}
    for node in nodes:
        by_proc.setdefault(node.procedure, []).append(node)
    body_by_proc = {body.procedure: body for body in bodies}
    patches: list[tuple[int, int, bytes, dict[str, Any]]] = []
    changes: _LineChanges = {}
    created: set[str] = set()
    for edit in edits:
        _validate_edit_shape(edit)
        procedure = edit["procedure"]
        if edit["operation"] in ("create_procedure", "update_procedure", "delete_procedure"):
            additions = _procedure_patches(raw, document, edit, encoding)
            if edit["operation"] == "create_procedure":
                if procedure in created:
                    raise ValueError(f"Procedure 重名: {procedure}")
                created.add(procedure)
                for index, previous in enumerate(patches):
                    if previous[3]["operation"] == "create_procedure":
                        patches[index] = (previous[0], previous[1], previous[2] + additions[0][2], previous[3])
                        break
                else:
                    patches.extend(additions)
            else:
                patches.extend(additions)
            continue
        matches = [item for item in document.procedures if item.name == procedure]
        if len(matches) != 1 or matches[0].semantic_warnings or matches[0].locked:
            raise ValueError(f"请选择语义完整且唯一存在的 Procedure: {procedure}")
        if procedure not in by_proc and procedure not in body_by_proc:
            raise ValueError(f"Procedure 不存在: {procedure}")
        proc_nodes = by_proc.get(procedure, [])
        operation = edit["operation"]
        start = edit["start_line"]
        end = edit.get("end_line", start)
        if operation == "insert":
            if start > len(proc_nodes) + 1:
                raise ValueError(f"insert 行号超出范围: {procedure}:{start}")
            selected = proc_nodes[start - 1:start] if start <= len(proc_nodes) else []
            body = body_by_proc.get(procedure)
            if body is None:
                raise ValueError(f"Procedure 缺少 body: {procedure}")
            lines = _edit_lines(edit)
            position = edit.get("position", "before")
            start_at, end_at, payload = _render_insert(
                raw, selected, proc_nodes, body, lines, encoding, position,
            )
            at = start if selected and position == "after" else start - 1
            changes.setdefault(procedure, []).append((at, at, len(lines)))
            patches.append((start_at, end_at, payload, edit))
            continue
        if end > len(proc_nodes):
            raise ValueError(f"代码行超出范围: {procedure}:{end}")
        selected = proc_nodes[start - 1:end]
        expected = edit.get("expected_text", edit.get("old_text"))
        if expected is not None and expected != _expected_range(selected):
            raise _text_mismatch(procedure, selected, proc_nodes, expected)
        if operation == "delete":
            changes.setdefault(procedure, []).append((start - 1, end, 0))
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
        lines = _edit_lines(edit, selected)
        changes.setdefault(procedure, []).append((start - 1, end, len(lines)))
        if len(selected) == 1 and len(lines) == 1 and "\n" not in lines[0][1]:
            kind, text = lines[0]
            if kind != selected[0].kind and edit.get("kind") != "auto":
                raise _kind_conflict(
                    selected, f"{procedure}:{start} 的节点类型是 {selected[0].kind}，"
                    f"改写为 {kind} 请使用 kind=auto",
                )
            if kind != selected[0].kind or _is_self_closing(raw, selected[0]):
                # 类型转换或自闭合元素需要重建标签，其余单行只替换文本区。
                patches.append((selected[0].start, selected[0].end,
                                _node_markup(kind, text, encoding), edit))
            else:
                _validate_node_text(kind, text)
                payload = escape(text).encode(_byte_encoding(encoding))
                patches.append((selected[0].text_start, selected[0].text_end, payload,
                                edit))
        else:
            newline = _line_ending(raw)
            indent = selected[0].indent
            # 替换区间从原节点标签开始，行首缩进留在原文里；首行不能重复前缀。
            rendered = newline.join(
                indent + _node_markup(kind, text, encoding) for kind, text in lines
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
    return result, changes


_RESPONSE_DETAILS = ("compact", "full")


def edit_hdevelop_code(
    path: str,
    expected_sha256: str,
    edits: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    allowed_roots: tuple[Path, ...] = (),
    validator: Any = None,
    detail: str = "compact",
) -> dict[str, Any]:
    """在已保存 HDevelop 源码上执行多编辑；默认原子写入，绝不执行程序。"""
    if not isinstance(detail, str) or detail not in _RESPONSE_DETAILS:
        return _error("invalid_argument", f"detail 必须是 {'/'.join(_RESPONSE_DETAILS)}: {detail!r}")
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
    if target.suffix.lower() not in (".hdev", ".hdvp", ".hdpl"):
        return _error("invalid_argument", "请选择 .hdev、.hdvp 或 .hdpl 文件")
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
        if (set(document.root.attrib) - {"file_version", "halcon_version"}
                or (document.root.text or "").strip()
                or any((child.tail or "").strip() for child in document.root)
                or any(item.attrib or len(item) or (item.text or "").strip()
                       for item in document.root.findall("library"))
                or len(document.root.findall("library")) > 1):
            return _error("incomplete_semantic_view", "文件包含未可靠解释的行为状态，已拒绝编辑")
        if target.suffix.lower() == ".hdpl" and document.root.find("library") is None:
            return _error("incomplete_semantic_view", ".hdpl 缺少原生库标记，已拒绝编辑")
        if len({item.name for item in document.procedures}) != len(document.procedures):
            return _error("ambiguous_procedure", "Procedure 名称重复，无法绑定唯一目标")
        selected_names = {item.get("procedure") for item in edits if isinstance(item, dict)
                          and isinstance(item.get("procedure"), str)}
        for item in document.procedures:
            if item.name in selected_names and item.locked:
                from halcon_mcp.readers.code import PASSWORD_DISCLOSURE

                return _error("password_required", "请取得用户本次授权密码后用 convert_hdevelop_source 生成临时副本",
                              file_sha256=source_sha,
                              protection_scope=[proc.name for proc in document.procedures if proc.locked],
                              password_disclosure=PASSWORD_DISCLOSURE)
            if item.name in selected_names and item.semantic_warnings:
                return _error("incomplete_semantic_view", "目标 Procedure 含尚未可靠解释的内容，已拒绝编辑",
                              semantic_warnings=list(item.semantic_warnings))
        encoding = _encoding(raw)
        if not _is_ascii_compatible(encoding):
            return _error(
                "unsupported_encoding",
                f"字节级保真编辑仅支持单字节兼容编码，当前源码声明为 {encoding}",
            )
        candidate, changes = _apply(raw, document, edits, encoding)
        if len(candidate) > MAX_SOURCE_BYTES:
            return _error("source_too_large", "编辑候选超过 4 MiB 写入限额")
        candidate_document = parse_source(candidate)
        if (not candidate_document.procedures
                or len({item.name for item in candidate_document.procedures}) != len(candidate_document.procedures)
                or any(item.semantic_warnings for item in candidate_document.procedures
                       if item.name in selected_names)):
            return _error("invalid_edit", "编辑候选的 Procedure 结构无效")
    except _EditError as exc:
        return _error(exc.code, str(exc), details=exc.details)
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
        "edits_applied": len(edits),
        "diff": _build_diff(document, candidate_document, changes) if changed else "",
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
            if temp_path.read_bytes() != candidate:
                result = _error("validation_failed", "候选源码发生变化，原文件保持不变")
                return result
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected_sha256:
                result = _error("file_changed", "提交前源文件已变化，原文件保持不变")
                return result
            if allowed_roots:
                validate_child_path(allowed_roots, target)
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
