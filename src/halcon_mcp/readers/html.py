"""官方 HTML（Operator Reference / 手册页）解析。

HALCON 的算子页把 HDevelop / C / C++ / .NET / Python 五种签名放在同一 HTML 里，
用 ``data-if`` 属性区分，默认只显示 HDevelop。本模块在解析时**剔除**非 HDevelop
子树，避免把别的语言签名误当成 HDevelop 签名输出。

只用标准库：不引入 HTML 解析依赖，也不执行页面里的脚本。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_SKIP_TAGS = {"script", "style", "svg"}
_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
_BLOCK_TAGS = {
    "p",
    "div",
    "li",
    "ul",
    "ol",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "tr",
    "table",
    "pre",
    "dl",
    "dt",
    "dd",
    "br",
}


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                parts.append(child.text())
        return "".join(parts)

    def iter(self) -> list[Node]:
        found = [self]
        for child in self.children:
            if not isinstance(child, str):
                found.extend(child.iter())
        return found

    def find_all(self, tag: str) -> list[Node]:
        """所有后代中匹配 tag 的节点（不含自身）。"""
        return [n for n in self.iter() if n.tag == tag and n is not self]

    def by_id(self, node_id: str) -> Node | None:
        for node in self.iter():
            if node.attrs.get("id") == node_id:
                return node
        return None

    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())


class _TreeBuilder(HTMLParser):
    """构建最小 DOM；跳过非 HDevelop 语言子树与脚本/样式。"""

    def __init__(self, language: str = "hdevelop") -> None:
        super().__init__(convert_charrefs=True)
        self._language = language
        self._root = Node("#document")
        self._stack: list[Node] = [self._root]
        self._skip_depth = 0

    @property
    def root(self) -> Node:
        return self._root

    def _should_skip(self, tag: str, attrs: dict[str, str]) -> bool:
        if tag in _SKIP_TAGS:
            return True
        data_if = attrs.get("data-if")
        return bool(data_if) and data_if != self._language

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if self._skip_depth:
            if tag not in _VOID_TAGS:
                self._skip_depth += 1
            return
        if self._should_skip(tag, attr_map):
            self._skip_depth = 1
            return
        node = Node(tag, attr_map)
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth or self._should_skip(tag, {k: (v or "") for k, v in attrs}):
            return
        self._stack[-1].children.append(Node(tag, {k: (v or "") for k, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            self._skip_depth -= 1
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if data.strip() or " " in data:
            self._stack[-1].children.append(data)


def parse_html(html: str, *, language: str = "hdevelop") -> Node:
    builder = _TreeBuilder(language)
    builder.feed(html)
    builder.close()
    return builder.root


def render_text(node: Node) -> str:
    """把节点渲染成便于阅读的纯文本（保留段落与换行）。"""
    out: list[str] = []

    def walk(current: Node) -> None:
        if current.tag in _BLOCK_TAGS and out and not out[-1].endswith("\n"):
            out.append("\n")
        for child in current.children:
            if isinstance(child, str):
                out.append(child)
            else:
                walk(child)
        if current.tag in _BLOCK_TAGS:
            out.append("\n")

    walk(node)
    text = "".join(out)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(" ", " ")).strip()


def page_title(root: Node) -> str:
    for node in root.find_all("title"):
        text = normalize_space(node.text())
        if text:
            return text
    return ""


_VERSION_IN_TITLE = re.compile(r"Version\s+(\d+\.\d+(?:\.\d+)?(?:\.\d+)?)")


def page_version(title: str) -> str | None:
    match = _VERSION_IN_TITLE.search(title)
    return match.group(1) if match else None


def section_id_map(root: Node) -> dict[str, Node]:
    """按 ``<h2 id="sec_*">`` 切分章节：返回 {section_id: 冒号}。

    返回的是 h2 本身，调用方用 :func:`section_text` 取到下一个 h2 之前的正文。
    """
    sections: dict[str, Node] = {}
    for node in root.find_all("h2"):
        node_id = node.attrs.get("id", "")
        if node_id.startswith("sec_"):
            sections[node_id] = node
    return sections


def _flatten(node: Node, out: list[Node]) -> None:
    for child in node.children:
        if isinstance(child, Node):
            out.append(child)
            _flatten(child, out)


def section_nodes(root: Node) -> list[Node]:
    """文档顺序的节点列表（含嵌套），用于按 h2 边界切片。"""
    flat: list[Node] = []
    _flatten(root, flat)
    return flat


_FOOTER_CLASSES = {"footer", "indexlink", "copyright", "socialmedia"}
_STOP_TAGS = {"h1", "h2", "hr"}


def section_body_nodes(root: Node, node: Node) -> list[Node]:
    """某个 h2 到下一个标题之间的节点序列（遇到页脚即停止）。

    HALCON 页面把 ``div.footer`` 放在正文末尾却没有后续标题，若不在页脚处截断，
    最后一个章节（``Module``）会把版权信息一并吞进去。
    """
    flat = section_nodes(root)
    try:
        start = next(i for i, item in enumerate(flat) if item is node)
    except StopIteration:
        return []
    body: list[Node] = []
    for item in flat[start + 1 :]:
        if item.tag in _STOP_TAGS or item.classes() & _FOOTER_CLASSES:
            break
        body.append(item)
    return body


def section_text(root: Node, node: Node, *, normalize: bool = False) -> str:
    """章节正文：仅渲染最外层块，按规范化文本去除精确重复块。

    ``normalize=False`` 保留 0.5.x 的 DFS 渲染，供旧 description 默认路径使用。
    """
    body = section_body_nodes(root, node)
    if not normalize:
        return "\n".join(
            text for item in body if item.tag in _BLOCK_TAGS
            if (text := render_text(item)).strip()
        ).strip()

    allowed = {id(item) for item in body}
    covered: set[int] = set()
    seen: set[str] = set()

    def clean(item: Node) -> Node | None:
        if id(item) not in allowed:
            return None
        key = normalize_space(render_text(item)) if item.tag in _BLOCK_TAGS else ""
        if key and key in seen:
            return None
        children: list[Node | str] = []
        for child in item.children:
            if isinstance(child, str):
                children.append(child)
            elif (cleaned := clean(child)) is not None:
                children.append(cleaned)
        # 先检查再登记：父块与其唯一子块文本相同不等于两个独立重复块。
        if key:
            seen.add(key)
        return Node(item.tag, item.attrs, children)

    pieces: list[str] = []
    for item in body:
        if item.tag not in _BLOCK_TAGS or id(item) in covered:
            continue
        covered.update(id(child) for child in item.iter())
        if (cleaned := clean(item)) is not None and (text := render_text(cleaned)):
            pieces.append(text)
    return "\n".join(pieces).strip()


def find_by_id(root: Node, node_id: str) -> Node | None:
    return root.by_id(node_id)


def anchor_names(root: Node) -> list[str]:
    """页面里出现在 ``<code><a href="x.html"><i>Name</i></a></code>`` 的算子名。"""
    names: list[str] = []
    for node in root.find_all("code"):
        for link in node.find_all("a"):
            href = link.attrs.get("href", "")
            if not href.endswith(".html") or href.startswith("#"):
                continue
            text = normalize_space(link.text())
            if text and re.fullmatch(r"[a-z0-9_]+", text):
                names.append(text)
    return names
