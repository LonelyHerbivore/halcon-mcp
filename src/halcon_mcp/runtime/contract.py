"""M9 Runtime 契约层：请求/结果数据模型、Tuple 采样、常量改写、失败归因。

本模块是**纯逻辑**：不导入 ``halcon``，因此可以在知识 MCP 的开发虚拟环境里被
pytest 完整覆盖；真正调用 HDevEngine 的代码在 :mod:`halcon_mcp.runtime.worker`。

四条来自 M8 实测（不得凭直觉改动）的硬约束：

1. **错误行号 = body 节点序号（1 起，含 ``<c>``）**，不是 ``<l>`` 序号，也不是
   文件物理行号。本机实测：``detect_coins.hdev`` 第 64 个 body 节点正是
   ``set_tposition``，HALCON 报 ``line: 64``；把 3 条语句前面加 1 条注释后，
   第 4 个节点的语法错误被报成 ``invalid program line: 4``。
2. **失败后禁止读 iconic 变量**：``get_iconic_var_by_name`` 会触发原生访问违例
   （``OSError: access violation``）。失败路径只读控制变量/错误信息。
3. **控制变量一律是 ``list``**（单值也是长度 1 的 list），Iconic 是 ``HObject``；
   多对象禁用 ``*_s`` 算子。
4. **相对路径会受 HALCON 改变 CWD 的影响**（M8 D1 / N2）：Worker 一律把路径
   ``resolve()`` 成绝对路径；调用方传相对路径且随之失败时，归因必须是
   ``cwd_dependent_path`` 而不是 ``path_missing``。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 运行状态与退出码
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_TIMEOUT = "timeout"
STATUS_CANCELLED = "cancelled"
STATUS_WORKER_CRASHED = "worker_crashed"
STATUS_REJECTED = "rejected"

STATUSES = (
    STATUS_OK,
    STATUS_FAILED,
    STATUS_TIMEOUT,
    STATUS_CANCELLED,
    STATUS_WORKER_CRASHED,
    STATUS_REJECTED,
)

# exit_status：成功 0；失败 1；超时沿用 coreutils 的 124；取消 130（SIGINT 惯例）；
# Worker 崩溃 -1。真实 HALCON 错误码只放在 failure.error_code，不塞进 exit_status。
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_TIMEOUT = 124
EXIT_CANCELLED = 130
EXIT_WORKER_CRASHED = -1

STATUS_EXIT_CODES = {
    STATUS_OK: EXIT_OK,
    STATUS_FAILED: EXIT_FAILED,
    STATUS_TIMEOUT: EXIT_TIMEOUT,
    STATUS_CANCELLED: EXIT_CANCELLED,
    STATUS_WORKER_CRASHED: EXIT_WORKER_CRASHED,
    STATUS_REJECTED: EXIT_FAILED,
}

# ---------------------------------------------------------------------------
# 失败归因（在 M8 probes.classify_failure 之外补充 M9 需要的两类）
# ---------------------------------------------------------------------------

KIND_PACKAGE_MISSING = "package_missing"
KIND_LIBRARY_MISSING = "library_missing"
KIND_VERSION_MISMATCH = "version_mismatch"
KIND_LICENSE = "license"
KIND_PROGRAM_MISSING = "program_missing"
KIND_PROGRAM_FORMAT = "program_format"
KIND_PROGRAM_SYNTAX = "program_syntax"
KIND_VARIABLE_NOT_FOUND = "variable_not_found"
KIND_PARAM_NOT_FOUND = "param_not_found"
KIND_INPUT_NOT_INITIALIZED = "input_not_initialized"
# T9-1 要求「缺图片」与其它失败可区分：HALCON 报 #5200 File not found。
KIND_INPUT_MISSING = "input_missing"
KIND_OPERATOR_PARAM = "operator_param"
KIND_DEV_OPERATOR = "dev_operator"
KIND_NATIVE_CRASH = "native_crash"
KIND_TIMEOUT = "timeout"
KIND_CANCELLED = "cancelled"
KIND_OUTPUT_LIMIT = "output_limit"
KIND_INVALID_REQUEST = "invalid_request"
# N2：相对路径 + HALCON 改变 CWD 导致的失败，必须与"文件真不存在"分开归因。
KIND_CWD_DEPENDENT_PATH = "cwd_dependent_path"
KIND_UNKNOWN = "unknown"

# 采样模式
MODE_SUMMARY = "summary"
MODE_ITEMS = "items"
MODES = (MODE_SUMMARY, MODE_ITEMS)

DEFAULT_SAMPLE_LIMIT = 16
MAX_SAMPLE_LIMIT = 500
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_TIMEOUT_SECONDS = 600.0

# 单次运行最多返回的变量个数/每个变量的最大采样长度，避免撑爆 Agent 上下文。
MAX_OUTPUT_NAMES = 64
MAX_RETURNED_ITEMS = MAX_SAMPLE_LIMIT

_ERROR_LINE = re.compile(r"in procedure: '([^']*)' line: (\d+)")
_INVALID_LINE = re.compile(r"invalid program line: (\d+)")
_OPERATOR_NAME = re.compile(r"line: \d+, ([A-Za-z_][A-Za-z0-9_]*):")

# 脚本里声明的输入文件（read_image 的第二参数是字符串字面量时才能静态发现）。
_READ_IMAGE = re.compile(
    r"\bread_image\s*\(\s*[A-Za-z_][A-Za-z0-9_]*\s*,\s*'((?:[^']|'')*)'", re.IGNORECASE
)


class ContractError(ValueError):
    """请求不合法（在启动 Worker 之前就该拒绝）。"""

    def __init__(self, message: str, *, kind: str = KIND_INVALID_REQUEST) -> None:
        super().__init__(message)
        self.kind = kind


def _text(exc: BaseException) -> str:
    return f"{type(exc).__module__}.{type(exc).__name__}: {exc}"


def classify_runtime_error(
    exc: BaseException,
    *,
    program_missing_hint: bool = False,
    relative_path_used: bool = False,
    cwd_changed: bool = False,
) -> tuple[str, str]:
    """把执行期异常映射成 M9 归因，返回 ``(kind, detail)``。

    与 M8 ``probes.classify_failure`` 的区别：这里额外处理 N2 的 CWD 边界，
    并区分「程序文件真不存在」与「相对路径被 HALCON 改 CWD 后失效」。
    ``relative_path_used`` / ``cwd_changed`` 由 Worker 侧观测后传入，纯逻辑
    单测可以任意组合这两个开关。
    """
    name = type(exc).__name__
    message = str(exc)
    code = getattr(exc, "error_code", None)

    if name == "ModuleNotFoundError" and "halcon" in message:
        return KIND_PACKAGE_MISSING, "Runtime 环境没有安装官方绑定 mvtec-halcon"
    if name == "HError" and "Unable to find any HALCON library" in message:
        return KIND_LIBRARY_MISSING, "绑定已安装但 PATH 中没有 HALCON DLL"
    if "Incompatible HALCON library versions" in message:
        return KIND_VERSION_MISMATCH, "绑定版本与 HALCON 库版本不匹配"
    if "license" in message.lower() or code == 2106:
        return KIND_LICENSE, "HALCON 授权不可用"
    if name == "OSError" and "access violation" in message:
        return KIND_NATIVE_CRASH, "原生层崩溃（读取未初始化/已释放的 iconic 变量）"

    # N2：路径类失败必须先看 CWD 边界。HALCON 在装载/执行 .hdev 时会改进程 CWD，
    # 因此「相对路径 + CWD 被动过」与「文件真不存在」是完全不同的原因。
    if "Unable to open file" in message:
        if relative_path_used or cwd_changed:
            return (
                KIND_CWD_DEPENDENT_PATH,
                "相对路径按进程 CWD 解析，而 HALCON 在装载/执行时会改变 CWD；"
                "请改用绝对路径（本 Worker 已统一 resolve，此条说明调用方传入的路径形态）",
            )
        return KIND_PROGRAM_MISSING, "HDevelop 程序文件不存在或不可读"
    if program_missing_hint and "for reading" in message:
        return KIND_PROGRAM_MISSING, "HDevelop 程序文件不存在或不可读"
    if "not a valid XML file" in message:
        return KIND_PROGRAM_FORMAT, "文件不是合法的 HDevelop XML（纯文本改名会必然失败）"
    if "invalid program line" in message:
        return KIND_PROGRAM_SYNTAX, "HDevelop 语句语法错误（HALCON 无法解析该行）"
    if code == 21060:
        return KIND_INPUT_NOT_INITIALIZED, "输入 iconic 参数未赋值就执行"
    if "no ctrl variable with name" in message or "no iconic variable with name" in message:
        return KIND_VARIABLE_NOT_FOUND, "按名称读取的变量在执行后不存在"
    if "unknown control input parameter" in message:
        return KIND_PARAM_NOT_FOUND, "Procedure 接口里没有该输入控制参数"
    if "unknown control output parameter" in message:
        return KIND_PARAM_NOT_FOUND, "Procedure 接口里没有该输出控制参数"
    if "No external procedure" in message or "No local procedure" in message:
        return KIND_PARAM_NOT_FOUND, "按名称加载的 procedure 不存在"
    if "index of iconic variable out of range" in message or (
        "index of control variable out of range" in message
    ):
        return KIND_VARIABLE_NOT_FOUND, "按序号读取超出实际变量个数"
    if "User defined error during execution" in message and "dev_" in message:
        return KIND_DEV_OPERATOR, "dev_* 在 HDevEngine 下的替代实现失败"
    # 实测：read_image 找不到文件 → #5200 "File not found"（不是 #4）。
    # 必须独立归因，否则 Agent 分不清「脚本错」与「输入图路径错」（T9-1）。
    if code == 5200 or "File not found" in message:
        return KIND_INPUT_MISSING, "脚本要读的输入文件不存在（如 read_image 的图片路径）"
    if isinstance(code, int) and 1200 <= code < 1400:
        return KIND_OPERATOR_PARAM, "HALCON 算子参数类型/取值错误"
    return KIND_UNKNOWN, f"未归类的运行时异常: {_text(exc)}"


def parse_error_location(message: str) -> tuple[str | None, int | None]:
    """从 HALCON 错误消息里取 ``(procedure, body_line)``；取不到就返回 None。

    ``body_line`` 是 **procedure body 的直接子节点序号（1 起，含 ``<c>``）**，
    与 HALCON 自己的 ``line:`` 编号一致（M8/M9 本机实测）。
    """
    found = _ERROR_LINE.search(message)
    if found:
        return found.group(1), int(found.group(2))
    invalid = _INVALID_LINE.search(message)
    if invalid:
        return None, int(invalid.group(1))
    return None, None


def parse_operator_name(message: str) -> str | None:
    """从 ``line: 64, set_tposition:`` 里取失败算子名（用于可读诊断）。"""
    found = _OPERATOR_NAME.search(message)
    return found.group(1) if found else None


# ---------------------------------------------------------------------------
# 物理行号映射
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BodyNode:
    """一个 body 直接子节点：``kind`` 为 ``statement`` / ``comment``。"""

    index: int  # 1 起，含注释
    kind: str
    text: str
    physical_line: int | None


_LINE_TAG = re.compile(r"<(l|c)(?:\s[^>]*)?>")


def body_nodes(script_text: str) -> tuple[BodyNode, ...]:
    """按文档顺序列出所有 procedure 的 body 节点（跨 procedure 连续编号）。

    与 HALCON 自己报的 ``line:`` 一致：``detect_coins.hdev`` 的 64 号节点是
    循环体内的 ``set_tposition``（含 63 号 ``for``）。物理行号用标签位置反算，
    标签数与节点数不一致时宁可不给行号，也不给错位行号。
    """
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(script_text.lstrip("﻿"))
    except ET.ParseError:
        return ()
    offsets = [
        script_text.count("\n", 0, match.start()) + 1 for match in _LINE_TAG.finditer(script_text)
    ]
    nodes: list[BodyNode] = []
    cursor = 0
    for procedure in root.findall("procedure"):
        body = procedure.find("body")
        if body is None:
            continue
        for child in body:
            if child.tag not in ("l", "c"):
                continue
            physical = offsets[cursor] if cursor < len(offsets) else None
            cursor += 1
            nodes.append(
                BodyNode(
                    index=len(nodes) + 1,
                    kind="statement" if child.tag == "l" else "comment",
                    text=(child.text or "").strip(),
                    physical_line=physical,
                )
            )
    return tuple(nodes)


def map_error_location(
    script_text: str, procedure: str | None, body_line: int | None
) -> dict[str, Any]:
    """把 HALCON 的 ``(procedure, line)`` 转成可直接打开的定位信息。"""
    nodes = body_nodes(script_text)
    payload: dict[str, Any] = {
        "procedure": procedure,
        "body_line": body_line,
        "body_line_scheme": "procedure_body_node_index",
        "physical_line": None,
        "statement": None,
        "resolved": False,
    }
    if body_line is None or not nodes:
        return payload
    if not 1 <= body_line <= len(nodes):
        payload["note"] = f"HALCON 报的 line={body_line} 超出 body 节点数 {len(nodes)}"
        return payload
    node = nodes[body_line - 1]
    payload.update(
        {
            "physical_line": node.physical_line,
            "statement": node.text[:200],
            "kind": node.kind,
            "resolved": True,
        }
    )
    return payload


# ---------------------------------------------------------------------------
# Tuple / 标量编码与采样
# ---------------------------------------------------------------------------


def encode_scalar(value: Any) -> Any:
    """把 HALCON 绑定返回的标量编码成 JSON 可表示的值。

    - ``int`` / ``str`` / ``bool`` 原样；
    - ``float`` 的 NaN/Inf 转成字符串（JSON 标准不支持；``json.dumps`` 默认会
      写出非法字面量 ``NaN``）；
    - ``HHandle``（如 ``WindowHandle``）转成 ``{"$type": "handle", ...}``，
      不把 C++ 指针塞进上下文；
    - 其它不可序列化对象退化成 ``{"$type": <类名>}``，绝不静默丢弃。
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    # HHandle：不 import halcon，按属性名判断，保持本模块可在无绑定环境导入。
    type_name = type(value).__name__
    if type_name == "HHandle":
        return {
            "$type": "handle",
            "handle_type": getattr(value, "type", None) or "unknown",
        }
    if isinstance(value, (list, tuple)):
        return [encode_scalar(item) for item in value]
    return {"$type": type_name, "repr": str(value)[:120]}


