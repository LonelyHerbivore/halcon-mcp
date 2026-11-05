"""共享 HDevelop 源码与位置模型；纯 Python，无 HALCON/Runtime 依赖。"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.parsers import expat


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


@dataclass(frozen=True)
class SourceDocument:
    raw: bytes
    root: ET.Element
    procedures: tuple[SourceProcedure, ...]
    file_sha256: str
    semantic_warnings: tuple[str, ...]
    element_lines: dict[int, int]


def parse_source(raw: bytes | str, *, require_hdevelop: bool = True) -> SourceDocument:
    """保留真实起始行；已解码文本沿用 Unicode 解析，文件 bytes 保留原始编码。"""
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    positions: dict[int, int] = {}

    def start(name: str, attrs: dict[str, str]) -> None:
        element = builder.start(name, attrs)
        positions[id(element)] = parser.CurrentLineNumber

    def reject_doctype(*args: object) -> None:
        raise SourceError("源码包含不支持的文档类型声明")

    parser.StartElementHandler = start
    parser.EndElementHandler = builder.end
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

    def warn(message: str) -> None:
        warnings[message] = None

    if set(root.attrib) - {"file_version", "halcon_version"}:
        warn("文件含未解释的行为属性")
    if any(child.tag != "procedure" for child in root):
        warn("文件含未解释的顶层内容")
    procedures: list[SourceProcedure] = []
    flat = 0
    names: set[str] = set()
    for element in root.findall("procedure"):
        name = element.get("name", "")
        if not name or name in names:
            warn("Procedure 名称缺失或重复")
        names.add(name)
        if set(element.attrib) - {"name"}:
            warn("Procedure 含未解释的行为属性")
        if (any(child.tag not in ("interface", "body", "docu") for child in element)
                or len(element.findall("body")) != 1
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
        lines: list[SourceLine] = []
        body = element.find("body")
        if body is not None:
            if body.attrib or (body.text or "").strip():
                warn("代码体包含未解释的行为属性或游离文本")
            for child in body:
                if (child.tail or "").strip():
                    warn("代码体包含游离文本")
                if child.tag not in ("l", "c"):
                    warn("代码体包含无法投影为纯代码的内容")
                    continue
                if child.attrib:
                    warn("代码行包含未解释的行为属性，执行状态尚未核验")
                if len(child):
                    warn("代码行包含嵌套结构，纯代码视图存在遗漏")
                flat += 1
                lines.append(SourceLine(len(lines) + 1, flat,
                                        "statement" if child.tag == "l" else "comment",
                                        child.text or "", positions[id(child)]))
        procedures.append(SourceProcedure(element.get("name", ""), interface, tuple(lines)))
    return SourceDocument(
        raw_bytes, root, tuple(procedures), hashlib.sha256(raw_bytes).hexdigest(),
        tuple(warnings), positions
    )
