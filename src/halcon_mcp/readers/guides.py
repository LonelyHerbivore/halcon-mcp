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

from halcon_mcp.readers.html import Node, normalize_space, parse_html, render_text

DEFAULT_MAX_CHARS = 4000
MAX_MAX_CHARS = 20000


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


def read_html_section(path: Path, *, max_chars: int = DEFAULT_MAX_CHARS) -> GuideText:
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
    text = render_text(body) if body is not None else ""
    if not text.strip():
        _strip_ui(root)
        text = render_text(root)
    text, truncated = _clip(text, max_chars)
    return GuideText(
        text=text,
        title=title or path.stem,
        path=path,
        page=None,
        truncated=truncated,
        extraction_note=None if text.strip() else "该章节未提取到正文文本",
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
