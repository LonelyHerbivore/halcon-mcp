"""HDevelop 源文件（.hdev / .hdvp）解析。

格式（HALCON 24.11 实测）：UTF-8 的 XML，
``<hdevelop halcon_version="24.11.1.0"><procedure name="main"><body>``；
body 的直接子元素就是程序行：``<l>`` 是语句行，``<c>`` 是注释行（文本自带 ``*``）。

行号语义：本模块把**所有 procedure 的 body 子元素按文档顺序展平**后从 1 开始编号。
HDevelop 自身的行号与文件物理行号都不等于该值，因此工具输出必须显式标注
``line_scheme="procedure_body_flattened"``，避免被误当成原文件行号使用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from halcon_mcp.readers.source import SourceError, parse_source

_OPERATOR_CALL = re.compile(r"^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")
_KEYWORDS = {
    "if",
    "elseif",
    "else",
    "endif",
    "for",
    "endfor",
    "while",
    "endwhile",
    "repeat",
    "until",
    "switch",
    "case",
    "endswitch",
    "break",
    "continue",
    "return",
    "stop",
    "try",
    "catch",
    "endtry",
    "throw",
    "exit",
    "import",
}


class HDevelopParseError(Exception):
    """文件不是可解析的 HDevelop XML。"""


@dataclass(frozen=True)
class CodeLine:
    number: int
    kind: str  # "statement" | "comment"
    text: str
    procedure: str
    physical_line: int | None = None  # 原始 XML 文件中的行号（可复现核对）

    @property
    def is_comment(self) -> bool:
        return self.kind == "comment"


@dataclass(frozen=True)
class Procedure:
    name: str
    line_numbers: tuple[int, ...]


@dataclass(frozen=True)
class HDevelopFile:
    path: Path
    halcon_version: str | None
    file_version: str | None
    procedures: tuple[Procedure, ...]
    lines: tuple[CodeLine, ...]

    @property
    def title(self) -> str:
        return self.path.stem

    def operators(self) -> tuple[str, ...]:
        """按出现顺序去重的算子调用名（不含控制关键字与过程调用）。"""
        seen: dict[str, None] = {}
        for line in self.lines:
            if line.is_comment:
                continue
            match = _OPERATOR_CALL.match(line.text)
            if not match:
                continue
            name = match.group(1)
            if name in _KEYWORDS:
                continue
            seen.setdefault(name, None)
        return tuple(seen)

    def comment_summary(self, max_chars: int = 400) -> str:
        """取文件开头连续的注释行作为说明（官方示例的惯例）。"""
        parts: list[str] = []
        for line in self.lines:
            if not line.is_comment:
                if parts:
                    break
                continue
            text = line.text.lstrip("*").strip()
            if text.startswith("****"):
                continue
            if text:
                parts.append(text)
            if sum(len(p) + 1 for p in parts) > max_chars:
                break
        summary = " ".join(parts)
        return summary[:max_chars].strip()


def read_hdevelop(path: Path) -> HDevelopFile:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise HDevelopParseError(f"无法读取 {path}: {exc}") from exc
    try:
        document = parse_source(raw)
    except SourceError as exc:
        raise HDevelopParseError(f"不是有效的 HDevelop XML: {path}: {exc}") from exc
    root = document.root
    procedures = [
        Procedure(item.name, tuple(line.legacy_line for line in item.lines))
        for item in document.procedures
    ]
    lines = [
        CodeLine(line.legacy_line, line.kind, line.text.rstrip("\n"), item.name,
                 line.physical_line)
        for item in document.procedures
        for line in item.lines
    ]
    return HDevelopFile(
        path=path,
        halcon_version=root.get("halcon_version"),
        file_version=root.get("file_version"),
        procedures=tuple(procedures),
        lines=tuple(lines),
    )
