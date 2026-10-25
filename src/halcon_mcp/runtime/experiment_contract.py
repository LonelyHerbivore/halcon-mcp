"""M12 实验契约层：参数网格、Region 几何、空间匹配与差异归因（**纯逻辑**）。

本模块**不导入** ``halcon``，因此可以在只装知识 MCP 依赖的开发环境里被完整
单测覆盖；真正接触 Region/HObject 的部分在 :mod:`halcon_mcp.runtime.experiment`
与 :mod:`halcon_mcp.runtime.worker`。

设计依据（v0.2 §M12 与 T12-1..T12-4）：

1. **数量不等于正确**。``CoinCount=16`` 只说明对象个数碰巧对上了：一个误拆分
   加一个漏检同样能得到 16。因此本模块的判定核心是**空间对应**——
   一一匹配（IoU + 中心距离），并把「合并 / 拆分 / 位移 / 假阳性 / 漏检」
   分别归因，而不是把 ``count == expected`` 当通过。
2. **几何必须可离线复算**。Region 用**游程编码（RLE）**保存：``(row, col_begin,
   col_end)``。本机实测（HALCON 24.11.1.0，16 枚硬币）用纯 Python 从 RLE 复算
   ``area`` / 质心与 HALCON ``area_center`` **逐位相同**，两区域的 IoU 与
   ``intersection``+``union2`` 完全相同。因此跨进程、跨会话的比较不需要重新
   拉起 HALCON，也不需要把像素推给 Agent。
3. **几何降级必须声明**。对象过多或游程过长时会退化成「面积+质心+bbox」的
   圆近似，此时 IoU 标 ``approx=True``，绝不把近似值当精确值汇报。
4. **无真值不称最优**。没有独立 Golden 时只返回探索结果，``selection_basis``
   为 ``exploration``，且明确写出「不构成精度验收」。
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.contract import (
    INPUT_SOURCE_DECLARED,
    INPUT_SOURCE_ICONIC,
)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# Golden / sweep 证据的 schema 版本；结构变更时必须递增，避免旧证据被误读。
# v2 = Ticket #2：新增 ``purpose`` 与 ``review`` 审核证据块（v1 文件仍可读）。
GOLDEN_SCHEMA_VERSION = 2
GOLDEN_SCHEMA_VERSIONS = (1, 2)
SWEEP_SCHEMA_VERSION = 1

# 单次 sweep 的默认/上限预算（T12-1 的「试验预算内」由此定义）。
DEFAULT_MAX_RUNS = 12
MAX_SWEEP_RUNS = 64
DEFAULT_MAX_SECONDS = 120.0
MAX_SWEEP_SECONDS = 3600.0
DEFAULT_TIMEOUT_PER_RUN = 30.0
# 实验引擎采集逐对象数组的采样上限。对象多于它时数组会被裁剪，而 count 仍是
# 真实值——这个事实必须写进 ``budget``（AGENTS.md M10：不得静默截断）。
SWEEP_SAMPLE_LIMIT = 128
# 调用方可调高的上限：超过它就不是「采样」而是近似全量搬运，与 M10 的内存预算
# 相悖。越界直接拒绝，不静默夹到某个值（调用方必须知道自己的请求没生效）。
MAX_SWEEP_SAMPLE_LIMIT = 1024

# 网格展开上限：超过即拒绝，而不是悄悄截断掉用户没看见的候选。
MAX_GRID_COMBINATIONS = 256
MAX_GRID_PARAMS = 16
MAX_GRID_VALUES = 64

# 空间匹配默认阈值。
DEFAULT_IOU_THRESHOLD = 0.5
DEFAULT_CENTER_TOLERANCE = 3.0
# 「合并/拆分」的判据：与目标的重叠不能太小，否则任意两块都会误判。
DEFAULT_MERGE_OVERLAP = 0.3

# 单次评估最多接受多少个对象；超出直接拒绝（不对半个结果做判定）。
MAX_SHAPES = 512
# 每个对象最多保留多少条游程；超出则该对象降级为圆近似并标记 reduced。
MAX_SHAPE_RUNS = 20000
# 归因桶的每一项都归属某一侧的对象，所以单桶条目数不会超过单侧对象数：
# matches / shifted ≤ min(预测, Golden)，merged / false_positive ≤ 预测数，
# split / missed ≤ Golden 数。两侧各自受 ``MAX_SHAPES`` 约束——Golden 侧在此文件
# 的 ``golden_from_dict`` 校验，预测侧在 ``experiment.extract_shapes``（实时抽取）
# 与 ``sweep._load_run_geometry``（读取落盘 shapes.json）各校验一次——因此六个桶
# 可以原样全量回显，「逐项可核对」（Ticket #4 AC1）在对象上限内始终成立，无需分页。

# 差异类别（返回值里的键名固定，便于 Agent 机读）。
DIFF_MATCHED = "matched"
DIFF_MERGED = "merged"
DIFF_SPLIT = "split"
DIFF_SHIFTED = "shifted"
DIFF_FALSE_POSITIVE = "false_positive"
DIFF_MISSED = "missed"

DIFF_KINDS = (
    DIFF_MATCHED,
    DIFF_MERGED,
    DIFF_SPLIT,
    DIFF_SHIFTED,
    DIFF_FALSE_POSITIVE,
    DIFF_MISSED,
)

# 判定与选择依据。
VERDICT_PASS = "pass"
VERDICT_GEOMETRY_FAILED = "geometry_failed"
VERDICT_NOT_EVALUATED = "not_evaluated"
SELECTION_GOLDEN = "golden"
SELECTION_EXPLORATION = "exploration"
SELECTION_UNVERIFIED = "unverified"

# Golden 用途：候选真值 / 机制测试 / 正式验收（ADR-0005 第 5 条）。
GOLDEN_PURPOSE_CANDIDATE = "candidate"
GOLDEN_PURPOSE_MECHANISM = "mechanism_test"
GOLDEN_PURPOSE_FORMAL = "formal_review"
GOLDEN_PURPOSES = (GOLDEN_PURPOSE_CANDIDATE, GOLDEN_PURPOSE_MECHANISM, GOLDEN_PURPOSE_FORMAL)

# 结论性质：精度验收 / 仅判定逻辑验证 / 探索 / 证据不足未验证。
ACCEPTANCE_PRECISION = "precision"
ACCEPTANCE_MECHANISM = "mechanism_test"
ACCEPTANCE_EXPLORATION = "exploration"
ACCEPTANCE_UNVERIFIED = "unverified"

# 图像身份状态（ADR-0005 决策 1/4）：正式精度要求运行原图与 Golden 来源原图
# 是同一张图。#2 只负责「不把未知/冲突当成 precision」；完整的身份映射、
# 多图输入与冲突错误留给 #3。
IDENTITY_MATCHED = "matched"
IDENTITY_UNVERIFIED = "unverified"
IDENTITY_CONFLICT = "conflict"
# 压根没做身份核验（无 Golden / 无几何 / 未产生结论）：与「核验了但不一致」
# 必须区分，否则回执会把「不适用」读成「身份核验失败」。
IDENTITY_NOT_APPLICABLE = "not_applicable"

# 身份核验「没得到 matched/conflict」时的具体原因（Ticket #3）。三者都必须
# 落到 ``unverified``，但补救办法完全不同：补 Golden 指纹 / 补输入指纹 /
# 补显式映射。只回一句「缺身份」会让调用方无从下手。
IDENTITY_REASON_NO_EXPECTED = "no_expected_sha256"
IDENTITY_REASON_NO_INPUT = "no_input_image"
IDENTITY_REASON_AMBIGUOUS = "ambiguous_inputs"
IDENTITY_REASON_NOT_OBSERVED = "declared_input_not_observed"
# 声明路径确实出现在输入清单里，但**只有** ``declared`` 这一层证据：清单里有它
# 不等于脚本读过它（P1：声明 A、实际执行 B）。
IDENTITY_REASON_DECLARED_NOT_BOUND = "declared_not_bound"
# 有观测项，但没有**执行绑定**证据：``static`` 只是 best_effort 候选（可能在未执行
# 分支里），旧 run.json 的 ``inputs[]`` 连来源都无从区分，``image_sha256`` 旧汇总
# 更是只有一句「这次运行认作原图的是它」。三者都只能贡献 UNVERIFIED。
IDENTITY_REASON_INPUT_NOT_BOUND = "input_not_bound"
# 执行期间同一路径的内容变了：事后读到的字节不能代表执行时加载的那一份，
# 「读了哪一份」无法断定。两份指纹都保留，结论只能是 UNVERIFIED。
IDENTITY_REASON_CONTENT_CHANGED = "input_content_changed"
# 有 ``source=iconic_input`` 却**没有**执行前指纹（旧记录）或前后指纹不一致到
# 无法证明稳定：缺字段不等于「已验证稳定」，不能默认放行。
IDENTITY_REASON_STABILITY_UNPROVEN = "input_stability_unproven"

# 结构化错误 kind（Ticket #3 / ADR-0005 决策 4：冲突返回明确错误）。
ERROR_IMAGE_IDENTITY_CONFLICT = "image_identity_conflict"
ERROR_GOLDEN_SOURCE_REPLACED = "golden_source_replaced"

# 正式验收 Golden 必须留存的审核证据字段（ADR-0005 第 3 条）。
REVIEW_FIELDS = ("reviewer", "reviewed_at", "method", "annotation_sha256")

EXPLORATION_NOTE = (
    "未提供独立 Golden：本次只返回探索结果（数量/面积/中心），"
    "不构成精度验收，也不声称某个参数最优。"
)

# ---------------------------------------------------------------------------
# 输出映射（Ticket #5 / ADR-0004 决策 1、父规格 T02、R3/K11）
# ---------------------------------------------------------------------------

# 评价所需的四个**角色**。角色是引擎的固定契约，变量名才是调用方可变的部分：
# 「任意合法变量名」指的是名字，不是把引擎改成认识任意语义。
OUTPUT_ROLE_COUNT = "count"
OUTPUT_ROLE_AREAS = "areas"
OUTPUT_ROLE_ROWS = "rows"
OUTPUT_ROLE_COLUMNS = "columns"
OUTPUT_ROLES = (
    OUTPUT_ROLE_COUNT,
    OUTPUT_ROLE_AREAS,
    OUTPUT_ROLE_ROWS,
    OUTPUT_ROLE_COLUMNS,
)

# 硬币案例配置：既保持旧请求的默认行为，也把「硬币命名」显式降级成一份案例配置
# （ADR-0004 决策 1、3）。引擎本身不再硬编码这四个名字。
COIN_OUTPUT_MAPPING: dict[str, str] = {
    OUTPUT_ROLE_COUNT: "CoinCount",
    OUTPUT_ROLE_AREAS: "Area",
    OUTPUT_ROLE_ROWS: "Row",
    OUTPUT_ROLE_COLUMNS: "Column",
}

# 输出映射的结构化诊断 kind（Ticket #5 AC3）。四类必须分开：补救办法完全不同
# （改映射名 / 改程序赋值 / 改结果类型 / 对齐数组长度）。
ERROR_OUTPUT_MAPPING_INVALID = "output_mapping_invalid"
ERROR_OUTPUT_VARIABLE_MISSING = "output_variable_missing"
ERROR_OUTPUT_TYPE_MISMATCH = "output_variable_type_mismatch"
ERROR_OUTPUT_LENGTH_MISMATCH = "output_variable_length_mismatch"
ERROR_OUTPUT_EMPTY = "output_empty"
# 数组被采样上限截断：不是请求错误，也不是长度不一致——是「看不全，无法校验」。
ERROR_OUTPUT_TRUNCATED = "output_truncated"

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class OutputMapping:
    """显式输出映射：四个角色 → 程序里真实存在的变量名。

    ``count`` 是对象个数（标量），``areas`` / ``rows`` / ``columns`` 是逐对象数组，
    三者长度必须一致且等于 ``count``。名字之间必须互不相同——同一个变量既当
    count 又当 areas，无法区分「1 个对象」与「1 个面积」。
    """

    count: str
    areas: str
    rows: str
    columns: str

    def as_dict(self) -> dict[str, str]:
        return {
            OUTPUT_ROLE_COUNT: self.count,
            OUTPUT_ROLE_AREAS: self.areas,
            OUTPUT_ROLE_ROWS: self.rows,
            OUTPUT_ROLE_COLUMNS: self.columns,
        }

    @property
    def names(self) -> tuple[str, ...]:
        """要去 Worker 采集的变量名（按角色顺序，去重后保持稳定）。"""
        return tuple(dict.fromkeys(self.as_dict()[role] for role in OUTPUT_ROLES))

    def name_for(self, role: str) -> str:
        return self.as_dict()[role]


def default_output_mapping() -> OutputMapping:
    """硬币案例配置对应的映射（旧请求/旧记录的默认行为）。

    做成函数而不是在各处写 ``OutputMapping(**COIN_OUTPUT_MAPPING)``：默认值只有
    一个来源，改案例配置时不会漏掉某个调用点。
    """
    return OutputMapping(**COIN_OUTPUT_MAPPING)


def parse_output_mapping(
    raw: Mapping[str, Any] | None, *, source: str = "request"
) -> OutputMapping:
    """把请求里的 ``output_mapping`` 解析成 :class:`OutputMapping`。

    ``None`` 表示调用方没声明：沿用硬币案例配置（旧请求兼容）。显式声明时
    必须给全四个角色——少一个就无法建立「逐对象数组 ↔ 个数」的一致关系，
    与其猜一个默认名，不如把缺的角色列出来让调用方补齐。
    """
    if raw is None:
        return default_output_mapping()
    if not isinstance(raw, Mapping):
        raise ExperimentError(
            "output_mapping 必须是对象：{count: 变量名, areas: 变量名, "
            "rows: 变量名, columns: 变量名}",
            kind=ERROR_OUTPUT_MAPPING_INVALID,
            field="output_mapping",
            expected="object",
            actual=type(raw).__name__,
        )
    unknown = sorted(set(raw) - set(OUTPUT_ROLES))
    if unknown:
        raise ExperimentError(
            f"output_mapping 有未知角色: {unknown}；允许 {'/'.join(OUTPUT_ROLES)}",
            kind=ERROR_OUTPUT_MAPPING_INVALID,
            field="output_mapping",
            expected="roles:" + ",".join(OUTPUT_ROLES),
            actual=unknown,
        )
    missing = [role for role in OUTPUT_ROLES if role not in raw]
    if missing:
        raise ExperimentError(
            f"output_mapping 缺少角色: {missing}；四个角色都必须显式给出"
            "（不想改名的角色可以填回默认变量名）",
            kind=ERROR_OUTPUT_MAPPING_INVALID,
            field="output_mapping",
            expected="roles:" + ",".join(OUTPUT_ROLES),
            actual=f"missing:{','.join(missing)}",
        )
    resolved: dict[str, str] = {}
    for role in OUTPUT_ROLES:
        value = raw[role]
        if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
            raise ExperimentError(
                f"output_mapping[{role}] 不是合法的 HALCON 变量名: {value!r}",
                kind=ERROR_OUTPUT_MAPPING_INVALID,
                field=f"output_mapping.{role}",
                expected="identifier",
                actual=value if isinstance(value, (str, int, float, bool)) else None,
            )
        resolved[role] = value
    duplicates = sorted(
        {name for name in resolved.values() if list(resolved.values()).count(name) > 1}
    )
    if duplicates:
        raise ExperimentError(
            f"output_mapping 的变量名必须互不相同，重复: {duplicates}；"
            "同一个变量无法同时承担两个角色",
            kind=ERROR_OUTPUT_MAPPING_INVALID,
            field="output_mapping",
            expected="distinct names",
            actual=duplicates,
        )
    return OutputMapping(**resolved)


def output_mapping_from_dict(
    raw: Mapping[str, Any] | None, *, source: str = "run_record"
) -> OutputMapping:
    """从**已落盘**的映射（``run.json`` 的 ``request.output_mapping``）还原。

    旧 run 没有这一块：按硬币案例配置读取，保持历史可比——这是**字段缺失**的
    兼容，不是对非法内容的容忍。

    落盘内容存在但非法时**抛出** :class:`ExperimentError`，由调用方决定怎么处置。
    静默退回硬币配置会让回执把「硬币名」当成该 run 实际生效的映射披露出去
    （AGENTS.md M9：结构化错误与准确的状态披露）——那比直接报错更糟。
    """
    # 历史 ``{}`` 与字段缺失**同义**：``RunRequest.output_mapping`` 的缺省值是
    # 空 dict，Ticket #5 之前落盘的每一次单次 run 都带着这个 ``{}``。把它判成
    # 「声明了一个非法空映射」会让所有既有历史无法 compare/identity。
    #
    # 判「是否真的声明过」以 :func:`is_mapping_declared` 为准（看 ``mapping_declared``
    # 这个身份字段，不看 dict 是否非空）；这里只负责把**合法内容**还原成映射。
    # 非空但内容非法的历史仍然抛错，不静默换成硬币配置去冒充「实际生效的映射」。
    if raw is None or (isinstance(raw, Mapping) and not raw):
        return default_output_mapping()
    return parse_output_mapping(raw, source=source)


def is_mapping_declared(raw: Mapping[str, Any] | None, declared: Any = None) -> bool:
    """判断一条 run 记录里的映射是否来自**调用方的显式声明**。

    显式声明是一个独立事实，不能从「映射内容是否非空」倒推：

    * 新记录带 ``mapping_declared`` 字段，直接采信。
    * 旧记录没有该字段（Ticket #5 之前落盘），只有 ``{}`` 这一种历史形态，
      按未声明处理——那时根本不存在「显式传空映射」被接受的可能，
      因为当时的入口还没有这个参数。
    """
    if isinstance(declared, bool):
        return declared
    if raw is None:
        return False
    return isinstance(raw, Mapping) and bool(raw)


@dataclass(frozen=True)
class OutputDiagnostic:
    """一次输出采集的结构化诊断（Ticket #5 AC3）。"""

    kind: str
    message: str
    field: str | None = None
    expected: str | None = None
    actual: Any = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.kind, "kind": self.kind, "message": self.message}
        if self.field is not None:
            payload["field"] = self.field
        if self.expected is not None:
            payload["expected"] = self.expected
        if self.actual is not None:
            payload["actual"] = self.actual
        return payload


