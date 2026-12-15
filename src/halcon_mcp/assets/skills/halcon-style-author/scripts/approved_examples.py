"""手动提炼的可选内存工具。只排版经人工脱敏及逐段批准的片段，不读写文件。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any


def render_examples(
    decisions: Iterable[dict[str, Any]], *, zero_reason: str = "",
) -> tuple[str, dict[str, bytes]]:
    """返回主文档段落和可纳入清单的文件。批准必须覆盖脱敏正文和完整来源。"""
    sections: list[str] = []
    bodies: set[str] = set()
    for item in decisions:
        if item.get("approved") is not True:
            continue
        if item.get("redacted") is not True:
            raise ValueError("示例尚未完成脱敏复核")
        if len(sections) >= 5:
            raise ValueError("请重新选取至多 5 段示例")

        path, proc = item.get("path"), item.get("procedure")
        start, end = item.get("start_line"), item.get("end_line")
        lines, note = item.get("lines"), item.get("note")
        if not (isinstance(path, str) and re.fullmatch(r"sample-\d+\.hd(?:ev|vp|pl)", path)
                and isinstance(proc, str) and re.fullmatch(r"main|proc_\d+", proc)
                and isinstance(note, str) and note.strip() and note.splitlines() == [note]):
            raise ValueError("请使用脱敏相对文件名、过程别名及单行来源说明")
        if not (type(start) is int and type(end) is int and start >= 1
                and isinstance(lines, list) and 5 <= len(lines) <= 20
                and end - start + 1 == len(lines)
                and all(isinstance(line, str) and line.splitlines() in ([], [line])
                        for line in lines)):
            raise ValueError("每段须对应同一过程内连续 5–20 行")
        body = "\n".join(lines)
        if not any(line.strip() not in {"", "*"} for line in lines) or body in bodies:
            raise ValueError("请移除空白或重复片段")
        bodies.add(body)
        # 别名和显式审批无法识别业务语义。这里只拦截明显的漏脱敏和 Markdown 越界。
        if any(re.search(r"```|[A-Za-z]:[\\/]|\\\\|(?:^|[\s'\"(=])/\w|"
                         r"(?i:password|api[_-]?key|token|secret)\s*[:=]", text)
               for text in [note, *lines]):
            raise ValueError("请重新脱敏并逐段批准")

        sections.append(
            f"## 示例 {len(sections) + 1}\n\n"
            f"`{path}` · Procedure `{proc}` · body_line {start}–{end} · {note}\n\n"
            f"```hdevelop\n{body}\n```\n"
        )
    if not sections:
        if zero_reason not in ("样本不足", "拒绝留存", "无片段获批"):
            raise ValueError("须提供不含来源信息的零段原因")
        return f"获批 0 段（{zero_reason}）。", {}
    # 5 段 × 20 行同时满足 300 行总预算，主文档只放索引。
    index = f"[个人示例](examples.md)（获批 {len(sections)} 段），用于核对排版与注释。"
    return index, {"examples.md": ("# 个人示例\n\n" + "\n".join(sections)).encode()}
