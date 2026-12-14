"""目录输入的有界快照与 best-effort 静态发现；不推断实际执行绑定。"""

from __future__ import annotations

import heapq
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceError, parse_source
from halcon_mcp.runtime.contract import ContractError, input_file_error

MAX_DIR_INPUTS = 200
MAX_DIR_INPUT_BYTES = 256 * 1024 * 1024
_LITERAL = re.compile(r"'((?:[^']|'')*)'")
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(.*)")
_CALL = re.compile(r"(list_files|list_image_files|read_image)\s*\((.*)\)\s*$", re.IGNORECASE)


def resolve_input_directory(value: str | Path, field: str) -> Path:
    """目录声明必须在派发前可解析且确为目录。"""
    try:
        path = Path(value).expanduser().resolve()
        if not path.is_dir():
            raise ContractError(
                f"目录声明须指向现有目录: {path}",
                kind="input_not_dir",
                field=field,
                details={"path": str(path), "phase": "resolve"},
            )
        return path
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, ContractError):
            raise
        error = input_file_error(value, field, "resolve", exc)
        raise ContractError(str(exc), kind=error["code"], field=field, details=error) from exc


def _arguments(text: str) -> list[str]:
    """只按顶层逗号拆参；字符串、元组与表达式中的逗号不分割。"""
    parts: list[str] = []
    start = depth = index = 0
    quoted = False
    while index < len(text):
        char = text[index]
        if char == "'":
            if quoted and text[index : index + 2] == "''":
                index += 2
                continue
            quoted = not quoted
        elif not quoted:
            if char in "([":
                depth += 1
            elif char in ")]":
                depth -= 1
            elif char == "," and depth == 0:
                parts.append(text[start:index].strip())
                start = index + 1
        index += 1
    parts.append(text[start:].strip())
    return parts


def discover_directories(
    script_text: str,
    base_dir: Path,
) -> tuple[list[Path], list[Path], list[str]]:
    """只认同过程紧邻单次字面量赋值；不跨过程、分支或表达式传播常量。"""
    try:
        document = parse_source(script_text)
    except SourceError:
        return [], [], []
    directories: list[Path] = []
    image_files: list[Path] = []
    unresolved: list[str] = []
    for procedure in document.procedures:
        statements = [
            line for line in procedure.lines if line.kind == "statement" and line.text.strip()
        ]
        assignments: dict[str, int] = {}
        for line in statements:
            match = _ASSIGN.fullmatch(line.text.strip())
            if match:
                name = match[1]
                assignments[name] = assignments.get(name, 0) + 1
        previous = ""
        for line in statements:
            text = line.text.strip()
            call = _CALL.fullmatch(text)
            if call:
                operator = call[1].lower()
                arguments = _arguments(call[2])
                index = 1 if operator == "read_image" else 0
                expression = arguments[index] if len(arguments) > index else "<missing>"
                literal = _LITERAL.fullmatch(expression)
                assignment = _ASSIGN.fullmatch(previous)
                if (
                    not literal
                    and assignment
                    and assignment[1] == expression
                    and assignments.get(expression) == 1
                ):
                    literal = _LITERAL.fullmatch(assignment[2])
                if literal and operator == "read_image":
                    raw = literal[1].replace("''", "'")
                    try:
                        path = Path(raw).expanduser()
                        image_files.append(
                            (path if path.is_absolute() else base_dir / path).resolve()
                        )
                    except (OSError, RuntimeError, ValueError) as exc:
                        unresolved.append(
                            f"{procedure.name}:{line.body_line} read_image 路径 {raw!r} 无法解析: {exc}"
                        )
                elif literal:
                    raw = literal[1].replace("''", "'")
                    try:
                        path = Path(raw).expanduser()
                        directories.append(
                            (path if path.is_absolute() else base_dir / path).resolve()
                        )
                    except (OSError, RuntimeError, ValueError) as exc:
                        unresolved.append(
                            f"{procedure.name}:{line.body_line} {operator} 目录 {raw!r} 无法解析: {exc}"
                        )
                elif operator == "read_image":
                    unresolved.append(
                        f"{procedure.name}:{line.body_line} read_image 未解析图像路径 {expression!r}；"
                        "请用 extra_inputs 或 iconic_inputs 声明对应输入。"
                    )
                else:
                    unresolved.append(
                        f"{procedure.name}:{line.body_line} {operator} 未解析目录 {expression!r}；"
                        "请用 extra_input_dirs 声明对应输入目录。"
                    )
            previous = text
    return directories, image_files, unresolved


@dataclass
class DirectoryInputs:
    """执行前冻结目录清单，执行后只复核同一批文件，绝不重新枚举。"""

    files: dict[Path, dict[str, Any]] = field(default_factory=dict)
    static_files: list[Path] = field(default_factory=list)
    directories: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    truncated: bool = False


def expand_input_directories(
    declared: tuple[Path, ...],
    script_text: str,
    base_dir: Path,
) -> DirectoryInputs:
    """所有目录合计最多 200 文件 / 256 MiB，只取文件名排序后的前缀，不跟随链接。"""
    static, image_files, unresolved = discover_directories(script_text, base_dir)
    result = DirectoryInputs(static_files=list(dict.fromkeys(image_files)), unresolved=unresolved)
    candidates = [
        (
            resolve_input_directory(path, f"extra_input_dirs[{index}]"),
            "declared",
            f"extra_input_dirs[{index}]",
        )
        for index, path in enumerate(declared)
    ]
    candidates.extend((path, "static", "") for path in static)
    seen: set[Path] = set()
    total_bytes = 0
    for directory, source, via in candidates:
        if directory in seen:
            continue
        seen.add(directory)
        metadata: dict[str, Any] = {"directory": str(directory)}
        declaration: dict[str, Any] = {"path": str(directory), "source": source, "recursive": False}
        if via:
            metadata["declared_via"] = declaration["declared_via"] = via
        else:
            metadata.update(discovery="list_files", best_effort=True)
            declaration.update(discovery="list_files", best_effort=True)
        result.directories.append(declaration)
        count = size = 0
        try:
            # nsmallest 只保留上限 + 1 项，避免为误传的大目录排序全部文件名。
            with os.scandir(directory) as iterator:
                entries = heapq.nsmallest(
                    MAX_DIR_INPUTS + 1,
                    (entry for entry in iterator if entry.is_file(follow_symlinks=False)),
                    key=lambda entry: entry.name,
                )
            for entry in entries:
                path = Path(entry.path)
                if path in result.files:
                    continue
                file_bytes = entry.stat(follow_symlinks=False).st_size
                if (
                    len(result.files) >= MAX_DIR_INPUTS
                    or total_bytes + file_bytes > MAX_DIR_INPUT_BYTES
                ):
                    result.truncated = True
                    declaration["truncated"] = True
                    result.warnings.append(
                        f"目录 {directory} 的输入已截断：全部目录合计上限 "
                        f"{MAX_DIR_INPUTS} 文件 / {MAX_DIR_INPUT_BYTES} 字节，非递归、文件名排序前缀。"
                    )
                    break
                result.files[path] = {**metadata, "relative_path": entry.name, "source": source}
                count += 1
                size += file_bytes
                total_bytes += file_bytes
        except OSError as exc:
            if via:
                error = input_file_error(directory, via, "resolve", exc)
                raise ContractError(str(exc), kind=error["code"], field=via, details=error) from exc
            result.warnings.append(f"静态目录 {directory} 无法展开（best_effort）: {exc}")
        declaration.update(files_count=count, bytes=size)
    return result
