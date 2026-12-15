"""CLI 风格统计与全局 profile 复制；仅依赖纯 Python 源码 reader。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PureWindowsPath
from typing import Any

from halcon_mcp import style_rules
from halcon_mcp.assets import bundled_files
from halcon_mcp.readers.source import SourceError, SourceProcedure, parse_source
from halcon_mcp.security.paths import is_reparse_point
from halcon_mcp.typography import analyze

_SUFFIXES = {".hdev", ".hdpl", ".hdvp"}
_SKIPPED_DIRS = {".git", "__pycache__"}
_EXEMPT_DIRS = {"probe", "probes", "tmp", "temp", "experiments", "logs"}
_PROFILE_SCHEMA = 2
_ENGINEERING = "engineering"
_MAX_SOURCE_BYTES = 4 * 1024 * 1024
_STRINGS = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_CALLS = re.compile(r"\b((?:dev|tuple)_[a-z0-9_]+)\s*\(")
_VARIABLES = re.compile(r"\b[A-Z_][A-Za-z0-9_]*\b")
_MAIN_DOCUMENT = "HALCON_CODING_STANDARDS.md"


def _prefix(name: str) -> str:
    first = name.lstrip("_").split("_", 1)[0]
    match = re.match(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[A-Z]+", first)
    return match[0] if match else first


def _top(names: list[str]) -> list[dict[str, Any]]:
    counts = Counter(_prefix(name) for name in names if name.strip("_"))
    return [{"prefix": name, "count": count}
            for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:10]]


def _procedure_stats(item: SourceProcedure, *, has_docu: bool) -> tuple[dict[str, Any], list[str]]:
    depth = maximum = loops = tuple_count = 0
    has_try_catch = False
    calls: set[str] = set()
    variables = {parameter["name"] for parameter in item.parameters}
    # ponytail: 单行词法启发式；需要精确控制流或类型分析时再接入完整解析器。
    for line in item.lines:
        if line.kind != "statement" or line.text.lstrip().startswith("*"):
            continue
        text = _STRINGS.sub("", line.text)
        if re.match(r"\s*for\b", text):
            loops += 1
            depth += 1
            maximum = max(maximum, depth)
        elif re.match(r"\s*endfor\b", text):
            depth = max(0, depth - 1)
        has_try_catch |= bool(re.match(r"\s*(?:try|catch)\b", text))
        found = _CALLS.findall(text)
        calls.update(found)
        tuple_count += sum(name.startswith("tuple_") for name in found)
        variables.update(_VARIABLES.findall(text))
    return {
        "name": item.name, "visibility": item.visibility,
        "lines": len(item.lines),
        "interface_counts": dict(zip(
            ("iconic_in", "iconic_out", "ctrl_in", "ctrl_out"),
            (len(item.interface[key]) for key in (
                "iconic_inputs", "iconic_outputs", "control_inputs", "control_outputs")),
            strict=True,
        )),
        "has_docu": has_docu, "for_count": loops, "max_for_depth": maximum,
        "has_try_catch": has_try_catch,
        "dev_ops": sorted(name for name in calls if name.startswith("dev_")),
        "tuple_ops": sorted(name for name in calls if name.startswith("tuple_")),
        "tuple_count": tuple_count,
    }, sorted(variables)


def _call(text: str) -> tuple[str, list[str]]:
    match = re.fullmatch(r"\s*([a-z][a-z0-9_]*)\s*\((.*)\)\s*", text)
    if not match:
        return "", []
    parts = []
    start = depth = 0
    for index, char in enumerate(match[2]):
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(match[2][start:index].strip())
            start = index + 1
    parts.append(match[2][start:].strip())
    return (match[1], parts) if depth == 0 else ("", [])


def _check(rule: str, file: str, procedure: str, line: int, *, hard: bool,
           message: str) -> dict[str, Any]:
    source = ("builtin:engineering/HALCON_CODING_STANDARDS.md" if rule.startswith("E")
              else "HALCON_CODING_STANDARDS.md")
    return {
        "rule_id": rule, "source": source, "file": file, "procedure": procedure,
        "body_line": line, "location": f"{file}:{procedure}:{line}",
        "confidence": "high" if hard else "medium",
        "severity": "hard" if hard else "advisory",
        "verdict": "FAIL" if hard else "REVIEW", "message": message,
    }


def _is_tautology(expression: str, counts: set[str],
                  previous_assignment: tuple[str, str] | None) -> bool:
    expression = re.sub(r"\s+", "", expression).strip("()")
    if any(expression in (f"{name}>=0", f"0<={name}") for name in counts):
        return True
    literal = re.fullmatch(r"(-?\d+)(==|=|>=|<=|>|<)(-?\d+)", expression)
    if literal:
        left, right = int(literal[1]), int(literal[3])
        return {"=": left == right, "==": left == right, ">=": left >= right,
                "<=": left <= right, ">": left > right, "<": left < right}[literal[2]]
    if previous_assignment:
        variable, value = previous_assignment
        if (re.fullmatch(r"[A-Z_]\w*\+[A-Z_]\w*", value)
                and set(value.split("+")) <= counts):
            return expression in (f"{variable}={value}", f"{variable}=={value}",
                                  f"{value}={variable}", f"{value}=={variable}")
    return False


def _assertion_checks(lines: list[tuple[int, str]], file: str,
                      procedure: str, acceptance: set[str]) -> list[dict[str, Any]]:
    checks = []
    counts: set[str] = set()
    previous_assignment: tuple[str, str] | None = None
    for line, text in lines:
        assignment = re.fullmatch(r"([A-Z_]\w*)\s*:=\s*(.+)", text)
        operator, args = _call(text)
        expression = ""
        confirmed = operator == "assert" and len(args) == 1
        if confirmed:
            expression = args[0]
        elif assignment and (assignment[1] in acceptance
                             or re.search(r"check|assert|valid|pass|success", assignment[1], re.I)):
            expression = assignment[2]
            confirmed = assignment[1] in acceptance
        if expression and _is_tautology(expression, counts, previous_assignment):
            checks.append(_check("E02", file, procedure, line, hard=confirmed,
                                 message=("已声明验收条件恒真或仅复核刚定义的计数恒等式" if confirmed
                                          else "候选条件恒真或仅计数自洽；核对其是否承担验收")))
        if assignment:
            counts.discard(assignment[1])
        elif operator in {"count_obj", "tuple_length"} and len(args) == 2:
            counts.discard(args[1])
        elif operator:
            # 普通调用可能改写控制输出，保守丢弃此前证明。
            counts.clear()
        else:
            counts.clear()
        if (operator in {"count_obj", "tuple_length"} and len(args) == 2
                and re.fullmatch(r"[A-Z_]\w*", args[1])):
            counts.add(args[1])
        previous_assignment = ((assignment[1], re.sub(r"\s+", "", assignment[2]))
                               if assignment else None)
    return checks


def _branch_assertion_checks(lines: list[tuple[int, str]], file: str,
                             procedure: str, acceptance: set[str]) -> list[dict[str, Any]]:
    # ponytail: 只沿直线赋值收集标志；嵌套控制、调用及分支汇合后重新建立数值证据。
    checks = []
    counts: set[str] = set()
    constants: dict[str, int] = {}
    previous: tuple[str, str] | None = None
    branches: list[tuple[set[str], dict[str, int], tuple[str, str] | None]] = []
    for index, (line, text) in enumerate(lines):
        condition = re.fullmatch(r"(if|elseif)\s*\((.*)\)", text)
        if condition:
            if condition[1] == "if":
                branches.append((counts.copy(), constants.copy(), previous))
            elif branches:
                saved_counts, saved_constants, previous = branches[-1]
                counts, constants = saved_counts.copy(), saved_constants.copy()
            else:
                counts, constants, previous = set(), {}, None
            expression = re.sub(r"\b[A-Z_]\w*\b",
                                lambda match, values=constants: str(values.get(match[0], match[0])),
                                condition[2])
            if _is_tautology(expression, counts, previous):
                flags = []
                for _, following in lines[index + 1:]:
                    assignment = re.fullmatch(r"([A-Z_]\w*)\s*:=\s*(.+)", following)
                    if not assignment:
                        break
                    if (assignment[1] in acceptance
                            or re.search(r"check|assert|valid|pass|success", assignment[1], re.I)):
                        flags.append(assignment[1])
                if flags:
                    hard = any(name in acceptance for name in flags)
                    checks.append(_check("E02", file, procedure, line, hard=hard,
                                         message="恒真或仅计数自洽的分支为验收标志赋值："
                                         + ", ".join(flags)))
            previous = None
            continue
        if text in {"else", "endif"}:
            if text == "else" and branches:
                saved_counts, saved_constants, _ = branches[-1]
                counts, constants = saved_counts.copy(), saved_constants.copy()
            else:
                if branches:
                    branches.pop()
                counts, constants = set(), {}
            previous = None
            continue
        assignment = re.fullmatch(r"([A-Z_]\w*)\s*:=\s*(.+)", text)
        operator, args = _call(text)
        if assignment:
            name, value = assignment[1], re.sub(r"\s+", "", assignment[2])
            counts.discard(name)
            constants.pop(name, None)
            if re.fullmatch(r"-?\d+", value):
                constants[name] = int(value)
            previous = name, value
        elif (operator in {"count_obj", "tuple_length"} and len(args) == 2
              and re.fullmatch(r"[A-Z_]\w*", args[1])):
            counts.add(args[1])
            constants.pop(args[1], None)
            previous = None
        else:
            counts, constants, previous = set(), {}, None
    return checks


def _resource_checks(lines: list[tuple[int, str]], file: str,
                     procedure: str) -> list[dict[str, Any]]:
    checks = []
    calls = [(line, *_call(text)) for line, text in lines]
    for index, (line, operator, args) in enumerate(calls):
        release = ""
        if operator.startswith("read_ocr_class_"):
            release = operator.replace("read_", "clear_", 1)
        elif operator.startswith("create_"):
            release = operator.replace("create_", "clear_", 1)
        elif operator in {"open_file", "open_window"}:
            release = operator.replace("open_", "close_", 1)
        elif operator.startswith("gen_measure_"):
            release = "close_measure"
        if (release and args and re.fullmatch(r"[A-Z_]\w*", args[-1])
                and not any(op == release and args[-1] in following
                            for _, op, following in calls[index + 1:])):
            checks.append(_check("E01", file, procedure, line, hard=False,
                                 message=f"同 Procedure 未发现资源配对 {operator} / {release}；核对所有权和异常路径"))
        if (operator == "compose3" and len(args) == 4 and args[0] == args[1] == args[2]
                and all(re.fullmatch(r"[A-Z_]\w*", value) for value in args)):
            for following_line, next_op, following in calls[index + 1:]:
                if next_op == "compose3" and following and following[-1] == args[3]:
                    break
                if (next_op == "paint_region" and len(following) == 5
                        and following[1] == following[2] == args[3]):
                    checks.append(_check("A-IMAGE", file, procedure, following_line, hard=False,
                                         message="同源 compose3 后原地 paint_region；按明确图像输出契约复核通道语义"))
                    break
    return checks


def _tuple_find_checks(lines: list[tuple[int, str]], file: str,
                       procedure: str) -> list[dict[str, Any]]:
    # ponytail: 仅检查同一词法段的直接计数/索引；哨兵检查、改写或未知调用后交给 reviewer。
    checks = []
    for index, (_, text) in enumerate(lines):
        operator, args = _call(text)
        if operator != "tuple_find" or len(args) != 3 or not re.fullmatch(r"[A-Z_]\w*", args[2]):
            continue
        if any(re.fullmatch(r"\[\s*\]", value) for value in args[:2]):
            continue
        name = args[2]
        variable = re.compile(rf"\b{re.escape(name)}\b")
        for line, following in lines[index + 1:]:
            if re.match(r"(?:else|elseif|endif|endfor|endwhile|catch|endtry)\b", following):
                break
            if not variable.search(following):
                continue
            # 允许直接哨兵比较及 min(Indices) >= 0；复杂守卫由人工核对控制流。
            compact = re.sub(r"\s+", "", following)
            operand = rf"(?:{re.escape(name)}(?:\[0\])?|min\({re.escape(name)}\))"
            if re.search(rf"{operand}(?:==|=|!=|#)-1|-1(?:==|=|!=|#){operand}", compact):
                break
            if re.search(rf"{operand}(?:>=0|>-1)|(?:0<=|-1<){operand}", compact):
                break
            assignment = re.fullmatch(r"([A-Z_]\w*)\s*:=\s*(.+)", following)
            next_op, next_args = _call(following)
            counted = bool(
                assignment and re.search(r"count|number|num|matches", assignment[1], re.I)
                and re.fullmatch(rf"\|\s*{re.escape(name)}\s*\|", assignment[2])
            ) or (next_op == "tuple_length" and len(next_args) == 2 and next_args[0] == name
                  and bool(re.search(r"count|number|num|matches", next_args[1], re.I)))
            indexed = bool(re.search(rf"\bsubset\s*\([^,]+,\s*{re.escape(name)}\s*\)", following)
                           or re.search(rf"\[\s*{re.escape(name)}\s*\]", following))
            indexed |= next_op == "tuple_select" and len(next_args) == 3 and next_args[1] == name
            if counted or indexed:
                checks.append(_check(
                    "R09-TUPLE-FIND", file, procedure, line, hard=True,
                    message=f"tuple_find 的 {name} 未判定未命中 -1 就用于"
                    + ("匹配计数；先判哨兵或对布尔 flags 求 sum" if counted else "索引；先判哨兵再选择元素"),
                ))
                break
            if (assignment and assignment[1] == name
                    or next_op and next_op not in {"if", "while", "for"}):
                break
    return checks


def _procedure_checks(item: SourceProcedure, file: str,
                      forbidden: set[str]) -> list[dict[str, Any]]:
    # ponytail: 只识别单行和同过程词法模式；跨过程别名、分支资源寿命交给 reviewer。
    lines = [(line.body_line, _STRINGS.sub("''", line.text).strip())
             for line in item.lines if line.kind == "statement"
             and not line.text.lstrip().startswith("*")]
    checks: list[dict[str, Any]] = []

    def add(rule: str, line: int, message: str, *, hard: bool = True) -> None:
        checks.append(_check(rule, file, item.name, line, hard=hard, message=message))

    for index, (line, text) in enumerate(lines):
        operator, _ = _call(text)
        if operator in forbidden:
            add("R-OP", line, f"调用已配置的禁用算子 {operator}")
        catch = re.fullmatch(r"catch\s*\(\s*([A-Z_]\w*)\s*\)", text)
        if catch:
            depth = 1
            block: list[str] = []
            for _, following in lines[index + 1:]:
                if following == "try":
                    depth += 1
                elif following == "endtry":
                    depth -= 1
                    if depth == 0:
                        break
                block.append(following)
            variable = re.compile(rf"\b{re.escape(catch[1])}\b")
            reads = [re.sub(r"^[A-Z_]\w*\s*:=", "", part) for part in block]
            used = any(variable.search(part) for part in reads)
            straight = not any(re.match(
                r"(?:if|elseif|else|endif|for|endfor|while|endwhile|repeat|until|try|catch|endtry|switch|case)\b",
                part) for part in block)
            if used and straight:
                for part, read in zip(block, reads, strict=True):
                    if variable.search(read):
                        break
                    if re.match(rf"{re.escape(catch[1])}\s*:=", part):
                        used = False
                        break
            if depth == 0 and not used:
                add("R07.2", line, "catch 原异常未被读取或在读取前清空；固定日志及无关重抛未传递原异常")
    acceptance = {match[1] for line in item.lines if line.kind == "comment"
                  and (match := re.fullmatch(r"\s*\* @halcon:acceptance\s+([A-Z_]\w*)\s*", line.text))}
    for _, text in lines:
        operator, args = _call(text)
        if operator == "assert" and len(args) == 1:
            acceptance.update(_VARIABLES.findall(args[0]))
    checks.extend(_assertion_checks(lines, file, item.name, acceptance))
    checks.extend(_branch_assertion_checks(lines, file, item.name, acceptance))
    checks.extend(_resource_checks(lines, file, item.name))
    checks.extend(_tuple_find_checks(lines, file, item.name))
    return checks


def _scan_file(path: Path, relative_path: str, *, r02: dict[str, Any], limited: bool = False,
               compact: bool = True, forbidden: set[str] | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "relative_path": relative_path, "sha256": None,
        "role_hint": {".hdev": "entry", ".hdpl": "library", ".hdvp": "procedure"}[path.suffix.lower()],
        "status": "skipped", "reason": None, "procedures": [],
        "proc_prefixes_top": [], "var_prefixes_top": [], "checks": [],
    }
    if limited or is_reparse_point(path):
        entry["reason"] = "max_files" if limited else "reparse_point"
        return entry
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_SOURCE_BYTES + 1)
        if len(raw) > _MAX_SOURCE_BYTES:
            entry["reason"] = "source_too_large"
            return entry
        entry["sha256"] = hashlib.sha256(raw).hexdigest()
        document = parse_source(raw)
    except SourceError:
        entry.update(status="error", reason="parse_error")
        return entry
    except OSError:
        entry.update(status="error", reason="read_error")
        return entry
    locked = [item for item in document.procedures if item.locked]
    library = document.root.find("library")
    if locked:
        supported = (
            len(locked) == len(document.procedures)
            and len({item.name for item in locked}) == len(locked)
            and all(item.name for item in locked)
            and (path.suffix.lower() != ".hdvp" or len(locked) == 1)
            and ((library is not None and not library.attrib and not len(library)
                  and not (library.text or "").strip())
                 if path.suffix.lower() == ".hdpl" else library is None)
        )
        entry["reason"] = "password_required" if supported else "unsupported_protection_layout"
        return entry
    if not document.procedures:
        entry.update(status="error", reason="parse_error")
        return entry
    if (document.semantic_warnings
            or any(item.documentation["incomplete_semantic_view"] for item in document.procedures)
            or (path.suffix.lower() == ".hdpl" and library is None)
            or (path.suffix.lower() == ".hdvp" and len(document.procedures) != 1)):
        entry["reason"] = "semantic_warnings"
        return entry
    first = document.procedures[0].lines
    if first and "* @halcon:probe" in first[0].text:
        entry.update(status="exempt", reason="probe_marker")
        return entry
    variables: list[str] = []
    elements = document.root.findall("procedure")
    for item, element in zip(document.procedures, elements, strict=True):
        stats, names = _procedure_stats(item, has_docu=element.find("docu") is not None)
        counts, typography, findings = analyze(item, r02)
        stats.update(counts, typography=typography)
        if not compact:
            stats["variables"] = names
        entry["procedures"].append(stats)
        entry["checks"].extend(_procedure_checks(item, relative_path, forbidden or set()))
        for finding in findings:
            rule = r02["rules"][finding.parameter]
            check = _check(rule["rule_id"], relative_path, item.name, finding.line,
                           hard=finding.hard, message=finding.message)
            check.update(source=rule["source"], version=rule["version"], profile=rule["profile"],
                         parameter=finding.parameter, hard=finding.hard)
            if finding.end is not None:
                check["end_body_line"] = finding.end
            entry["checks"].append(check)
        variables.extend(names)
    entry.update(status="ok", proc_prefixes_top=_top([item.name for item in document.procedures]),
                 var_prefixes_top=_top(variables))
    return entry


@dataclass(frozen=True)
class _ScanPolicy:
    root: Path
    source: dict[str, str] | None
    forbidden: set[str]
    r02: dict[str, Any]


def _project_snapshots(profile: Path, metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if "composition" not in metadata and "direct_inherits" not in metadata and not (profile / "inherited").exists():
        return {}  # A standalone legacy declaration may lack local snapshots.

    declared = set(metadata.get("inherits", []))
    composed = declared
    if "composition" in metadata:
        parts = metadata["composition"]
        if not isinstance(parts, list) or not parts or any(
            not isinstance(part, dict) or not isinstance(part.get("name"), str) for part in parts
        ):
            raise ValueError("metadata.json composition 须为非空 profile 来源列表")
        names = [_profile_slug(part["name"]) for part in parts]
        if len(names) != len(set(names)):
            raise ValueError("metadata.json composition 含重复来源")
        # style use writes dependencies first and the selected profile last.
        composed = set(names[:-1])

    # Follow the snapshots' own declarations too. A rewritten root manifest
    # must not turn a lost transitive dependency into a legacy missing_parent.
    inherited: dict[str, dict[str, Any]] = {}
    pending = sorted(declared | composed)
    while pending:
        slug = pending.pop()
        if slug in inherited:
            continue
        snapshot = _verify_profile(profile / "inherited" / slug)
        inherited[slug] = snapshot
        pending.extend(snapshot.get("inherits", []))
    if inherited.keys() != declared or declared != composed:
        raise ValueError("metadata.json inherits、composition 与继承快照的依赖不一致")
    return inherited


def _project_policy(root: Path, forbidden: set[str], samples: bool) -> _ScanPolicy:
    profile = root / "halcon-mcp"
    metadata = _verify_profile(profile)
    try:
        inherited = _project_snapshots(profile, metadata)
    except ValueError as exc:
        raise ProfileError(exc, profile) from exc
    metadata_file = profile / "metadata.json"
    source = {"path": str(metadata_file), "sha256": hashlib.sha256(metadata_file.read_bytes()).hexdigest()}
    operators = forbidden.union(_operator_names(metadata.get("forbidden_operators", [])))
    return _ScanPolicy(root, source, operators,
                       style_rules.resolve_rules(profile, metadata, inherited, samples=samples))


def scan(path: Path, *, max_files: int = 200, include_skipped_dirs: bool = False,
         compact: bool = True, forbidden_operators: list[str] | None = None,
         samples: bool = False) -> dict[str, Any]:
    if max_files < 1:
        raise ValueError("--max-files 须为正整数")
    root = path.expanduser().resolve(strict=True)
    if root.is_file():
        if root.suffix.lower() not in _SUFFIXES:
            raise ValueError("请选择 .hdev、.hdpl 或 .hdvp 文件")
        candidates = [root]
        base = root.parent
    elif root.is_dir():
        base = root
        candidates = []
        for current, dirs, file_names in os.walk(root, followlinks=False):
            current_path = Path(current)
            dirs[:] = sorted(
                name for name in dirs
                if (include_skipped_dirs or name not in _SKIPPED_DIRS)
                and not is_reparse_point(current_path / name)
            )
            candidates.extend(
                current_path / name for name in sorted(file_names)
                if Path(name).suffix.lower() in _SUFFIXES
            )
    else:
        raise ValueError("扫描路径须为普通文件或目录")
    forbidden = set(_operator_names(forbidden_operators or []))

    @cache
    def policy_for(directory: Path) -> _ScanPolicy:
        profile = directory / "halcon-mcp"
        # The reserved inherited/ tree also identifies a composed profile
        # whose root manifest was lost. Never fall through to an ancestor.
        if any(os.path.lexists(profile / name) for name in (
            "metadata.json", style_rules.PARAMETERS, "inherited",
        )):
            return _project_policy(directory, forbidden, samples)
        if (directory / ".git").exists() or (profile / _MAIN_DOCUMENT).is_file():
            scope = directory
        elif directory.parent == directory:
            scope = base
        else:
            return policy_for(directory.parent)
        return _ScanPolicy(scope, None, forbidden,
                           style_rules.resolve_rules(profile, None, {}, samples=samples))

    entry_policy = policy_for(base)
    candidates = sorted(candidates, key=lambda item: item.relative_to(base).as_posix())
    file_reports: list[dict[str, Any]] = []
    exempt: list[dict[str, Any]] = []
    for candidate in candidates:
        relative = candidate.relative_to(base)
        policy = policy_for(candidate.parent)
        scope_dirs = (*candidate.relative_to(policy.root).parts[:-1], policy.root.name)
        reason = ("exempt_directory" if any(part.lower() in _EXEMPT_DIRS for part in scope_dirs)
                  else "exempt_prefix" if candidate.stem.lower().startswith(("probe_", "diag_", "test_"))
                  else None)
        overrides: dict[str, Any] = {}
        if policy is not entry_policy:
            overrides.update(policy_source=policy.source, r02=policy.r02,
                             forbidden_operators=sorted(policy.forbidden))
        if reason:
            exempt.append({"relative_path": relative.as_posix(), "reason": reason, **overrides})
            continue
        entry = _scan_file(candidate, relative.as_posix(), limited=len(file_reports) >= max_files,
                           compact=compact, forbidden=policy.forbidden, r02=policy.r02)
        if entry["status"] == "exempt":
            exempt.append({"relative_path": entry["relative_path"], "reason": entry["reason"],
                           "sha256": entry["sha256"], **overrides})
        else:
            entry.update(overrides)
            file_reports.append(entry)
    skipped = [
        {"relative_path": item["relative_path"], "reason": item["reason"]}
        for item in file_reports if item["status"] != "ok"
    ]
    checks = [check for item in file_reports for check in item["checks"]]
    hard_fail = any(check["severity"] == "hard" for check in checks)
    return {
        "schema_version": 3, "root": str(root), "r02": entry_policy.r02,
        "totals": {
            "files": len(file_reports) + len(exempt),
            "ok": sum(item["status"] == "ok" for item in file_reports),
            "skipped": len(skipped), "exempt": len(exempt),
            "error": sum(item["status"] == "error" for item in file_reports),
            "procedures": sum(len(item["procedures"]) for item in file_reports),
        },
        "heuristic": True, "enforced_files": file_reports, "skipped_exempt": exempt,
        "skipped": skipped, "checks": checks, "policy_source": entry_policy.source,
        "forbidden_operators": sorted(entry_policy.forbidden),
        "scan_verdict": "FAIL" if hard_fail else "UNVERIFIED" if skipped or not file_reports else "PASS",
        "compact": compact,
    }


def _operator_names(value: Any) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in value
    ):
        raise ValueError("forbidden_operators 须为算子名称列表")
    return value


def style_home() -> Path:
    override = os.environ.get("HALCON_MCP_STYLE_HOME")
    return Path(override).expanduser() if override else Path.home() / ".halcon-mcp" / "style"


class ProfileError(ValueError):
    def __init__(self, error: OSError | ValueError, profile: Path) -> None:
        self.details = {"path": str(profile), **profile_failure(error, profile)}
        super().__init__(str(error))


def profile_failure(error: OSError | ValueError, profile: Path) -> dict[str, str]:
    if isinstance(error, ProfileError):
        return error.details
    if isinstance(error, PermissionError):
        status, reason = "unreadable", "permission_denied"
        repair = (f'运行 icacls "{profile}" 检查权限，再运行安装器为当前用户重新安装规范；'
                  "也可设置 HALCON_MCP_STYLE_HOME 指向可读的风格库后重试。")
    elif isinstance(error, FileNotFoundError):
        status, reason = "missing", "missing_file"
        repair = (f"从备份恢复 {profile} 中缺失的 metadata.json 和规范文件，"
                  "或运行安装器重新安装规范后重试。")
    elif isinstance(error, OSError):
        status, reason = "unreadable", "read_error"
        repair = f"检查 {profile} 所在磁盘和文件占用，恢复文件读取后重试。"
    else:
        status, reason = "invalid", "invalid_format"
        repair = (f"从可信备份恢复 {profile} 的 UTF-8 metadata.json、规范及 files SHA-256；"
                  "内置规范可运行安装器重新安装后重试。")
    return {"status": status, "reason": reason, "message": str(error), "repair": repair}


def list_profiles() -> list[dict[str, Any]]:
    root = style_home()
    builtin = json.loads(bundled_files("style/engineering")["metadata.json"])
    profiles = [{
        "name": _ENGINEERING, "version": builtin["version"], "updated_at": builtin["updated_at"],
        "source_summary": builtin["source_summary"], "path": "builtin:engineering",
        "builtin": True, "inherits": [],
    }]
    try:
        candidates = sorted(root.iterdir(), key=lambda item: (item.name.casefold(), item.name))
    except FileNotFoundError:
        candidates = []
    except OSError as exc:
        raise ProfileError(exc, root) from exc
    for profile in candidates:
        if profile.name == _ENGINEERING:
            continue
        try:
            if is_reparse_point(profile):
                raise ValueError(f"拒绝读取风格库重解析路径: {profile}")
            if not stat.S_ISDIR(profile.stat().st_mode):
                continue
            metadata = _verify_profile(profile)
        except (OSError, ValueError) as exc:
            profiles.append({"name": profile.name, "path": str(profile), "builtin": False,
                             **profile_failure(exc, profile)})
            continue
        profiles.append({
            "name": metadata.get("name", profile.name),
            "version": metadata.get("version"), "updated_at": metadata.get("updated_at"),
            "source_summary": metadata.get("source_summary"), "path": str(profile),
            "builtin": False, "inherits": list(dict.fromkeys([_ENGINEERING, *metadata.get("inherits", [])])),
        })
    return sorted(profiles, key=lambda item: (str(item["name"]).casefold(), str(item["name"])))


def _profile_file(profile: Path, raw_path: str) -> tuple[str, Path]:
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError("metadata.json files 含空文件路径")
    normalized = raw_path.replace("\\", "/")
    windows = PureWindowsPath(normalized)
    parts = normalized.split("/")
    if (windows.is_absolute() or windows.drive or any(part in ("", ".", "..") for part in parts)
            or Path(normalized).is_absolute()):
        raise ValueError(f"metadata.json files 路径必须是 profile 下的相对路径: {raw_path!r}")
    target = profile.joinpath(*parts)
    current = profile
    for part in parts:
        current = current / part
        if is_reparse_point(current):
            raise ValueError(f"拒绝 profile 重解析路径: {raw_path!r}")
    return "/".join(parts), target


def _walk_error(error: OSError) -> None:
    raise error


def _verify_profile(profile: Path) -> dict[str, Any]:
    try:
        return _verify_profile_files(profile)
    except (OSError, ValueError) as exc:
        raise ProfileError(exc, profile) from exc


def _verify_profile_files(profile: Path) -> dict[str, Any]:
    if is_reparse_point(profile) or not stat.S_ISDIR(profile.stat().st_mode):
        raise ValueError(f"风格 profile 须为普通目录: {profile}")
    metadata_file = profile / "metadata.json"
    actual_files: set[str] = set()
    for current, dirs, files in os.walk(profile, followlinks=False, onerror=_walk_error):
        current_path = Path(current)
        if is_reparse_point(current_path):
            raise ValueError(f"拒绝 profile 重解析路径: {current_path}")
        for name in dirs + files:
            if is_reparse_point(current_path / name):
                raise ValueError(f"拒绝 profile 重解析路径: {current_path / name}")
        for name in files:
            file = current_path / name
            if file != metadata_file and stat.S_ISREG(file.stat().st_mode):
                actual_files.add(file.relative_to(profile).as_posix())
    if is_reparse_point(metadata_file) or not stat.S_ISREG(metadata_file.stat().st_mode):
        raise ValueError("profile 缺少普通 metadata.json 文件")
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("schema_version") not in (1, _PROFILE_SCHEMA):
        raise ValueError("metadata.json schema_version 须为 1 或 2")
    inherits = metadata.get("inherits", [])
    if not isinstance(inherits, list) or any(not isinstance(name, str) for name in inherits):
        raise ValueError("metadata.json inherits 须为 profile slug 列表")
    for name in inherits:
        _profile_slug(name)
    direct = metadata.get("direct_inherits", [])
    if not isinstance(direct, list) or any(name not in inherits for name in direct):
        raise ValueError("metadata.json direct_inherits 须为 inherits 的子集")
    _operator_names(metadata.get("forbidden_operators", []))
    if not isinstance(metadata.get("files"), dict):
        raise ValueError("metadata.json 缺少 files 哈希映射")
    files = metadata["files"]
    if _MAIN_DOCUMENT not in {str(name).replace("\\", "/") for name in files}:
        raise ValueError(f"metadata.json files 须包含主文档 {_MAIN_DOCUMENT}")
    normalized_files: set[str] = set()
    r02_bytes = None
    for raw_path, expected in files.items():
        relative, target = _profile_file(profile, raw_path)
        if relative == "metadata.json" or relative in normalized_files:
            raise ValueError(f"metadata.json files 包含自引用或重复路径: {relative}")
        normalized_files.add(relative)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            raise ValueError(f"无效 SHA-256: {relative}")
        if not stat.S_ISREG(target.stat().st_mode):
            raise ValueError(f"profile 须使用普通文件: {relative}")
        raw = target.read_bytes()
        if relative == style_rules.PARAMETERS:
            r02_bytes = raw
        actual = hashlib.sha256(raw).hexdigest()
        if actual.lower() != expected.lower():
            raise ValueError(f"SHA-256 不符: {relative}")
    if actual_files != normalized_files:
        raise ValueError("metadata.json files 未覆盖完整 profile 文件")
    style_rules.parameters(r02_bytes, metadata)
    return metadata


def _profile_slug(name: str) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)
            or ".." in name or "/" in name or "\\" in name or Path(name).is_absolute()
            or PureWindowsPath(name).drive):
        raise ValueError(f"非法 profile slug: {name!r}")
    return name


def _stage_bundled_profile(name: str, stage: Path) -> tuple[Path, dict[str, Any]]:
    profile = stage / "builtin" / name
    profile.mkdir(parents=True)
    try:
        files = bundled_files(f"style/{name}")
    except OSError as exc:
        raise ProfileError(exc, profile) from exc
    for relative, content in files.items():
        _, target = _profile_file(profile, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    metadata = _verify_profile(profile)
    origin = metadata.get("origin_sha256")
    actual = hashlib.sha256((profile / _MAIN_DOCUMENT).read_bytes()).hexdigest()
    if not isinstance(origin, str) or origin.lower() != actual:
        raise ProfileError(ValueError(
            f"包内 {name} origin_sha256 与 {_MAIN_DOCUMENT} SHA-256 不符"), profile)
    return profile, metadata


def _resolve_profiles(name: str, library: Path, stage: Path,
                      fallbacks: list[dict[str, Any]]) -> list[tuple[str, Path, dict[str, Any]]]:
    builtin, builtin_metadata = _stage_bundled_profile(_ENGINEERING, stage)
    resolved: list[tuple[str, Path, dict[str, Any]]] = []
    visited: set[str] = set()
    active: set[str] = set()

    def visit(slug: str) -> None:
        _profile_slug(slug)
        if slug in active:
            raise ValueError(f"profile inherits 存在循环: {slug}")
        if slug in visited:
            return
        active.add(slug)
        profile = builtin if slug == _ENGINEERING else library / slug
        try:
            metadata = builtin_metadata if slug == _ENGINEERING else _verify_profile(profile)
        except ProfileError as exc:
            if slug != "default" or exc.details["reason"] != "permission_denied":
                raise
            original = profile
            profile, metadata = _stage_bundled_profile(slug, stage)
            fallbacks.append({"name": slug, "from": str(original), "to": f"builtin:{slug}",
                              **profile_failure(exc, original),
                              "origin_sha256": metadata["origin_sha256"]})
        for parent in metadata.get("inherits", []):
            visit(parent)
        resolved.append((slug, profile, metadata))
        active.remove(slug)
        visited.add(slug)

    visit(_ENGINEERING)
    visit(name)
    return resolved


def _compose_profile(name: str, library: Path, stage: Path,
                     fallbacks: list[dict[str, Any]]) -> Path:
    profiles = _resolve_profiles(name, library, stage, fallbacks)
    selected = next(item for item in profiles if item[0] == name)
    staged = stage / "profile"
    shutil.copytree(selected[1], staged, copy_function=shutil.copyfile)
    _verify_profile(staged)
    if (staged / "inherited").exists():
        raise ValueError("profile 的 inherited 目录由 style use 保留")
    metadata = dict(selected[2])
    links = []
    composition = []
    operators: set[str] = set()
    for slug, profile, source in profiles:
        operators.update(source.get("forbidden_operators", []))
        composition.append({"name": slug, "version": source.get("version"),
                            "main_sha256": source["files"][_MAIN_DOCUMENT]})
        if slug == name:
            continue
        target = staged / "inherited" / slug
        shutil.copytree(profile, target, copy_function=shutil.copyfile)
        _verify_profile(target)
        links.append(f"- [{slug}](inherited/{slug}/{_MAIN_DOCUMENT})")
    if links:
        main = staged / _MAIN_DOCUMENT
        with main.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("\n继承规范（R02 按项目已确认的参数逐项覆盖，其他适用 hard 项共同检查）：\n\n"
                         + "\n".join(links) + "\n")
    metadata.update(schema_version=_PROFILE_SCHEMA, direct_inherits=metadata.get("inherits", []),
                    inherits=[item[0] for item in profiles if item[0] != name],
                    composition=composition, forbidden_operators=sorted(operators))
    if fallbacks:
        metadata["fallbacks"] = fallbacks
    metadata["files"] = {
        file.relative_to(staged).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in sorted(staged.rglob("*")) if file.is_file() and file != staged / "metadata.json"
    }
    (staged / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _verify_profile(staged)
    return staged


def _remove_style_stage(stage: Path) -> None:
    def retry_writable(function: Callable[..., Any], path: str, exc_info: Any) -> None:
        error = exc_info[1]
        if isinstance(error, FileNotFoundError):
            return
        if (not isinstance(error, PermissionError) or function not in (os.unlink, os.rmdir)
                or is_reparse_point(Path(path))):
            raise error
        target = Path(path)
        target.chmod(target.stat().st_mode | stat.S_IWUSR)
        function(path)

    shutil.rmtree(stage, onerror=retry_writable)


def use_profile(name: str, dest: Path, *, force: bool = False) -> dict[str, Any]:
    _profile_slug(name)
    library = style_home()
    destination = dest.expanduser().resolve() / "halcon-mcp"
    if is_reparse_point(destination):
        raise ValueError(f"拒绝覆盖重解析路径: {destination}")
    if destination.exists() and not force:
        raise FileExistsError(f"目标已存在: {destination}（使用 --force 覆盖）")
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".halcon-mcp-style-", dir=destination.parent))
    backup: Path | None = None
    fallbacks: list[dict[str, Any]] = []
    operation_error: Exception | None = None
    applied = False
    try:
        staged = _compose_profile(name, library, stage, fallbacks)
        if destination.exists():
            backup = destination.with_name(destination.name + ".bak")
            if backup.exists():
                raise FileExistsError(f"备份已存在，拒绝覆盖: {backup}")
            destination.rename(backup)
        try:
            staged.rename(destination)
            applied = True
        except OSError:
            if backup is not None and backup.exists() and not destination.exists():
                backup.rename(destination)
                backup = None
            raise
    except OSError as exc:
        error = ProfileError(exc, Path(exc.filename) if exc.filename else stage)
        error.details["repair"] = (
            f"检查目标项目目录 {destination.parent} 的写入权限、文件占用和磁盘空间后重试。")
        operation_error = error
        raise error from exc
    except Exception as exc:
        operation_error = exc
        raise
    finally:
        try:
            _remove_style_stage(stage)
        except OSError as exc:
            error = ProfileError(exc, stage)
            message = f"暂存目录清理失败: {exc}"
            if operation_error is not None:
                message += f"；原操作错误: {operation_error}"
            if applied:
                message += f"；规范已写入 {destination}，原目录备份: {backup}"
            error.details.update(
                status="error", reason="cleanup_failed", message=message,
                repair=f'关闭占用文件的程序，运行 attrib -R "{stage}\\*" /S /D 后，'
                       f'运行 rmdir /S /Q "{stage}" 清理本次暂存目录。',
            )
            error.args = (message,)
            raise error from exc
    return {"ok": True, "destination": str(destination),
            "backup": str(backup) if backup else None, "fallbacks": fallbacks}