@dataclass(frozen=True)
class OutputValues:
    """按映射从一次运行里读出的评价输入。

    ``error`` 非空时表示**硬失败**（读到的值不能用于评价）；``missing_roles``
    是**软缺失**：``count`` 拿到了，但部分逐对象数组没采集到。两者必须分开——
    「只采集了对象个数」的旧记录仍然可以披露数量差，不该被当成非法请求。
    """

    mapping: OutputMapping
    count: int | None = None
    areas: tuple[int, ...] = ()
    centers: tuple[tuple[float, float], ...] = ()
    error: OutputDiagnostic | None = None
    missing_roles: tuple[str, ...] = ()
    # 逐对象数组被采样上限截断的角色（诊断里已说明，此处供调用方机读）。
    truncated_roles: tuple[str, ...] = ()
    # ``count`` 变量缺失、由逐对象数组长度推导而来（#5 之前的既有行为）。
    derived_count: bool = False

    def diagnostic_dict(self) -> dict[str, Any] | None:
        """对外披露用的诊断（已序列化）：硬失败优先，其次软缺失。"""
        found = self.diagnostic()
        return None if found is None else found.as_dict()

    def diagnostic(self) -> OutputDiagnostic | None:
        """对外披露用的诊断：硬失败优先，其次软缺失。"""
        if self.error is not None:
            return self.error
        if not self.missing_roles:
            return None
        names = "、".join(
            f"{role}({self.mapping.name_for(role)})" for role in self.missing_roles
        )
        return OutputDiagnostic(
            kind=ERROR_OUTPUT_VARIABLE_MISSING,
            message=(
                f"逐对象数组未采集到：{names}；对象个数 "
                f"{self.mapping.count}={self.count} 仍可用，"
                "但面积/中心缺失，本次几何比较不可用"
            ),
            field="output_mapping",
            expected=",".join(self.missing_roles),
            actual=None,
        )


def _variable_items(variables: Mapping[str, Any], name: str) -> list[Any] | None:
    """取一个已采集变量的条目数组；变量不存在时返回 ``None``（与空数组区分）。"""
    if name not in variables:
        return None
    raw = variables.get(name)
    if isinstance(raw, Mapping):
        items = raw.get("items")
        return list(items) if isinstance(items, list) else []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return []


def _is_truncated(variables: Mapping[str, Any], name: str) -> bool:
    """该变量是否被采样裁剪（``truncated=True`` 或 ``length > returned``）。

    ``sweep`` 用 ``SampleSpec(limit=128)`` 采集逐对象数组；对象多于上限时数组会
    被裁剪，而 ``count`` 仍是真实值。拿裁剪后的数组做维度一致性判定会把一次
    正常的大批量运行误诊成「长度不一致」——所以必须先认出裁剪，再决定能不能判。
    """
    raw = variables.get(name)
    if not isinstance(raw, Mapping):
        return False
    if raw.get("truncated"):
        return True
    length = raw.get("length")
    returned = raw.get("returned")
    return isinstance(length, int) and isinstance(returned, int) and length > returned


def sample_truncation_report(
    variables: Mapping[str, Any], mapping: OutputMapping
) -> dict[str, dict[str, int]]:
    """本次采集中被采样上限裁剪的角色（AGENTS.md M10）。

    只统计**真的被裁剪**的角色：``returned < length`` 或 Worker 标了
    ``truncated``。每项给出 ``limit`` / ``returned`` / ``available``，调用方
    据此知道「对象有多少、看全了多少」，不必从诊断文本里猜。
    """
    report: dict[str, dict[str, int]] = {}
    for role in (OUTPUT_ROLE_AREAS, OUTPUT_ROLE_ROWS, OUTPUT_ROLE_COLUMNS):
        name = mapping.name_for(role)
        if not _is_truncated(variables, name):
            continue
        raw = variables.get(name)
        payload = raw if isinstance(raw, Mapping) else {}
        length = payload.get("length")
        returned = payload.get("returned")
        available = length if isinstance(length, int) else 0
        kept = returned if isinstance(returned, int) else 0
        limit = payload.get("limit")
        report[role] = {
            "limit": limit if isinstance(limit, int) else SWEEP_SAMPLE_LIMIT,
            "returned": kept,
            "available": available,
        }
    return report