def _is_float(raw: Any) -> bool:
    return isinstance(raw, float)


def summarize_values(
    values: Sequence[Any],
    *,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_SUMMARY,
) -> dict[str, Any]:
    """按需返回 Tuple 的表现形式：摘要 / 分页 / 截断。

    ``mode="summary"`` 只给长度、类型与首尾若干值；``mode="items"`` 按
    ``offset``/``limit`` 取真实切片。两种模式都显式给出 ``total`` /
    ``returned`` / ``truncated``，避免调用方误以为拿到了完整数组。
    """
    if mode not in MODES:
        raise ContractError(f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    if limit < 1:
        raise ContractError("limit 必须 >= 1")
    limit = min(limit, MAX_SAMPLE_LIMIT)
    offset = max(0, offset)
    total = len(values)
    element_types = sorted({type(item).__name__ for item in values})
    payload: dict[str, Any] = {
        "length": total,
        "element_types": element_types,
        "contains_float": any(_is_float(item) for item in values),
    }
    if mode == MODE_ITEMS:
        page = list(values[offset : offset + limit])
        payload.update(
            {
                "mode": MODE_ITEMS,
                "offset": offset,
                "limit": limit,
                "returned": len(page),
                "items": [encode_scalar(item) for item in page],
            }
        )
    else:
        head = list(values[:limit])
        payload.update(
            {
                "mode": MODE_SUMMARY,
                "limit": limit,
                "returned": len(head),
                "items": [encode_scalar(item) for item in head],
            }
        )
    payload["truncated"] = (offset + payload["returned"]) < total
    payload["next_offset"] = (
        offset + payload["returned"] if payload["truncated"] else None
    )
    return payload


def describe_value(value: Any, *, limit: int, offset: int, mode: str) -> dict[str, Any]:
    """把一个控制变量（``list``）或输出参数编码成采样结果。"""
    if isinstance(value, (list, tuple)):
        return summarize_values(list(value), limit=limit, offset=offset, mode=mode)
    return summarize_values([value], limit=limit, offset=offset, mode=mode)


# ---------------------------------------------------------------------------
# 常量改写（隔离的临时 XML 副本）
# ---------------------------------------------------------------------------


def _render_literal(value: Any) -> str:
    """把 Python 值渲染成 HDevelop 字面量。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ContractError("常量不能是 NaN/Inf")
        return repr(value)
    if isinstance(value, str):
        # HDevelop 字符串：单引号包裹，内部单引号写两遍。
        return "'" + value.replace("'", "''") + "'"
    raise ContractError(f"常量类型不支持: {type(value).__name__}（只支持 int/float/str/bool）")


_ASSIGNMENT = re.compile(
    r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(?P<value>.+)$", re.DOTALL
)


@dataclass(frozen=True)
class ConstantRewrite:
    """一次常量改写的结果：改了哪些、跳过了哪些、改写前后哈希。"""

    text: str
    applied: dict[str, Any]
    skipped: dict[str, str]
    source_sha256: str
    rewritten_sha256: str
    changed: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "skipped": self.skipped,
            "source_sha256": self.source_sha256,
            "rewritten_sha256": self.rewritten_sha256,
            "changed": self.changed,
        }


def _literal_looks_typed(literal: str) -> bool:
    """判断 ``:=`` 右侧是不是「字面量」而不是表达式/循环变量。"""
    text = literal.strip()
    if not text:
        return False
    if text.startswith("'") and text.endswith("'"):
        return True
    return bool(re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text))


def rewrite_constants(
    script_text: str, constants: Mapping[str, Any]
) -> ConstantRewrite:
    """在**内存中的 XML 文本**里改写指定常量的 ``:=`` 赋值。

    M9 的硬约束（v0.2 计划 §M9 第 4 条）：``hrun -D`` 不会覆盖程序内部的
    ``:=`` 赋值，因此兼容老程序只能改 XML 副本；**用户原始 .hdev 必须保持
    字节不变**，调用方负责把结果写到隔离目录。

    只在**第一次**匹配到 ``Name := <纯字面量>`` 时替换，其余同上形式的后续
    赋值（例如循环重设）不动，并在 ``skipped`` 里说明。右侧不是字面量
    （表达式、函数调用、另一变量）时不改写——否则会静默改变语义。
    """
    source_hash = hashlib.sha256(script_text.encode("utf-8")).hexdigest()
    if not constants:
        return ConstantRewrite(
            text=script_text,
            applied={},
            skipped={},
            source_sha256=source_hash,
            rewritten_sha256=source_hash,
            changed=False,
        )
    lines = script_text.split("\n")
    applied: dict[str, Any] = {}
    skipped: dict[str, str] = {}
    done: set[str] = set()
    for position, line in enumerate(lines):
        match = re.fullmatch(r"(\s*)<l>(.*?)</l>(\s*)", line)
        if not match:
            continue
        prefix, body, suffix = match.groups()
        assignment = _ASSIGNMENT.match(body.strip())
        if not assignment:
            continue
        name = assignment.group("name")
        if name not in constants:
            continue
        if name in done:
            skipped[name] = "已改写首次赋值，后续同名赋值保持不变"
            continue
        literal = assignment.group("value")
        if not _literal_looks_typed(literal):
            skipped[name] = f"右侧不是字面量，拒绝改写: {literal.strip()[:60]}"
            continue
        new_literal = _render_literal(constants[name])
        lines[position] = f"{prefix}<l>{name} := {new_literal}</l>{suffix}"
        applied[name] = {
            "previous_literal": literal.strip(),
            "new_literal": new_literal,
            "body_index": position + 1,
        }
        done.add(name)
    text = "\n".join(lines)
    for name in constants:
        if name not in applied and name not in skipped:
            skipped[name] = "脚本中没有找到该名称的 := 字面量赋值"
    rewritten_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return ConstantRewrite(
        text=text,
        applied=applied,
        skipped=skipped,
        source_sha256=source_hash,
        rewritten_sha256=rewritten_hash,
        changed=source_hash != rewritten_hash,
    )


# ---------------------------------------------------------------------------
# 输入文件发现与哈希
# ---------------------------------------------------------------------------


def discover_input_paths(script_text: str, base_dir: Path) -> tuple[Path, ...]:
    """从脚本里静态发现 ``read_image`` 的字面量路径（按脚本所在目录解析）。

    只作为**额外证据**：找不到不代表没有输入（路径可能来自变量/表达式），
    因此调用方必须把这份列表标成 ``best_effort``，不能据此断言输入完整。
    """
    found: list[Path] = []
    seen: set[str] = set()
    for match in _READ_IMAGE.finditer(script_text):
        raw = match.group(1).replace("''", "'").strip()
        if not raw:
            continue
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if str(resolved) in seen:
            continue
        seen.add(str(resolved))
        found.append(resolved)
    return tuple(found)


def file_sha256(path: Path) -> str:
    """分块计算 SHA-256；读不到时抛 ``OSError`` 由调用方处理。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_inputs(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """为每个输入文件给出 ``path/exists/sha256/bytes``；缺失不当作错误。"""
    results: list[dict[str, Any]] = []
    for path in paths:
        entry: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
        if entry["exists"]:
            try:
                entry["sha256"] = file_sha256(path)
                entry["bytes"] = path.stat().st_size
            except OSError as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
        results.append(entry)
    return results


# ---------------------------------------------------------------------------
# 请求
# ---------------------------------------------------------------------------

_SCALAR_TYPES = (int, float, str, bool)


@dataclass(frozen=True)
class SampleSpec:
    """Tuple 采样参数。"""

    limit: int = DEFAULT_SAMPLE_LIMIT
    offset: int = 0
    mode: str = MODE_SUMMARY

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ContractError(f"mode 必须是 {'/'.join(MODES)}: {self.mode!r}")
        if self.limit < 1:
            raise ContractError("limit 必须 >= 1")
        if self.limit > MAX_SAMPLE_LIMIT:
            raise ContractError(f"limit 不能超过 {MAX_SAMPLE_LIMIT}")
        if self.offset < 0:
            raise ContractError("offset 必须 >= 0")

    def as_dict(self) -> dict[str, Any]:
        return {"limit": self.limit, "offset": self.offset, "mode": self.mode}


@dataclass(frozen=True)
class ValidateRequest:
    """``validate_hdevelop`` 的请求：只加载、不执行。"""

    script: Path
    procedure: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        _check_timeout(self.timeout_seconds)


@dataclass(frozen=True)
class RunRequest:
    """``run_hdevelop`` 的请求。

    ``parameters`` 优先作为 **Procedure 输入控制参数**（``.hdvp`` 或 ``.hdev``
    里的非 main procedure）；目标是没有输入参数的 main 程序时，调用方必须改用
    ``constants``（XML 副本改写），否则返回结构化错误，不静默忽略。
    """

    script: Path
    procedure: str | None = None
    # Procedure 的输入**控制**参数（标量）。图标参数走 ``iconic_inputs``。
    parameters: Mapping[str, Any] = field(default_factory=dict)
    # Procedure 的输入**图标**参数：名称 → 本机图像文件绝对路径。
    iconic_inputs: Mapping[str, Path] = field(default_factory=dict)
    constants: Mapping[str, Any] = field(default_factory=dict)
    outputs: tuple[str, ...] = ()
    sample: SampleSpec = field(default_factory=SampleSpec)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    extra_inputs: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        _check_timeout(self.timeout_seconds)
        for name, value in self.parameters.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"参数名不是合法标识符: {name!r}")
            if not isinstance(value, _SCALAR_TYPES):
                raise ContractError(
                    f"参数 {name} 的类型 {type(value).__name__} 不受支持（只支持 int/float/str/bool）"
                )
        for name, value in self.constants.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"常量名不是合法标识符: {name!r}")
            if not isinstance(value, _SCALAR_TYPES):
                raise ContractError(
                    f"常量 {name} 的类型 {type(value).__name__} 不受支持（只支持 int/float/str/bool）"
                )
        for name, path in self.iconic_inputs.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"图标参数名不是合法标识符: {name!r}")
            candidate = Path(path)
            if not candidate.is_file():
                raise ContractError(
                    f"图标参数 {name} 指向的文件不存在: {candidate}",
                    kind="input_missing",
                )
        if len(self.outputs) > MAX_OUTPUT_NAMES:
            raise ContractError(f"outputs 最多 {MAX_OUTPUT_NAMES} 个")
        for name in self.outputs:
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"输出变量名不是合法标识符: {name!r}")
        if self.procedure is not None and not _IDENTIFIER.fullmatch(self.procedure):
            raise ContractError(f"procedure 名不是合法标识符: {self.procedure!r}")

    @property
    def targets_procedure(self) -> bool:
        """是否走 ``HDevProcedureCall`` 路径（.hdvp 或显式指定非 main procedure）。

        ``.hdev`` 里的 ``main`` 只能整体执行（``HDevProgramCall``）——它没有
        输入参数，实测对它调用 ``HDevProcedureCall`` 拿不到输出参数。
        ``.hdvp`` 是库文件，没有 ``main``，因此必然走 procedure 路径
        （procedure 名 = 文件 stem，M7/M8 实测）。
        """
        if self.script.suffix.lower() == ".hdvp":
            return True
        return self.procedure is not None and self.procedure != "main"


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_timeout(value: float) -> None:
    if not isinstance(value, (int, float)) or value <= 0:
        raise ContractError("timeout_seconds 必须 > 0")
    if value > MAX_TIMEOUT_SECONDS:
        raise ContractError(f"timeout_seconds 不能超过 {MAX_TIMEOUT_SECONDS}")


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuntimeFailure:
    """一次失败的结构化原因。``physical_line`` 可直接按行打开源文件。"""

    kind: str
    message: str
    detail: str = ""
    error_code: int | None = None
    error_type: str | None = None
    operator: str | None = None
    procedure: str | None = None
    body_line: int | None = None
    physical_line: int | None = None
    statement: str | None = None
    process_alive: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "detail": self.detail,
            "error_code": self.error_code,
            "error_type": self.error_type,
            "operator": self.operator,
            "procedure": self.procedure,
            "body_line": self.body_line,
            "body_line_scheme": "procedure_body_node_index",
            "physical_line": self.physical_line,
            "statement": self.statement,
            "process_alive": self.process_alive,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RuntimeFailure:
        return cls(
            kind=str(raw.get("kind") or KIND_UNKNOWN),
            message=str(raw.get("message") or ""),
            detail=str(raw.get("detail") or ""),
            error_code=_optional_int(raw.get("error_code")),
            error_type=_optional_str(raw.get("error_type")),
            operator=_optional_str(raw.get("operator")),
            procedure=_optional_str(raw.get("procedure")),
            body_line=_optional_int(raw.get("body_line")),
            physical_line=_optional_int(raw.get("physical_line")),
            statement=_optional_str(raw.get("statement")),
            process_alive=raw.get("process_alive") if isinstance(raw.get("process_alive"), bool) else None,
        )


