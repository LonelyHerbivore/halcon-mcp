"""共享 HDevelop 源码与位置模型；纯 Python，无 HALCON/Runtime 依赖。"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from xml.parsers import expat

_KNOWN_LINE_METADATA_ATTRS = frozenset({"as_id", "as_name", "as_grp", "as_ord"})


class SourceError(ValueError):
    """可读源码模型构建失败，解析错误可附原始位置。"""

    def __init__(self, message: str, position: tuple[int, int] | None = None) -> None:
        super().__init__(message)
        self.position = position


@dataclass(frozen=True)
class SourceLine:
    body_line: int
    legacy_line: int
    kind: str
    text: str
    physical_line: int


@dataclass(frozen=True)
class SourceProcedure:
    name: str
    interface: dict[str, list[str]]
    lines: tuple[SourceLine, ...]
    visibility: str = "public"
    parameters: tuple[dict[str, Any], ...] = ()
    documentation: dict[str, Any] = field(default_factory=dict)
    locked: bool = False
    semantic_warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceDocument:
    raw: bytes
    root: ET.Element
    procedures: tuple[SourceProcedure, ...]
    file_sha256: str
    semantic_warnings: tuple[str, ...]
    element_lines: dict[int, int]
    element_spans: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)


def tag_end(raw: bytes, start: int) -> int:
    """跳过属性引号内的 >，返回起始标签之后的字节偏移。"""
    quote = 0
    for index in range(start, len(raw)):
        value = raw[index]
        if quote:
            if value == quote:
                quote = 0
        elif value in (34, 39):
            quote = value
        elif value == 62:
            return index + 1
    raise SourceError("源码标签未闭合")


def documentation_view(element: ET.Element | None) -> dict[str, Any]:
    """文档按字段及语言投影为文本；保留是否含未解释格式的状态。"""
    result: dict[str, Any] = {"fields": [], "parameters": [], "incomplete_semantic_view": False}
    if element is None:
        return result
    def unprojected_text(parent: ET.Element) -> bool:
        return bool((parent.text or "").strip()
                    or any((child.tail or "").strip() for child in parent))

    if set(element.attrib) - {"id"} or unprojected_text(element):
        result["incomplete_semantic_view"] = True

    def fields(parent: ET.Element) -> list[dict[str, Any]]:
        if unprojected_text(parent):
            result["incomplete_semantic_view"] = True
        values = []
        for child in parent:
            if len(child) or set(child.attrib) - {"lang"}:
                result["incomplete_semantic_view"] = True
            values.append({"field": child.tag, "language": child.get("lang"),
                           "text": "".join(child.itertext())})
        return values

    for child in element:
        if child.tag == "parameters":
            if child.attrib or unprojected_text(child):
                result["incomplete_semantic_view"] = True
            for parameter in child:
                if parameter.tag != "parameter" or set(parameter.attrib) - {"id"}:
                    result["incomplete_semantic_view"] = True
                result["parameters"].append({"name": parameter.get("id"),
                                               "fields": fields(parameter)})
        else:
            wrapper = ET.Element("fields")
            wrapper.append(child)
            result["fields"].extend(fields(wrapper))
    return result


def parse_source(raw: bytes | str, *, require_hdevelop: bool = True) -> SourceDocument:
    """保留真实起始行；已解码文本沿用 Unicode 解析，文件 bytes 保留原始编码。"""
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    positions: dict[int, int] = {}
    spans: dict[int, tuple[int, int, int, int]] = {}
    stack: list[tuple[ET.Element, int, int]] = []
    # 字节补丁只用于 ASCII 兼容编码；其他编码仍能读取语义及物理行。
    byte_spans = b"\x00" not in raw_bytes[:512]

    def start(name: str, attrs: dict[str, str]) -> None:
        element = builder.start(name, attrs)
        positions[id(element)] = parser.CurrentLineNumber
        index = parser.CurrentByteIndex
        stack.append((element, index, tag_end(raw_bytes, index) if byte_spans else index))

    def end(name: str) -> None:
        element, index, opening_end = stack.pop()
        closing_start = parser.CurrentByteIndex
        if byte_spans:
            empty = raw_bytes[index:opening_end].rstrip().endswith(b"/>")
            spans[id(element)] = (index, opening_end, opening_end if empty else closing_start,
                                  opening_end if empty else tag_end(raw_bytes, closing_start))
        builder.end(name)

    def reject_doctype(*args: object) -> None:
        raise SourceError("源码包含不支持的文档类型声明")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        parser.Parse(raw, True)
        root = builder.close()
    except expat.ExpatError as exc:
        raise SourceError("HDevelop 源码格式无效", (exc.lineno, exc.offset)) from exc
    except (ET.ParseError, ValueError) as exc:
        raise SourceError("HDevelop 源码格式无效") from exc
    if require_hdevelop and root.tag != "hdevelop":
        raise SourceError("文件缺少 HDevelop 文档结构")
    warnings: dict[str, None] = {}
    local_warnings: dict[str, None] | None = None

    def warn(message: str) -> None:
        warnings[message] = None
        if local_warnings is not None:
            local_warnings[message] = None

    if set(root.attrib) - {"file_version", "halcon_version"}:
        warn("文件含未解释的行为属性")
    if any(child.tag not in ("procedure", "library") for child in root):
        warn("文件含未解释的顶层内容")
    libraries = root.findall("library")
    if (len(libraries) > 1 or any(item.attrib or len(item) or (item.text or "").strip()
                                  for item in libraries)):
        warn("库标记包含未解释的内容")
    procedures: list[SourceProcedure] = []
    flat = 0
    names: set[str] = set()
    for element in root.findall("procedure"):
        local_warnings = {}
        name = element.get("name", "")
        if not name or name in names:
            warn("Procedure 名称缺失或重复")
        names.add(name)
        access = element.get("access")
        visibility = "private" if access == "local" else "public" if access is None else "unknown"
        if set(element.attrib) - {"name", "access"} or visibility == "unknown":
            warn("Procedure 含未解释的行为属性")
        locked = any(item.tag == "xb" for item in element.iter())
        if locked:
            warn("Procedure 含不透明的受保护正文，需授权转换后读取")
        if (any(child.tag not in ("interface", "body", "docu") for child in element)
                or (element.text or "").strip()
                or any((child.tail or "").strip() for child in element)
                or len(element.findall("body")) != 1
                or len(element.findall("docu")) > 1
                or len(element.findall("interface")) != 1):
            warn("Procedure 结构包含未解释或缺失的内容")
        signature = element.find("interface")
        if signature is not None:
            if signature.attrib or any(group.tag not in ("io", "oo", "ic", "oc") for group in signature):
                warn("Procedure 接口包含未解释的内容")
            for group in signature:
                if group.attrib or any(par.tag != "par" for par in group):
                    warn("Procedure 参数组包含未解释的内容")
                for par in group:
                    if (not par.get("name") or len(par)
                            or set(par.attrib) - {"name", "base_type", "dimension"}):
                        warn("Procedure 参数包含未解释的内容")
        interface: dict[str, list[str]] = {}
        for tag, key in (("io", "iconic_inputs"), ("oo", "iconic_outputs"),
                         ("ic", "control_inputs"), ("oc", "control_outputs")):
            interface[key] = [par.get("name", "") for par in element.findall(f"interface/{tag}/par")]
        parameters: list[dict[str, Any]] = []
        parameter_names: set[str] = set()
        groups: set[str] = set()
        for group in signature if signature is not None else []:
            if group.tag not in ("io", "oo", "ic", "oc"):
                continue
            if group.tag in groups:
                warn("Procedure 参数组重复")
            groups.add(group.tag)
            base_type = "iconic" if group.tag in ("io", "oo") else "ctrl"
            for par in group.findall("par"):
                dimension = par.get("dimension", "0")
                valid_dimension = len(dimension) <= 6 and dimension.isascii() and dimension.isdigit()
                if (par.get("name") in parameter_names or par.get("base_type") != base_type
                        or not valid_dimension):
                    warn("Procedure 参数类型、维度或名称尚未可靠解释")
                parameter_names.add(par.get("name", ""))
                parameters.append({"name": par.get("name", ""),
                                   "base_type": par.get("base_type", ""),
                                   "direction": "in" if group.tag in ("io", "ic") else "out",
                                   "dimension": int(dimension) if valid_dimension else dimension,
                                   "position": len(parameters) + 1})
        lines: list[SourceLine] = []
        body = element.find("body")
        if body is not None:
            if body.attrib or (body.text or "").strip():
                warn("代码体包含未解释的行为属性或游离文本")
            for body_line, child in enumerate(body, 1):
                if (child.tail or "").strip():
                    warn("代码体包含游离文本")
                if child.tag not in ("l", "c"):
                    warn("代码体包含无法投影为纯代码的内容")
                    continue
                if set(child.attrib) - _KNOWN_LINE_METADATA_ATTRS:
                    warn("代码行包含未解释的行为属性，执行状态尚未核验")
                if len(child):
                    warn("代码行包含嵌套结构，纯代码视图存在遗漏")
                flat += 1
                lines.append(SourceLine(body_line, flat,
                                        "statement" if child.tag == "l" else "comment",
                                        child.text or "", positions[id(child)]))
        procedures.append(SourceProcedure(
            name, interface, () if locked else tuple(lines), visibility, tuple(parameters),
            documentation_view(element.find("docu")), locked, tuple(local_warnings),
        ))
    return SourceDocument(
        raw_bytes, root, tuple(procedures), hashlib.sha256(raw_bytes).hexdigest(),
        tuple(warnings), positions, spans
    )
