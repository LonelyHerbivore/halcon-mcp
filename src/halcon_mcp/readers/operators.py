"""HALCON Operator Reference HTML → 结构化算子定义（仅 HDevelop 签名）。

页面结构（实测基线 24.11.1.0）：
- ``<h1 id="sec_name">`` 后是算子名；``<h2>Name</h2>`` 段是 "name — 一句话描述"；
- ``<h2 id="sec_synopsis">`` 下的 ``<div data-if="hdevelop">`` 给出 HDevelop 调用形式；
- ``<h2 id="sec_description">`` 是详细描述；
- ``<h2 id="sec_parameters">`` 下每个 ``div.par`` 描述一个参数
  （``input_object`` / ``output_object`` / ``input_control`` / ``output_control``），
  含 ``pardesc`` 说明、``Default``、``Suggested values``；
- ``sec_see`` / ``sec_predecessors`` / ``sec_successors`` / ``sec_alternatives``
  给出关联算子名（链接到同名 .html）。

**只解析 HDevelop**：``parse_html`` 已剔除其他语言子树，避免跨语言误读。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from halcon_mcp.readers.html import (
    Node,
    normalize_space,
    page_title,
    page_version,
    parse_html,
    render_text,
    section_body_nodes,
    section_id_map,
    section_text,
)

PARAM_KINDS = ("input_object", "output_object", "input_control", "output_control")

_SIGNATURE_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*)\)\s*$", re.S)
_PAREN_GROUP_RE = re.compile(r"\(([^()]*)\)")
_PARDESC_PREFIXES = ("Default:", "Suggested values:", "Value range:", "List of values:")


class OperatorParseError(Exception):
    """页面不是可解析的算子参考页。"""


@dataclass(frozen=True)
class OperatorParam:
    name: str
    kind: str
    type_name: str
    description: str
    default: str | None = None
    suggested: str | None = None
    value_range: str | None = None


@dataclass(frozen=True)
class OperatorDoc:
    name: str
    title: str
    one_liner: str
    signature: str | None
    image_params: tuple[str, ...]
    control_params: tuple[str, ...]
    description: str
    parameters: tuple[OperatorParam, ...]
    see_also: tuple[str, ...]
    predecessors: tuple[str, ...]
    successors: tuple[str, ...]
    alternatives: tuple[str, ...]
    module: str
    version: str | None
    extras: dict[str, str] = field(default_factory=dict)
    normalized_description: str = ""


def _split_signature(signature: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """"name(A, B : C : D, E : )" → (图像参数, 控制参数)。"""
    match = _SIGNATURE_RE.match(signature)
    if not match:
        return (), ()
    body = match.group(2)
    parts = body.split(":")
    image_part = parts[0] if parts else ""
    control_part = parts[2] if len(parts) > 2 else ""

    def names(chunk: str) -> tuple[str, ...]:
        return tuple(item.strip() for item in chunk.split(",") if item.strip())

    return names(image_part), names(control_part)


def _linked_operators(nodes: list[Node]) -> tuple[str, ...]:
    """从章节里的 ``<a href="x.html">`` 提取关联算子名（页内锚点不算）。"""
    names: list[str] = []
    for node in nodes:
        for link in node.find_all("a"):
            href = link.attrs.get("href", "")
            match = re.fullmatch(r"([a-z0-9_]+)\.html", href)
            if match:
                names.append(match.group(1))
    return tuple(dict.fromkeys(names))


def _param_kind(head_text: str) -> tuple[str, int] | None:
    """从 parhead 里取参数种类与括号组结束位置。

    实测基线 24.11.1.0 存在带修饰的写法：``(input_control, state is modified)``，
    因此不能按 ``"(input_control)"`` 全等匹配，只取括号组里的第一个词元。
    返回 ``(kind, 右括号下标)``；没有可识别的种类时返回 ``None``。
    """
    for match in _PAREN_GROUP_RE.finditer(head_text):
        tokens = [token.strip() for token in match.group(1).split(",")]
        if tokens and tokens[0] in PARAM_KINDS:
            return tokens[0], match.end()
    return None


def _param_from_div(div: Node) -> OperatorParam | None:
    name_span = None
    kind = ""
    type_name = ""
    for span in div.find_all("span"):
        if "parname" in span.classes():
            name_span = span
            break
    if name_span is None:
        return None
    # parname 的文本是 "Image (input_object)"：参数名只取 <code> 里的内容，
    # 否则参数名会带上种类后缀，与签名里的名字对不上。
    codes = name_span.find_all("code")
    raw = normalize_space(codes[0].text()) if codes else normalize_space(name_span.text())
    name = raw.split(" (", 1)[0].strip()
    if not name:
        return None

    head = div.find_all("div")
    head_text = normalize_space(head[0].text()) if head else normalize_space(div.text())
    detected = _param_kind(head_text)
    if detected is None:
        return None
    kind, kind_end = detected

    # 类型：parhead 里种类括号组与 "→" 之间的是 HALCON 类型（如 number(-array)），
    # "→" 之后是 HDevelop 侧类型（object 等）；这里保留前者。
    tail = head_text[kind_end:].strip()
    type_name = normalize_space(tail.split("→", 1)[0])

    description = ""
    default = None
    suggested = None
    value_range = None
    for para in div.find_all("p"):
        if "pardesc" not in para.classes():
            continue
        text = normalize_space(para.text())
        if not text:
            continue
        matched_prefix = next((p for p in _PARDESC_PREFIXES if text.startswith(p)), None)
        if matched_prefix == "Default:":
            default = normalize_space(text[len("Default:") :])
        elif matched_prefix == "Suggested values:":
            suggested = normalize_space(text[len("Suggested values:") :])
        elif matched_prefix == "Value range:":
            value_range = normalize_space(text[len("Value range:") :])
        elif matched_prefix is not None:
            continue
        else:
            description = f"{description} {text}".strip()

    return OperatorParam(
        name=name,
        kind=kind,
        type_name=type_name,
        description=description,
        default=default,
        suggested=suggested,
        value_range=value_range,
    )


def parse_operator_html(html: str, *, source: Path | None = None) -> OperatorDoc:
    root = parse_html(html, language="hdevelop")
    title = page_title(root)
    version = page_version(title)

    name = ""
    h1 = root.by_id("sec_name")
    if h1 is None:
        # Class 页（HBarCode 等）的 <h1> 没有 id，但仍取第一个词作为名称；
        # 没有 sec_synopsis 的页面最终会因 signature=None 被判为非算子页。
        headings = root.find_all("h1")
        h1 = headings[0] if headings else None
    if h1 is not None:
        name = normalize_space(h1.text()).split(" ")[0]
    if not name:
        name = (source.stem if source is not None else "").strip()
    if not name:
        raise OperatorParseError("无法确定算子名")

    # `<h2>Name</h2>` 没有 id，按文本挑出来（其余有 sec_* id）。
    name_head = next(
        (node for node in root.find_all("h2") if normalize_space(node.text()) == "Name"),
        None,
    )
    sections = section_id_map(root)

    one_liner = ""
    if name_head is not None:
        one_liner = " ".join(
            render_text(item)
            for item in section_body_nodes(root, name_head)
            if item.tag in ("p", "div")
        ).strip()

    signature: str | None = None
    if "sec_synopsis" in sections:
        for node in section_body_nodes(root, sections["sec_synopsis"]):
            if node.tag != "code":
                continue
            text = normalize_space(node.text())
            if "(" in text and text.split("(", 1)[0].endswith(name):
                signature = text
                break
    description = ""
    normalized_description = ""
    if "sec_description" in sections:
        description = section_text(root, sections["sec_description"], normalize=False)
        normalized_description = section_text(
            root, sections["sec_description"], normalize=True
        )

    params: list[OperatorParam] = []
    if "sec_parameters" in sections:
        for node in section_body_nodes(root, sections["sec_parameters"]):
            if node.tag == "div" and "par" in node.classes():
                param = _param_from_div(node)
                if param is not None:
                    params.append(param)

    def section_names(section_id: str) -> tuple[str, ...]:
        node = sections.get(section_id)
        if node is None:
            return ()
        return _linked_operators(section_body_nodes(root, node))

    module = ""
    if "sec_module" in sections:
        module = normalize_space(section_text(root, sections["sec_module"], normalize=False))

    image_names, control_names = (
        _split_signature(signature) if signature else ((), ())
    )
    extras: dict[str, str] = {}
    if "sec_attention" in sections:
        attr = normalize_space(section_text(root, sections["sec_attention"], normalize=False))
        if attr:
            extras["attention"] = attr
    if "sec_execution" in sections:
        info = normalize_space(section_text(root, sections["sec_execution"], normalize=False))
        if info:
            extras["execution"] = info
    if "sec_example_all" in sections:
        sample = section_text(root, sections["sec_example_all"], normalize=False)
        if sample:
            extras["example"] = sample[:2000]

    return OperatorDoc(
        name=name,
        title=title,
        one_liner=one_liner,
        signature=signature,
        image_params=image_names,
        control_params=control_names,
        description=description,
        parameters=tuple(params),
        see_also=section_names("sec_see"),
        predecessors=section_names("sec_predecessors"),
        successors=section_names("sec_successors"),
        alternatives=section_names("sec_alternatives"),
        module=module,
        version=version,
        extras=extras,
        normalized_description=normalized_description,
    )