def _optional_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def new_run_id(now: datetime | None = None) -> str:
    """生成可排序的 run_id：``run_<UTC 时间戳>_<8 位随机>``。"""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S%f")
    return f"run_{stamp}_{uuid.uuid4().hex[:8]}"


@dataclass
class RunRecord:
    """一次运行的全部可追溯信息；落盘为 ``<run_dir>/run.json``。"""

    run_id: str
    status: str
    exit_status: int
    script: str
    procedure: str | None
    mode: str
    halcon_version: str
    started_at: str
    finished_at: str
    duration_ms: float
    script_sha256: str
    executed_script_sha256: str
    executed_script: str
    isolated_copy: bool
    constants_applied: dict[str, Any] = field(default_factory=dict)
    constants_skipped: dict[str, str] = field(default_factory=dict)
    inputs: list[dict[str, Any]] = field(default_factory=list)
    variables: dict[str, dict[str, Any]] = field(default_factory=dict)
    iconic: dict[str, dict[str, Any]] = field(default_factory=dict)
    failure: RuntimeFailure | None = None
    worker: dict[str, Any] = field(default_factory=dict)
    sample: dict[str, Any] = field(default_factory=dict)
    request: dict[str, Any] = field(default_factory=dict)
    source_unchanged: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "exit_status": self.exit_status,
            "script": self.script,
            "procedure": self.procedure,
            "mode": self.mode,
            "halcon_version": self.halcon_version,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "script_sha256": self.script_sha256,
            "executed_script_sha256": self.executed_script_sha256,
            "executed_script": self.executed_script,
            "isolated_copy": self.isolated_copy,
            "constants_applied": self.constants_applied,
            "constants_skipped": self.constants_skipped,
            "inputs": self.inputs,
            "inputs_note": (
                "由脚本内 read_image 字面量路径静态发现，best_effort；"
                "路径来自变量或表达式时不会出现在此列表"
            ),
            "variables": self.variables,
            "iconic": self.iconic,
            "failure": self.failure.as_dict() if self.failure is not None else None,
            "worker": self.worker,
            "sample": self.sample,
            "request": self.request,
            "source_unchanged": self.source_unchanged,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RunRecord:
        failure = raw.get("failure")
        return cls(
            run_id=str(raw["run_id"]),
            status=str(raw.get("status") or STATUS_FAILED),
            exit_status=int(raw.get("exit_status") or EXIT_FAILED),
            script=str(raw.get("script") or ""),
            procedure=_optional_str(raw.get("procedure")),
            mode=str(raw.get("mode") or MODE_SUMMARY),
            halcon_version=str(raw.get("halcon_version") or ""),
            started_at=str(raw.get("started_at") or ""),
            finished_at=str(raw.get("finished_at") or ""),
            duration_ms=float(raw.get("duration_ms") or 0.0),
            script_sha256=str(raw.get("script_sha256") or ""),
            executed_script_sha256=str(raw.get("executed_script_sha256") or ""),
            executed_script=str(raw.get("executed_script") or ""),
            isolated_copy=bool(raw.get("isolated_copy")),
            constants_applied=dict(raw.get("constants_applied") or {}),
            constants_skipped=dict(raw.get("constants_skipped") or {}),
            inputs=list(raw.get("inputs") or []),
            variables=dict(raw.get("variables") or {}),
            iconic=dict(raw.get("iconic") or {}),
            failure=RuntimeFailure.from_dict(failure) if isinstance(failure, Mapping) else None,
            worker=dict(raw.get("worker") or {}),
            sample=dict(raw.get("sample") or {}),
            request=dict(raw.get("request") or {}),
            source_unchanged=bool(raw.get("source_unchanged", True)),
        )


