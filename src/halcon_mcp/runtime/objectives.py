"""Ticket #7：显式评价目标（``objectives``）与候选排序的共享契约。

``sweep_parameters`` 与 ``compare_runs`` 必须用**同一份**规则校验目标并排序，
否则两个公开入口对同一批测量会给出不同结论。本模块只承载两件事：

1. 请求里 ``objectives`` 的规范化与校验（白名单、方向、阈值类型）；
2. 按目标顺序的字典序排序，以及无效候选的稳定后排。

阈值**只产出约束结果**（``met``），不参与排序；排序完全由声明的目标值按顺序
决定，最后用稳定序号兜底。省略 ``objectives`` 的旧请求走 ``legacy`` 模式，
排序继续沿用 ``experiment_contract.rank_key``，键、值与顺序都不变。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# 白名单（协调者裁决）：只收已有直接测量/评价字段，派生指标（area_count、
# 中心均值等）暂缓。metric 与 direction 必须逐字等于规范名（原裁决曾写「大小写
# 不敏感匹配」，协调者复核后收紧为精确匹配，以精确匹配为准）。
MEASURED_METRICS = ("count", "area_min", "area_max", "area_mean")
GOLDEN_METRICS = (
    "matched",
    "error_count",
    "min_iou",
    "mean_iou",
    "max_center_distance",
    "missed",
    "merged",
    "split",
    "shifted",
    "false_positive",
)
ALLOWED_METRICS = (*MEASURED_METRICS, *GOLDEN_METRICS)
ALLOWED_DIRECTIONS = ("maximize", "minimize")

OBJECTIVES_SCHEMA_VERSION = "1"

# legacy 说明拆出来，避免嵌进回执字典字面量里难以对齐。
LEGACY_NOTE = (
    "未声明 objectives：沿用既有 selection.best 排序（状态成功 → matched → "
    "error → min IoU → mean IoU → 候选序号），行为与 Ticket #7 之前一致"
)

# 逐目标求值的取值类别。数值缺失/类型不符/非有限/不适用/运行失败各自分类，
# 不合并成一串自由文本。
KIND_VALUE = "value"
KIND_MISSING = "missing"
KIND_WRONG_TYPE = "wrong_type"
KIND_NON_FINITE = "non_finite"
KIND_NON_APPLICABLE = "non_applicable"
KIND_RUN_FAILED = "run_failed"

ERROR_INVALID = "invalid_request"


class ObjectivesError(ValueError):
    """``objectives`` 声明非法：结构化字段随异常带出，供工具层回执。"""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        field: str | None = None,
        expected: Any = None,
        actual: Any = None,
        **extra: Any,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.field = field
        self.expected = expected
        self.actual = actual
        self.extra = extra


@dataclass(frozen=True)
class Objective:
    """一个已规范化的评价目标声明。"""

    metric: str
    direction: str
    threshold: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "direction": self.direction,
            "threshold": self.threshold,
        }


def _finite(raw: Any) -> float | None:
    """把数值压成有限 float；超出 float 范围（含 ``10**400``）时返回 ``None``。

    直接 ``float(raw)`` 对超大整数会抛 ``OverflowError``——那是未分类的崩溃，
    不是结构化诊断。这里先按 float 范围判断，再转换。
    """
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _json_safe(value: Any) -> Any:
    """把原值压成 JSON 安全形状：NaN/Inf/超大整数只留诊断文本，不写进严格 JSON。"""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return value if _finite(value) is not None else None
    return {"type": type(value).__name__, "repr": repr(value)[:120]}


def _norm_metric(raw: Any, index: int) -> str:
    if not isinstance(raw, str):
        raise ObjectivesError(
            ERROR_INVALID,
            f"objectives[{index}].metric 必须是字符串，收到 {type(raw).__name__}",
            field=f"objectives[{index}].metric",
            expected="one of " + ", ".join(ALLOWED_METRICS),
            actual=_json_safe(raw),
            allowed_metrics=list(ALLOWED_METRICS),
        )
    metric = raw
    if metric not in ALLOWED_METRICS:
        raise ObjectivesError(
            ERROR_INVALID,
            f"未知指标 {raw!r}；可用指标见 allowed_metrics",
            field=f"objectives[{index}].metric",
            expected="one of " + ", ".join(ALLOWED_METRICS),
            actual=raw,
            allowed_metrics=list(ALLOWED_METRICS),
        )
    return metric


def _norm_direction(raw: Any, index: int, metric: str) -> str:
    if not isinstance(raw, str) or raw not in ALLOWED_DIRECTIONS:
        raise ObjectivesError(
            ERROR_INVALID,
            f"objectives[{index}].direction 必须是 maximize 或 minimize",
            field=f"objectives[{index}].direction",
            expected=list(ALLOWED_DIRECTIONS),
            actual=_json_safe(raw),
        )
    return raw


def _norm_threshold(raw: Any, index: int) -> float | None:
    """阈值只能是有限数字或显式 ``null``；bool 与数字字符串都按类型错误拒绝。"""
    field = f"objectives[{index}].threshold"
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ObjectivesError(
            ERROR_INVALID,
            f"objectives[{index}].threshold 必须是有限数字或 null",
            field=field,
            expected="finite number or null",
            actual=_json_safe(raw),
        )
    value = _finite(raw)
    if value is None:
        raise ObjectivesError(
            ERROR_INVALID,
            f"objectives[{index}].threshold 必须是有限数字",
            field=field,
            expected="finite number or null",
            actual=_json_safe(raw),
        )
    return value


def _explicit_threshold(item: Mapping[str, Any], index: int) -> Any:
    """三字段契约：``threshold`` 必须**显式出现**；省略与显式 ``null`` 不等价。"""
    if "threshold" not in item:
        raise ObjectivesError(
            ERROR_INVALID,
            f"objectives[{index}] 缺少 threshold（无阈值约束请显式写 null）",
            field=f"objectives[{index}].threshold",
            expected="finite number or null",
            actual=None,
        )
    return item["threshold"]


def parse_objectives(raw: Any) -> tuple[Objective, ...]:
    """把请求里的 ``objectives`` 规范化为有序元组；``None``/空数组表示 legacy。"""
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes, Mapping)) or not isinstance(raw, Sequence):
        raise ObjectivesError(
            ERROR_INVALID,
            "objectives 必须是有序数组",
            field="objectives",
            expected="array of {metric, direction, threshold}",
            actual=_json_safe(raw),
        )
    parsed: list[Objective] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ObjectivesError(
                ERROR_INVALID,
                f"objectives[{index}] 必须是对象",
                field=f"objectives[{index}]",
                expected="{metric, direction, threshold}",
                actual=_json_safe(item),
            )
        unknown = sorted(set(item) - {"metric", "direction", "threshold"})
        if unknown:
            raise ObjectivesError(
                ERROR_INVALID,
                f"objectives[{index}] 含未知字段: {', '.join(unknown)}",
                field=f"objectives[{index}]",
                expected=["metric", "direction", "threshold"],
                actual=unknown,
            )
        if "metric" not in item:
            raise ObjectivesError(
                ERROR_INVALID,
                f"objectives[{index}] 缺少 metric",
                field=f"objectives[{index}].metric",
                expected="one of " + ", ".join(ALLOWED_METRICS),
                actual=None,
                allowed_metrics=list(ALLOWED_METRICS),
            )
        if "direction" not in item:
            raise ObjectivesError(
                ERROR_INVALID,
                f"objectives[{index}] 缺少 direction",
                field=f"objectives[{index}].direction",
                expected=list(ALLOWED_DIRECTIONS),
                actual=None,
            )
        metric = _norm_metric(item["metric"], index)
        parsed.append(
            Objective(
                metric=metric,
                direction=_norm_direction(item["direction"], index, metric),
                threshold=_norm_threshold(_explicit_threshold(item, index), index),
            )
        )
    return tuple(parsed)


# ---------------------------------------------------------------------------
# 逐目标求值
# ---------------------------------------------------------------------------


def _measure(raw: Any, kind: str | None) -> tuple[str, float | None, Any]:
    """把测得的原值分类成 (kind, value, 诊断用原值)。"""
    if kind is not None:
        return kind, None, _json_safe(raw)
    if raw is None:
        return KIND_MISSING, None, None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return KIND_WRONG_TYPE, None, _json_safe(raw)
    value = _finite(raw)
    if value is None:
        return KIND_NON_FINITE, None, repr(raw)
    return KIND_VALUE, value, None


def _sort_value(value: float, direction: str) -> float:
    """统一成「越小越好」：maximize 取负，minimize 保持。"""
    return -value if direction == "maximize" else value


def _threshold_met(value: float, objective: Objective) -> bool | None:
    if objective.threshold is None:
        return None
    if objective.direction == "maximize":
        return value >= objective.threshold
    return value <= objective.threshold


@dataclass(frozen=True)
class CandidateEvaluation:
    """单个候选（或单个 run）的目标评价结果。"""

    index: int
    per_metric: tuple[dict[str, Any], ...]
    sort_key: tuple[Any, ...] | None
    invalid_reason: dict[str, Any] | None

    @property
    def valid(self) -> bool:
        return self.invalid_reason is None


def evaluate_candidate(
    index: int,
    objectives: Sequence[Objective],
    read: Any,
    *,
    run_status: str | None = None,
) -> CandidateEvaluation:
    """按目标顺序读取测量并求值。

    ``read(metric) -> (raw, kind)``：``kind`` 为 ``None`` 表示测得原值；否则带
    出调用方已知的分类（例如不适用、运行失败）。任一已声明目标无效即整条候选
    无效——排序字典序要求每个目标都可比较，不能拿「缺失」当「极差」混进排序。
    """
    per_metric: list[dict[str, Any]] = []
    values: list[float] = []
    failed = str(run_status or "") not in ("", "ok")
    for objective in objectives:
        raw, kind = read(objective.metric)
        if failed and kind is None:
            kind = KIND_RUN_FAILED
        measured_kind, value, original = _measure(raw, kind)
        entry: dict[str, Any] = {
            "metric": objective.metric,
            "direction": objective.direction,
            "threshold": objective.threshold,
            "kind": measured_kind,
            "value": value,
            "original": original,
            "met": None,
        }
        if measured_kind == KIND_VALUE:
            assert value is not None
            entry["met"] = _threshold_met(value, objective)
            values.append(_sort_value(value, objective.direction))
        per_metric.append(entry)
    bad = [item for item in per_metric if item["kind"] != KIND_VALUE]
    if bad:
        first = bad[0]
        reason = {
            "kind": first["kind"],
            "metric": first["metric"],
            "message": _invalid_message(first),
            "invalid_metrics": [item["metric"] for item in bad],
        }
        return CandidateEvaluation(
            index=index, per_metric=tuple(per_metric), sort_key=None, invalid_reason=reason
        )
    return CandidateEvaluation(
        index=index,
        per_metric=tuple(per_metric),
        sort_key=(*values, index),
        invalid_reason=None,
    )


def _invalid_message(metric_entry: Mapping[str, Any]) -> str:
    kind = metric_entry["kind"]
    metric = metric_entry["metric"]
    if kind == KIND_MISSING:
        return f"指标 {metric} 缺失（测量为空）"
    if kind == KIND_WRONG_TYPE:
        return f"指标 {metric} 类型不符，原值: {metric_entry.get('original')!r}"
    if kind == KIND_NON_FINITE:
        return f"指标 {metric} 为非有限数值（{metric_entry.get('original')}）"
    if kind == KIND_NON_APPLICABLE:
        return f"指标 {metric} 在当前条件下不适用（如缺 Golden 或无可用几何）"
    if kind == KIND_RUN_FAILED:
        return f"指标 {metric} 不可用：该候选执行失败、超时或输出不可用"
    return f"指标 {metric} 不可用（{kind}）"


def rank_candidates(
    evaluations: Sequence[CandidateEvaluation],
) -> tuple[list[CandidateEvaluation], CandidateEvaluation | None]:
    """有效候选按目标字典序在前；无效候选按序号稳定排在后面。返回 (排序, 最优)。"""
    def _key(item: CandidateEvaluation) -> tuple[Any, ...]:
        # 有效候选的 sort_key 必然非空（``evaluate_candidate`` 只在无效时才给 None）。
        return item.sort_key if item.sort_key is not None else (item.index,)

    valid = sorted((item for item in evaluations if item.valid), key=_key)
    invalid = sorted((item for item in evaluations if not item.valid), key=lambda it: it.index)
    ordered = [*valid, *invalid]
    return ordered, (valid[0] if valid else None)


def objectives_block(
    objectives: Sequence[Objective], *, extra: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """回执与落盘的 ``objectives`` 块：完整声明 + 排序规则说明。"""
    if not objectives:
        return {
            "mode": "legacy",
            "schema_version": None,
            "items": [],
            "allowed_metrics": list(ALLOWED_METRICS),
            "note": LEGACY_NOTE,
            **(dict(extra) if extra else {}),
        }
    return {
        "mode": "declared",
        "schema_version": OBJECTIVES_SCHEMA_VERSION,
        "items": [objective.as_dict() for objective in objectives],
        "allowed_metrics": list(ALLOWED_METRICS),
        "note": (
            "排序按 objectives 声明顺序逐项比较（字典序），阈值只产出 constraint 结果、"
            "不参与排序；全部目标相等时按稳定序号升序"
        ),
        **(dict(extra) if extra else {}),
    }


def ranking_block(
    ordered: Sequence[CandidateEvaluation],
    *,
    best: CandidateEvaluation | None,
    tie_break: str,
    ranking_basis: str,
) -> dict[str, Any]:
    """``selection.ranking``：可复查的排序依据（每个候选的目标值与约束结果）。"""
    return {
        "ranking_basis": ranking_basis,
        "tie_break": tie_break,
        "best_index": None if best is None else best.index,
        "valid_count": sum(1 for item in ordered if item.valid),
        "invalid_count": sum(1 for item in ordered if not item.valid),
        "ranking": [
            {
                "rank": position,
                "index": item.index,
                "valid": item.valid,
                "sort_key": None if item.sort_key is None else list(item.sort_key),
                "per_metric": [dict(metric) for metric in item.per_metric],
                "invalid_reason": item.invalid_reason,
            }
            for position, item in enumerate(ordered, start=1)
        ],
    }
