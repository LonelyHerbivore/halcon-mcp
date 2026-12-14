"""目录输入的有界快照与 best-effort 静态发现；不推断实际执行绑定。"""

from __future__ import annotations

import heapq
import os
import re
from collections.abc import Mapping, Sequence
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


def _string_value(expression: str, known: Mapping[str, str]) -> str | None:
    """只为声明匹配解释字面量/已知字符串的加法；不执行 HDevelop 表达式。"""
    term = re.compile(r"\s*('(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_]*)\s*")
    value = ""
    offset = 0
    while match := term.match(expression, offset):
        token = match[1]
        literal = _LITERAL.fullmatch(token)
        part = literal[1].replace("''", "'") if literal else known.get(token)
        if part is None:
            return None
        value += part
        if len(value) > 32768:
            return None
        offset = match.end()
        if offset == len(expression):
            return value
        if expression[offset] != "+":
            return None
        offset += 1
    return None


@dataclass
class InputReference:
    warning: str
    path: Path | None = None
    directory: Path | None = None


def discover_directories(
    script_text: str,
    base_dir: Path,
) -> tuple[list[Path], list[Path], list[str]]:
    directories, image_files, references = _scan_inputs(script_text, base_dir)
    return directories, image_files, [reference.warning for reference in references]


def _scan_inputs(
    script_text: str,
    base_dir: Path,
) -> tuple[list[Path], list[Path], list[InputReference]]:
    """自动发现仍只认紧邻字面量；更宽的字符串关系只用于核对显式声明。"""
    try:
        document = parse_source(script_text)
    except SourceError:
        return [], [], []
    directories: list[Path] = []
    image_files: list[Path] = []
    unresolved: list[InputReference] = []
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
        known: dict[str, str] = {}
        enumerated: dict[str, Path] = {}
        depth = 0
        for line in statements:
            text = line.text.strip()
            if re.match(r"(?:endif|endfor|endwhile|until|endtry|endswitch)\b", text):
                depth = max(0, depth - 1)
            assignment = _ASSIGN.fullmatch(text)
            if assignment:
                name = assignment[1]
                known.pop(name, None)
                enumerated.pop(name, None)
                value = _string_value(assignment[2], known)
                if depth == 0 and assignments[name] == 1 and value is not None:
                    known[name] = value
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
                raw = literal[1].replace("''", "'") if literal else _string_value(expression, known)
                resolved = None
                if raw is not None:
                    try:
                        path = Path(raw).expanduser()
                        resolved = (path if path.is_absolute() else base_dir / path).resolve()
                    except (OSError, RuntimeError, ValueError):
                        pass
                if literal and resolved is not None:
                    (image_files if operator == "read_image" else directories).append(resolved)
                elif operator == "read_image":
                    member = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\[\]]+\])?", expression)
                    unresolved.append(InputReference(
                        f"{procedure.name}:{line.body_line} read_image 未解析图像路径 {expression!r}；"
                        "请用 extra_inputs 或 extra_input_dirs 声明对应输入，并确保路径关系可确认。",
                        path=resolved,
                        directory=enumerated.get(member[1]) if member else None,
                    ))
                else:
                    unresolved.append(InputReference(
                        f"{procedure.name}:{line.body_line} {operator} 未解析目录 {expression!r}；"
                        "请用 extra_input_dirs 声明对应输入目录，并确保路径关系可确认。",
                        directory=resolved,
                    ))
                if operator != "read_image" and arguments:
                    output = arguments[-1]
                    known.pop(output, None)
                    enumerated.pop(output, None)
                    nonrecursive = (
                        len(arguments) == 3 and arguments[1] == "'files'"
                        if operator == "list_files"
                        else len(arguments) == 4 and arguments[2] == "[]"
                    )
                    if depth == 0 and resolved is not None and nonrecursive:
                        enumerated[output] = resolved
            elif not assignment:
                # 未知算子/Procedure 的参数方向不可证，不能把可能改写的变量继续传播。
                for name in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", text):
                    if re.match(r"[A-Za-z_][A-Za-z0-9_]*\s*\(", text):
                        known.pop(name, None)
                        enumerated.pop(name, None)
            if re.match(r"(?:if|for|while|repeat|try|switch)\b", text):
                depth += 1
            previous = text
    return directories, image_files, unresolved


@dataclass
class DirectoryInputs:
    """执行前冻结目录清单，执行后只复核同一批文件，绝不重新枚举。"""

    files: dict[Path, dict[str, Any]] = field(default_factory=dict)
    static_files: list[Path] = field(default_factory=list)
    directories: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unresolved: list[InputReference] = field(default_factory=list)
    truncated: bool = False

    def untracked_warnings(
        self,
        inputs: Sequence[Mapping[str, Any]] = (),
        declared_files: Sequence[Path] = (),
    ) -> list[str]:
        """逐调用核对路径关系与本次指纹，声明存在本身不是覆盖证据。"""
        stable = {
            str(entry["path"])
            for entry in inputs
            if entry.get("sha256_before")
            and entry.get("sha256_before") == entry.get("sha256")
            and not entry.get("error")
            and not entry.get("content_changed")
        }
        files = {
            str(entry["path"])
            for entry in inputs
            if str(entry["path"]) in stable and entry.get("source") == "iconic_input"
        }
        files.update(
            str(path.expanduser().resolve()) for path in declared_files
            if str(path.expanduser().resolve()) in stable
        )
        directories: set[str] = set()
        for declaration in self.directories:
            path = str(declaration["path"])
            members = [str(file) for file, metadata in self.files.items()
                       if metadata.get("directory") == path]
            if (members
                    and not declaration.get("truncated")
                    and len(members) == declaration.get("files_count")
                    and all(member in stable for member in members)):
                directories.add(path)
                files.update(members)
        return [
            reference.warning
            for reference in self.unresolved
            if not (
                (reference.path is not None and str(reference.path) in files)
                or (reference.directory is not None and str(reference.directory) in directories)
            )
        ]


def expand_input_directories(
    declared: tuple[Path, ...],
    script_text: str,
    base_dir: Path,
) -> DirectoryInputs:
    """所有目录合计最多 200 文件 / 256 MiB，只取文件名排序后的前缀，不跟随链接。"""
    static, image_files, unresolved = _scan_inputs(script_text, base_dir)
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
