"""HDevelop 源文件的结构校验与错误定位。

与 :mod:`halcon_mcp.writers.hdevelop` 配合：生成之后、交给 HALCON 之前先用本模块
做静态检查，把「XML 坏了 / 结构不对 / HDevelop 一定加载不了」的问题在本地报出来，
并给出**两套行号**：

- ``physical_line``：该节点在 .hdev 文件里的物理行号（1 起，可直接按行打开）；
- ``body_line``：procedure body 展平后的行号（与 :mod:`readers.hdevelop` 的
  ``procedure_body_flattened`` 方案一致，HDevelop 报错里用的也是这个）。

本模块只读、不执行 HALCON、不修改文件。它不能替代真实 ``hrun -b -P`` 加载：
结构合法 ≠ 语句里的算子调用合法，后者只有 HALCON 自己能判定。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_LINE_TAG = re.compile(r"<(l|c)(?:\s[^>]*)?>")
_PROCEDURE_TAG = re.compile(r"<procedure(?:\s[^>]*)?>")


@dataclass(frozen=True)
class Diagnostic:
    """一条可定位的问题。``severity`` 为 error 时 HALCON 一定加载失败。"""

    code: str
    message: str
    severity: str = "error"
    procedure: str | None = None
    body_line: int | None = None
    physical_line: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "procedure": self.procedure,
            "body_line": self.body_line,
            "physical_line": self.physical_line,
            "location": self.describe(),
        }

    def describe(self) -> str:
        parts: list[str] = []
        if self.procedure:
            parts.append(f"procedure={self.procedure}")
        if self.body_line is not None:
            parts.append(f"body_line={self.body_line}")
        if self.physical_line is not None:
            parts.append(f"physical_line={self.physical_line}")
        return " ".join(parts) if parts else "文件级"


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    diagnostics: tuple[Diagnostic, ...]
    procedures: tuple[str, ...]
    body_lines: int
    has_main: bool
    halcon_version: str | None
    file_version: str | None

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        return tuple(item for item in self.diagnostics if item.severity == "error")

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return tuple(item for item in self.diagnostics if item.severity != "error")

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "procedures": list(self.procedures),
            "body_lines": self.body_lines,
            "has_main": self.has_main,
            "halcon_version": self.halcon_version,
            "file_version": self.file_version,
            "errors": [item.as_dict() for item in self.errors],
            "warnings": [item.as_dict() for item in self.warnings],
        }


def _line_offsets(text: str) -> list[tuple[str, int]]:
    """按文档顺序列出每个 ``<l>``/``<c>`` 的标签与其所在物理行号。"""
    return [
        (match.group(1), text.count("\n", 0, match.start()) + 1)
        for match in _LINE_TAG.finditer(text)
    ]


def _procedure_offsets(text: str) -> list[int]:
    return [
        text.count("\n", 0, match.start()) + 1 for match in _PROCEDURE_TAG.finditer(text)
    ]


def validate_text(
    text: str, *, require_main: bool = False, source: str = "<memory>"
) -> ValidationResult:
    """校验一段 HDevelop XML 文本。"""
    diagnostics: list[Diagnostic] = []
    stripped = text.lstrip("﻿ \t\r\n")
    if not stripped:
        return ValidationResult(
            ok=False,
            diagnostics=(
                Diagnostic(
                    "empty_source",
                    f"{source}: 内容为空；纯文本或空文件都不是可加载的 .hdev",
                    physical_line=1,
                ),
            ),
            procedures=(),
            body_lines=0,
            has_main=False,
            halcon_version=None,
            file_version=None,
        )
    if not stripped.startswith("<"):
        return ValidationResult(
            ok=False,
            diagnostics=(
                Diagnostic(
                    "not_xml",
                    f"{source}: 不是 XML。HALCON 24.11 的 .hdev 是 XML 文档，"
                    "把纯文本改名成 .hdev 会报 'The file is not a valid XML file'。"
                    "请用生成器生成骨架。",
                    physical_line=1,
                ),
            ),
            procedures=(),
            body_lines=0,
            has_main=False,
            halcon_version=None,
            file_version=None,
        )

    try:
        root = ET.fromstring(text.lstrip("﻿"))
    except ET.ParseError as exc:
        # ElementTree 的 position 就是物理行/列，可直接回给 Agent 定位。
        line, column = getattr(exc, "position", (None, None))
        return ValidationResult(
            ok=False,
            diagnostics=(
                Diagnostic(
                    "xml_parse_error",
                    f"{source}: XML 解析失败：{exc}",
                    physical_line=line,
                ),
            ),
            procedures=(),
            body_lines=0,
            has_main=False,
            halcon_version=None,
            file_version=None,
        )

    if root.tag != "hdevelop":
        diagnostics.append(
            Diagnostic(
                "wrong_root",
                f"{source}: 根元素必须是 <hdevelop>，实际是 <{root.tag}>",
                physical_line=1,
            )
        )

    procedure_lines = _procedure_offsets(text)
    line_tags = _line_offsets(text)
    tag_cursor = 0
    body_counter = 0
    names: list[str] = []
    has_main = False

    for index, procedure in enumerate(root.findall("procedure")):
        physical = procedure_lines[index] if index < len(procedure_lines) else None
        name = procedure.get("name") or ""
        if not name:
            diagnostics.append(
                Diagnostic(
                    "missing_procedure_name",
                    f"{source}: <procedure> 缺少 name 属性",
                    physical_line=physical,
                )
            )
            continue
        if not _IDENTIFIER.match(name):
            diagnostics.append(
                Diagnostic(
                    "invalid_procedure_name",
                    f"{source}: procedure 名不是合法标识符: {name!r}",
                    procedure=name,
                    physical_line=physical,
                )
            )
        if name in names:
            diagnostics.append(
                Diagnostic(
                    "duplicate_procedure",
                    f"{source}: procedure 重名: {name}",
                    procedure=name,
                    physical_line=physical,
                )
            )
        names.append(name)
        if name == "main":
            has_main = True

        body = procedure.find("body")
        if body is None:
            diagnostics.append(
                Diagnostic(
                    "missing_body",
                    f"{source}: procedure {name} 缺少 <body>",
                    procedure=name,
                    physical_line=physical,
                )
            )
            continue
        if procedure.find("interface") is None:
            # HALCON 能加载，但 HDevelop 自己保存的文件总有该节点；提示而不拦。
            diagnostics.append(
                Diagnostic(
                    "missing_interface",
                    f"{source}: procedure {name} 缺少 <interface>（HALCON 可加载，"
                    "但不符合 HDevelop 的保存格式）",
                    severity="warning",
                    procedure=name,
                    physical_line=physical,
                )
            )

        for child in body:
            if child.tag not in ("l", "c"):
                diagnostics.append(
                    Diagnostic(
                        "unknown_body_element",
                        f"{source}: <body> 下出现非 <l>/<c> 元素 <{child.tag}>；"
                        "HALCON 会忽略它，但语句会因此丢失",
                        severity="warning",
                        procedure=name,
                    )
                )
                continue
            body_counter += 1
            current = body_counter
            tag, physical_line = (
                line_tags[tag_cursor] if tag_cursor < len(line_tags) else (child.tag, None)
            )
            tag_cursor += 1
            if tag != child.tag:
                physical_line = None  # 标签顺序对不上时宁可不给行号
            content = child.text or ""
            if child.tag == "c":
                # 实测（HALCON 24.11.1.0，hrun -b -P）：空 / 纯空白 / 自闭合的
                # <c> 都能加载（exit 0），HDevelop 自己保存的官方示例里也存在
                # 这类节点；只有**非空且不以 `*` 开头**的注释才会报
                # invalid program line。因此空注释放行，不能判错。
                if content.strip() and not content.lstrip().startswith("*"):
                    diagnostics.append(
                        Diagnostic(
                            "comment_without_star",
                            f"{source}: 非空注释 <c> 的文本必须以 '*' 开头，"
                            f"否则 HALCON 报 invalid program line（内容: {content[:40]!r}）；"
                            "空注释可以不带 '*'",
                            procedure=name,
                            body_line=current,
                            physical_line=physical_line,
                        )
                    )
            else:
                if not content.strip():
                    diagnostics.append(
                        Diagnostic(
                            "empty_statement",
                            f"{source}: 语句 <l> 为空",
                            severity="warning",
                            procedure=name,
                            body_line=current,
                            physical_line=physical_line,
                        )
                    )
                elif "\n" in content or "\r" in content:
                    # 实测：单条语句折行可加载（换行被当作空白，`a := 1 +\n2`
                    # 得到 3）；但把两条语句塞进同一个 <l> 会报 invalid program
                    # line。静态检查无法区分二者，因此只给 warning 并说明风险。
                    diagnostics.append(
                        Diagnostic(
                            "multiline_statement",
                            f"{source}: 语句 <l> 内含换行；HALCON 会把换行当作空白，"
                            "单条语句折行仍可加载，但两条语句写进同一 <l> 会报 "
                            "invalid program line。建议一条语句一个 <l>",
                            severity="warning",
                            procedure=name,
                            body_line=current,
                            physical_line=physical_line,
                        )
                    )

    if not names:
        diagnostics.append(
            Diagnostic(
                "no_procedures",
                f"{source}: 没有任何 <procedure>；HALCON 无法执行该文件",
            )
        )
    if require_main and names and not has_main:
        diagnostics.append(
            Diagnostic(
                "missing_main",
                f"{source}: 可执行的 .hdev 需要名为 main 的 procedure；"
                ".hdvp 只作被 import 的库文件",
            )
        )

    return ValidationResult(
        ok=not any(item.severity == "error" for item in diagnostics),
        diagnostics=tuple(diagnostics),
        procedures=tuple(names),
        body_lines=body_counter,
        has_main=has_main,
        halcon_version=root.get("halcon_version"),
        file_version=root.get("file_version"),
    )


def validate_file(path: Path, *, require_main: bool = False) -> ValidationResult:
    """读取文件并校验；读不到文件时返回单条可操作的诊断。"""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return ValidationResult(
            ok=False,
            diagnostics=(
                Diagnostic("unreadable", f"无法读取 {path}: {exc}", physical_line=None),
            ),
            procedures=(),
            body_lines=0,
            has_main=False,
            halcon_version=None,
            file_version=None,
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return ValidationResult(
            ok=False,
            diagnostics=(
                Diagnostic(
                    "not_utf8",
                    f"{path}: 不是 UTF-8 编码（{exc}）；HALCON 24.11 的 .hdev 使用 UTF-8",
                    physical_line=None,
                ),
            ),
            procedures=(),
            body_lines=0,
            has_main=False,
            halcon_version=None,
            file_version=None,
        )
    return validate_text(text, require_main=require_main, source=str(path))


__all__ = ["Diagnostic", "ValidationResult", "validate_file", "validate_text"]
