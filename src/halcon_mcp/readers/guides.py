"""指南章节的按需读取（HTML 章节页 / PDF 页）。

- HTML：使用 :mod:`halcon_mcp.readers.html` 解析，按标题提取正文；
- PDF：使用 pypdf **只提取请求页**，不预转换整本手册；
- 文本长度受 ``max_chars`` 限制，超出时显式标记截断。

图表、公式在 PDF 中通常不可提取（或提取成乱码），此时返回 ``extraction_note``
提示以原始页面为准，绝不编造内容。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from halcon_mcp.readers.html import (
    Node,
    normalize_space,
    parse_html,
    render_text,
    section_nodes,
)

DEFAULT_MAX_CHARS = 4000
MAX_MAX_CHARS = 20000

_HEADING_TAGS = ("h2", "h3", "h4", "h5", "h6")


class GuideReadError(Exception):
    """指南不可读取（文件缺失、页码越界、格式不支持）。"""


@dataclass(frozen=True)
class GuideText:
    text: str
    title: str
    path: Path
    page: int | None
    truncated: bool
    extraction_note: str | None = None
    section: str | None = None
    section_titles: tuple[str, ...] = ()

    @property
    def section_count(self) -> int:
        return len(self.section_titles)


def _clip(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


_UI_CLASSES = {
    "breadcrumb",
    "tabbar",
    "indexlink",
    "footer",
    "toc",
    "navigation",
    "navbar",
    "webbar",
}


def _strip_ui(node: Node) -> None:
    """就地删除页面导航/页脚子树。

    HALCON 手册页把语言切换 tab（HDevelop/.NET/Python…）、面包屑和页脚都放在
    正文容器里；不剔除的话，章节文本会以 "HDevelop .NET Python C++ C" 开头。
    """
    kept: list[Node | str] = []
    for child in node.children:
        if isinstance(child, Node):
            if child.classes() & _UI_CLASSES:
                continue
            _strip_ui(child)
        kept.append(child)
    node.children = kept


def html_sections(path: Path) -> list[str]:
    """HTML 指南里的章节标题（文档顺序，h2..h6）。"""
    root = parse_html(path.read_text(encoding="utf-8", errors="replace"))
    body = _main_body(root)
    _strip_ui(body if body is not None else root)
    titles: list[str] = []
    for node in section_nodes(body if body is not None else root):
        if node.tag in _HEADING_TAGS:
            text = normalize_space(render_text(node))
            if text:
                titles.append(text)
    return titles


def _select_section(
    nodes: list[Node], selector: str
) -> tuple[Node | None, list[Node], str]:
    """按标题选择章节。

    ``selector`` 支持两种写法：
    - 1 起始的序号（"3"），对应 :func:`html_sections` 的顺序；
    - 标题文本的不区分大小写子串（"Calibration Object"）。
    返回 (标题节点, 该章节的正文节点, 错误说明)。
    """
    headings = [node for node in nodes if node.tag in _HEADING_TAGS]
    chosen: Node | None = None
    if selector.isdigit():
        index = int(selector)
        if 1 <= index <= len(headings):
            chosen = headings[index - 1]
    else:
        needle = selector.strip().lower()
        for heading in headings:
            if needle and needle in normalize_space(render_text(heading)).lower():
                chosen = heading
                break
    if chosen is None:
        available = [normalize_space(render_text(h)) for h in headings][:20]
        return None, [], f"未找到章节 {selector!r}；可用章节: {available}"

    # 章节正文到下一个同级或更高级标题为止，避免把子章节整段吞掉。
    level = int(chosen.tag[1])
    start = nodes.index(chosen)
    collected: list[Node] = []
    for node in nodes[start + 1 :]:
        if node.tag in _HEADING_TAGS and int(node.tag[1]) <= level:
            break
        collected.append(node)
    # section_nodes 是扁平列表（含嵌套）。若某个容器已在结果里，它的后代会被
    # 再渲染一次，正文就重复了；这里只保留最外层的节点。用 id() 判等：
    # Node 是 dataclass，`==` 会做结构比较，内容相同的兄弟节点会被误判为同一个。
    nested: set[int] = set()
    top_level: list[Node] = []
    for node in collected:
        if id(node) in nested:
            continue
        top_level.append(node)
        nested.update(id(child) for child in node.iter() if child is not node)
    return chosen, top_level, ""


def read_html_section(
    path: Path, *, section: str | None = None, max_chars: int = DEFAULT_MAX_CHARS
) -> GuideText:
    if not path.is_file():
        raise GuideReadError(f"章节文件不存在: {path}")
    root = parse_html(path.read_text(encoding="utf-8", errors="replace"))
    title = ""
    for node in root.find_all("title"):
        title = normalize_space(node.text())
        break

    body = _main_body(root)
    if body is not None:
        _strip_ui(body)
    base = body if body is not None else root
    nodes = section_nodes(base)
    sections = tuple(
        normalize_space(render_text(node))
        for node in nodes
        if node.tag in _HEADING_TAGS
    )

    section_name: str | None = None
    extraction_note: str | None = None
    if section is not None and str(section).strip():
        chosen, collected, error = _select_section(nodes, str(section).strip())
        if chosen is None:
            raise GuideReadError(error)
        section_name = normalize_space(render_text(chosen))
        pieces = [render_text(node).strip() for node in collected]
        text = "\n".join(piece for piece in pieces if piece)
        if not text.strip():
            extraction_note = f"章节 {section_name!r} 未提取到正文文本"
    else:
        text = render_text(base)
        if not text.strip():
            _strip_ui(root)
            text = render_text(root)

    text, truncated = _clip(text, max_chars)
    if extraction_note is None and not text.strip():
        extraction_note = "该章节未提取到正文文本"
    return GuideText(
        text=text,
        title=title or path.stem,
        path=path,
        page=None,
        truncated=truncated,
        extraction_note=extraction_note,
        section=section_name,
        section_titles=sections,
    )


def _main_body(root: Node) -> Node | None:
    for node in root.iter():
        classes = node.classes()
        if "body_main" in classes or "content" in classes:
            return node
    for node in root.find_all("body"):
        return node
    return None


def read_pdf_page(
    path: Path, page: int, *, max_chars: int = DEFAULT_MAX_CHARS
) -> GuideText:
    if not path.is_file():
        raise GuideReadError(f"PDF 文件不存在: {path}")
    if page < 1:
        raise GuideReadError(f"页码必须 >= 1，收到 {page}")
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖已锁定
        raise GuideReadError("缺少 pypdf，无法读取 PDF") from exc

    try:
        reader = PdfReader(str(path))
        total = len(reader.pages)
        if page > total:
            raise GuideReadError(f"页码 {page} 超出范围（共 {total} 页）")
        raw = reader.pages[page - 1].extract_text() or ""
    except GuideReadError:
        raise
    except Exception as exc:  # pypdf 对损坏文件抛多种异常
        raise GuideReadError(f"PDF 解析失败: {exc}") from exc

    text = normalize_space(raw.replace(" ", " "))
    text, truncated = _clip(text, max_chars)
    note = None
    if not text.strip():
        note = "该页未提取到文本（可能为纯图片/扫描页），请查阅原始 PDF 页面"
    return GuideText(
        text=text,
        title=path.stem,
        path=path,
        page=page,
        truncated=truncated,
        extraction_note=note,
    )


def clamp_max_chars(value: int | None) -> int:
    if value is None:
        return DEFAULT_MAX_CHARS
    return max(200, min(int(value), MAX_MAX_CHARS))