def read_output_values(
    variables: Mapping[str, Any],
    mapping: OutputMapping,
    *,
    variable_errors: Mapping[str, str] | None = None,
    strict: bool = True,
) -> OutputValues:
    """按显式映射读出一个运行的对象个数、面积与中心，并给出精确诊断。

    检查顺序刻意固定，因为「为什么读不到」与「读到的是什么东西」需要分开回答：

    1. **缺变量**：映射名不在本次采集结果里——附上 Worker 的读取错误原文（若有）
       与本次实际采集到的变量名，让调用方能立刻看出是名字写错还是程序没赋值；
    2. **类型不符**：count 不是整数标量，或 areas/rows/columns 出现非数值项；
    3. **采样裁剪**：数组被 ``limit`` 截断，无法校验维度一致性（不误判为不一致）；
    4. **维度不一致**：三个数组长度不等，或与 count 不等；
    5. **空结果**：count 为 0 / 逐对象数组全空（合法运行，但不是可用结果）。

    ``strict`` 由**映射是否由调用方显式声明**决定（``is_mapping_declared``），
    与「实时运行 / 读取历史」无关：``strict=True``（显式声明，含 compare 读历史）
    时四个角色都必须拿到，缺一个就是硬失败——调用方声明的映射必须被真实验证；
    ``strict=False``（省略映射，用默认硬币配置，实时与历史都一样）：逐对象数组
    缺失降级为 ``missing_roles`` 软缺失，只要 ``count`` 还在就仍可披露数量差，
    与「旧记录只采集了 CoinCount」的历史证据保持可比。

    **``count`` 变量缺失但逐对象数组存在**时（旧脚本只做 ``area_center`` 不做
    ``count_obj``，或旧 run.json 只采集了 Area），用数组长度推导对象个数并在
    ``derived_count`` 上如实披露——这是 #5 之前就有的行为，不能让一次映射声明
    把它变成硬失败。
    """
    errors = dict(variable_errors or {})
    collected = sorted(str(name) for name in variables)

    def _missing(role: str) -> OutputDiagnostic:
        name = mapping.name_for(role)
        detail = errors.get(name)
        suffix = f"；Worker 读取错误：{detail}" if detail else ""
        return OutputDiagnostic(
            kind=ERROR_OUTPUT_VARIABLE_MISSING,
            message=(
                f"output_mapping.{role} 指向的变量 {name!r} 不在本次运行结果里"
                f"{suffix}；本次实际采集到的变量：{collected}"
            ),
            field=f"output_mapping.{role}",
            expected=name,
            actual=collected,
        )

    count_present = mapping.count in variables
    count_missing_error: OutputDiagnostic | None = None
    if not count_present:
        # 旧行为兼容：count 缺失但 areas 有值 → 用数组长度推导（见 docstring）。
        # 只在**读取历史**（strict=False）时这样做：实时运行里调用方刚声明的映射
        # 必须被真实执行验证，缺 count 就是缺，不能拿数组长度悄悄顶替。
        #
        # R3：先别急着返回。逐对象数组里可能还藏着 Worker 的读取错误原文
        # （``variable_errors``），它是比「按数组长度猜」更具体的事实；等下面
        # 扫完数组再决定——数组齐全时才是真正的旧路径兼容，否则要如实报原因。
        areas_probe = _variable_items(variables, mapping.areas)
        if strict or not areas_probe:
            return OutputValues(mapping=mapping, error=_missing(OUTPUT_ROLE_COUNT))
        count_missing_error = _missing(OUTPUT_ROLE_COUNT)

    missing_roles: list[str] = []
    array_errors: OutputDiagnostic | None = None
    for role in (OUTPUT_ROLE_AREAS, OUTPUT_ROLE_ROWS, OUTPUT_ROLE_COLUMNS):
        if mapping.name_for(role) not in variables:
            if strict:
                return OutputValues(mapping=mapping, error=_missing(role))
            missing_roles.append(role)
            if array_errors is None and errors.get(mapping.name_for(role)):
                array_errors = _missing(role)
    if count_missing_error is not None and missing_roles:
        return OutputValues(
            mapping=mapping,
            error=array_errors or count_missing_error,
            missing_roles=tuple(missing_roles),
        )

    count_items = _variable_items(variables, mapping.count) or []
    area_items = _variable_items(variables, mapping.areas) or []
    row_items = _variable_items(variables, mapping.rows) or []
    column_items = _variable_items(variables, mapping.columns) or []

    # count 是**标量**：采集到多项说明映射指错了变量（例如指向逐对象数组）。
    # 只读第一项会把后面的值悄悄丢掉，于是「映射错了」被伪装成「一切正常」。
    if len(count_items) > 1:
        return OutputValues(
            mapping=mapping,
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_TYPE_MISMATCH,
                message=(
                    f"output_mapping.count 变量 {mapping.count!r} 有 "
                    f"{len(count_items)} 项；对象个数必须是整数标量，"
                    "多项说明该变量不是 count（可能指向了逐对象数组）"
                ),
                field=f"output_mapping.{mapping.count}",
                expected="integer scalar",
                actual=count_items[:5] if len(count_items) > 5 else count_items,
            ),
        )
    count = _as_int(count_items[0]) if count_items else None
    if count_items and count is None:
        return OutputValues(
            mapping=mapping,
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_TYPE_MISMATCH,
                message=(
                    f"output_mapping.count 变量 {mapping.count!r} 的第一个值不是整数："
                    f"{count_items[0]!r}"
                ),
                field=f"output_mapping.{mapping.count}",
                expected="integer",
                actual=count_items[0] if isinstance(
                    count_items[0], (str, int, float, bool)
                ) else None,
            ),
        )

    areas: list[int] = []
    for item in area_items:
        value = _as_int(item)
        if value is None:
            return OutputValues(
                mapping=mapping,
                error=OutputDiagnostic(
                    kind=ERROR_OUTPUT_TYPE_MISMATCH,
                    message=(
                        f"output_mapping.areas 变量 {mapping.areas!r} 含非整数项：{item!r}"
                    ),
                    field=f"output_mapping.{mapping.areas}",
                    expected="integer[]",
                    actual=item if isinstance(item, (str, int, float, bool)) else None,
                ),
            )
        areas.append(value)

    rows = _as_float_list(row_items, mapping.rows, OUTPUT_ROLE_ROWS)
    if isinstance(rows, OutputDiagnostic):
        return OutputValues(mapping=mapping, error=rows)
    columns = _as_float_list(column_items, mapping.columns, OUTPUT_ROLE_COLUMNS)
    if isinstance(columns, OutputDiagnostic):
        return OutputValues(mapping=mapping, error=columns)

    # count 变量缺失但 areas 有值：沿用 #5 之前的推导（数组长度即对象个数），
    # 并在 derived_count 上披露来源，不把「没声明 count_obj」当成失败。
    derived_count = False
    if count is None and areas:
        count = len(areas)
        derived_count = True

    # ``rows`` / ``columns`` 是 ``area_center`` 的**同一对**输出：要么都有值，
    # 要么都没值。只给其中一个说明这批结果无法构成坐标——不能因为「非空数组
    # 长度恰好相等」就放行（``areas=[10]`` + ``columns=[2.0]`` + ``rows=[]``
    # 会让 ``centers`` 静默变成空元组，评价却看起来成功）。
    if bool(rows) != bool(columns):
        return OutputValues(
            mapping=mapping,
            count=count,
            areas=tuple(areas),
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_LENGTH_MISMATCH,
                message=(
                    f"逐对象坐标不成对：{mapping.rows}={len(rows)} 项、"
                    f"{mapping.columns}={len(columns)} 项；"
                    "row 与 column 必须同时有值，否则无法构成对象中心"
                ),
                field="output_mapping",
                expected="rows 与 columns 同为非空或同为空",
                actual={OUTPUT_ROLE_ROWS: len(rows), OUTPUT_ROLE_COLUMNS: len(columns)},
            ),
        )

    # 只比对**非空**数组：空数组表示「这个角色本次没有值」（脚本没赋值、或调用方
    # 只采集了部分角色），与「同一批对象长度不一致」是两件事——后者才是要诊断的
    # 结构错误。空数组的情形由 ``centers`` 的完整性与下面的空结果检查分别表达。
    populated = {
        OUTPUT_ROLE_AREAS: len(areas),
        OUTPUT_ROLE_ROWS: len(rows),
        OUTPUT_ROLE_COLUMNS: len(columns),
    }
    populated = {role: length for role, length in populated.items() if length}

    # 采样裁剪优先判定：被截断的数组长度不等于真实对象数，拿它比维度只会产生
    # 假诊断。这里如实标「无法校验」，而不是猜。
    truncated_roles = [
        role
        for role in (OUTPUT_ROLE_AREAS, OUTPUT_ROLE_ROWS, OUTPUT_ROLE_COLUMNS)
        if _is_truncated(variables, mapping.name_for(role))
    ]
    if truncated_roles:
        return OutputValues(
            mapping=mapping,
            count=count,
            areas=tuple(areas),
            centers=tuple(zip(rows, columns, strict=False)),
            truncated_roles=tuple(truncated_roles),
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_TRUNCATED,
                message=(
                    "逐对象数组被采样上限截断："
                    + "、".join(f"{role}({mapping.name_for(role)})" for role in truncated_roles)
                    + f"；对象个数 {mapping.count}={count} 是真实值，但数组只取回部分元素，"
                    "无法校验维度一致性，也不足以支撑逐对象几何比较"
                ),
                field="output_mapping",
                expected="complete arrays",
                actual={role: populated.get(role, 0) for role in truncated_roles},
            ),
        )

    if len(set(populated.values())) > 1:
        return OutputValues(
            mapping=mapping,
            count=count,
            areas=tuple(areas),
            centers=tuple(zip(rows, columns, strict=False)),
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_LENGTH_MISMATCH,
                message=(
                    "逐对象数组长度不一致："
                    + "、".join(
                        f"{role}({mapping.name_for(role)})={length}"
                        for role, length in populated.items()
                    )
                    + "；同一批对象的面积/行/列必须一一对应"
                ),
                field="output_mapping",
                expected="equal lengths",
                actual=populated,
            ),
        )
    # 三个非空数组此刻已确认等长，任取其一即代表逐对象结果的长度。
    per_object_length = next(iter(populated.values()), 0)
    if count is not None and populated and count != per_object_length:
        expected_length = per_object_length
        return OutputValues(
            mapping=mapping,
            count=count,
            areas=tuple(areas),
            centers=tuple(zip(rows, columns, strict=False)),
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_LENGTH_MISMATCH,
                message=(
                    f"对象个数 {mapping.count}={count} 与逐对象数组长度 "
                    f"{expected_length} 不一致；请确认 count 与 areas/rows/columns "
                    "取自同一批对象"
                ),
                field=f"output_mapping.{mapping.count}",
                expected=f"length == {expected_length}",
                actual=count,
            ),
        )

    if not areas and not rows and not columns:
        # 逐对象数组全空：count 为 0 是「本次确实没检出」，count>0 则是「脚本报告了
        # 对象却没有任何逐对象结果」——后者同样是不可评价的空结果，必须给出诊断，
        # 不能因为 count 非零就静默通过。
        reported = "本次运行没有对象" if count in (None, 0) else "脚本报告了对象但没有任何逐对象结果"
        return OutputValues(
            mapping=mapping,
            count=count,
            error=OutputDiagnostic(
                kind=ERROR_OUTPUT_EMPTY,
                message=(
                    f"{reported}：{mapping.count}={count}、"
                    f"{mapping.areas}/{mapping.rows}/{mapping.columns} 均为空；"
                    "空结果不能作为评价依据（参数可能把对象全过滤掉了，"
                    "或 count 与逐对象结果来自不同变量）"
                ),
                field="output_mapping",
                expected="count >= 1 且逐对象数组非空",
                actual=count,
            ),
        )

    centers = tuple(zip(rows, columns, strict=False))
    return OutputValues(
        mapping=mapping,
        count=count,
        areas=tuple(areas),
        centers=centers,
        missing_roles=tuple(missing_roles),
        derived_count=derived_count,
    )