def dumps(payload: Mapping[str, Any]) -> str:
    """统一 JSON 序列化：UTF-8 中文不转义，NaN/Inf 已在 encode_scalar 处理。"""
    return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)


__all__ = [
    "DEFAULT_SAMPLE_LIMIT",
    "DEFAULT_TIMEOUT_SECONDS",
    "EXIT_CANCELLED",
    "EXIT_FAILED",
    "EXIT_OK",
    "EXIT_TIMEOUT",
    "EXIT_WORKER_CRASHED",
    "KIND_CANCELLED",
    "KIND_CWD_DEPENDENT_PATH",
    "KIND_INPUT_MISSING",
    "KIND_INPUT_NOT_INITIALIZED",
    "KIND_INVALID_REQUEST",
    "KIND_LICENSE",
    "KIND_NATIVE_CRASH",
    "KIND_OPERATOR_PARAM",
    "KIND_OUTPUT_LIMIT",
    "KIND_PARAM_NOT_FOUND",
    "KIND_PROGRAM_FORMAT",
    "KIND_PROGRAM_MISSING",
    "KIND_PROGRAM_SYNTAX",
    "KIND_TIMEOUT",
    "KIND_UNKNOWN",
    "KIND_VARIABLE_NOT_FOUND",
    "MAX_SAMPLE_LIMIT",
    "MAX_TIMEOUT_SECONDS",
    "MODE_ITEMS",
    "MODE_SUMMARY",
    "MODES",
    "BodyNode",
    "ConstantRewrite",
    "ContractError",
    "RunRecord",
    "RunRequest",
    "RuntimeFailure",
    "SampleSpec",
    "STATUSES",
    "STATUS_CANCELLED",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_REJECTED",
    "STATUS_TIMEOUT",
    "STATUS_WORKER_CRASHED",
    "STATUS_EXIT_CODES",
    "ValidateRequest",
    "body_nodes",
    "classify_runtime_error",
    "describe_value",
    "discover_input_paths",
    "dumps",
    "encode_scalar",
    "file_sha256",
    "hash_inputs",
    "map_error_location",
    "new_run_id",
    "parse_error_location",
    "parse_operator_name",
    "rewrite_constants",
    "summarize_values",
]