def _as_int(value: Any) -> int | None:
    """严格整数：``True``/``"16"``/``16.5`` 都不是对象个数。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)


def _as_float_list(
    items: Sequence[Any], name: str, role: str
) -> list[float] | OutputDiagnostic:
    result: list[float] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return OutputDiagnostic(
                kind=ERROR_OUTPUT_TYPE_MISMATCH,
                message=f"output_mapping.{role} 变量 {name!r} 含非数值项：{item!r}",
                field=f"output_mapping.{name}",
                expected="number[]",
                actual=item if isinstance(item, (str, int, float, bool)) else None,
            )
        result.append(float(item))
    return result


# Worker 侧 golden 构建使用的独立管线（与 detect_coins 的 mean_image 不同）。
GOLDEN_METHOD = "median_background_dyn_threshold"
GOLDEN_PIPELINE_NOTE = (
    "独立管线：median_image(circle) 估计背景 → dyn_threshold('dark') → fill_up → "
    "connection → area 筛选。刻意不复用被测脚本的 mean_image 参数，"
    "因此不是把算法预测复制成真值。"
)


class ExperimentError(ValueError):
    """实验请求不合法（在启动 Worker 之前就该拒绝）。

    ``field`` / ``expected`` / ``actual`` 只在**字段级**类型错误时出现，让调用方
    不只看到「Golden 不合法」，还能定位到哪个字段、期望什么、实际拿到什么
    （Ticket #2：verified 用严格布尔，类型错误必须结构化）。
    """

    def __init__(
        self,
        message: str,
        *,
        kind: str = "invalid_request",
        field: str | None = None,
        expected: str | None = None,
        actual: Any = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.field = field
        self.expected = expected
        self.actual = actual


# ---------------------------------------------------------------------------
# Region 几何：游程编码 + 纯 Python 复算
# ---------------------------------------------------------------------------

Run = tuple[int, int, int]  # (row, column_begin, column_end)，闭区间


@dataclass(frozen=True)
class Shape:
    """一个 Region 对象的几何摘要 + 可选游程。

    坐标一律 **row/column、0 起**，与 HALCON 原图网格一致。``runs`` 为 ``None``
    表示该对象已降级（游程过长被截断），此时 :func:`shape_iou` 只能用圆近似。
    """

    index: int
    area: int
    row: float
    column: float
    bbox: tuple[int, int, int, int]
    circularity: float | None = None
    runs: tuple[Run, ...] | None = None
    reduced: bool = False
    run_count: int = 0

    def as_dict(self, *, include_runs: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index": self.index,
            "area": self.area,
            "row": round(self.row, 6),
            "column": round(self.column, 6),
            "bbox": list(self.bbox),
            "reduced": self.reduced,
            "run_count": self.run_count,
        }
        if self.circularity is not None:
            payload["circularity"] = round(self.circularity, 6)
        if include_runs and self.runs is not None:
            payload["runs"] = [list(run) for run in self.runs]
        return payload


def shape_from_runs(
    index: int,
    runs: Iterable[Sequence[int]],
    *,
    circularity: float | None = None,
    max_runs: int = MAX_SHAPE_RUNS,
) -> Shape:
    """从游程复算面积、质心与 bbox（不发散、不做浮点累积误差放大）。

    ``area`` 与质心公式与 HALCON ``area_center`` 的定义一致（像素按整数格点、
    质心为面积加权平均）。本机实测 16/16 枚硬币与 HALCON 输出**逐位相同**。
    """
    collected: list[Run] = []
    area = 0
    row_sum = 0
    column_sum = 0.0
    row1 = row2 = None
    column1 = column2 = None
    truncated = False
    for raw in runs:
        row, begin, end = int(raw[0]), int(raw[1]), int(raw[2])
        if end < begin:
            continue
        length = end - begin + 1
        if len(collected) < max_runs:
            collected.append((row, begin, end))
        else:
            truncated = True
        area += length
        row_sum += row * length
        column_sum += (begin + end) / 2.0 * length
        row1 = row if row1 is None else min(row1, row)
        row2 = row if row2 is None else max(row2, row)
        column1 = begin if column1 is None else min(column1, begin)
        column2 = end if column2 is None else max(column2, end)
    if area == 0 or row1 is None or row2 is None or column1 is None or column2 is None:
        raise ExperimentError("Region 为空（area=0），无法建立几何摘要", kind="empty_region")
    return Shape(
        index=int(index),
        area=area,
        row=row_sum / area,
        column=column_sum / area,
        bbox=(row1, column1, row2, column2),
        circularity=circularity,
        runs=None if truncated else tuple(collected),
        reduced=truncated,
        run_count=len(collected),
    )


def _runs_by_row(runs: Sequence[Run]) -> dict[int, list[tuple[int, int]]]:
    grouped: dict[int, list[tuple[int, int]]] = {}
    for row, begin, end in runs:
        grouped.setdefault(row, []).append((begin, end))
    return grouped


def _interval_intersection(
    left: Sequence[tuple[int, int]], right: Sequence[tuple[int, int]]
) -> int:
    """同一行内两组闭区间集合的交集长度（双指针归并）。"""
    total = 0
    i = j = 0
    while i < len(left) and j < len(right):
        a1, a2 = left[i]
        b1, b2 = right[j]
        low = max(a1, b1)
        high = min(a2, b2)
        if low <= high:
            total += high - low + 1
        if a2 < b2:
            i += 1
        else:
            j += 1
    return total


def rle_intersection_area(a: Sequence[Run], b: Sequence[Run]) -> int:
    """两个游程集合的交集像素数（精确，等价于 HALCON ``intersection`` 的面积）。"""
    left = _runs_by_row(a)
    right = _runs_by_row(b)
    if len(left) > len(right):
        left, right = right, left
    total = 0
    for row, intervals in left.items():
        other = right.get(row)
        if other:
            total += _interval_intersection(intervals, other)
    return total


def _circle_intersection(area_a: int, area_b: int, distance: float) -> float:
    """两个等面积圆（半径由面积反推）的近似交叠面积。

    只在游程被截断/降级时使用；结果必须与 ``approx=True`` 一起返回。
    """
    radius_a = math.sqrt(area_a / math.pi)
    radius_b = math.sqrt(area_b / math.pi)
    if distance >= radius_a + radius_b:
        return 0.0
    if distance <= abs(radius_a - radius_b):
        return math.pi * min(radius_a, radius_b) ** 2
    # 标准两圆交叠面积公式。
    d = distance
    a_term = radius_a**2 * math.acos(
        max(-1.0, min(1.0, (d**2 + radius_a**2 - radius_b**2) / (2 * d * radius_a)))
    )
    b_term = radius_b**2 * math.acos(
        max(-1.0, min(1.0, (d**2 + radius_b**2 - radius_a**2) / (2 * d * radius_b)))
    )
    cross = 0.5 * math.sqrt(
        max(
            0.0,
            (-d + radius_a + radius_b)
            * (d + radius_a - radius_b)
            * (d - radius_a + radius_b)
            * (d + radius_a + radius_b),
        )
    )
    return a_term + b_term - cross


@dataclass(frozen=True)
class Overlap:
    """一对 Shape 的重叠度量。``approx`` 表示用了圆近似而非精确游程。"""

    iou: float
    intersection: float
    union: float
    coverage_of_b: float
    approx: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "iou": round(self.iou, 6),
            "intersection": round(self.intersection, 3),
            "union": round(self.union, 3),
            "coverage_of_b": round(self.coverage_of_b, 6),
            "approx": self.approx,
        }


def shape_overlap(a: Shape, b: Shape) -> Overlap:
    """两个 Shape 的 IoU。

    两者都有完整游程时用精确归并；任一降级则退回等面积圆近似并标 ``approx``。
    """
    distance = math.hypot(a.row - b.row, a.column - b.column)
    if a.runs is not None and b.runs is not None:
        intersection = float(rle_intersection_area(a.runs, b.runs))
        union = float(a.area + b.area) - intersection
        iou = 0.0 if union <= 0 else intersection / union
        coverage = 0.0 if b.area <= 0 else intersection / float(b.area)
        return Overlap(iou=iou, intersection=intersection, union=union,
                       coverage_of_b=coverage, approx=False)
    intersection = _circle_intersection(a.area, b.area, distance)
    union = max(1.0, float(a.area + b.area) - intersection)
    return Overlap(
        iou=intersection / union,
        intersection=intersection,
        union=union,
        coverage_of_b=intersection / float(b.area) if b.area else 0.0,
        approx=True,
    )


def center_distance(a: Shape, b: Shape) -> float:
    """两个 Shape 质心的欧氏距离（row/column 原图坐标）。"""
    return math.hypot(a.row - b.row, a.column - b.column)


def shapes_from_payload(items: Iterable[Mapping[str, Any]]) -> list[Shape]:
    """把已落盘的 ``shapes.json`` 条目还原成 Shape（跨会话比较用）。

    没有 ``runs`` 的条目按 ``reduced`` 处理——绝不假设降级条目拥有完整几何。
    """
    shapes: list[Shape] = []
    for item in items:
        runs_raw = item.get("runs")
        runs = tuple((int(r[0]), int(r[1]), int(r[2])) for r in runs_raw) if runs_raw else None
        shapes.append(
            Shape(
                index=int(item.get("index") or len(shapes) + 1),
                area=int(item.get("area") or 0),
                row=float(item.get("row") or 0.0),
                column=float(item.get("column") or 0.0),
                bbox=tuple(int(v) for v in (item.get("bbox") or (0, 0, 0, 0))),  # type: ignore[arg-type]
                circularity=(
                    float(item["circularity"]) if item.get("circularity") is not None else None
                ),
                runs=runs,
                reduced=bool(item.get("reduced", runs is None)),
                run_count=int(item.get("run_count") or (len(runs) if runs else 0)),
            )
        )
    return shapes


# ---------------------------------------------------------------------------
# 参数网格（受限网格搜索）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GridSpec:
    """一个参数的取值范围：``values``（离散）与 ``start/stop/step``（等距）二选一。

    **不做随机采样、不做自适应优化**：M12 明确先实现受限网格搜索，预算内的
    每个候选都是可复现、可枚举、可列举的。
    """

    name: str
    values: tuple[float | int, ...] | None = None
    start: float | int | None = None
    stop: float | int | None = None
    step: float | int | None = None
    integer: bool = False

    def expand(self) -> list[float | int]:
        if self.values is not None:
            if not self.values:
                raise ExperimentError(f"参数 {self.name} 的 values 不能为空")
            if len(self.values) > MAX_GRID_VALUES:
                raise ExperimentError(
                    f"参数 {self.name} 的 values 超过 {MAX_GRID_VALUES} 个"
                )
            return list(self.values)
        if self.start is None or self.stop is None or self.step is None:
            raise ExperimentError(
                f"参数 {self.name} 需要 values，或同时给 start/stop/step"
            )
        step = float(self.step)
        if step <= 0:
            raise ExperimentError(f"参数 {self.name} 的 step 必须 > 0")
        low, high = float(self.start), float(self.stop)
        if high < low:
            raise ExperimentError(f"参数 {self.name} 的 stop({high}) 小于 start({low})")
        count = int(math.floor((high - low) / step + 1e-9)) + 1
        if count > MAX_GRID_VALUES:
            raise ExperimentError(
                f"参数 {self.name} 展开出 {count} 个取值，超过 {MAX_GRID_VALUES}"
            )
        expanded: list[float | int] = []
        for position in range(count):
            value = low + step * position
            if self.integer:
                expanded.append(int(round(value)))
            else:
                expanded.append(round(value, 10))
        return expanded


def parse_grid(raw: Mapping[str, Any]) -> tuple[GridSpec, ...]:
    """把请求里的 ``grid``（``{name: {...}}``）解析成有序的 GridSpec 列表。

    参数顺序按请求里给出的键顺序保留（Python dict 有序），这样候选的枚举顺序
    稳定可复现，证据里的 ``candidate_index`` 才有意义。
    """
    if not isinstance(raw, Mapping) or not raw:
        raise ExperimentError("grid 必须是非空对象：{参数名: {values|start/stop/step}}")
    if len(raw) > MAX_GRID_PARAMS:
        raise ExperimentError(f"grid 最多 {MAX_GRID_PARAMS} 个参数")
    specs: list[GridSpec] = []
    for name, spec in raw.items():
        if not isinstance(name, str) or not name.isidentifier():
            raise ExperimentError(f"grid 参数名不是合法标识符: {name!r}")
        if not isinstance(spec, Mapping):
            raise ExperimentError(f"grid[{name}] 必须是对象（values 或 start/stop/step）")
        unknown = set(spec) - {"values", "start", "stop", "step", "integer"}
        if unknown:
            raise ExperimentError(
                f"grid[{name}] 有未知字段: {sorted(unknown)}；"
                "允许 values / start / stop / step / integer"
            )
        values = spec.get("values")
        if values is not None:
            if not isinstance(values, (list, tuple)):
                raise ExperimentError(f"grid[{name}].values 必须是数组")
            if not values:
                raise ExperimentError(f"grid[{name}].values 不能为空")
            scalar_values = tuple(_as_scalar(value, f"grid[{name}].values") for value in values)
            specs.append(GridSpec(name=name, values=scalar_values))  # type: ignore[arg-type]
            continue
        ranged = GridSpec(
            name=name,
            start=_as_scalar(spec.get("start"), f"grid[{name}].start"),
            stop=_as_scalar(spec.get("stop"), f"grid[{name}].stop"),
            step=_as_scalar(spec.get("step"), f"grid[{name}].step"),
            integer=bool(spec.get("integer", False)),
        )
        # 在解析阶段就展开一次：把「缺 start/stop/step」「step<=0」「stop<start」
        # 这类错误挡在启动 Worker 之前，而不是等到跑了一半才报。
        ranged.expand()
        specs.append(ranged)
    return tuple(specs)


def _as_scalar(value: Any, label: str) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExperimentError(f"{label} 必须是数字: {value!r}")
    return int(value) if isinstance(value, int) else float(value)


def expand_grid(specs: Sequence[GridSpec]) -> list[dict[str, float | int]]:
    """笛卡尔积展开；重复组合只保留第一次出现（顺序稳定）。"""
    combos: list[dict[str, float | int]] = [{}]
    for spec in specs:
        values = spec.expand()
        next_combos: list[dict[str, float | int]] = []
        for base in combos:
            for value in values:
                merged = dict(base)
                merged[spec.name] = value
                next_combos.append(merged)
        combos = next_combos
        if len(combos) > MAX_GRID_COMBINATIONS:
            raise ExperimentError(
                f"网格展开出超过 {MAX_GRID_COMBINATIONS} 个候选：请缩小范围，"
                "或显式用 max_runs 指定更小的试验预算"
            )
    return combos


# ---------------------------------------------------------------------------
# 空间匹配与差异归因（T12-2 的核心）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    """一个预测对象与一个 Golden 对象的对应关系。"""

    predicted_index: int
    golden_index: int
    iou: float
    center_distance: float
    approx: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "predicted_index": self.predicted_index,
            "golden_index": self.golden_index,
            "iou": round(self.iou, 6),
            "center_distance": round(self.center_distance, 4),
            "approx": self.approx,
        }


@dataclass
class GeometryDiff:
    """一次「预测 vs Golden」的空间比较结果。

    ``matches`` 只含达到 IoU 与中心距离双阈值的一一对应；其余落在
    ``merged`` / ``split`` / ``shifted`` / ``false_positive`` / ``missed`` 五类里，
    每一类都单独可计数——这样「数量碰巧相同」不会掩盖错误结构。
    """

    matches: list[Match] = field(default_factory=list)
    merged: list[dict[str, Any]] = field(default_factory=list)
    split: list[dict[str, Any]] = field(default_factory=list)
    shifted: list[dict[str, Any]] = field(default_factory=list)
    false_positives: list[dict[str, Any]] = field(default_factory=list)
    missed: list[dict[str, Any]] = field(default_factory=list)
    iou_threshold: float = DEFAULT_IOU_THRESHOLD
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE
    approx_pairs: int = 0
    # 归因去重说明（例如「位移配对已被 merged 认领，不再重复计入 fp/missed」）。
    note: str = ""

    @property
    def counts(self) -> dict[str, int]:
        return {
            DIFF_MATCHED: len(self.matches),
            DIFF_MERGED: len(self.merged),
            DIFF_SPLIT: len(self.split),
            DIFF_SHIFTED: len(self.shifted),
            DIFF_FALSE_POSITIVE: len(self.false_positives),
            DIFF_MISSED: len(self.missed),
        }

    @property
    def error_count(self) -> int:
        """除「一一对应」外的所有异常项数量。"""
        counts = self.counts
        return sum(counts[key] for key in DIFF_KINDS if key != DIFF_MATCHED)

    @property
    def mean_iou(self) -> float | None:
        if not self.matches:
            return None
        return sum(match.iou for match in self.matches) / len(self.matches)

    @property
    def min_iou(self) -> float | None:
        if not self.matches:
            return None
        return min(match.iou for match in self.matches)

    @property
    def max_center_distance(self) -> float | None:
        if not self.matches:
            return None
        return max(match.center_distance for match in self.matches)

    def as_dict(self, *, detail: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "counts": self.counts,
            "error_count": self.error_count,
            "iou_threshold": self.iou_threshold,
            "center_tolerance": self.center_tolerance,
            "mean_iou": None if self.mean_iou is None else round(self.mean_iou, 6),
            "min_iou": None if self.min_iou is None else round(self.min_iou, 6),
            "max_center_distance": (
                None if self.max_center_distance is None else round(self.max_center_distance, 4)
            ),
            "approx_pairs": self.approx_pairs,
        }
        if self.note:
            payload["attribution_note"] = self.note
        if detail:
            # 六个桶全部原样回显，不做裁剪：每桶条目数不超过单侧对象数，而两侧
            # 都受 ``MAX_SHAPES`` 约束（见文件头说明），「逐项可核对」
            # （Ticket #4 AC1）因此在对象上限内成立。
            payload["matches"] = [match.as_dict() for match in self.matches]
            for key, items in (
                (DIFF_MERGED, self.merged),
                (DIFF_SPLIT, self.split),
                (DIFF_SHIFTED, self.shifted),
                (DIFF_FALSE_POSITIVE, self.false_positives),
                (DIFF_MISSED, self.missed),
            ):
                payload[key] = [dict(item) for item in items]
        return payload


def diff_shapes(
    predicted: Sequence[Shape],
    golden: Sequence[Shape],
    *,
    iou_threshold: float = DEFAULT_IOU_THRESHOLD,
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE,
    merge_overlap: float = DEFAULT_MERGE_OVERLAP,
) -> GeometryDiff:
    """把预测对象与 Golden 做一一匹配并归因（含合并/拆分/位移/假阳性/漏检）。

    算法分三步，全部确定性：

    1. 计算所有配对的重叠（精确游程归并，降级对象用圆近似）；
       ``IoU < iou_threshold`` 的配对直接丢弃，避免「挨着就算匹配」。
    2. 按 IoU 降序贪心一一匹配；**IoU 相同的配对按索引升序决定**，保证同样输入
       永远得到同样结果（T12-3 的可复现要求）。
    3. 未匹配项按几何关系归因：
       - 一个 Golden 覆盖多个预测 → ``split``（误拆分）；
       - 多个 Golden 被一个预测覆盖 → ``merged``（粘连/漏检的常见形态）；
       - 一对一但中心距离超阈值 → ``shifted``（位移）；
       - 剩下的预测 → ``false_positive``；剩下的 Golden → ``missed``。
    """
    diff = GeometryDiff(iou_threshold=iou_threshold, center_tolerance=center_tolerance)
    if not predicted or not golden:
        diff.false_positives = [_shape_brief(shape) for shape in predicted]
        diff.missed = [_shape_brief(shape) for shape in golden]
        return diff

    pairs: list[tuple[float, float, int, int, bool]] = []
    overlap_cache: dict[tuple[int, int], Overlap] = {}
    for left in predicted:
        for right in golden:
            overlap = shape_overlap(left, right)
            overlap_cache[(left.index, right.index)] = overlap
            if overlap.approx:
                diff.approx_pairs += 1
            distance = center_distance(left, right)
            if overlap.iou >= iou_threshold:
                pairs.append((overlap.iou, distance, left.index, right.index, overlap.approx))

    # 排序键里带上索引，保证同分时结果稳定（不依赖输入顺序或哈希）。
    pairs.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))

    used_predicted: set[int] = set()
    used_golden: set[int] = set()
    tentative: list[tuple[Shape, Shape, float, float, bool]] = []
    for iou, distance, predicted_index, golden_index, approx in pairs:
        if predicted_index in used_predicted or golden_index in used_golden:
            continue
        used_predicted.add(predicted_index)
        used_golden.add(golden_index)
        tentative.append(
            (
                _by_index(predicted, predicted_index),
                _by_index(golden, golden_index),
                iou,
                distance,
                approx,
            )
        )

    # 被接受但中心偏得太远的匹配降级为 shifted：数量对了、位置不对。
    for predicted_shape, golden_shape, iou, distance, approx in tentative:
        if distance <= center_tolerance:
            diff.matches.append(
                Match(
                    predicted_index=predicted_shape.index,
                    golden_index=golden_shape.index,
                    iou=iou,
                    center_distance=distance,
                    approx=approx,
                )
            )
        else:
            diff.shifted.append(
                {
                    **_shape_brief(predicted_shape),
                    "golden_index": golden_shape.index,
                    "iou": round(iou, 6),
                    "center_distance": round(distance, 4),
                    "reason": "中心距离超过容差：面积/轮廓重叠够但位置偏移",
                }
            )
            used_predicted.discard(predicted_shape.index)
            used_golden.discard(golden_shape.index)

    leftover_predicted = [shape for shape in predicted if shape.index not in used_predicted]
    leftover_golden = [shape for shape in golden if shape.index not in used_golden]

    # 拆分：一个 Golden 的像素被两个及以上预测覆盖（各自 coverage 达标）。
    for golden_shape in leftover_golden:
        covering = [
            shape
            for shape in leftover_predicted
            if overlap_cache[(shape.index, golden_shape.index)].coverage_of_b >= merge_overlap
        ]
        if len(covering) >= 2:
            diff.split.append(
                {
                    "golden_index": golden_shape.index,
                    "golden": _shape_brief(golden_shape),
                    "predicted_indices": [shape.index for shape in covering],
                    "reason": "同一个 Golden 被多个预测对象覆盖：误拆分",
                }
            )
            for shape in covering:
                leftover_predicted.remove(shape)
            leftover_golden = [item for item in leftover_golden if item.index != golden_shape.index]

    # 合并：一个预测覆盖多个 Golden（粘连时最典型）。
    for predicted_shape in list(leftover_predicted):
        covered = [
            shape
            for shape in leftover_golden
            if overlap_cache[(predicted_shape.index, shape.index)].coverage_of_b >= merge_overlap
        ]
        if len(covered) >= 2:
            diff.merged.append(
                {
                    **_shape_brief(predicted_shape),
                    "golden_indices": [shape.index for shape in covered],
                    "reason": "一个预测对象覆盖多个 Golden：粘连或漏检",
                }
            )
            leftover_predicted.remove(predicted_shape)
            leftover_golden = [item for item in leftover_golden if item.index not in {
                shape.index for shape in covered
            }]

    # 一处结构错误只记一次，但**按侧去重**：预测侧与 Golden 侧各自独立归因，
    # 两侧都必须逐项可核对（Ticket #4 / K2）。注意「只记一次」指同一条 ``shifted``
    # 配对不再重复计入 fp / missed；被 ``split`` / ``merged`` 认领后，**另一侧**
    # 仍会各自补一条（例如 split 1 + missed 1 → ``error_count=2``）。
    #
    # 两个对称场景都必须处理，否则会丢项或重复：
    #
    # 1. 预测侧已被 split/merged 认领、Golden 侧未认领 —— 丢弃该 shifted 条目后，
    #    该 Golden 必须补进 ``missed``（旧实现整条丢弃，Golden 从所有桶消失）。
    # 2. Golden 侧已被 split/merged 认领、预测侧未认领 —— 丢弃该 shifted 条目后，
    #    该预测对象必须补进 ``false_positive``（否则它会从预测侧消失）。
    #
    # 判据因此是「预测侧或 Golden 侧任一侧已被更具体的归因认领」。
    claimed_predicted = {item.get("index") for item in diff.merged}
    claimed_predicted |= {
        index for item in diff.split for index in item.get("predicted_indices") or ()
    }
    claimed_golden = {item.get("golden_index") for item in diff.split}
    claimed_golden |= {
        index for item in diff.merged for index in item.get("golden_indices") or ()
    }

    # 只保留「两侧都还没被更具体归因认领」的 shifted 条目。
    kept_shifted = [
        item
        for item in diff.shifted
        if item.get("index") not in claimed_predicted
        and item.get("golden_index") not in claimed_golden
    ]
    dropped = len(diff.shifted) - len(kept_shifted)
    diff.shifted = kept_shifted
    # 保留条目的对象已被 shifted 认领，不再重复进 fp / missed。
    kept_shifted_predicted = {item.get("index") for item in kept_shifted}
    kept_shifted_golden = {item.get("golden_index") for item in kept_shifted}

    # 预测侧：既没被 split/merged 认领、也没被保留的 shifted 认领 → false_positive。
    diff.false_positives = [
        _shape_brief(shape)
        for shape in leftover_predicted
        if shape.index not in kept_shifted_predicted
    ]
    # ``leftover_golden`` 已排除 matched / split / merged 认领的 Golden，
    # 这里再排除**保留的** shifted 配对所指的 Golden，其余一律计入 missed——
    # 包括「预测侧被 split/merged 认领而丢弃 shifted」后无人认领的那些 Golden。
    diff.missed = [
        _shape_brief(shape)
        for shape in leftover_golden
        if shape.index not in kept_shifted_golden
    ]
    if dropped:
        diff.note = (
            f"{dropped} 个位移配对的一侧已由更具体的 merged/split 认领，"
            "不再重复计入 shifted；另一侧未被认领的对象分别归入 "
            "false_positive / missed，保证两侧都完整"
        )
    return diff


def _by_index(shapes: Sequence[Shape], index: int) -> Shape:
    for shape in shapes:
        if shape.index == index:
            return shape
    raise ExperimentError(f"内部错误：找不到索引 {index} 的 Shape")


def _shape_brief(shape: Shape) -> dict[str, Any]:
    return {
        "index": shape.index,
        "area": shape.area,
        "row": round(shape.row, 4),
        "column": round(shape.column, 4),
    }


# ---------------------------------------------------------------------------
# Golden（独立真值）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GoldenReview:
    """一次人工审核的证据（Ticket #2 / ADR-0005 第 3 条）。

    ``annotation_sha256`` 必须等于**实际审核的标注**指纹（见
    :func:`annotation_fingerprint`），而不是随手填的字符串：加载时会重新计算
    并逐字比对，不一致直接报 ``golden_review_mismatch``。
    """

    reviewer: str
    reviewed_at: str
    method: str
    annotation_sha256: str
    record: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "reviewer": self.reviewer,
            "reviewed_at": self.reviewed_at,
            "method": self.method,
            "annotation_sha256": self.annotation_sha256,
        }
        if self.record:
            payload["record"] = self.record
        return payload


@dataclass(frozen=True)
class Golden:
    """独立审核过的真值：每枚目标对象的轮廓/中心。

    ``verified=False`` 时只是「候选真值」，:func:`evaluate_golden` 会把它当
    探索依据而不是精度依据——避免把自己生成的标注冒充独立审核结论。

    ``purpose`` 说明这份标注**打算**用来做什么（候选 / 机制测试 / 正式审核）；
    ``review`` 是它**实际**有什么审核证据。两者分开，是因为「声明用途」不等于
    「已审核」：只有 review 证据齐全并核对通过，才可能给出精度结论。
    """

    shapes: tuple[Shape, ...]
    source_image_sha256: str = ""
    # 声明 Golden 的来源原图路径（Ticket #3）：有了它才能在加载后核对磁盘内容是
    # 否被替换，也才能在多图运行里把「哪一张」说清楚。空串表示未声明。
    source_image_path: str = ""
    method: str = ""
    note: str = ""
    verified: bool = False
    verified_by: str | None = None
    purpose: str = GOLDEN_PURPOSE_CANDIDATE
    review: GoldenReview | None = None
    schema_version: int = GOLDEN_SCHEMA_VERSION

    def as_dict(self, *, include_runs: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "kind": "m12_coin_golden",
            "count": len(self.shapes),
            "source_image_sha256": self.source_image_sha256,
            "source_image_path": self.source_image_path,
            "method": self.method,
            "note": self.note,
            "purpose": self.purpose,
            "verified": self.verified,
            "verified_by": self.verified_by,
            "shapes": [shape.as_dict(include_runs=include_runs) for shape in self.shapes],
        }
        if self.review is not None:
            payload["review"] = self.review.as_dict()
        return payload

    @property
    def required_review_fields(self) -> tuple[str, ...]:
        """本用途下必须齐备的审核证据字段。

        ``formal_review`` 额外要求 ``record``：正式精度必须能回指一份可追溯的
        审核记录（ADR-0005 第 3、6 条），只写指纹不够。

        ``mechanism_test`` 返回空：机制测试只验证判定逻辑（ADR-0005 第 5 条），
        人工审核证据不是它的前置条件。否则公开回执会一边给
        ``acceptance=mechanism_test``、一边列四项「缺审核证据」，自相矛盾。
        """
        if self.purpose == GOLDEN_PURPOSE_MECHANISM:
            return ()
        if self.purpose == GOLDEN_PURPOSE_FORMAL:
            return (*REVIEW_FIELDS, "record")
        return REVIEW_FIELDS

    @property
    def missing_review_fields(self) -> tuple[str, ...]:
        """当前用途下还缺哪些审核证据字段；空元组表示证据齐全。"""
        if self.review is None:
            return self.required_review_fields
        return tuple(
            name
            for name in self.required_review_fields
            if not str(getattr(self.review, name) or "").strip()
        )

    def evidence_block(self) -> dict[str, Any]:
        """公开回执里的 Golden 证据块（Ticket #2：用途、审核证据、缺项一次说清）。

        Ticket #3 追加两项证据定位：``annotation_sha256``（这份标注自己的指纹，
        与 review 里声明的那个同源）和 ``review_record``（审核记录位置）。这样
        只看回执就能回指「审的是哪一份标注、记录在哪」，不必再去翻 Golden 文件。
        """
        return {
            "count": len(self.shapes),
            "purpose": self.purpose,
            "verified": self.verified,
            "verified_by": self.verified_by,
            "method": self.method,
            "source_image_sha256": self.source_image_sha256,
            "source_image_path": self.source_image_path,
            "annotation_sha256": annotation_fingerprint(self.shapes),
            "review_record": self.review.record if self.review is not None else None,
            "note": self.note,
            "review": self.review.as_dict() if self.review is not None else None,
            "missing_review_fields": list(self.missing_review_fields),
        }


def annotation_fingerprint(shapes: Sequence[Shape]) -> str:
    """计算**实际标注**的规范指纹（Ticket #2）。

    只取几何事实（index / area / 质心 / bbox / 游程），按 index 排序后做规范化
    JSON 再取 SHA-256。审核记录里写这个值，就能证明「当时审的是这一版标注」：
    任何一枚硬币被挪动、增删或轮廓变化都会改变指纹。
    """
    import hashlib
    import json

    canonical = [
        {
            "index": shape.index,
            "area": shape.area,
            "row": round(shape.row, 6),
            "column": round(shape.column, 6),
            "bbox": list(shape.bbox),
            "runs": [list(run) for run in shape.runs] if shape.runs is not None else None,
            "reduced": shape.reduced,
        }
        for shape in sorted(shapes, key=lambda item: item.index)
    ]
    text = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _review_text(raw: Mapping[str, Any], key: str, *, source: str) -> str:
    """review 块里的字符串字段：非字符串一律结构化拒绝（不 str() 猜）。"""
    value = raw.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ExperimentError(
            f"Golden 字段 review.{key} 必须是字符串，实际是 {type(value).__name__}: {value!r}"
            f"（{source}）",
            kind="golden_invalid",
            field=f"review.{key}",
            expected="string",
            actual=value,
        )
    return value.strip()


def review_from_dict(
    raw: Any,
    *,
    shapes: Sequence[Shape],
    source: str = "inline",
) -> GoldenReview | None:
    """解析审核证据块；缺字段留空（由评价层判 UNVERIFIED），类型错误/指纹冲突报错。"""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ExperimentError(
            f"Golden 的 review 必须是对象，实际是 {type(raw).__name__}（{source}）",
            kind="golden_invalid",
            field="review",
            expected="object",
            actual=raw,
        )
    reviewer = _review_text(raw, "reviewer", source=source)
    reviewed_at = _review_text(raw, "reviewed_at", source=source)
    method = _review_text(raw, "method", source=source)
    annotation_sha256 = _review_text(raw, "annotation_sha256", source=source).lower()
    record = _review_text(raw, "record", source=source) or None
    if reviewed_at and not _has_timezone(reviewed_at):
        raise ExperimentError(
            f"Golden 的 review.reviewed_at 必须带时区（例如 2026-10-24T19:30:00-07:00），"
            f"实际是 {reviewed_at!r}（{source}）",
            kind="golden_invalid",
            field="review.reviewed_at",
            expected="ISO-8601 with timezone",
            actual=reviewed_at,
        )
    if annotation_sha256:
        actual = annotation_fingerprint(shapes)
        if annotation_sha256 != actual:
            raise ExperimentError(
                f"Golden 审核标注指纹与实际标注不一致：review.annotation_sha256="
                f"{annotation_sha256}，实际标注={actual}（{source}）。"
                "审核记录对应的不是这份标注，不能作为精度依据。",
                kind="golden_review_mismatch",
                field="review.annotation_sha256",
                expected=actual,
                actual=annotation_sha256,
            )
    return GoldenReview(
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        method=method,
        annotation_sha256=annotation_sha256,
        record=record,
    )


def _has_timezone(value: str) -> bool:
    """``reviewed_at`` 是否带时区（``Z`` 或 ±HH:MM）。"""
    from datetime import datetime

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


# ---------------------------------------------------------------------------
# 图像身份（Ticket #3 / ADR-0005 决策 1、4）
# ---------------------------------------------------------------------------


def _normalized_path(value: str) -> str:
    """把路径归一成可比较的形式；非法路径原样返回（比较退化为字符串相等）。"""
    import os

    if not value:
        return ""
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(value)))
    except OSError:
        return os.path.normcase(value)


@dataclass(frozen=True)
class ImageIdentity:
    """一次身份核验的完整结果（Ticket #3）。

    ``status`` 只有四种取值，语义与 #2 保持一致（``matched`` / ``unverified`` /
    ``conflict`` / ``not_applicable``）。#3 追加的是**可诊断性**：

    - ``reason_kind`` 说明为什么没到 ``matched``（缺 Golden 指纹 / 运行没记录输入 /
      多图未映射 / 声明的原图没出现在本次输入里），四者的补救办法不同；
    - ``candidates`` 在多图未映射时列出本次运行的全部输入，供调用方补显式映射；
    - ``error`` 在 ``conflict`` 时给出 ``code/field/expected/actual/actual_path``，
      调用方不必去解析人话理由。
    """

    status: str = IDENTITY_UNVERIFIED
    expected_sha256: str = ""
    expected_path: str = ""
    actual_sha256: str = ""
    actual_path: str = ""
    reason_kind: str = ""
    candidates: tuple[dict[str, Any], ...] = ()
    error: dict[str, Any] | None = None

    @property
    def matched(self) -> bool:
        return self.status == IDENTITY_MATCHED

    @property
    def conflict(self) -> bool:
        return self.status == IDENTITY_CONFLICT

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "expected_sha256": self.expected_sha256,
            "actual_sha256": self.actual_sha256,
            "expected_path": self.expected_path,
            "actual_path": self.actual_path,
        }
        if self.reason_kind:
            payload["reason_kind"] = self.reason_kind
        if self.candidates:
            payload["candidates"] = [dict(item) for item in self.candidates]
        if self.error is not None:
            payload["error"] = dict(self.error)
        return payload


def _input_source(item: Mapping[str, Any]) -> str:
    """取一条输入项的来源；缺字段视为旧版记录（``""``，来源不可考）。

    旧 run.json 没有 ``source``：那时的 ``inputs[]`` 把静态发现项和调用方声明项
    合并在一起，无法再区分。可读性保留，但它不构成执行绑定证据。
    """
    return str(item.get("source") or "")


def _binds_execution(item: Mapping[str, Any]) -> bool:
    """这条输入能否作为「实际执行输入」的证据。

    需要两个条件同时成立：

    1. ``source=iconic_input``：Worker 回执 ``applied_iconic_inputs`` 证明那份图
       确实被 ``read_image`` 并 ``set_input_iconic_param_by_name`` 送进了执行；
    2. **指纹在执行前后稳定**：同路径内容若在运行期间被换掉，事后读到的字节
       已经不能代表执行时加载的那一份（``content_changed``）。

    ``static`` 只是 best_effort 候选（可能写在未执行分支，实际执行的是变量/
    表达式路径）；``declared`` 只是调用方的声明；旧记录连来源都无法区分。
    这些都不足以支撑 ``matched``（P1）。

    **稳定性必须显式成立**：``sha256_before`` 与 ``sha256`` 都存在、都是有效
    64 位十六进制、且彼此相同。缺字段或前指纹为 null 只说明「没记录变化」，
    不能当成「已验证稳定」——本票中间版本落过 ``source=iconic_input`` 但只有
    事后哈希的 run.json，必须保留可读并降级。
    """
    if _input_source(item) != INPUT_SOURCE_ICONIC:
        return False
    if item.get("content_changed") is True:
        return False
    before = str(item.get("sha256_before") or "").strip().lower()
    after = str(item.get("sha256") or "").strip().lower()
    if len(before) != 64 or len(after) != 64:
        return False
    if any(char not in "0123456789abcdef" for char in before + after):
        return False
    return before == after


def observed_inputs(
    input_images: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """只保留「文件存在且有指纹」的输入项，并按 path 去重。

    ``exists`` 缺省视为 True：内部已收敛过的观测项（本函数的输出）本来就没有这个
    键，再要求一次会把有效的指纹全部丢掉。``sweep`` / ``compare`` 与身份映射共用
    同一份口径，避免「回执里的输入清单」和「身份判定用的输入清单」不一致。

    每条结果保留 ``source``（``static`` / ``iconic_input`` / ``declared``）：
    这是**按来源分级的观测输入**，清单里出现某个文件不代表脚本读过它。
    """
    observed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in input_images:
        if not isinstance(item, Mapping):
            continue
        if item.get("exists") is False or not item.get("sha256"):
            continue
        path = str(item.get("path") or "")
        key = _normalized_path(path) or str(item.get("sha256"))
        if key in seen:
            continue
        seen.add(key)
        entry: dict[str, Any] = {
            "path": path,
            "sha256": str(item["sha256"]).strip().lower(),
            "bytes": item.get("bytes"),
        }
        source = _input_source(item)
        if source:
            entry["source"] = source
        if "sha256_before" in item:
            before = item.get("sha256_before")
            entry["sha256_before"] = (
                str(before).strip().lower() if isinstance(before, str) and before else None
            )
        if item.get("content_changed") is True:
            entry["content_changed"] = True
        observed.append(entry)
    return observed


def _path_conflict(
    *, expected_path: str, actual: Mapping[str, Any], message: str
) -> ImageIdentity:
    actual_sha = str(actual["sha256"]).strip().lower()
    return ImageIdentity(
        status=IDENTITY_CONFLICT,
        expected_sha256="",
        expected_path=expected_path,
        actual_sha256=actual_sha,
        actual_path=str(actual["path"]),
        error={
            "code": ERROR_IMAGE_IDENTITY_CONFLICT,
            "kind": ERROR_IMAGE_IDENTITY_CONFLICT,
            "message": message,
            "field": "source_image_path",
            "expected": expected_path,
            "actual": str(actual["path"]),
            "expected_path": expected_path,
            "actual_path": str(actual["path"]),
        },
    )


def resolve_image_identity(
    *,
    golden: Golden | None,
    input_images: Iterable[Mapping[str, Any]] = (),
    source_image_path: str | Path | None = None,
) -> ImageIdentity:
    """把「运行实际读了哪张图」映射到「Golden 声明的来源原图」（Ticket #3）。

    映射规则（显式优先，绝不猜）：

    1. 调用方给了 ``source_image_path``（或 Golden 自己声明了 ``source_image_path``）
       → 只在本次运行记录的输入里找那一条；找不到且没有任何「确实读了别的图」的
       证据时是 ``unverified``（``declared_input_not_observed``），**不**退化成
       「用另一张图的哈希顶上」。
    2. 没给路径但运行只有一个输入 → 就用它（单图脚本保持 #2 行为）。
    3. 没给路径且有多个输入 → ``unverified``（``ambiguous_inputs``），并把候选
       全部列出来，让调用方显式指定。
    4. 两侧指纹都有且不同 → ``conflict`` + 结构化 ``error``。

    **证据分级（P1：声明 A、实际执行 B）**：``matched`` 与 ``conflict`` 都需要
    执行绑定证据（``iconic_input``，即 Worker 回执 ``applied_iconic_inputs``）。
    只有 ``declared`` / ``static`` / 旧记录时一律 ``unverified``：

    - 声明的那张图只有 ``declared`` → ``declared_not_bound``；
    - 其余（``static`` 指向别处、旧 run.json 无来源、仅 ``image_sha256`` 汇总）
      → ``input_not_bound``。

    静态字面量可能位于未执行分支（``if(false)`` 里的 ``read_image``），也可能实际
    执行的是变量/表达式路径，因此它指向另一张图**不能**升级为 ``conflict``：没有
    执行绑定就没有「确定执行输入」可比。``conflict`` 只在存在绑定且与声明不一致时给。

    条目里没有 ``inputs[]`` 明细时，调用方改用 :meth:`RunMetrics.image_sha256`
    这个单图汇总视图（见 :func:`_image_identity`）：可读性保留，但同样只是
    ``input_not_bound``。
    """
    expected_sha = (golden.source_image_sha256 if golden is not None else "").strip().lower()
    expected_path = str(
        source_image_path if source_image_path is not None else (
            golden.source_image_path if golden is not None else ""
        )
    ).strip()
    observed = observed_inputs(input_images)
    # 两个集合必须分开：
    # - ``iconic`` 是**实际被加载**的图标输入（Worker 回执确认），哪怕它在执行期间
    #   被改写或缺少执行前指纹——它仍然是一次真实输入，构成多图歧义；
    # - ``binding`` 是其中**稳定性也成立**的那部分，只有它才支撑 matched/conflict。
    # 只按 ``binding`` 数个数会把「A 稳定 + B 不稳定」误判成「只有一个输入」。
    iconic = [item for item in observed if _input_source(item) == INPUT_SOURCE_ICONIC]
    binding = [item for item in observed if _binds_execution(item)]

    def _unverified(
        reason: str, candidates: Sequence[Mapping[str, Any]] | None = None
    ) -> ImageIdentity:
        listed = [dict(item) for item in (observed if candidates is None else candidates)]
        return ImageIdentity(
            status=IDENTITY_UNVERIFIED,
            expected_sha256=expected_sha,
            expected_path=expected_path,
            reason_kind=reason,
            candidates=tuple(listed),
        )

    if not expected_sha:
        return _unverified(IDENTITY_REASON_NO_EXPECTED)
    if not observed:
        return ImageIdentity(
            status=IDENTITY_UNVERIFIED,
            expected_sha256=expected_sha,
            expected_path=expected_path,
            reason_kind=IDENTITY_REASON_NO_INPUT,
        )
    def _identity_candidates() -> list[Mapping[str, Any]]:
        """本次身份判定真正依赖的那些观测项（与它无关的输入不参与降级）。

        声明了原图时，答案只能来自「声明路径上的那一项」，其它输入（包括同样被
        加载但稳定性未证的）不参与降级，只在候选清单里如实披露；未声明原图时，
        有图标输入就只认它们（**含不稳定的那些**——它们同样构成多图歧义），
        没有图标输入才退回全部观测项。
        """
        if not expected_path:
            return list(iconic) if iconic else list(observed)
        target = _normalized_path(expected_path)
        return [
            item for item in observed if _normalized_path(str(item["path"])) == target
        ]

    if any(item.get("content_changed") is True for item in _identity_candidates()):
        # 执行期间内容变了：事前/事后两份指纹都留下，但无法断定执行时读的是哪一份。
        return _unverified(IDENTITY_REASON_CONTENT_CHANGED)
    if not binding:
        # 没有任何「稳定」的执行绑定：声明/静态/旧记录都只够披露，不够判同图或冲突。
        if iconic:
            # 确实加载过图标输入，但稳定性没有证据：不能放行，也不能说没加载。
            return _unverified(IDENTITY_REASON_STABILITY_UNPROVEN)
        if expected_path:
            target = _normalized_path(expected_path)
            declared = next(
                (
                    item
                    for item in observed
                    if _normalized_path(item["path"]) == target
                    and _input_source(item) == INPUT_SOURCE_DECLARED
                ),
                None,
            )
            if declared is not None:
                return _unverified(IDENTITY_REASON_DECLARED_NOT_BOUND)
            if any(_normalized_path(item["path"]) == target for item in observed):
                # 有静态/旧记录命中声明路径，同样缺执行绑定。
                return _unverified(IDENTITY_REASON_INPUT_NOT_BOUND)
            return _unverified(IDENTITY_REASON_NOT_OBSERVED)
        if len(observed) == 1:
            return _unverified(
                IDENTITY_REASON_DECLARED_NOT_BOUND
                if _input_source(observed[0]) == INPUT_SOURCE_DECLARED
                else IDENTITY_REASON_INPUT_NOT_BOUND
            )
        return _unverified(IDENTITY_REASON_INPUT_NOT_BOUND)
    if expected_path:
        target = _normalized_path(expected_path)
        # 声明路径上的那一项若是**实际加载**的图标输入，只是稳定性没证据：
        # 要报「稳定性未证」，不能报成「声明的图没被执行」（那是相反的指控）。
        declared_iconic = next(
            (item for item in iconic if _normalized_path(item["path"]) == target), None
        )
        if declared_iconic is not None and not _binds_execution(declared_iconic):
            return _unverified(IDENTITY_REASON_STABILITY_UNPROVEN)
        actual = next(
            (item for item in binding if _normalized_path(item["path"]) == target), None
        )
        if actual is None:
            # 未声明路径却存在多个实际加载的图标输入：多图歧义优先于「换成别的图」
            # 的指控——除非确实只有一个加载项，那时才是真的换图。
            if len(iconic) > 1:
                return _unverified(IDENTITY_REASON_AMBIGUOUS, candidates=iconic)
            return _path_conflict(
                expected_path=expected_path,
                actual=iconic[0] if iconic else binding[0],
                message=(
                    f"声明的来源原图 {expected_path} 没有被加载进本次执行，"
                    f"实际加载的是 {(iconic or binding)[0]['path']}：声明与执行输入不符，"
                    "不能按声明的原图继续评价。"
                ),
            )
    elif any(not _binds_execution(item) for item in iconic):
        # 有图标输入但其中至少一条稳定性没通过：先报「稳定性未证」——它比
        # 「多图歧义」更具体，调用方需要先补执行前指纹才能继续。
        return _unverified(IDENTITY_REASON_STABILITY_UNPROVEN)
    elif len(iconic) > 1:
        # 全部稳定、却有多个实际加载的图标输入：这是纯多图歧义。
        return _unverified(IDENTITY_REASON_AMBIGUOUS, candidates=iconic)
    elif len(binding) == 1:
        actual = binding[0]
    elif len(binding) > 1:
        return _unverified(IDENTITY_REASON_AMBIGUOUS, candidates=binding)
    else:
        # 只有一个实际加载项，但它的稳定性没通过：说清楚是哪一种缺证据。
        return _unverified(IDENTITY_REASON_STABILITY_UNPROVEN)

    actual_sha = str(actual["sha256"]).strip().lower()
    if actual_sha == expected_sha:
        return ImageIdentity(
            status=IDENTITY_MATCHED,
            expected_sha256=expected_sha,
            expected_path=expected_path,
            actual_sha256=actual_sha,
            actual_path=str(actual["path"]),
        )
    return ImageIdentity(
        status=IDENTITY_CONFLICT,
        expected_sha256=expected_sha,
        expected_path=expected_path,
        actual_sha256=actual_sha,
        actual_path=str(actual["path"]),
        error={
            "code": ERROR_IMAGE_IDENTITY_CONFLICT,
            "kind": ERROR_IMAGE_IDENTITY_CONFLICT,
            "message": (
                "运行原图与 Golden 来源原图的 SHA-256 不一致：几何可能碰巧匹配，"
                "但这不是同一张图的精度结论。请确认 Golden 的来源原图，"
                "或改用与该图对应的 Golden 重新评价。"
            ),
            "field": "source_image_sha256",
            "expected": expected_sha,
            "actual": actual_sha,
            "expected_path": expected_path,
            "actual_path": str(actual["path"]),
        },
    )


def verify_golden_source_image(golden: Golden) -> dict[str, Any]:
    """核对 Golden 声明的来源原图**磁盘当前内容**是否仍是声明的那份（Ticket #3）。

    这一层专门堵「同路径内容替换」：路径没变、声明指纹没变，但文件被换掉了。
    只有声明了 ``source_image_path`` 才校验；未声明时明确返回 ``not_declared``，
    绝不因为「没查」而回一句 ok。
    """
    from halcon_mcp.runtime.contract import file_sha256

    declared = (golden.source_image_sha256 or "").strip().lower()
    path = (golden.source_image_path or "").strip()
    report: dict[str, Any] = {
        "declared_sha256": declared,
        "actual_sha256": "",
        "path": path or None,
    }
    if not path:
        return {**report, "ok": False, "status": "not_declared"}
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        return {**report, "ok": False, "status": "missing"}
    actual = file_sha256(candidate).lower()
    report["actual_sha256"] = actual
    if not declared:
        return {**report, "ok": False, "status": "no_declared_sha256"}
    if actual != declared:
        raise ExperimentError(
            f"Golden 声明的来源原图内容已被替换：{path} 声明 {declared}，"
            f"磁盘当前 {actual}。审核结论对应的是被替换前的那张图，不能继续作为精度依据。",
            kind=ERROR_GOLDEN_SOURCE_REPLACED,
            field="source_image_sha256",
            expected=declared,
            actual=actual,
        )
    return {**report, "ok": True, "status": "matched"}


def load_golden(path: Path) -> Golden:
    """读取 Golden JSON；结构不对时明确拒绝，不做「尽力解析」。"""
    import json

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ExperimentError(f"Golden 文件读不到: {path}（{exc}）", kind="golden_missing") from exc
    except json.JSONDecodeError as exc:
        raise ExperimentError(f"Golden 不是合法 JSON: {path}（{exc}）", kind="golden_invalid") from exc
    return golden_from_dict(raw, source=str(path))


def golden_from_dict(raw: Mapping[str, Any], *, source: str = "inline") -> Golden:
    if not isinstance(raw, Mapping):
        raise ExperimentError(f"Golden 必须是对象: {source}", kind="golden_invalid")
    version = raw.get("schema_version", GOLDEN_SCHEMA_VERSION)
    # 严格布尔是 R2 的教训：这里同样不能把 ``True`` /字符串 ``"2"`` 交给 int()
    # 猜意图——JSON 里 ``true`` 会被 int() 变成 1，等于放行一份版本不明的文件。
    if not isinstance(version, int) or isinstance(version, bool):
        raise ExperimentError(
            f"Golden schema_version 必须是整数，实际是 {type(version).__name__}: "
            f"{version!r}（{source}）",
            kind="golden_invalid",
            field="schema_version",
            expected="integer",
            actual=version,
        )
    if version not in GOLDEN_SCHEMA_VERSIONS:
        raise ExperimentError(
            f"Golden schema_version={version} 不受支持，当前实现接受 "
            f"{'/'.join(str(item) for item in GOLDEN_SCHEMA_VERSIONS)}"
            f"（写入版本 {GOLDEN_SCHEMA_VERSION}）",
            kind="golden_invalid",
            field="schema_version",
            expected="/".join(str(item) for item in GOLDEN_SCHEMA_VERSIONS),
            actual=version,
        )
    items = raw.get("shapes")
    if not isinstance(items, list) or not items:
        raise ExperimentError(f"Golden 缺少非空 shapes 数组: {source}", kind="golden_invalid")
    shapes = shapes_from_payload(items)
    if len(shapes) > MAX_SHAPES:
        raise ExperimentError(
            f"Golden 有 {len(shapes)} 个对象，超过上限 {MAX_SHAPES}", kind="golden_invalid"
        )
    for shape in shapes:
        if shape.area <= 0:
            raise ExperimentError(
                f"Golden 第 {shape.index} 个对象面积为 0", kind="golden_invalid"
            )
    purpose = raw.get("purpose", GOLDEN_PURPOSE_CANDIDATE)
    if not isinstance(purpose, str) or purpose not in GOLDEN_PURPOSES:
        raise ExperimentError(
            f"Golden 的 purpose 必须是 {list(GOLDEN_PURPOSES)} 之一，实际是 {purpose!r}"
            f"（{source}）",
            kind="golden_invalid",
            field="purpose",
            expected=" / ".join(GOLDEN_PURPOSES),
            actual=purpose,
        )
    verified_by = str(raw["verified_by"]).strip() if raw.get("verified_by") else None
    review = review_from_dict(raw.get("review"), shapes=shapes, source=source)
    if review is not None and verified_by and review.reviewer and verified_by != review.reviewer:
        # ADR-0005 第 3 条：审核人与审核记录必须能对上。写入侧已拒绝这种冲突，
        # 但手工编辑过的文件同样会走到读取路径，不能只在写入时守。
        raise ExperimentError(
            f"Golden 的 verified_by={verified_by!r} 与 review.reviewer="
            f"{review.reviewer!r} 不一致：同一份 Golden 只能有一个审核人（{source}）",
            kind="golden_invalid",
            field="verified_by",
            expected=review.reviewer,
            actual=verified_by,
        )
    return Golden(
        shapes=tuple(shapes),
        source_image_sha256=str(raw.get("source_image_sha256") or ""),
        source_image_path=str(raw.get("source_image_path") or ""),
        method=str(raw.get("method") or ""),
        note=str(raw.get("note") or ""),
        verified=_strict_bool(raw, "verified", source=source),
        verified_by=verified_by,
        purpose=purpose,
        review=review,
    )


def _strict_bool(raw: Mapping[str, Any], key: str, *, source: str) -> bool:
    """严格布尔解析（Ticket #2 / R2）：只认 JSON ``true`` / ``false``。

    历史实现用 ``bool(raw.get(key, False))``，于是字符串 ``"false"`` 被读成
    ``True``，未审核标注被当成审核结论参与精度判定。这里：
    - 缺字段 → ``False``（旧文件仍可读取，语义是「没有审核标记」）；
    - 显式 ``null`` 或其他非布尔 → 结构化错误，绝不猜测调用方意图。
    """
    if key not in raw:
        return False
    value = raw[key]
    if isinstance(value, bool):
        return value
    raise ExperimentError(
        f"Golden 字段 {key} 必须是布尔值，实际是 {type(value).__name__}: {value!r}"
        f"（{source}）",
        kind="golden_invalid",
        field=key,
        expected="boolean",
        actual=value,
    )


def save_golden(golden: Golden, path: Path) -> dict[str, Any]:
    """写出 Golden 并返回文件指纹（供报告引用）。"""
    import hashlib
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(golden.as_dict(include_runs=True), ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


# ---------------------------------------------------------------------------
# 单次评估（run → 指标 → 与 Golden 的空间判定）
# ---------------------------------------------------------------------------


@dataclass
class RunMetrics:
    """一次运行的可量化结果（全部来自 HALCON 真实返回，不推断）。"""

    status: str
    count: int | None = None
    areas: tuple[int, ...] = ()
    centers: tuple[tuple[float, float], ...] = ()
    shapes: tuple[Shape, ...] = ()
    shapes_reduced: bool = False
    image_sha256: str = ""
    # 本次运行实际读入的每个文件（path/exists/sha256），来自 run.json 的 inputs[]。
    # Ticket #3：只有拿到明细才能做单图/多图显式映射；``image_sha256`` 是它的
    # 单图汇总视图，保留给 #2 的既有调用方。
    input_images: tuple[dict[str, Any], ...] = ()
    # Ticket #5 R3：被采样上限裁剪的逐对象角色（空 = 完整）。判定据此降级为
    # ``unverified``，避免拿「取回的那部分全对上」冒充整体通过。
    truncated_roles: tuple[str, ...] = ()
    # Ticket #5 R3：输出不可用于评价的结构化诊断（缺变量/类型不符/维度不一致/
    # 空结果）。HALCON 退出 0 但拿不到成体系的逐对象结果时，判定不能装作没看见。
    output_error: OutputDiagnostic | None = None

    @property
    def area_mean(self) -> float | None:
        if not self.areas:
            return None
        return sum(self.areas) / len(self.areas)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "count": self.count,
            "area_min": min(self.areas) if self.areas else None,
            "area_max": max(self.areas) if self.areas else None,
            "area_mean": None if self.area_mean is None else round(self.area_mean, 3),
            "centers": [[round(row, 4), round(column, 4)] for row, column in self.centers],
            "shapes_extracted": len(self.shapes),
            "truncated_roles": list(self.truncated_roles),
            "shapes_reduced": self.shapes_reduced,
            "image_sha256": self.image_sha256,
        }


@dataclass
class Verdict:
    """一次运行相对 Golden 的判定。**数量不参与通过条件**。

    ``acceptance`` 与 ``verdict`` 是两件事：``verdict`` 说几何对不对，
    ``acceptance`` 说这个结论**能当什么用**（精度验收 / 仅机制验证 / 探索 /
    证据不足未验证）。Ticket #2 要求布尔 true 单独出现时也要核验证据，因此
    ``verdict=pass`` 不必然等于 ``acceptance=precision``。
    """

    verdict: str
    selection_basis: str
    reason: str
    count: int | None
    golden_count: int | None
    diff: GeometryDiff | None = None
    acceptance: str = ACCEPTANCE_EXPLORATION
    missing_review_fields: tuple[str, ...] = ()
    golden_purpose: str = GOLDEN_PURPOSE_CANDIDATE
    image_identity: str = IDENTITY_UNVERIFIED
    # Ticket #3：``image_identity`` 是给旧调用方的三态字符串；``identity`` 是它的
    # 可诊断版本（为什么没匹配上、冲突时的结构化错误、多图候选清单）。
    identity: ImageIdentity | None = None
    # Ticket #5 R3：采样裁剪的角色（空表示完整）。裁剪后「候选判 0 错误」只说明
    # 取回的那部分对象对上了，不覆盖其余对象——判定必须降级为不可评价。
    truncated_roles: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return self.verdict == VERDICT_PASS

    def as_dict(self, *, detail: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "verdict": self.verdict,
            "passed": self.passed,
            "acceptance": self.acceptance,
            "image_identity": self.image_identity,
            "selection_basis": self.selection_basis,
            "golden_purpose": self.golden_purpose,
            "reason": self.reason,
            "count": self.count,
            "golden_count": self.golden_count,
            "count_matches": (
                None
                if self.count is None or self.golden_count is None
                else self.count == self.golden_count
            ),
            # 即使未审核 Golden 只走 exploration，也要把「数量差」披露出来：
            # 否则调用方会误以为连「5 vs 16」这种明显差异都没比较过。
            "count_delta": (
                None
                if self.count is None or self.golden_count is None
                else self.count - self.golden_count
            ),
            "count_is_not_correctness": (
                "数量相同不等于正确：误拆分 + 漏检同样可以得到相同数量，"
                "本判定以空间一一对应与差异归因为准"
            ),
        }
        if self.identity is not None:
            payload["identity"] = self.identity.as_dict()
        if self.missing_review_fields:
            payload["missing_review_fields"] = list(self.missing_review_fields)
        if self.truncated_roles:
            payload["truncated_roles"] = list(self.truncated_roles)
        if self.diff is not None:
            payload["geometry"] = self.diff.as_dict(detail=detail)
        return payload


def evaluate_against_golden(
    metrics: RunMetrics,
    golden: Golden | None,
    *,
    iou_threshold: float = DEFAULT_IOU_THRESHOLD,
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE,
    source_image_path: str | Path | None = None,
) -> Verdict:
    """用空间对应判定一次运行；**绝不**用 ``count == golden_count`` 判通过。

    - 没有 Golden：``verdict=not_evaluated``、``selection_basis=exploration``，
      只返回探索指标；
    - Golden 未标 ``verified``：仍做空间比较，但判定降级为 ``not_evaluated``
      （不能把未审核的标注当验收依据）；
    - ``verified=true`` 但**审核证据不全**：``acceptance=unverified``，
      逐项列出缺哪些字段——布尔 true 单独出现时不足以给出精度结论（Ticket #2）；
    - ``verified=true`` 且审核证据齐全：所有对象一一对应才 ``pass``，否则
      ``geometry_failed``；``acceptance=precision``；
    - ``purpose=candidate``：即使证据齐全也只给 ``exploration``——用途由调用方显式
      声明，候选真值不会因为被标了 true 就变成验收依据；
    - 正式精度要求同图：运行原图与 Golden 来源原图的 SHA-256 缺失或不同时降级为
      ``acceptance=unverified``（``image_identity`` 如实给出 ``unverified``/``conflict``）；
      Ticket #3 起 ``identity`` 块给出可诊断原因与冲突的结构化错误；
    - ``purpose=mechanism_test``：允许给出几何结论用于验证判定逻辑本身，但
      ``acceptance=mechanism_test``——机制测试永远不冒充正式精度，也不做人工
      审核证据与同图门禁（它验证的是判定逻辑）；
    - 采样裁剪（``metrics.truncated_roles`` 非空）：逐对象数组只取回了一部分，
      「候选 0 错误」只覆盖取回的那部分，结论降级为 ``acceptance=unverified``。
      该分支排在 Golden 相关判定**之前**：裁剪是输入本身不完整，与 Golden 标注
      是否可信无关，未审核 Golden 下也不能退回「探索」；
    - 输出不可用（``metrics.output_error`` 非空，例如声明映射后缺变量）：
      同样在 Golden 判定之前降级为 ``unverified``，理由原样转发诊断文本。

    分支顺序即优先级：计数 → 无 Golden → 无几何 → 差分计算 → 裁剪/输出不可用
    → 未审核 → 证据不全 → 候选用途 → 图像身份 → 几何结论。裁剪与硬失败两支只改写
    结论，差分、Golden 计数与用途照常透传（#2-#4 已结算的字段不能因降级丢失）。
    """
    if metrics.count is None:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_EXPLORATION,
            reason=f"本次运行状态为 {metrics.status}，没有可用的检测结果，未做空间比较",
            count=None,
            golden_count=len(golden.shapes) if golden else None,
            golden_purpose=golden.purpose if golden else GOLDEN_PURPOSE_CANDIDATE,
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    if golden is None:
        # 没有 Golden 时不存在 diff/identity 可保留，裁剪可以就地降级：输入本身
        # 不完整，不能把「取回的那部分」当完整结果去探索选优。
        if metrics.truncated_roles:
            return Verdict(
                verdict=VERDICT_NOT_EVALUATED,
                selection_basis=SELECTION_UNVERIFIED,
                acceptance=ACCEPTANCE_UNVERIFIED,
                truncated_roles=metrics.truncated_roles,
                reason=(
                    "逐对象输出被采样上限裁剪（"
                    + "、".join(metrics.truncated_roles)
                    + f" 只取回部分元素，对象数仍为 {metrics.count}）："
                    "本次结果不完整，不能据此选优或判通过；"
                    "缩小对象数或提高 sample_limit 后重跑"
                ),
                count=metrics.count,
                golden_count=None,
                image_identity=IDENTITY_NOT_APPLICABLE,
            )
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_EXPLORATION,
            reason=EXPLORATION_NOTE,
            count=metrics.count,
            golden_count=None,
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    if not metrics.shapes:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_EXPLORATION,
            reason="本次运行没有抽取到 Region 几何，无法做空间比较（不代表检测正确）",
            count=metrics.count,
            golden_count=len(golden.shapes),
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    diff = diff_shapes(
        metrics.shapes,
        golden.shapes,
        iou_threshold=iou_threshold,
        center_tolerance=center_tolerance,
    )
    # R3：裁剪与硬失败只改写**结论**（verdict / acceptance / reason），保留 diff、
    # golden_count 与 golden_purpose——调用方仍需要「看全的那部分差在哪」以及
    # Golden 的用途/计数口径。因此这两支放在 ``diff`` 算完之后，并透传差分。
    if metrics.output_error is not None or metrics.truncated_roles:
        if metrics.output_error is not None:
            detail = (
                f"输出不可用于评价（{metrics.output_error.kind}）："
                f"{metrics.output_error.message}"
            )
        else:
            detail = (
                "逐对象输出被采样上限裁剪（"
                + "、".join(metrics.truncated_roles)
                + f" 只取回部分元素，对象数仍为 {metrics.count}）："
                "上面的差分只覆盖取回的那一部分，不能据此给出通过结论；"
                "缩小对象数或提高 sample_limit 后重跑"
            )
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_UNVERIFIED,
            acceptance=ACCEPTANCE_UNVERIFIED,
            golden_purpose=golden.purpose,
            truncated_roles=metrics.truncated_roles,
            reason=detail,
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    if not golden.verified:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_EXPLORATION,
            acceptance=ACCEPTANCE_EXPLORATION,
            golden_purpose=golden.purpose,
            reason=(
                "Golden 未标记 verified：仍给出空间比较结果，但它只是候选真值，"
                "不构成精度验收（需独立审核后重跑）"
            ),
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    mechanism = golden.purpose == GOLDEN_PURPOSE_MECHANISM
    missing = () if mechanism else golden.missing_review_fields
    if missing:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_UNVERIFIED,
            acceptance=ACCEPTANCE_UNVERIFIED,
            golden_purpose=golden.purpose,
            missing_review_fields=missing,
            reason=(
                "Golden 标了 verified=true 但审核证据不完整（缺 "
                + "、".join(f"review.{name}" for name in missing)
                + "）：布尔 true 本身不能作为精度依据，结论为 UNVERIFIED"
            ),
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
        )
    if golden.purpose == GOLDEN_PURPOSE_CANDIDATE:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_EXPLORATION,
            acceptance=ACCEPTANCE_EXPLORATION,
            golden_purpose=golden.purpose,
            reason=(
                "Golden 的 purpose=candidate 表示只用于探索：即使带审核证据也不构成"
                "精度验收；需要正式结论时把 purpose 声明为 formal_review 并补齐记录"
            ),
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
            image_identity=IDENTITY_NOT_APPLICABLE,
        )
    identity = _image_identity(metrics, golden, source_image_path=source_image_path)
    if not mechanism and identity.status != IDENTITY_MATCHED:
        return Verdict(
            verdict=VERDICT_NOT_EVALUATED,
            selection_basis=SELECTION_UNVERIFIED,
            acceptance=ACCEPTANCE_UNVERIFIED,
            golden_purpose=golden.purpose,
            image_identity=identity.status,
            identity=identity,
            reason=_identity_reason(identity),
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
        )
    acceptance = ACCEPTANCE_MECHANISM if mechanism else ACCEPTANCE_PRECISION
    basis = SELECTION_GOLDEN
    prefix = "机制测试用途：" if mechanism else ""
    if diff.error_count == 0 and len(diff.matches) == len(golden.shapes) == metrics.count:
        return Verdict(
            verdict=VERDICT_PASS,
            selection_basis=basis,
            acceptance=acceptance,
            golden_purpose=golden.purpose,
            image_identity=identity.status,
            identity=identity,
            reason=(
                f"{prefix}{metrics.count} 个预测与 {len(golden.shapes)} 个 Golden 一一对应，"
                f"IoU≥{iou_threshold}、中心距离≤{center_tolerance}"
                + ("（仅验证判定逻辑，不构成人工精度验收）" if mechanism else "")
            ),
            count=metrics.count,
            golden_count=len(golden.shapes),
            diff=diff,
        )
    return Verdict(
        verdict=VERDICT_GEOMETRY_FAILED,
        selection_basis=basis,
        acceptance=acceptance,
        golden_purpose=golden.purpose,
        image_identity=identity.status,
        identity=identity,
        reason=prefix + _failure_reason(diff, metrics.count, len(golden.shapes)),
        count=metrics.count,
        golden_count=len(golden.shapes),
        diff=diff,
    )


def _image_identity(
    metrics: RunMetrics,
    golden: Golden,
    *,
    source_image_path: str | Path | None = None,
) -> ImageIdentity:
    """把一次运行映射到 Golden 的来源原图（ADR-0005 决策 1、4）。

    #2 的实现只看单个 ``image_sha256``：多图时无法判断是哪一张，只能一律降级。
    #3 起改为按 ``inputs[]`` 明细 + 显式 ``source_image_path`` 映射；只有明细
    缺失时才回落到 ``image_sha256`` 这个单图汇总视图，保持 #2 的调用方式可用。
    """
    inputs = metrics.input_images
    if not inputs and (metrics.image_sha256 or "").strip():
        inputs = (
            {
                "path": str(source_image_path or ""),
                "exists": True,
                "sha256": metrics.image_sha256,
            },
        )
    return resolve_image_identity(
        golden=golden,
        input_images=inputs,
        source_image_path=source_image_path,
    )


def _identity_reason(identity: ImageIdentity) -> str:
    """把身份状态翻成可执行的中文理由（冲突/缺证据的补救办法不同）。"""
    if identity.status == IDENTITY_CONFLICT:
        field = (identity.error or {}).get("field")
        if field == "source_image_path":
            return (
                f"声明的来源原图 {identity.expected_path or '（未给出路径）'} "
                f"与脚本实际读取的 {identity.actual_path or '（未知）'} 不一致："
                "声明与执行输入不符，空间比较结果只作参考，不能作为精度验收"
            )
        return (
            "运行原图与 Golden 来源原图的 SHA-256 不一致（声明 "
            f"{identity.expected_sha256[:12]}…，实际 {identity.actual_sha256[:12]}…）："
            "空间比较结果只作参考，不能作为精度验收（复用旧 Golden 或选错图片时"
            "几何可能碰巧匹配）"
        )
    if identity.reason_kind == IDENTITY_REASON_DECLARED_NOT_BOUND:
        return (
            "声明的来源原图只有调用方声明、没有脚本实际读取的证据（脚本可能用变量/"
            "表达式指定路径）：结论为 UNVERIFIED，请改用 Procedure 图标输入"
            "（Worker 回执 applied_iconic_inputs 可证）后重跑"
        )
    if identity.reason_kind == IDENTITY_REASON_INPUT_NOT_BOUND:
        return (
            "本次运行没有可证明的执行绑定证据（静态字面量可能位于未执行分支，"
            "旧记录也不区分来源）：结论为 UNVERIFIED，请改用 Procedure 图标输入"
            "或提供可绑定的执行证据后重跑"
        )
    if identity.reason_kind == IDENTITY_REASON_CONTENT_CHANGED:
        return (
            "输入图在本次执行期间被改写（执行前后 SHA-256 不同）：事后读到的字节"
            "不能代表执行时加载的那一份，结论为 UNVERIFIED；请固定输入文件后重跑"
        )
    if identity.reason_kind == IDENTITY_REASON_STABILITY_UNPROVEN:
        return (
            "输入图只有图标输入的加载记录、没有执行前后的指纹稳定性证据"
            "（旧记录缺 sha256_before 或前后不一致）：结论为 UNVERIFIED，"
            "请用当前版本重新执行以补齐执行前指纹"
        )
    if identity.reason_kind == IDENTITY_REASON_AMBIGUOUS:
        return (
            f"本次运行读取了 {len(identity.candidates)} 张输入图，但未声明哪一张对应 "
            "Golden 的来源原图：请显式指定 image_path 后重跑，否则结论为 UNVERIFIED"
        )
    if identity.reason_kind == IDENTITY_REASON_NOT_OBSERVED:
        return (
            "声明的来源原图没有出现在本次运行的输入记录里：可能是脚本读了别的图，"
            "或输入来自变量/表达式而未被记录。结论为 UNVERIFIED，请核对输入来源"
        )
    if identity.reason_kind == IDENTITY_REASON_NO_EXPECTED:
        return (
            "缺少图像身份依据：Golden 未记录来源原图 SHA-256，无法核对是否同一张图，"
            "结论为 UNVERIFIED，需补齐 source_image_sha256 后重跑才能作为精度验收"
        )
    return (
        "缺少图像身份依据：本次运行没有可用的输入图指纹，结论为 UNVERIFIED，"
        "需显式声明 input_paths 或让脚本的 read_image 使用字面量路径后重跑"
    )


def _failure_reason(diff: GeometryDiff, count: int | None, golden_count: int) -> str:
    counts = diff.counts
    parts = [
        f"matched={counts[DIFF_MATCHED]}",
        f"merged={counts[DIFF_MERGED]}",
        f"split={counts[DIFF_SPLIT]}",
        f"shifted={counts[DIFF_SHIFTED]}",
        f"false_positive={counts[DIFF_FALSE_POSITIVE]}",
        f"missed={counts[DIFF_MISSED]}",
    ]
    head = f"数量 {count} / Golden {golden_count}"
    if count == golden_count:
        head += "（数量相同也不能判通过）"
    return head + "；差异：" + ", ".join(parts)


def rank_key(entry: Mapping[str, Any]) -> tuple[Any, ...]:
    """候选排序键（越小越好），全部确定性、可复现。

    排序优先级：状态成功 → matched 多 → error 少 → min IoU 高 → mean IoU 高
    → 候选序号（稳定兜底）。没有 Golden 时 matched/error 都为 0，于是退化为
    「成功优先 + 候选序号」，不假装在优化精度。
    """
    geometry = entry.get("geometry") or {}
    counts = geometry.get("counts") or {}
    ok = 0 if entry.get("status") == "ok" else 1
    return (
        ok,
        -int(counts.get(DIFF_MATCHED) or 0),
        int(geometry.get("error_count") or 0),
        -(float(geometry.get("min_iou") or 0.0)),
        -(float(geometry.get("mean_iou") or 0.0)),
        int(entry.get("candidate_index") or 0),
    )


def select_best(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """从候选里选出最优项；空列表返回 ``None``。"""
    if not entries:
        return None
    best = min(entries, key=lambda entry: rank_key(entry))
    return dict(best)


# ---------------------------------------------------------------------------
# 证据表（CSV / JSON 索引）
# ---------------------------------------------------------------------------

CSV_COLUMNS = (
    "candidate_index",
    "run_id",
    "status",
    "exit_status",
    "parameters",
    "count",
    "area_min",
    "area_max",
    "area_mean",
    "matched",
    "merged",
    "split",
    "shifted",
    "false_positive",
    "missed",
    "min_iou",
    "mean_iou",
    "max_center_distance",
    "verdict",
    "image_sha256",
    "source_unchanged",
    "overlay_path",
    "run_dir",
    # Ticket #3：新列只追加在末尾，既有列的相对次序与位置保持不变，
    # 按列序号/固定前缀读取 CSV 的消费方不受影响。
    "acceptance",
    "image_identity",
)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Mapping):
        # 嵌套对象整体按一个字段处理：先拼接再统一加引号，否则内层引号会把
        # 外层字段提前截断（实测 `note=a,b"c` 会让整行错列）。
        return _csv_quote(";".join(f"{key}={_csv_cell(item)}" for key, item in value.items()))
    return _csv_quote(str(value))


def _csv_quote(text: str) -> str:
    """按 RFC 4180 转义：含逗号/引号/换行时整体加引号并把内层引号加倍。"""
    if any(char in text for char in ',"\n'):
        return '"' + text.replace('"', '""') + '"'
    return text


def entries_to_csv(entries: Sequence[Mapping[str, Any]]) -> str:
    """把运行表渲染成 CSV（固定列顺序，缺失值留空而不是丢列）。"""
    lines = [",".join(CSV_COLUMNS)]
    for entry in entries:
        geometry = entry.get("geometry") or {}
        counts = geometry.get("counts") or {}
        values = {
            "candidate_index": entry.get("candidate_index"),
            "run_id": entry.get("run_id"),
            "status": entry.get("status"),
            "exit_status": entry.get("exit_status"),
            "parameters": entry.get("parameters"),
            "count": entry.get("count"),
            "area_min": entry.get("area_min"),
            "area_max": entry.get("area_max"),
            "area_mean": entry.get("area_mean"),
            "matched": counts.get(DIFF_MATCHED),
            "merged": counts.get(DIFF_MERGED),
            "split": counts.get(DIFF_SPLIT),
            "shifted": counts.get(DIFF_SHIFTED),
            "false_positive": counts.get(DIFF_FALSE_POSITIVE),
            "missed": counts.get(DIFF_MISSED),
            "min_iou": geometry.get("min_iou"),
            "mean_iou": geometry.get("mean_iou"),
            "max_center_distance": geometry.get("max_center_distance"),
            "verdict": entry.get("verdict"),
            "acceptance": entry.get("acceptance"),
            "image_identity": entry.get("image_identity"),
            "image_sha256": entry.get("image_sha256"),
            "source_unchanged": entry.get("source_unchanged"),
            "overlay_path": (entry.get("overlay") or {}).get("path"),
            "run_dir": entry.get("run_dir"),
        }
        lines.append(",".join(_csv_cell(values[column]) for column in CSV_COLUMNS))
    return "\n".join(lines) + "\n"
