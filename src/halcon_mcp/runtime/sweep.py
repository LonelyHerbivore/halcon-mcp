"""M12 实验编排（父进程侧）：``sweep_parameters`` 与 ``compare_runs``。

本模块**不导入** ``halcon``：所有像素/几何都通过 Controller 派发给 Worker 作业，
因此可以在只装知识 MCP 依赖的环境里用假控制器做纯逻辑单测。

三条不可让步的约束（对应 T12-2 / T12-3 / T12-4）：

1. **数量不是正确性**。每次运行都要拿 Region 几何与 Golden 做空间一一对应；
   只要出现合并/拆分/位移/假阳性/漏检，即使 ``count == golden_count`` 也判失败。
2. **历史不丢**。每次候选都先经 ``RuntimeController.run()`` 落盘 ``run.json``
   （含脚本/输入 SHA-256、参数、状态、耗时），再写实验表；超时、失败、取消
   同样进表，不允许因为「没成功」就把它从证据里抹掉。
3. **原图不可变**。运行前后核对源脚本与输入图哈希；叠加图只画在图像副本上。
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from halcon_mcp.runtime import evidence
from halcon_mcp.runtime.contract import INPUT_SOURCE_DECLARED
from halcon_mcp.runtime.experiment_contract import (
    ACCEPTANCE_EXPLORATION,
    ACCEPTANCE_MECHANISM,
    ACCEPTANCE_PRECISION,
    ACCEPTANCE_UNVERIFIED,
    DEFAULT_CENTER_TOLERANCE,
    DEFAULT_MAX_RUNS,
    DEFAULT_MAX_SECONDS,
    DEFAULT_TIMEOUT_PER_RUN,
    ERROR_OUTPUT_TRUNCATED,
    GOLDEN_PURPOSE_CANDIDATE,
    GOLDEN_PURPOSE_MECHANISM,
    IDENTITY_CONFLICT,
    IDENTITY_MATCHED,
    IDENTITY_NOT_APPLICABLE,
    IDENTITY_UNVERIFIED,
    MAX_SHAPES,
    SELECTION_EXPLORATION,
    SELECTION_GOLDEN,
    SELECTION_UNVERIFIED,
    SWEEP_SAMPLE_LIMIT,
    SWEEP_SCHEMA_VERSION,
    VERDICT_GEOMETRY_FAILED,
    VERDICT_NOT_EVALUATED,
    ExperimentError,
    Golden,
    ImageIdentity,
    OutputDiagnostic,
    OutputMapping,
    RunMetrics,
    Shape,
    Verdict,
    annotation_fingerprint,
    default_output_mapping,
    diff_shapes,
    entries_to_csv,
    evaluate_against_golden,
    expand_grid,
    golden_from_dict,
    is_mapping_declared,
    load_golden,
    observed_inputs,
    output_mapping_from_dict,
    parse_grid,
    read_output_values,
    resolve_image_identity,
    sample_truncation_report,
    select_best,
    shapes_from_payload,
    verify_golden_source_image,
)
from halcon_mcp.runtime.objectives import (
    GOLDEN_METRICS,
    KIND_NON_APPLICABLE,
    KIND_VALUE,
    CandidateEvaluation,
    Objective,
    evaluate_candidate,
    objectives_block,
    rank_candidates,
    ranking_block,
)


class ExperimentController(Protocol):
    """实验编排依赖的最小控制器接口（便于用假实现做纯逻辑单测）。"""

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def experiment(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        run_id: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_PER_RUN,
        cancel_event: Any = None,
        deadline_at: float | None = None,
    ) -> dict[str, Any]:
        ...


@dataclass
class SweepRequest:
    """``sweep_parameters`` 的请求。

    ``base_constants`` 是每个候选都会先套用的公共常量（例如 ``MeanMaskSize``）；
    ``grid`` 里的参数覆盖同名常量。两者都只在**隔离副本**里改写，用户原
    ``.hdev`` 字节不变。
    """

    script: Path
    grid: Mapping[str, Any]
    base_constants: Mapping[str, Any] = field(default_factory=dict)
    # Ticket #6：复用 ``run_hdevelop`` 的 Procedure 输入契约。``procedure`` 显式
    # 指定被调用的过程（``.hdvp`` 省略时取文件 stem）；``parameters`` 是每个候选
    # 都送进 Procedure 的**固定控制输入**；每个候选把它与本次 ``grid`` 值合并送出，
    # ``grid`` 名不得与 ``parameters`` 重名（候选真正送出的控制输入见条目
    # ``effective_parameters``）；
    # ``iconic_inputs`` 是固定的图标输入（名称 → 本机图像路径）。
    # 是否走 Procedure 路径由 ``targets_procedure`` 统一判定，与单次运行一致。
    procedure: str | None = None
    parameters: Mapping[str, Any] = field(default_factory=dict)
    iconic_inputs: Mapping[str, Path] = field(default_factory=dict)
    # Ticket #5：评价所需的四个角色 → 程序里的真实变量名。``outputs`` 由映射
    # 派生（调用方仍可显式追加额外要采集的变量），引擎不再硬编码硬币命名。
    output_mapping: OutputMapping = field(default_factory=default_output_mapping)
    # 调用方是否**显式**声明了映射。没声明 = 走 #5 之前的旧路径：count 变量缺失
    # 时由逐对象数组长度推导（基线行为），逐对象数组缺失降级为软缺失。声明了就
    # 必须被真实执行验证，缺 count 报结构化诊断，不拿数组长度顶替。
    mapping_declared: bool = False
    outputs: tuple[str, ...] = ()
    # 逐对象数组的采样上限。对象多于它时数组被裁剪并在 ``budget`` 里如实披露
    # （AGENTS.md M10）；调用方可显式调高，上限见 ``MAX_SWEEP_SAMPLE_LIMIT``。
    sample_limit: int = SWEEP_SAMPLE_LIMIT
    object_name: str = "SelectedRegions"
    image_name: str = "Image"
    capture_iconic: tuple[str, ...] = ()
    name: str | None = None
    max_runs: int = DEFAULT_MAX_RUNS
    max_seconds: float = DEFAULT_MAX_SECONDS
    timeout_seconds: float = DEFAULT_TIMEOUT_PER_RUN
    stop_on_pass: bool = True
    iou_threshold: float = 0.5
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE
    evidence_dir: Path | None = None
    golden: Golden | None = None
    golden_path: Path | None = None
    include_overlay: bool = True
    # 显式输入图（T12-4：运行前后都要核对哈希）。脚本里 `read_image(Image, ImagePath)`
    # 这类间接路径无法从字面量发现，因此必须允许调用方显式声明。
    input_paths: tuple[Path, ...] = ()
    # Ticket #3：显式声明「哪一张输入图是 Golden 的来源原图」。多图运行缺了它
    # 就只能落到 unverified，不允许猜第一张。
    image_path: Path | None = None
    # Ticket #7：调用方显式声明的评价目标（有序）。空元组 = 旧请求，排序沿用
    # ``experiment_contract.select_best``（即 ``rank_key``），历史键值不变。
    objectives: tuple[Objective, ...] = ()

    @property
    def targets_procedure(self) -> bool:
        """是否走 Procedure 执行路径：与 ``RunRequest.targets_procedure`` 同一判定。

        ``.hdvp`` 没有 ``main``，必然走 ``HDevProcedureCall``；``.hdev`` 只有显式
        指定非 main 的 procedure 才走那条路径，否则整体执行 ``main``（常量模式）。
        """
        if self.script.suffix.lower() == ".hdvp":
            return True
        return self.procedure is not None and self.procedure != "main"

    def control_inputs(self, parameters: Mapping[str, Any]) -> dict[str, Any]:
        """某个候选真正送进 Procedure 的控制输入：固定值 + 该候选的 grid 值。"""
        merged = dict(self.parameters)
        merged.update(parameters)
        return merged

    @property
    def collected_outputs(self) -> tuple[str, ...]:
        """真正交给 Worker 的采集清单：映射名在前，额外 ``outputs`` 去重追加。"""
        return tuple(dict.fromkeys((*self.output_mapping.names, *self.outputs)))


def _error_payload(kind: str, message: str) -> dict[str, Any]:
    """实验层的结构化错误：``kind`` 与工具层 ``code`` 同值，调用方只需认一个字段。"""
    return {"code": kind, "kind": kind, "message": message}


# ---------------------------------------------------------------------------
# Ticket #9：单次参数实验总时限（硬截止）
# ---------------------------------------------------------------------------

DEADLINE_KIND_TOTAL_BUDGET = "total_budget"
"""条目级 ``deadline.kind``：本次候选被**总预算**（不是单次超时）中止。"""

DEADLINE_DETECTION_MAX_MS = 250
"""总截止的检测上限（毫秒）。

实现方式是把「剩余总预算」压进本次子操作的 ``timeout_seconds``：控制器在
``_read_line_with_timeout`` 里按 ``poll_interval=0.05s`` 轮询，超时即抛
``TimeoutExpired`` 并结束整棵进程树。因此检测延迟 = 一次轮询间隔 + 判定开销，
250 ms 与取消检测（``CANCEL_DETECTION_MAX_MS``）同量级，留足余量。

**适用范围**：这个上限只覆盖「Worker 内执行」这一段（含 Controller 的准备与
``ensure_worker``，因为 deadline 在派发前就已按剩余预算压缩超时）。纯本地的
准备/评价步骤（网格展开、Golden 解析、几何后处理）由截止**前置检查**拦截，
不承诺 250 ms——见 ``_deadline_exhausted``。
"""

_clock: Callable[[], float] = time.monotonic
"""单调时钟入口。默认 ``time.monotonic``；测试可替换成受控时钟以精确断言。

只用于**经过时间**（截止算术、实测耗时），不用于任何对外时间戳——那些仍走
``_now()`` 的带时区 ISO 时间。
"""


def _clamp_to_deadline(
    timeout_seconds: float, deadline_at: float | None
) -> tuple[float, float | None]:
    """把单次超时压到「剩余总预算」以内，返回 ``(生效超时, 剩余秒数)``。

    Ticket #9 的核心：**单一绝对截止**。每个子操作（候选运行、几何提取、叠加图）
    都拿到同一个 ``deadline_at``，因此不会各自重新获得一份完整预算。
    ``deadline_at`` 为 ``None`` 时原样返回（未声明总时限的旧请求行为不变）。
    """
    if deadline_at is None:
        return timeout_seconds, None
    remaining = deadline_at - _clock()
    return min(timeout_seconds, max(remaining, 0.0)), remaining


def _deadline_exhausted(deadline_at: float | None) -> bool:
    """总预算是否已经耗尽（用于**本地**步骤前的拦截，不派新 Worker）。"""
    return deadline_at is not None and _clock() >= deadline_at


def _effective_timeout(timeout_seconds: float, deadline_at: float | None) -> float:
    """子操作真正可用的超时：被总截止压缩，且**恒为正**。

    ``RunRequest`` 会拒绝 ``timeout_seconds <= 0``；截止已耗尽时这里给一个极小
    正值，让调用方先经 ``_deadline_exhausted`` 拦下，而不是把「预算耗尽」误报成
    ``invalid_request`` 或 ``rejected``。
    """
    effective, _ = _clamp_to_deadline(timeout_seconds, deadline_at)
    return max(effective, MIN_EFFECTIVE_TIMEOUT_SECONDS)


MIN_EFFECTIVE_TIMEOUT_SECONDS = 0.001
"""生效超时的下界：保证传给 ``RunRequest`` 的值恒为正（见 ``_effective_timeout``）。"""


def _deadline_block(
    *,
    configured: float,
    effective: float,
    remaining: float | None,
    expired: bool,
    effective_source: str = "dispatch",
    remaining_source: str | None = None,
) -> dict[str, Any]:
    """条目级截止证据：生效超时与配置超时的差别必须可复查。

    ``remaining_seconds_at_start`` 与 ``effective_timeout_seconds`` 都是「还剩多少
    预算」的派生量，且必须取自**同一时刻**：参数非法的拒绝条目两者都用报告时刻的
    读数，其余条目（正常完成、超时、控制器侧拒绝）都用控制器阻塞等待前的读数。
    否则会出现「还剩 20s 却只能跑 0s」这类自相矛盾的数字。剩余为负时按 0 报
    （预算已耗尽），透支量另记 ``remaining_overdraft_seconds``。

    ``effective_source`` 说明这组数字取自哪一侧：``controller`` 是控制器在阻塞
    等待前重算的（含准备阶段消耗），``controller_partial`` 是控制器只回报了生效
    值、没回报剩余量（此时剩余按**未知**报，不拿派发前的旧值冒充），``dispatch``
    是本函数派发前算的。回落分支必须可辨——只看数值无法区分「没被压缩」与
    「压缩信息缺失」。

    ``remaining`` 为 ``None`` 表示剩余量确实未知：``remaining_seconds_at_start``
    与 ``remaining_overdraft_seconds`` 都报 ``None``，而不是编一个数出来。
    ``remaining_source`` 缺省与 ``effective_source`` 同源；剩余未知时恒为
    ``unknown``。
    """
    if remaining is None:
        remaining_at_start: float | None = None
        overdraft: float | None = None
        remaining_source = "unknown"
    else:
        remaining_at_start = round(max(remaining, 0.0), 3)
        overdraft = round(max(-remaining, 0.0), 3)
        if remaining_source is None:
            remaining_source = effective_source
    return {
        "kind": DEADLINE_KIND_TOTAL_BUDGET,
        "clamped": effective < configured,
        "configured_timeout_seconds": configured,
        "effective_timeout_seconds": round(effective, 3),
        "effective_source": effective_source,
        "remaining_seconds_at_start": remaining_at_start,
        "remaining_overdraft_seconds": overdraft,
        "remaining_source": remaining_source,
        "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "expired": expired,
    }


# Ticket #8：中断来源 → 回执里的结构化 stop 块。主动取消、断连与预算必须分开
# 披露（Issue #8 AC4），不能都写成「提前结束」。
_STOP_TEXT = {
    "client_cancel": "调用方取消：已完成的候选保留在证据里",
    "disconnect": "客户端断连：已完成的候选保留在证据里",
}


def cancel_stop_block(cancel_event: Any) -> dict[str, Any]:
    """把取消信号翻译成 ``stop`` 块；来源取信号的首次置位记录。"""
    snapshot: dict[str, Any] = {}
    getter = getattr(cancel_event, "snapshot", None)
    if callable(getter):
        with contextlib.suppress(Exception):
            value = getter()
            if isinstance(value, dict):
                snapshot = value
    source = str(snapshot.get("source") or "client_cancel")
    kind = source if source in _STOP_TEXT else "client_cancel"
    return {
        "kind": kind,
        "reason": _STOP_TEXT[kind],
        "detail": {
            "cancel_source": source,
            "cancel_reason": snapshot.get("reason"),
        },
    }

def validate_procedure_inputs(request: SweepRequest) -> None:
    """Ticket #6：固定输入与搜索网格的组合校验，**在启动 Worker 之前**拒绝。

    四种误用在单次运行里各自无效或有歧义，实验层同样不能静默：
    ``parameters`` / ``iconic_inputs`` 只有 Procedure 路径才生效；``base_constants``
    是 main 的隔离副本改写，与 Procedure 输入是两条互斥的路径；同一个名字既给
    固定值又在 grid 里搜索，候选集合就无法无歧义展开。
    """
    if request.targets_procedure:
        if request.base_constants:
            raise ExperimentError(
                "procedure 模式按 Procedure 输入参数传值，不能同时用 base_constants"
                "（后者只在 main 程序里改写隔离副本）；请把公共值放进 parameters",
                kind="base_constants_require_main",
                field="base_constants",
            )
        # 文件在真正执行前就不存在：直接拒绝，不把 N 个候选都跑一遍才失败。
        for name, path in request.iconic_inputs.items():
            if not Path(path).expanduser().is_file():
                raise ExperimentError(
                    f"图标参数 {name!r} 指向的文件不存在: {path}",
                    kind="input_missing",
                    field=f"iconic_inputs.{name}",
                )
        clash = sorted(set(request.parameters) & set(request.grid))
        if clash:
            name = clash[0]
            raise ExperimentError(
                f"参数 {name!r} 同时出现在 parameters（固定值）与 grid（搜索维度）里，"
                "无法确定候选；请二选一",
                kind="parameter_conflict",
                field=f"grid.{name}",
            )
        return
    if request.parameters:
        raise ExperimentError(
            "parameters 只在 Procedure 执行路径生效；本次执行的是 main 程序，"
            "要改老程序里的常量请用 base_constants（隔离副本改写）",
            kind="parameters_require_procedure",
            field="parameters",
        )
    if request.iconic_inputs:
        raise ExperimentError(
            "iconic_inputs 只在 Procedure 执行路径生效；main 程序整体执行，"
            "图标输入无法送入",
            kind="iconic_inputs_require_procedure",
            field="iconic_inputs",
        )


def resolve_golden(request: SweepRequest) -> Golden | None:
    """按优先级取 Golden：内联对象 → 文件路径。都没有时返回 ``None``（探索模式）。"""
    if request.golden is not None:
        return request.golden
    if request.golden_path is not None:
        return load_golden(request.golden_path)
    return None


def golden_provenance(golden_path: Path | None) -> dict[str, Any] | None:
    """Golden 的来源文件与指纹（父规格「保存实际使用的 Golden」）。

    ``evidence_block()`` 只描述 Golden 的**内容**；复查时还需要知道本次到底读了
    哪个文件、字节是否变过，因此把路径与 SHA-256 一起落盘。内联 Golden 没有
    文件可指，返回 ``None``（``golden_source=null`` 表示「不是从文件读的」）。
    """
    if golden_path is None:
        return None
    path = Path(golden_path).expanduser().resolve()
    return {"path": str(path), "sha256": _file_sha(path)}


def golden_evidence(
    golden_path: Path | None, golden: Golden | None
) -> dict[str, Any] | None:
    """Golden 的完整证据定位（Ticket #3 AC3）。

    ``golden_source`` 保持 #2 的 ``{path, sha256}`` 形状不动（既有消费者按这两个键
    取值）；本块再把「实际标注指纹、审核记录位置、Golden 声明的来源原图」补齐，
    使一次评价能回指到**审的是哪份标注**而不只是哪个文件。
    """
    if golden is None:
        return None
    return {
        "golden_file": None if golden_path is None else str(Path(golden_path).expanduser().resolve()),
        "golden_file_sha256": None if golden_path is None else _file_sha(Path(golden_path)),
        "annotation_sha256": annotation_fingerprint(golden.shapes),
        "review_record": golden.review.record if golden.review is not None else None,
        "review_annotation_sha256": (
            golden.review.annotation_sha256 if golden.review is not None else None
        ),
        "source_image_path": golden.source_image_path or None,
        "source_image_sha256": golden.source_image_sha256 or None,
    }


def _single_input_sha(observed: Sequence[Mapping[str, Any]]) -> str:
    """观测输入里**唯一**那张图的指纹；多于一张时返回空串（不拿第一张冒充）。

    ``_resolved_image_sha`` 的兜底段与 ``_load_run_geometry`` 都走这一份口径，
    避免两处各写一遍「len == 1 才取」。
    """
    return str(observed[0]["sha256"]) if len(observed) == 1 else ""


def _resolved_image_sha(
    identity: ImageIdentity, inputs: Sequence[Mapping[str, Any]]
) -> str:
    """身份映射出的「本次运行原图指纹」；映射不到时退回唯一输入（再退回空串）。

    ``entry.image_sha256`` 是 #2 起的公开字段，语义是「这次运行的原图指纹」：

    - **单图**：与 #2 完全一致——就是那张唯一输入图的指纹；
    - **多图且显式映射成功**：给出被映射到的那一张（只有 ``matched`` / 显式路径
      命中才有 ``actual_sha256``），因此比 #2 的「多图一律空串」多一个可用值；
    - **多图无法映射**：仍为空串，绝不拿第一张冒充。
    """
    if identity.actual_sha256:
        return identity.actual_sha256
    return _single_input_sha(observed_inputs(inputs))


def summarize_identities(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把逐条身份结果汇总成整批结论（sweep / compare 共用）。

    汇总只按「最坏情况」走，绝不比条目层更宽松：冲突 > 未验证 > 匹配。同时把
    每个冲突的结构化错误、每个未验证的具体原因收进列表，调用方不必逐条翻。
    """
    # 先把每条身份块规整成一份，避免同一份 dict 被反复 (entry.get(...) or {}) 取四次。
    blocks = [
        (entry, identity)
        for entry in entries
        if (identity := entry.get("identity")) is not None
    ]
    statuses = [str(identity.get("status") or "") for _, identity in blocks]
    conflicts = [identity["error"] for _, identity in blocks if identity.get("error")]
    unverified = [
        {
            "candidate_index": entry.get("candidate_index"),
            "reason_kind": identity.get("reason_kind"),
            "candidates": identity.get("candidates"),
        }
        for entry, identity in blocks
        if identity.get("status") == IDENTITY_UNVERIFIED
    ]
    checked = [entry for entry, _ in blocks]
    if IDENTITY_CONFLICT in statuses:
        status = IDENTITY_CONFLICT
    elif IDENTITY_UNVERIFIED in statuses:
        status = IDENTITY_UNVERIFIED
    elif IDENTITY_MATCHED in statuses:
        status = IDENTITY_MATCHED
    else:
        status = IDENTITY_NOT_APPLICABLE
    return {
        "status": status,
        "checked_entries": len(checked),
        "conflict_entries": len(conflicts),
        "unverified_entries": len(unverified),
        "errors": conflicts,
        "unverified": unverified,
        "rule": (
            "整批身份按最坏情况汇总（冲突 > 未验证 > 匹配）；"
            "冲突返回 image_identity_conflict，未验证给出 reason_kind"
        ),
    }


def _entry_from_run(
    result: Mapping[str, Any],
    *,
    candidate_index: int,
    parameters: Mapping[str, Any],
    request: SweepRequest,
    golden: Golden | None = None,
) -> dict[str, Any]:
    """把一次 ``run_hdevelop`` 的结果转成实验表的一行（不推断任何未返回的值）。

    Ticket #5：读取一律走 ``request.output_mapping``——引擎认识的是角色，
    变量名由调用方声明；硬币命名只是默认的案例配置。
    """
    variables = result.get("variables") or {}
    # ``strict`` 由「调用方是否显式声明映射」决定，而不是「实时 vs 历史」：
    # 未声明的旧请求保留基线语义（count 缺失由面积长度推导）；声明了就必须被
    # 真实执行验证，缺 count 报结构化诊断。见 ``SweepRequest.mapping_declared``。
    values = read_output_values(
        variables,
        request.output_mapping,
        variable_errors=result.get("variable_errors"),
        strict=request.mapping_declared,
    )
    diagnostic = values.diagnostic()
    count = values.count
    areas = list(values.areas)
    centers = list(values.centers)
    inputs = result.get("inputs") or []
    # 身份映射在这里一次算清（Ticket #3）：先按显式 image_path 找对应输入，
    # 再与 Golden 的来源原图比对。entry 里同时留下 can-diagnose 的 identity 块。
    identity = resolve_image_identity(
        golden=golden,
        input_images=inputs,
        source_image_path=request.image_path,
    )
    image_sha = _resolved_image_sha(identity, inputs)
    entry: dict[str, Any] = {
        "candidate_index": candidate_index,
        "parameters": dict(parameters),
        # Ticket #6：候选**真正送出**的控制输入（固定 parameters + 本候选 grid）；
        # ``parameters`` 保持「搜索维度」的原义，两者分开，调用方不必自行合并。
        "effective_parameters": (
            request.control_inputs(parameters) if request.targets_procedure else {}
        ),
        # 只有 Worker 回执 ``applied_iconic_inputs`` 才证明图标输入真的送进了执行。
        "applied_iconic_inputs": dict(result.get("applied_iconic_inputs") or {}),
        # 失败候选同样保留原因与位置：条目原本只有 kind（``failure``）和 message，
        # 调用方看不到 error_code / body_line / physical_line。「失败也有历史」
        # 要求这些诊断在实验表里同样可复查。
        # Ticket #38：同样的 ``errors[]`` 逐条位置在实验表里也可复查（含
        # ``resolved`` / ``reason`` / ``physical_line``），旧字段逐字保留。
        "failure_detail": (
            {
                key: value
                for key, value in (result.get("failure") or {}).items()
                if key
                in (
                    "kind",
                    "error_code",
                    "error_type",
                    "operator",
                    "procedure",
                    "body_line",
                    "physical_line",
                    "statement",
                    "errors",
                    "errors_meta",
                    "location_source",
                )
            }
            if result.get("failure")
            else None
        ),
        "run_id": result.get("run_id"),
        "status": result.get("status"),
        "exit_status": result.get("exit_status"),
        # R3：硬失败（缺变量/类型不符/维度不一致/空结果/裁剪）说明输出不可用于
        # 评价——HALCON 退出 0 也不能让条目显得「整体成功」。
        "ok": bool(result.get("ok")) and values.error is None,
        "stdout": result.get("stdout"),
        "stderr": result.get("stderr"),
        "duration_ms": result.get("duration_ms"),
        "halcon_version": result.get("halcon_version"),
        "script": result.get("script"),
        "script_sha256": result.get("script_sha256"),
        "executed_script_sha256": result.get("executed_script_sha256"),
        "constants_applied": result.get("constants_applied"),
        "constants_skipped": result.get("constants_skipped"),
        "count": count,
        # AC1/协调者-1：count 是推导来的还是 HALCON 报的，必须能被调用方分辨。
        "count_derived": values.derived_count,
        # 协调者-3 / M10：本条目被采样裁剪的角色与长度，汇总进顶层 ``budget``。
        "output_truncation": sample_truncation_report(variables, request.output_mapping),
        "area_min": min(areas) if areas else None,
        "area_max": max(areas) if areas else None,
        "area_mean": round(sum(areas) / len(areas), 3) if areas else None,
        "centers": [[round(row, 4), round(column, 4)] for row, column in centers],
        "centers_complete": len(centers) == count if count is not None else False,
        "image_sha256": image_sha,
        # Ticket #3：身份映射结果（含 reason_kind / candidates / 冲突结构化错误）。
        "identity": identity.as_dict(),
        "input_images": observed_inputs(inputs),
        "source_unchanged": result.get("source_unchanged"),
        # 没有真实运行目录时保持 None：``Path("")`` 会解析成 CWD，下游把
        # shapes.json 写进当前目录的副作用正是这样来的。
        "run_dir": result.get("run_dir") or None,
        "failure": (result.get("failure") or {}).get("kind") if result.get("failure") else None,
        # Ticket #5 AC2：每条候选都披露**本次实际用的映射**，历史落盘同样带。
        "output_mapping": request.output_mapping.as_dict(),
        # AC3：缺变量/类型不符/维度不一致/空结果分别结构化披露，不并入「失败」。
        # 字段恒存在（无诊断时为 null），调用方不必区分「没这个键」与「没问题」。
        "output_diagnostic": None if diagnostic is None else diagnostic.as_dict(),
    }
    if result.get("failure"):
        entry["failure_message"] = (result["failure"] or {}).get("message")
    if request.object_name not in (result.get("object_refs") or {}).get("iconic", []):
        entry["object_capture_note"] = (
            f"本次运行没有捕获 {request.object_name!r}：几何比较不可用，"
            "请确认 capture_iconic 生效（脚本必须成功执行）"
        )
    return entry


def _sample_budget(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把各条目的采样裁剪事实汇总成 ``budget`` 块（AGENTS.md M10）。

    多个候选各自的裁剪量可能不同（对象数随参数变化），因此按角色取**最坏情况**
    ——``returned`` 最小、``available`` 最大——调用方看到的是「这一轮里最少看全了
    多少、最多本该有多少」。``truncated`` 恒存在：没裁剪时为 ``False``，调用方不必
    区分「没这个键」与「没裁剪」。
    """
    trimmed: dict[str, dict[str, int]] = {}
    for entry in entries:
        for role, fact in (entry.get("output_truncation") or {}).items():
            current = trimmed.get(role)
            if current is None:
                trimmed[role] = dict(fact)
                continue
            trimmed[role] = {
                "limit": min(current["limit"], fact["limit"]),
                "returned": min(current["returned"], fact["returned"]),
                "available": max(current["available"], fact["available"]),
            }
    # ``trimmed`` 在既有分页契约里登记的是**被裁剪的容器名**（``items``/``pixels``…），
    # 实验侧同名字段也必须回答同一个问题，于是这里登记被裁剪的**种类**，角色明细
    # 留在 ``trimmed_outputs``。逐对象数组在分页词表里就是 ``items`` 这一容器。
    return {
        "truncated": bool(trimmed),
        "trimmed": ["sample_items"] if trimmed else [],
        "trimmed_outputs": trimmed,
    }


def _hard_diagnostic(raw: Any) -> OutputDiagnostic | None:
    """从已披露的诊断块还原「输出不可用」硬失败；裁剪与软缺失另有分支。"""
    if not isinstance(raw, Mapping):
        return None
    kind = raw.get("kind")
    # 裁剪（output_truncated）不在这里处理：它由 ``truncated_roles`` 表达，
    # 两者都会让判定降级，但理由不同，不能混成一句。
    if not isinstance(kind, str) or kind == ERROR_OUTPUT_TRUNCATED:
        return None
    return OutputDiagnostic(
        kind=kind,
        message=str(raw.get("message") or ""),
        field=raw.get("field"),
        expected=raw.get("expected"),
        actual=raw.get("actual"),
    )


def _metrics_from_entry(entry: Mapping[str, Any], shapes: Sequence[Shape]) -> RunMetrics:
    areas = tuple(int(value) for value in (entry.get("_areas") or ()))
    centers = tuple(
        (float(pair[0]), float(pair[1])) for pair in (entry.get("centers") or ())
    )
    return RunMetrics(
        status=str(entry.get("status") or ""),
        count=entry.get("count"),
        areas=areas,
        centers=centers,
        shapes=tuple(shapes),
        shapes_reduced=any(shape.reduced for shape in shapes),
        image_sha256=str(entry.get("image_sha256") or ""),
        input_images=tuple(entry.get("input_images") or ()),
        # R3：裁剪/硬失败事实进判定，与条目披露的 ``output_truncation`` /
        # ``output_diagnostic`` 同一份。
        truncated_roles=tuple(entry.get("output_truncation") or ()),
        output_error=_hard_diagnostic(entry.get("output_diagnostic")),
    )


# ---------------------------------------------------------------------------
# sweep_parameters
# ---------------------------------------------------------------------------


def run_sweep(
    controller: ExperimentController,
    request: SweepRequest,
    *,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """受限网格搜索：逐候选真实执行、取几何、按 Golden 判定、落盘证据。"""
    started = _clock()
    # Ticket #9：**单一绝对截止**。起算点就是这里的 ``started``——它早于网格展开、
    # Golden 解析、空间检查与目录创建，因此「准备阶段」同样消耗总预算，不会被
    # 每次子操作重新获得一份完整时间。整个 sweep 只有一个 deadline。
    deadline_at = started + request.max_seconds
    validate_procedure_inputs(request)
    specs = parse_grid(request.grid)
    candidates = expand_grid(specs)
    golden = resolve_golden(request)
    if golden is not None:
        # Ticket #3：Golden 声明了来源原图路径时，先核对磁盘内容没被替换。
        # 同路径内容替换此时会抛 golden_source_replaced，而不是拿旧审核结论去评新图。
        verify_golden_source_image(golden)
    sweep_id = _sweep_id(request.name)
    evidence_dir = _evidence_dir(request, sweep_id)
    # Ticket #10：**建目录之前**先检查余量。先 mkdir 再检查会留下空证据目录，
    # 让「被拒绝的实验」看起来像「跑过但没写成」。
    policy = _schedule_policy()
    shortage = evidence.check_space(evidence_dir.parent, policy)
    if shortage is not None:
        return _space_refusal(sweep_id, shortage)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    owner_write = evidence.mark_active(evidence_dir, run_id=sweep_id)
    # 所有权标记写失败时实验照常跑（它是清理保护、不是运行前提），但必须如实披露。
    owner_note = None if owner_write.get("written") else owner_write.get("error")
    images_dir = evidence_dir / "images"
    image_note = None
    if request.include_overlay:
        try:
            images_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            # 叠加图写不出来不阻断测量，但回执要说明「图缺失、数据仍在」。
            image_note = f"{type(exc).__name__}: {exc}"

    # T12-4：把「运行前后输入图/脚本哈希不变」做成结构性保证，而不是靠肉眼。
    source_hashes_before = _hash_paths(
        [request.script, *request.input_paths, *([request.image_path] if request.image_path else [])]
    )
    entries: list[dict[str, Any]] = []
    unrun: list[dict[str, Any]] = []
    stopped_early = False
    stop_reason: str | None = None
    # Ticket #8：中断原因要能区分「主动取消 / 断连 / 预算」。``stop`` 是本票新增的
    # 结构化块；``stop_reason`` 保持原有中文文本，旧消费者不受影响。
    stop_block: dict[str, Any] | None = None
    best: dict[str, Any] | None = None
    space_stop: dict[str, Any] | None = None

    for position, parameters in enumerate(candidates):
        elapsed = _clock() - started
        # 顺序有契约含义：§5.2 明文「max_runs 与 max_seconds 同时满足时归因到总截止」。
        # 因此先判时间预算、再判候选数预算——反过来会让同刻到达时归因漂移到
        # ``max_runs``，调用方就分不清「时间用完了」还是「候选数用完了」。
        if elapsed >= request.max_seconds:
            stopped_early = True
            stop_reason = f"已达到 max_seconds={request.max_seconds} 的时间预算"
            stop_block = {"kind": "budget", "reason": stop_reason,
                          "detail": {"budget": "max_seconds", "limit": request.max_seconds}}
        elif len(entries) >= request.max_runs:
            stopped_early = True
            stop_reason = f"已达到 max_runs={request.max_runs} 的试验预算"
            stop_block = {"kind": "budget", "reason": stop_reason,
                          "detail": {"budget": "max_runs", "limit": request.max_runs}}
        if stopped_early:
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position:], start=position)
            ]
            break
        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
            stopped_early = True
            stop_block = cancel_stop_block(cancel_event)
            stop_reason = stop_block["reason"]
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position:], start=position)
            ]
            break
        # Ticket #10：候选间再查一次余量——中途空间耗尽只停止调度，已完成候选
        # 照常留存并落盘，不把整批变成失败。
        shortage = evidence.check_space(evidence_dir, policy)
        if shortage is not None:
            stopped_early = True
            stop_reason = (
                f"disk_space_insufficient：候选 {position} 之后磁盘余量低于阈值 "
                f"{policy.min_free_bytes} 字节（剩 {shortage.get('free_bytes')}），已停止调度；"
                "已完成的候选保留在证据里"
            )
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position:], start=position)
            ]
            space_stop = shortage
            break
        # Ticket #9：循环顶部的 ``elapsed >= max_seconds`` 与实际派发之间还有一段
        # 时间（空间检查、参数构造）。若预算恰好在这段窗口内耗尽，继续派发会让
        # 候选拿到 0 秒超时，被 ``RunRequest`` 以 ``invalid_request`` 拒绝——那既
        # 丢掉了总截止归因，也会让用户误以为是自己的参数写错。这里在**派发前**
        # 再判一次，命中就按「候选之间截止」停止调度。
        if _deadline_exhausted(deadline_at):
            stopped_early = True
            stop_reason = (
                f"已达到 max_seconds={request.max_seconds} 的时间预算：候选 "
                f"{position + 1} 开始前预算已耗尽，后续候选停止调度；"
                "已完成的候选保留在证据里"
            )
            stop_block = {
                "kind": "budget",
                "reason": stop_reason,
                "detail": {"budget": "max_seconds", "limit": request.max_seconds},
            }
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position:], start=position)
            ]
            break

        entry = _run_candidate(
            controller,
            request,
            parameters,
            candidate_index=position + 1,
            golden=golden,
            images_dir=images_dir if request.include_overlay else None,
            cancel_event=cancel_event,
            deadline_at=deadline_at,
        )
        entries.append(entry)
        # Ticket #9：总截止在候选**内部**到达时，当前候选已被压到剩余预算后中止，
        # 后续候选必须立即停止调度——不能等到下一个候选开头再判断（那时已经
        # 多跑了一次候选）。这条分支与「单次超时」分开披露。
        if entry.get("deadline", {}).get("expired"):
            stopped_early = True
            # 阶段决定归因：候选**内部**到达（执行/几何/叠加图）与「准备阶段就已
            # 越过截止」（拉起 Worker 前预算花完，候选根本没有执行）是两种事实，
            # 必须能分辨——后者条目仍是 rejected，只有 trigger 能说明真相。
            deadline_phase = entry["deadline"].get("phase")
            trigger = (
                "deadline_during_preparation"
                if deadline_phase == "preparation"
                else "deadline_mid_candidate"
            )
            if trigger == "deadline_during_preparation":
                stop_reason = (
                    f"已达到 max_seconds={request.max_seconds} 的总时间预算：候选 "
                    f"{entry.get('candidate_index')} 在准备阶段（拉起 Worker 之前）"
                    "就已越过截止，未执行；后续候选停止调度；已完成的候选保留在证据里"
                )
            else:
                stop_reason = (
                    f"已达到 max_seconds={request.max_seconds} 的总时间预算：候选 "
                    f"{entry.get('candidate_index')} 被中止，后续候选停止调度；"
                    "已完成的候选保留在证据里"
                )
            stop_block = {
                "kind": "budget",
                "reason": stop_reason,
                "detail": {
                    "budget": "max_seconds",
                    "limit": request.max_seconds,
                    "trigger": trigger,
                    "candidate_index": entry.get("candidate_index"),
                    "phase": deadline_phase,
                    "effective_timeout_seconds": entry["deadline"].get(
                        "effective_timeout_seconds"
                    ),
                    "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
                },
            }
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position + 1:], start=position + 1)
            ]
            break
        if entry.get("verdict") == "pass" and request.stop_on_pass:
            stopped_early = True
            stop_reason = (
                f"候选 {entry['candidate_index']} 已通过独立 Golden 的空间判定；"
                "按 stop_on_pass 提前结束"
            )
            stop_block = {
                "kind": "passed",
                "reason": stop_reason,
                "detail": {"candidate_index": entry.get("candidate_index")},
            }
            unrun = [
                {"candidate_index": index + 1, "parameters": candidate,
                 "status": "not_run", "reason": stop_reason}
                for index, candidate in enumerate(candidates[position + 1:], start=position + 1)
            ]
            break

    # Ticket #7：声明了 objectives 时，selection.best 由目标排序决定；省略时
    # 走 legacy（与 Ticket #7 之前一字不差：键、值、顺序都保持）。
    ordered: list[CandidateEvaluation] = []
    best_evaluation: CandidateEvaluation | None = None
    if request.objectives:
        ordered, best_evaluation = rank_candidates(
            [
                evaluate_candidate(
                    entry["candidate_index"],
                    request.objectives,
                    _sweep_metric_reader(entry, golden),
                    run_status=str(entry.get("status") or ""),
                )
                for entry in entries
            ]
        )
        by_index = {entry["candidate_index"]: entry for entry in entries}
        best = dict(by_index[best_evaluation.index]) if best_evaluation is not None else None
    else:
        best = select_best(entries)
    summary = _summarize(entries, golden, best, request)
    source_hashes_after = _hash_paths(
        [request.script, *request.input_paths, *([request.image_path] if request.image_path else [])]
    )
    # Ticket #3 裁决：身份冲突要让回执明确拒绝（ok=false + 结构化 error），
    # 同时保留全部 entries / identity / 落盘证据，不靠抛错丢历史。
    identity_summary = summarize_identities(entries)
    conflict_error = identity_conflict_error(identity_summary)
    payload: dict[str, Any] = {
        "ok": conflict_error is None,
        "schema_version": SWEEP_SCHEMA_VERSION,
        "sweep_id": sweep_id,
        "status": "ok",
        "script": str(request.script),
        "grid": {spec.name: list(spec.expand()) for spec in specs},
        "base_constants": dict(request.base_constants),
        # Ticket #6：本次实际生效的执行模式与 Procedure 固定输入；main 模式下
        # procedure/parameters/iconic_inputs 如实为空（不是「省略了没说」）。
        "mode": "procedure" if request.targets_procedure else "program",
        # 与 run.json 的 ``procedure`` 同义：显式名，省略时为文件 stem；main 为 None。
        "procedure": (
            request.procedure or request.script.stem
            if request.targets_procedure
            else None
        ),
        "parameters": dict(request.parameters) if request.targets_procedure else {},
        "iconic_inputs": {
            name: str(path) for name, path in request.iconic_inputs.items()
        }
        if request.targets_procedure
        else {},
        # Ticket #5 AC2：回执披露实际映射与真正采集的变量清单。
        "output_mapping": request.output_mapping.as_dict(),
        "outputs_collected": list(request.collected_outputs),
        "candidates_total": len(candidates),
        "candidates_run": len(entries),
        "candidates_not_run": unrun,
        "stopped_early": stopped_early,
        "stop_reason": stop_reason,
        # Ticket #8 AC4：主动取消 / 断连 / 预算 / 通过 分别可读；未中断时为 null。
        "stop": stop_block,
        "budget": {
            "max_runs": request.max_runs,
            "max_seconds": request.max_seconds,
            "timeout_seconds_per_run": request.timeout_seconds,
            "elapsed_seconds": round(_clock() - started, 3),
            "runs_completed": len(entries),
            # Ticket #10：本次使用的空间阈值，便于事后判断为何中途停止调度。
            "min_free_bytes": policy.min_free_bytes,
            # 协调者-3 / AGENTS.md M10：采样裁剪同样是一种预算裁剪，必须写进
            # ``budget``，不得只留一条诊断让调用方自己去猜上限与丢失量。
            "sample_limit": request.sample_limit,
            **_sample_budget(entries),
            # Ticket #9：总截止的口径与实测。``max_seconds`` 是配置守卫值，
            # ``elapsed_seconds`` 是实测经过时间（两者分开写，不互相冒充）；
            # ``deadline_at`` 是唯一的绝对截止，``deadline_reached`` 说明它是否
            # 真的到达过（而不是「接近」）。
            "deadline": {
                "clock": "time.monotonic",
                "started_at_monotonic": round(started, 3),
                "deadline_at_monotonic": round(deadline_at, 3),
                "max_seconds": request.max_seconds,
                "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
                "deadline_reached": _deadline_exhausted(deadline_at),
                "candidates_cut_by_deadline": [
                    entry.get("candidate_index")
                    for entry in entries
                    if (entry.get("deadline") or {}).get("expired")
                ],
            },
        },
        "space": {
            "policy": policy.as_dict(),
            "stopped_for_space": space_stop is not None,
            "detail": (
                None
                if space_stop is None
                else {key: value for key, value in space_stop.items() if key != "ok"}
            ),
        },
        "selection": {
            "basis": summary["selection_basis"],
            "acceptance": summary["acceptance"],
            "best": best,
            "note": summary["selection_note"],
            # Ticket #7：目标、排序依据与约束结果与 basis/acceptance 并列披露。
            "objectives": objectives_block(request.objectives),
            # Ticket #7 AC4：排名、约束与**正式空间精度**三者分别披露。精度结论
            # 仍只由 acceptances 与 ADR-0005 决定，排序不会改写它。
            "precision": {
                "acceptance": summary["acceptance"],
                "basis": summary["selection_basis"],
                "note": summary["selection_note"],
                "affected_by_ranking": False,
            },
            **_objective_selection_block(
                request,
                ordered,
                best_evaluation,
                golden=golden,
                candidates_total=len(candidates),
                candidates_run=len(entries),
            ),
        },
        "summary": summary,
        "golden": None if golden is None else golden.evidence_block(),
        # 父规格要求「保存实际使用的 Golden」：内容摘要之外再记来源文件与指纹。
        "golden_source": golden_provenance(request.golden_path),
        "golden_evidence": golden_evidence(request.golden_path, golden),
        # Ticket #3：整批身份汇总（最坏情况）与逐条块（entries[].identity）。
        "identity": identity_summary,
        "image_path": str(request.image_path) if request.image_path else None,
        "entries": entries,
        "evidence": {
            "dir": str(evidence_dir),
            "json": str(evidence_dir / "sweep.json"),
            "csv": str(evidence_dir / "sweep.csv"),
            "images_dir": (
                str(images_dir)
                if request.include_overlay and image_note is None
                else None
            ),
            # 写入途中故障披露：哪些没写成、哪些写了一半、以及如何恢复。
            "images_error": image_note,
            "owner_error": owner_note,
            # 派生产物（叠加图 / shapes.json）缺失的整批汇总：逐候选的原错误
            # 仍留在 entries[] 里，这里只给出「哪些材料没落地」，便于整批判断。
            "artifacts_status": _artifacts_status(entries, include_overlay=request.include_overlay),
        },
        # AC4：证据按角色分三类，避免把显示图/派生材料当原图引用。
        "artifacts": _evidence_artifacts(
            request,
            evidence_dir,
            entries,
            golden=golden,
            include_overlay=request.include_overlay,
        ),
        "object_name": request.object_name,
        "image_name": request.image_name,
        # 判定门槛随证据一起落盘：调用方可以只用 shapes.json 离线复算。
        "iou_threshold": request.iou_threshold,
        "center_tolerance": request.center_tolerance,
        # T12-4：源文件与输入图在整个 sweep 前后的哈希对照。
        "source_integrity": {
            "before": source_hashes_before,
            "after": source_hashes_after,
            "unchanged": source_hashes_before == source_hashes_after,
            "note": (
                "脚本与显式输入图在 sweep 前后逐一比对 SHA-256；"
                "叠加图只画在图像副本上，不写回原文件"
            ),
        },
        "finished_at": _now(),
    }
    if conflict_error is not None:
        payload["error"] = conflict_error
    # Ticket #10：写盘失败不得抹掉已取得材料——回执照样返回，另附
    # evidence_write 块说明写成了什么、缺了什么、怎么恢复。
    payload["evidence_write"] = _persist_evidence(evidence_dir, payload)
    if not payload["evidence_write"]["complete"]:
        payload["ok"] = False
        payload["error"] = _write_failure_error(payload["evidence_write"])
    payload["evidence"]["csv_sha256"] = _file_sha(evidence_dir / "sweep.csv")
    payload["evidence"]["json_sha256"] = _file_sha(evidence_dir / "sweep.json")
    settled = evidence.mark_settled(evidence_dir, worker_pid=_last_worker_pid(payload))
    if not settled.get("written"):
        # 收尾也写不进去（演示：owner.json 被占用/只读）：证据仍可读，但所有权
        # 停留在 active 或整份缺失，清理侧会保守拒绝——如实告诉调用方。
        payload["evidence"]["settle_error"] = settled.get("error")
    return payload


def _last_worker_pid(payload: Mapping[str, Any]) -> int | None:
    """最后一个候选的 Worker PID：清理前据此核对对象引用是否仍存活（Ticket #10）。

    条目里只留 ``run_dir``，Worker 信息在落盘的 ``run.json`` 里。
    """
    entries = payload.get("entries") or []
    for entry in reversed(entries):
        raw = entry.get("run_dir")
        if not raw:
            continue
        try:
            run = json.loads((Path(raw) / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        value = evidence.worker_pid_from(run)
        if value is not None:
            return value
    return None


class EvidenceWriteError(OSError):
    """证据落盘中途失败；消息里带上是哪个文件、哪一步失败的。"""


def _persist_evidence(evidence_dir: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """写证据并回报逐文件结果；异常不外抛（否则已取得材料会随异常丢失）。

    写失败时**逐个文件**核对：存在且能被完整解析（JSON）或读出表头（CSV）才算
    已写成；写了一半的文件列进 ``truncated``，不混进 ``missing``，也不冒充完整。
    """
    json_path = evidence_dir / "sweep.json"
    csv_path = evidence_dir / "sweep.csv"
    try:
        _write_evidence(evidence_dir, payload)
    except (OSError, EvidenceWriteError) as exc:
        written: list[str] = []
        missing: list[str] = []
        truncated: list[str] = []
        for path in (json_path, csv_path):
            state = _evidence_file_state(path)
            bucket = {"complete": written, "missing": missing, "truncated": truncated}[state]
            bucket.append(str(path))
        return {
            "complete": False,
            "written": written,
            "missing": missing,
            "truncated": truncated,
            "partial": bool(written or truncated),
            "error": f"{type(exc).__name__}: {exc}",
            "recovery": (
                "本次回执仍含全部候选结果，但服务已断开时调用方可能收不到："
                "释放磁盘空间后重跑同一实验即可补齐 sweep.json / sweep.csv；"
                "run 目录里已落盘的 shapes.json / run.json 可离线复算。"
                "缺失与截断文件都不会被伪装成已写出"
            ),
        }
    return {
        "complete": True,
        "written": [str(json_path), str(csv_path)],
        "missing": [],
        "truncated": [],
        "partial": False,
        "error": None,
        "recovery": None,
    }


def _evidence_file_state(path: Path) -> str:
    """单个证据文件的状态：``complete`` / ``truncated`` / ``missing``。"""
    if not path.is_file():
        return "missing"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "truncated"
    if path.suffix == ".json":
        try:
            json.loads(text)
        except ValueError:
            return "truncated"
        return "complete"
    header = text.splitlines()[:1]
    return "complete" if header and "," in header[0] else "truncated"


def _write_failure_error(write: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "code": "evidence_write_failed",
        "kind": "evidence_write_failed",
        "message": (
            f"证据写入失败（已写成 {len(write.get('written') or [])} 个、"
            f"缺失 {len(write.get('missing') or [])} 个、"
            f"截断 {len(write.get('truncated') or [])} 个）: {write.get('error')}"
        ),
        "written": list(write.get("written") or []),
        "missing": list(write.get("missing") or []),
        "truncated": list(write.get("truncated") or []),
        "partial": bool(write.get("partial")),
        "recovery": write.get("recovery"),
    }


def _run_candidate(
    controller: ExperimentController,
    request: SweepRequest,
    parameters: Mapping[str, Any],
    *,
    candidate_index: int,
    golden: Golden | None,
    images_dir: Path | None,
    cancel_event: Any,
    deadline_at: float | None = None,
) -> dict[str, Any]:
    from halcon_mcp.runtime.contract import RunRequest, SampleSpec

    procedure_mode = request.targets_procedure
    constants = dict(request.base_constants)
    constants.update(parameters)
    capture = tuple(dict.fromkeys((*request.capture_iconic, request.object_name, request.image_name)))
    # Ticket #9：本次候选（含其后的几何提取与叠加图）共用同一个绝对截止，
    # 单次超时被压到「剩余总预算」以内；后续子操作继续按同一截止压缩。
    #
    # 这里用 ``_effective_timeout`` 而不是裸 ``_clamp_to_deadline``：预算恰好在此刻
    # 耗尽时裸 clamp 会返回 0，而 ``RunRequest`` 拒绝 ``timeout_seconds <= 0``，
    # 于是「被总截止中止」会被记成 ``rejected`` + ``invalid_request``。下界
    # ``MIN_EFFECTIVE_TIMEOUT_SECONDS`` 保证请求恒为正，控制器按剩余预算再压一次后
    # 立刻超时，条目照常按总截止归因。
    effective_timeout = _effective_timeout(request.timeout_seconds, deadline_at)
    _, remaining = _clamp_to_deadline(request.timeout_seconds, deadline_at)
    try:
        run_request = RunRequest(
            script=request.script,
            # Ticket #6：Procedure 路径下固定输入与 grid 值都作为 Procedure 控制
            # 输入送入（不写隔离副本）；main 路径保持 #6 之前的常量改写语义。
            procedure=request.procedure if procedure_mode else None,
            parameters=request.control_inputs(parameters) if procedure_mode else {},
            iconic_inputs=dict(request.iconic_inputs) if procedure_mode else {},
            constants={} if procedure_mode else constants,
            outputs=request.collected_outputs,
            output_mapping=request.output_mapping.as_dict(),
            # 省略映射的 sweep 也落盘完整映射（compare 要读），但身份要保持「未声明」，
            # 否则历史 compare 会把旧请求当成显式声明、丢掉缺 count 的推导语义。
            mapping_declared=request.mapping_declared,
            sample=SampleSpec(limit=request.sample_limit, mode="items"),
            timeout_seconds=effective_timeout,
            capture_iconic=capture,
            # Ticket #5：M10 捕获的 count 变量同样来自映射，不再写死 CoinCount。
            capture_control=(request.output_mapping.count,),
            # 显式输入图同样进 `inputs[]`，于是每次运行都带输入 SHA-256（T12-4）。
            extra_inputs=tuple(request.input_paths),
            # Ticket #9：绝对截止传给控制器，准备阶段同样消耗总预算。
            deadline_at=deadline_at,
        )
    except Exception as exc:  # 参数非法：也要留在表里，不能让候选凭空消失
        # 字段与正常条目同形：拒绝的候选同样披露本次请求的映射，调用方按统一
        # 形状读表，不必为 rejected 行写分支。
        return {
            "candidate_index": candidate_index,
            "parameters": dict(parameters),
            "status": "rejected",
            "ok": False,
            "error": _error_payload(getattr(exc, "kind", "invalid_request"), str(exc)),
            "verdict": "not_evaluated",
            "count_derived": False,
            "output_truncation": {},
            "output_mapping": request.output_mapping.as_dict(),
            "output_diagnostic": None,
            # 同表字段同形：拒绝的候选同样给出完整的 ``deadline`` 块。值必须是
            # 与正常条目同形的 dict——下游（循环内的截止判断、历史摘要、消费者）
            # 都按 dict 读，给 None 会让它们各自崩一次。
            #
            # 参数非法被拒（这里）与「预算已到」是两回事：按 ``expired=false`` 报。
            # 剩余量按**报告时刻**重算，避免披露派发前的旧值（准备阶段可能已经
            # 把预算吃穿，旧值会让「还剩多少」偏大）。没有总截止时剩余量确实
            # 不存在，报 ``null``（``remaining_source=unknown``），不拿 0.0 冒充
            # 「预算已耗尽」。
            "deadline": _deadline_block(
                configured=request.timeout_seconds,
                effective=effective_timeout,
                remaining=((deadline_at - _clock()) if deadline_at is not None else None),
                expired=False,
            ),
        }
    result = controller.run(run_request, cancel_event=cancel_event)
    entry = _entry_from_run(
        result,
        candidate_index=candidate_index,
        parameters=parameters,
        request=request,
        golden=golden,
    )
    if entry.get("status") == "rejected":
        # 控制器侧拒绝（例如 ``ensure_worker`` 早退）与参数非法是同一种对外形状：
        # 都给出结构化 ``error``，调用方不必为「谁拒的」写分支。原因原样透出，
        # 不因总截止也到了就被改写——截止事实只体现在 ``deadline`` / ``stop``。
        failure = result.get("failure") or {}
        entry["error"] = _error_payload(
            str(failure.get("kind") or "invalid_request"),
            str(failure.get("message") or ""),
        )
    # Ticket #9：总预算到达时正在执行的候选被压到剩余预算后超时——这条事实必须
    # 在条目上可辨（``deadline.kind=total_budget``），否则它和「用户自己设的
    # timeout_seconds 到了」看起来一模一样。
    #
    # 判定用**语义**而不是「墙钟是否已过 deadline」：生效超时真的被总预算压缩过
    # 且本次确实超时，就说明是总预算先到。用墙钟比较会在睡眠恰好结束于
    # deadline 边界时漏判（睡眠时长就是剩余预算，醒来时可能还差几微秒）。
    #
    # 关键：压缩可能发生在**两处**——派发前（本函数算的 ``effective_timeout``），
    # 以及控制器阻塞等待前按绝对截止再算一次（准备阶段的读脚本/哈希/拉起 Worker
    # 都消耗总预算）。只看前者会漏掉「派发时还剩 30s、准备花掉 20s、真正只剩
    # 10s」这一整类：条目会报 ``clamped=false``/``expired=false``，把总截止造成的
    # 中止误记成用户自己的单次超时。因此以**控制器回报的生效值**为准。
    worker_deadline = ((result.get("worker") or {}).get("deadline")) or {}
    dispatch_effective = worker_deadline.get("effective_timeout_seconds")
    # 剩余量同样取控制器**阻塞等待前**的读数：两个字段齐全时同一时刻、同一来源，
    # 才能互相印证。沿用派发前的剩余会与已压缩的生效值对不上（实测出现过
    # 「还剩 20s 却只能跑 0s」）；控制器没给剩余量时宁可报未知，也不拿旧值凑。
    dispatch_remaining = worker_deadline.get("remaining_seconds_before_wait")
    # 两个字段**分别**取：控制器回报的生效值就是它真正用于阻塞等待的那个数，
    # 即使剩余量缺失也照样是已知的压缩结果。要求两者同时存在会把已知值丢掉，
    # 退回派发前的未压缩值，于是「已压到 20s」被报成「clamped=false / 还剩 40s」。
    reported_effective: float | None = None
    reported_remaining: float | None = None
    effective_source = "dispatch"
    if isinstance(dispatch_effective, (int, float)):
        reported_effective = float(dispatch_effective)
        effective_source = "controller"
    if isinstance(dispatch_remaining, (int, float)):
        reported_remaining = float(dispatch_remaining)
    elif reported_effective is not None:
        # 剩余量未知：标成部分回报，剩余按 None 报（不拿派发前的旧值冒充）。
        effective_source = "controller_partial"
    if reported_effective is None:
        # 回落：控制器没回报阻塞等待前的读数（第三方 Controller 实现、或协议扩展）。
        # 只能报派发前的值，因此必须显式标注来源——这组数字**不含**准备阶段的
        # 消耗，不能与控制器回报值当成同一种证据读。不在这里按报告时刻重算：
        # 等待结束时剩余预算本来就已耗尽，重算只会把「被允许跑多久」抹成 0。
        reported_effective = effective_timeout
        reported_remaining = remaining
    clamped = reported_effective < request.timeout_seconds
    deadline_phase: str | None = None
    if deadline_at is not None and clamped and entry.get("status") == "timeout":
        deadline_phase = "candidate_run"
    elif (
        deadline_at is not None
        and clamped
        and entry.get("status") == "rejected"
        and reported_remaining is not None
        and reported_remaining <= 0.0
    ):
        # 启动阶段失败（``ensure_worker`` 早退）时条目没有执行，但控制器回报的
        # 阻塞等待前剩余量已经 <= 0：总预算在准备阶段就花完了。此时保留原启动
        # 失败原因与 ``status="rejected"``（不伪造成 timeout、不谎称杀过树），
        # 只把截止事实如实标出来，阶段归到准备。
        deadline_phase = "preparation"
    entry["deadline"] = _deadline_block(
        configured=request.timeout_seconds,
        # 对外披露的生效值取控制器真正用于阻塞等待的那个数：它才是「这次候选
        # 实际被允许跑多久」，也是超时归因的依据。
        effective=reported_effective,
        remaining=reported_remaining,
        expired=deadline_phase is not None,
        effective_source=effective_source,
    )
    # Ticket #9：**检测时延**必须用控制器给出的等待事件算，不能用
    # ``duration_ms - effective_timeout``——``duration_ms`` 里混着杀进程树与排空
    # stdout/stderr 的时间，减出来的值会把收尾动作算进检测延迟。
    #
    # 事件与 ``deadline_at`` 同在 ``time.monotonic`` 坐标系（真实控制器如此）。
    # 受控时钟的纯逻辑用例不提供这些事件，此时不出现 ``detection`` 块，而不是
    # 拿两套坐标系相减算出一个假数。
    #
    # ``detection`` **只在本次候选真的被总截止中止时出现**：正常跑完的候选也有
    # 等待事件，若照样输出，``wait_ended - deadline_at`` 会是负数（例如 −118578 ms），
    # 消费者按字段名理解就会误读成「检测提前」。未触发时干脆不给这个块。
    timing = ((result.get("worker") or {}).get("timing")) or {}
    wait_ended = timing.get("wait_ended_at_monotonic")
    if (
        deadline_phase is not None
        and deadline_at is not None
        and isinstance(wait_ended, (int, float))
    ):
        # 检测时延只对「截止发生在等待段」有意义。准备阶段（读脚本/哈希/拉起
        # Worker）就已越过截止时，等待段本身几乎为 0，``wait_ended − deadline_at``
        # 量到的是准备超出的那段时间（实测可达 3050 ms），与 250 ms 上限不可比。
        # 这种情形标 ``detection_phase=preparation`` 并把时延置 null，不报一个
        # 看着像违规的假数字；``wait_started_at_monotonic`` 一并给出，消费者可自证。
        wait_started = timing.get("wait_started_at_monotonic")
        started_after_deadline = (
            isinstance(wait_started, (int, float)) and float(wait_started) >= deadline_at
        )
        block: dict[str, Any] = {
            "clock": "time.monotonic",
            "deadline_at_monotonic": round(deadline_at, 3),
            "wait_started_at_monotonic": (
                round(float(wait_started), 3)
                if isinstance(wait_started, (int, float))
                else None
            ),
            "wait_ended_at_monotonic": round(float(wait_ended), 3),
            "detection_phase": "preparation" if started_after_deadline else "wait",
            "detection_latency_ms": (
                None
                if started_after_deadline
                else round((float(wait_ended) - deadline_at) * 1000.0, 3)
            ),
            "wait_elapsed_seconds": timing.get("wait_elapsed_seconds"),
            "post_wait_ms": timing.get("post_wait_ms"),
            "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
            "note": (
                "检测时延 = 等待结束单调时刻 − 绝对截止；不含杀进程树与排空输出"
                "（后者单列 post_wait_ms 与 worker.kill 的时刻）"
            ),
        }
        if started_after_deadline:
            block["note"] = (
                "截止在准备阶段就已越过（wait_started ≥ deadline_at），等待段本身"
                "有时长为 0 的可能；此时不披露检测时延，见 detection_phase"
            )
        entry["deadline"]["detection"] = block
    # 与 ``_entry_from_run`` 同一份参数：R3 之前这里漏传 ``variable_errors``，
    # 同一批变量在条目诊断里有 Worker 原文、在几何比较里却没有。
    entry["_areas"] = list(
        read_output_values(
            result.get("variables") or {},
            request.output_mapping,
            variable_errors=result.get("variable_errors"),
        ).areas
    )

    shapes: list[Shape] = []
    if entry.get("status") == "ok":
        extracted = _extract_shapes(
            controller, request, entry, cancel_event=cancel_event, deadline_at=deadline_at
        )
        if extracted is not None:
            shapes, saved = extracted
            entry["shapes_path"] = saved
            if not saved:
                entry["shapes_save_error"] = (
                    "形状已取到，但 run 目录里的 shapes.json 未能写出："
                    "本次判定有效，离线复算不可用"
                )
            entry["shapes_count"] = len(shapes)
        else:
            entry["shapes_note"] = "未能从 Worker 取到 Region 几何：本次几何比较不可用"
        # Ticket #9：几何阶段跨过总截止时，本候选的「已取得结果」仍保留
        # （执行确实成功），但截止原因必须记在条目上——不能因为
        # ``controller.run`` 当时没超时就报成「正常跑完」。几何取到与否都要判：
        # 子作业可能刚好在截止前返回，而总预算已在它返回时耗尽。
        if deadline_phase is None and _deadline_exhausted(deadline_at):
            deadline_phase = "shape_extraction"
    metrics = _metrics_from_entry(entry, shapes)
    verdict = evaluate_against_golden(
        metrics,
        golden,
        iou_threshold=request.iou_threshold,
        center_tolerance=request.center_tolerance,
        source_image_path=request.image_path,
    )
    entry["verdict"] = verdict.verdict
    entry["verdict_reason"] = verdict.reason
    entry["acceptance"] = verdict.acceptance
    entry["golden_purpose"] = verdict.golden_purpose
    entry["image_identity"] = verdict.image_identity
    if verdict.identity is not None:
        entry["identity"] = verdict.identity.as_dict()
    if verdict.missing_review_fields:
        entry["missing_review_fields"] = list(verdict.missing_review_fields)
    # R3：裁剪角色在条目上同样恒存在（无裁剪时为 []），与 ``output_truncation``
    # （含上限/实际/应有长度）分开——前者是判定结论，后者是预算事实。
    entry["truncated_roles"] = list(verdict.truncated_roles)
    entry["geometry"] = verdict.as_dict(detail=True).get("geometry")
    entry["golden_count"] = verdict.golden_count
    entry["count_delta"] = (
        None
        if verdict.count is None or verdict.golden_count is None
        else verdict.count - verdict.golden_count
    )
    entry["selection_basis"] = verdict.selection_basis
    entry.pop("_areas", None)

    if images_dir is not None and shapes and entry.get("status") == "ok":
        overlay = _render_overlay(
            controller, request, entry, shapes=shapes, verdict=verdict,
            images_dir=images_dir, cancel_event=cancel_event, deadline_at=deadline_at,
        )
        if overlay is not None:
            entry["overlay"] = overlay
        # Ticket #9：叠加图阶段跨过总截止同样要记在条目上（它是最后一个子操作）。
        if deadline_phase is None and _deadline_exhausted(deadline_at):
            deadline_phase = "overlay"
    # 截止发生在子操作阶段时，把阶段与结论写回条目：``expired`` 仍为真，
    # ``phase`` 说明是执行、几何还是叠加图阶段到达的。
    if deadline_phase is not None:
        entry["deadline"]["expired"] = True
        entry["deadline"]["phase"] = deadline_phase
    return entry


def _extract_shapes(
    controller: ExperimentController,
    request: SweepRequest,
    entry: Mapping[str, Any],
    *,
    cancel_event: Any,
    deadline_at: float | None = None,
) -> tuple[list[Shape], str] | None:
    run_id = str(entry.get("run_id") or "")
    if not run_id:
        return None
    # Ticket #9：几何提取同样受**同一个**绝对截止约束——它不重新获得一份完整预算。
    # 截止已耗尽时不必再派作业：直接返回 None，由调用方把阶段记成
    # ``shape_extraction``，避免把「预算耗尽」误报成子作业失败。
    if _deadline_exhausted(deadline_at):
        return None
    effective_timeout = _effective_timeout(request.timeout_seconds, deadline_at)
    payload = controller.experiment(
        "shapes",
        {"object_name": request.object_name, "image_name": request.image_name},
        run_id=run_id,
        timeout_seconds=effective_timeout,
        cancel_event=cancel_event,
        # Ticket #9：绝对截止一并传给子作业。只传压缩后的超时不够——控制器在
        # 真正阻塞等待前还有准备（写 job.json、``ensure_worker``），那段时间同样
        # 应当计入总预算，否则子操作会各自重新获得一份完整预算。
        deadline_at=deadline_at,
    )
    if not payload.get("ok"):
        return None
    raw_shapes = list(payload.get("shapes") or ())
    shapes = shapes_from_payload(raw_shapes)
    raw_run_dir = str(entry.get("run_dir") or "")
    run_dir = Path(raw_run_dir)
    saved = ""
    # 空 run_dir 表示受控控制器/单元测试没有真实运行目录：Path("") 会解析成 CWD，
    # 落盘会把 shapes.json 写到工作树根，这里必须显式排除。
    if raw_run_dir and run_dir.is_dir():
        path = run_dir / "shapes.json"
        try:
            path.write_text(
                json.dumps(
                    {
                        "run_id": run_id,
                        "object_name": request.object_name,
                        "count": len(shapes),
                        "shapes": raw_shapes,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
            saved = str(path)
        except OSError:
            # 形状已从 Worker 拿到：落盘失败只影响后续离线复算，不能因此
            # 取消整批、丢掉本候选的结果（Ticket #10 AC5）。
            saved = ""
    return shapes, saved


def _render_overlay(
    controller: ExperimentController,
    request: SweepRequest,
    entry: Mapping[str, Any],
    *,
    shapes: Sequence[Shape],
    verdict: Verdict,
    images_dir: Path,
    cancel_event: Any,
    deadline_at: float | None = None,
) -> dict[str, Any] | None:
    geometry = (verdict.as_dict(detail=True).get("geometry") or {}) if verdict.diff else {}
    highlight = {
        "false_positive_indices": [
            item.get("index") for item in geometry.get("false_positive") or ()
        ],
        "missed_golden_indices": [
            item.get("index") for item in geometry.get("missed") or ()
        ],
        "shifted_predicted_indices": [
            item.get("index") for item in geometry.get("shifted") or ()
        ],
    }
    filename = f"candidate_{int(entry.get('candidate_index') or 0):02d}.png"
    golden_shapes: list[dict[str, Any]] = []
    if verdict.diff is not None:
        golden_shapes = [
            shape.as_dict(include_runs=True) for shape in _golden_shapes_for_overlay(request)
        ]
    # Ticket #9：叠加图是证据材料，不是判定前提——截止到达后它同样被压缩预算，
    # 失败只影响图片、不影响已取得的几何与判定。
    if _deadline_exhausted(deadline_at):
        # ``error.kind`` 只用既有词表：总截止造成的中止就是一次 timeout，
        # 「哪类预算先到」看条目级 ``deadline.kind/budget``，不在这里另造取值。
        return {"error": {"kind": "timeout", "message": "总时间预算已耗尽"},
                "skipped": DEADLINE_KIND_TOTAL_BUDGET,
                "note": "叠加图未生成；几何结果仍有效"}
    effective_timeout = _effective_timeout(request.timeout_seconds, deadline_at)
    payload = controller.experiment(
        "overlay",
        {
            "object_name": request.object_name,
            "image_name": request.image_name,
            "filename": filename,
            "golden_shapes": golden_shapes,
            "highlight": highlight,
        },
        run_id=str(entry.get("run_id") or ""),
        timeout_seconds=effective_timeout,
        cancel_event=cancel_event,
        deadline_at=deadline_at,
    )
    if not payload.get("ok"):
        return {"error": payload.get("error"), "note": "叠加图生成失败；几何结果仍有效"}
    source = Path(str(payload.get("path") or ""))
    target = images_dir / filename
    if source.is_file():
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            # 图拷不出来不影响几何判定；回执明确「图缺失、几何有效」。
            return {
                "error": f"{type(exc).__name__}: {exc}",
                "note": "叠加图未能写入证据目录（几何结果仍有效）",
                "job_path": str(source),
                "missing": str(target),
            }
        payload["path"] = str(target)
        payload["job_path"] = str(source)
    return payload


def _artifacts_status(
    entries: list[dict[str, Any]], *, include_overlay: bool
) -> dict[str, Any]:
    """派生产物的整批状态：写成了多少、缺了什么、被截断了什么。

    「写入途中失败」时单条候选的 ``shapes_save_error`` / ``overlay.error`` 已经
    表示原因，但整批回执还需要一眼看出**材料缺多少**：用户据此决定是重跑还是
    就地补救。这里只做汇总，不改写逐候选的原错误。
    """
    written: list[str] = []
    missing: list[dict[str, Any]] = []
    truncated: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        run_id = str(entry.get("run_id") or f"#{index}")
        if entry.get("status") == "ok":
            if entry.get("shapes_path"):
                written.append(f"{run_id}:shapes.json")
            elif entry.get("shapes_count") is not None:
                truncated.append(
                    {
                        "run_id": run_id,
                        "artifact": "shapes.json",
                        "error": entry.get("shapes_save_error"),
                        "note": "几何已取得并参与判定，只是没能落盘",
                    }
                )
            elif include_overlay:
                missing.append(
                    {
                        "run_id": run_id,
                        "artifact": "shapes.json",
                        "error": None,
                        "note": str(entry.get("shapes_note") or "未取到 Region 几何"),
                    }
                )
        if not include_overlay:
            continue
        overlay = entry.get("overlay") or {}
        if overlay.get("path"):
            written.append(f"{run_id}:overlay.png")
        elif overlay.get("missing") or overlay.get("error"):
            missing.append(
                {
                    "run_id": run_id,
                    "artifact": "overlay.png",
                    "error": overlay.get("error"),
                    "missing": overlay.get("missing"),
                    "job_path": overlay.get("job_path"),
                    "note": overlay.get("note"),
                }
            )
    return {
        "written": written,
        "missing": missing,
        "truncated": truncated,
        "complete": not missing and not truncated,
        "recovery": (
            None
            if not missing and not truncated
            else "几何与判定结果仍有效；缺失的派生材料可重跑对应候选补齐，"
            "或从回执里的 job_path 另行取回"
        ),
    }


def _golden_shapes_for_overlay(request: SweepRequest) -> tuple[Shape, ...]:
    """取本次请求的 Golden 形状（供叠加图绘制）；没有 Golden 时返回空元组。"""
    golden = resolve_golden(request)
    return golden.shapes if golden is not None else ()


def _sweep_metric_reader(entry: Mapping[str, Any], golden: Golden | None) -> Any:
    """把一次候选的已披露字段映射成 ``objectives`` 的目标读取器。

    Golden 类指标只在**本次确实做过空间比较**（``entry["geometry"]`` 存在）时
    才有值；没有 Golden 或几何不可用时一律 ``non_applicable``，不拿 0 冒充。
    """
    geometry = entry.get("geometry") or {}
    counts = geometry.get("counts") or {}

    def read(metric: str) -> tuple[Any, str | None]:
        if metric in ("count", "area_min", "area_max", "area_mean"):
            return entry.get(metric), None
        if golden is None or not counts:
            return None, KIND_NON_APPLICABLE
        if metric in ("matched", "missed", "merged", "split", "shifted", "false_positive"):
            return counts.get(metric), None
        if metric == "error_count":
            return geometry.get("error_count"), None
        return geometry.get(metric), None

    return read


def _metric_at(item: CandidateEvaluation, position: int) -> Mapping[str, Any] | None:
    """第 ``position`` 个目标的求值结果（``per_metric`` 与 objectives 同序同长）。"""
    return item.per_metric[position] if position < len(item.per_metric) else None


def _constraint_block(
    ordered: Sequence[CandidateEvaluation], objectives: Sequence[Objective]
) -> list[dict[str, Any]]:
    """把逐目标的 ``met`` 汇总成约束结果：只描述达标与否，不参与排序。

    同一 metric 可以以不同阈值声明多次，``per_metric`` 按目标顺序逐项对应，
    因此汇总必须按**目标出现位置**取第 ``position`` 项，不能按 metric 名查找
    （那样两次声明都会落到第一条，后一条阈值形同虚设）。
    """
    result: list[dict[str, Any]] = []
    for position, objective in enumerate(objectives):
        if objective.threshold is None:
            continue
        passed = [
            item.index
            for item in ordered
            if (metric := _metric_at(item, position)) is not None and metric.get("met") is True
        ]
        failed = [
            item.index
            for item in ordered
            if (metric := _metric_at(item, position)) is not None and metric.get("met") is False
        ]
        unmet_kinds = sorted(
            {
                str(metric.get("kind"))
                for item in ordered
                if (metric := _metric_at(item, position)) is not None
                and metric.get("kind") != KIND_VALUE
            }
        )
        result.append(
            {
                "metric": objective.metric,
                "direction": objective.direction,
                "threshold": objective.threshold,
                "satisfied_by": passed,
                "violated_by": failed,
                "not_evaluated_kinds": unmet_kinds,
            }
        )
    return result


_OBJECTIVE_PRECISION_NOTE = (
    "排序领先只说明按声明目标比较的候选次序，不构成正式空间精度结论；"
    "正式精度仍以 Golden 身份、人工审核证据与逐对象空间判定为准"
)


def _objective_selection_block(
    request: SweepRequest,
    ordered: Sequence[CandidateEvaluation],
    best_evaluation: CandidateEvaluation | None,
    *,
    golden: Golden | None,
    candidates_total: int,
    candidates_run: int,
) -> dict[str, Any]:
    """``selection`` 里属于 Ticket #7 的部分；legacy 请求只给空排序 + 说明。"""
    if not request.objectives:
        return {
            "ranking": [],
            "ranking_basis": None,
            "constraints": [],
            "objective_precision_note": _OBJECTIVE_PRECISION_NOTE,
        }
    ranking = ranking_block(
        ordered,
        best=best_evaluation,
        tie_break="candidate_index 升序",
        ranking_basis=ranking_basis("candidate_index 升序"),
    )
    if best_evaluation is None:
        ranking["best_note"] = "所有已运行候选在至少一个已声明目标上无效，没有可排序的最优候选"
    return {
        **ranking,
        "constraints": _constraint_block(ordered, request.objectives),
        "objective_coverage": _coverage_block(
            request,
            golden_available=golden is not None,
            candidates_total=candidates_total,
            candidates_run=candidates_run,
        ),
        "objective_precision_note": _OBJECTIVE_PRECISION_NOTE,
    }


def ranking_basis(tie_break: str) -> str:
    """两入口共用的排序规则说明；只有「全部相等时」的兜底下标不同。"""
    return (
        "按 objectives 声明顺序逐项比较目标值（maximize 取大、minimize 取小），"
        f"前一项相等才比较下一项；全部相等时按{tie_break}。"
        "阈值只产出 constraints 结果，不改变排序。"
    )


def _coverage_block(
    request: SweepRequest | CompareRequest,
    *,
    golden_available: bool,
    candidates_total: int,
    candidates_run: int,
) -> dict[str, Any]:
    """预算裁剪与指标可适用性：未运行候选不进入排序，必须显式报告（两入口共用）。"""
    unrun = candidates_total - candidates_run
    return {
        "declared": len(request.objectives),
        "golden_metrics": sorted(
            {o.metric for o in request.objectives if o.metric in GOLDEN_METRICS}
        ),
        "golden_available": golden_available,
        "candidates_total": candidates_total,
        "candidates_run": candidates_run,
        "candidates_not_run": unrun,
        "note": (
            "未运行的候选（预算/提前结束）不进入排序；裁剪事实见 budget 与 stop_reason"
            if unrun
            else "全部候选均已运行"
        ),
    }


def _objective_summary_note(request: SweepRequest, best: Mapping[str, Any] | None) -> str:
    """声明 objectives 时，整体说明必须与排序结论一致，不得再声称「不选最优」。"""
    if not request.objectives:
        return ""
    if best is None:
        return "已按声明 objectives 排序，但没有有效候选可选为最优。"
    return (
        "已按声明 objectives 的字典序选出最优候选 "
        f"（candidate_index={best.get('candidate_index')}）；"
        "该排名不构成正式空间精度结论。"
    )


def _summarize(
    entries: Sequence[Mapping[str, Any]],
    golden: Golden | None,
    best: Mapping[str, Any] | None,
    request: SweepRequest | None = None,
) -> dict[str, Any]:
    passing = [entry for entry in entries if entry.get("verdict") == "pass"]
    statuses: dict[str, int] = {}
    for entry in entries:
        status = str(entry.get("status") or "unknown")
        statuses[status] = statuses.get(status, 0) + 1
    basis, acceptance, note = _selection_story(
        golden,
        [str(entry.get("acceptance") or "") for entry in entries],
        objectives_declared=bool(request is not None and request.objectives),
    )
    objective_note = (
        _objective_summary_note(request, best) if request is not None else ""
    )
    return {
        "selection_basis": basis,
        "acceptance": acceptance,
        "selection_note": note,
        # Ticket #7：声明 objectives 时给出与排序结论一致的整体说明（空串 = legacy）。
        "objective_note": objective_note,
        "runs": len(entries),
        "passing_candidates": len(passing),
        "status_counts": statuses,
        "best_candidate_index": (best or {}).get("candidate_index"),
        "best_parameters": (best or {}).get("parameters"),
        "best_count": (best or {}).get("count"),
        "best_verdict": (best or {}).get("verdict"),
        "best_run_id": (best or {}).get("run_id"),
        "count_same_but_geometry_failed": [
            entry.get("candidate_index")
            for entry in entries
            if entry.get("verdict") == "geometry_failed"
            and entry.get("count") is not None
            and golden is not None
            and entry.get("count") == len(golden.shapes)
        ],
        # 探索模式下判定不会升级为 geometry_failed，但「数量差」仍要披露：
        # 只披露事实，不提供最优声明（T12-1 的 5 → 16 过程可见）。
        "count_mismatched_candidates": [
            {
                "candidate_index": entry.get("candidate_index"),
                "count": entry.get("count"),
                "golden_count": entry.get("golden_count"),
                "count_delta": entry.get("count_delta"),
            }
            for entry in entries
            if entry.get("count_delta") not in (None, 0)
        ],
    }


def _selection_story(
    golden: Golden | None,
    entry_acceptances: Sequence[str] = (),
    *,
    objectives_declared: bool = False,
) -> tuple[str, str, str]:
    """按 Golden 的用途与审核证据给出「依据 / 结论性质 / 说明」三件套。

    Ticket #2 要求候选、机制测试、正式审核三种用途分别披露；旧的
    「verified 即 golden 依据」把机制测试与正式验收混成一件事。

    分支顺序与 ``evaluate_against_golden`` 保持一致，避免回执在整体结论上
    比逐条判定更宽松。``entry_acceptances`` 传入逐条判定结果，用于把**条目层
    已发生的降级**（图像身份缺失/冲突）如实反映到整体结论：Golden 自己证据
    齐全，不代表本次运行真的能在同一张原图上完成比较。
    """
    if golden is None:
        # 声明了 objectives 时不能再说「不声称某个参数最优」：回执确实按目标
        # 给出了最优，只是这个最优不构成正式精度（Ticket #7）。
        return (
            SELECTION_EXPLORATION,
            ACCEPTANCE_EXPLORATION,
            (
                "未提供独立 Golden：已按声明 objectives 给出候选排序与最优，"
                "但排序领先不构成精度验收。"
                if objectives_declared
                else "未提供独立 Golden：只在预算内枚举候选并回放真实指标，"
                "不声称某个参数最优，也不构成精度验收。"
            ),
        )
    if not golden.verified:
        return (
            SELECTION_EXPLORATION,
            ACCEPTANCE_EXPLORATION,
            "Golden 未标记 verified：已给出空间比较，但只能作为探索依据；"
            "独立审核后重跑才能作为精度验收。",
        )
    if golden.purpose == GOLDEN_PURPOSE_MECHANISM:
        return (
            SELECTION_GOLDEN,
            ACCEPTANCE_MECHANISM,
            "机制测试用途的 Golden：结论只验证判定逻辑本身，不构成人工精度验收；"
            "排序按「通过空间判定 → matched 多 → 差异少 → min/mean IoU 高」。",
        )
    missing = golden.missing_review_fields
    if missing:
        return (
            SELECTION_UNVERIFIED,
            ACCEPTANCE_UNVERIFIED,
            "Golden 标了 verified=true 但审核证据不完整（缺 "
            + "、".join(f"review.{name}" for name in missing)
            + "）：只披露空间比较，结论为 UNVERIFIED。",
        )
    if golden.purpose == GOLDEN_PURPOSE_CANDIDATE:
        return (
            SELECTION_EXPLORATION,
            ACCEPTANCE_EXPLORATION,
            "Golden 的 purpose=candidate 表示只用于探索：即使带审核证据也不构成"
            "精度验收；需要正式结论时把 purpose 声明为 formal_review 并补齐记录。",
        )
    if not entry_acceptances:
        return (
            SELECTION_EXPLORATION,
            ACCEPTANCE_EXPLORATION,
            "没有任何可比对的运行结果：只有 Golden 本身，不构成精度验收。",
        )
    if ACCEPTANCE_UNVERIFIED in entry_acceptances:
        return (
            SELECTION_UNVERIFIED,
            ACCEPTANCE_UNVERIFIED,
            "Golden 的审核证据齐全，但本次运行无法确认与 Golden 是同一张原图"
            "（缺图像身份或来源冲突）：空间比较仍保留，结论为 UNVERIFIED。",
        )
    if ACCEPTANCE_PRECISION in entry_acceptances:
        return (
            SELECTION_GOLDEN,
            ACCEPTANCE_PRECISION,
            "最优候选按「通过空间判定 → matched 多 → 差异少 → min/mean IoU 高」"
            "排序；数量相同但空间不符的候选不会胜出。",
        )
    return (
        SELECTION_EXPLORATION,
        ACCEPTANCE_EXPLORATION,
        "Golden 的审核证据齐全，但没有候选取得可比较的几何结果"
        "（失败/超时/无 Region）：整批只作探索，不构成精度验收。",
    )


def _evidence_artifacts(
    request: SweepRequest,
    evidence_dir: Path,
    entries: Sequence[Mapping[str, Any]],
    *,
    golden: Golden | None,
    include_overlay: bool,
) -> dict[str, Any]:
    """证据清单：明确区分**原图 / 显示图 / 派生材料**（Ticket #3 AC4）。

    三类混在一起时，报告很容易把叠加图当成「原图」引用（#2 报告里已经出现过一次
    把输入图指纹当成 Golden 文件指纹的混淆）。这里按角色登记：

    ``originals`` —— 只读输入：脚本、运行实际读入的原图（带指纹）；Golden 文件。
    ``display``   —— 给人看的呈现图（叠加图），可能带缩放/标注，不能当原图用。
    ``derived``   —— 由本次运行计算出来的材料：sweep.json / sweep.csv / shapes.json。
    """
    originals: list[dict[str, Any]] = [
        {
            "role": "script",
            "path": str(request.script),
            "sha256": _file_sha(request.script),
        }
    ]
    seen_paths: set[str] = {_evidence_key(str(request.script))}
    for item in request.input_paths:
        key = str(item)
        if _evidence_key(key) in seen_paths:
            continue
        seen_paths.add(_evidence_key(key))
        originals.append(
            {
                "role": "declared_input",
                "path": key,
                "sha256": _file_sha(item),
                "source": INPUT_SOURCE_DECLARED,
            }
        )
    source_image = request.image_path
    # 运行里实际观测到的指纹/来源可作兜底：证据可能在不含原图的机器上复算
    # （例如 CI），此时磁盘哈希取不到，仍应保留「本次运行认作原图的那份指纹」。
    # 索引按归一化路径建：``request.image_path`` 只 expanduser，``input_images``
    # 里是 Worker 解析过的绝对路径，直接比字符串会全部匹配不上。
    observed = _observed_index(entries)
    if source_image is not None:
        key = str(source_image)
        disk_sha = _file_sha(source_image)
        seen = observed.get(_evidence_key(key)) or {}
        if _evidence_key(key) not in seen_paths:
            seen_paths.add(_evidence_key(key))
            originals.append(
                {
                    "role": "source_image",
                    "path": key,
                    "sha256": disk_sha or seen.get("sha256"),
                    "sha256_source": "disk" if disk_sha else "run_inputs",
                    "source": seen.get("source") or INPUT_SOURCE_DECLARED,
                }
            )
        else:
            # 该路径已被 input_paths / run_inputs 登记过：升级成 source_image 的同时
            # 必须回填真实的指纹与来源，否则「已读取的原图」会保留 declared 标签。
            for original in originals:
                if _evidence_key(original["path"]) != _evidence_key(key):
                    continue
                original["role"] = "source_image"
                if disk_sha:
                    original["sha256"] = disk_sha
                    original["sha256_source"] = "disk"
                elif original.get("sha256"):
                    original["sha256_source"] = "run_inputs"
                if seen.get("sha256") and not original.get("sha256"):
                    original["sha256"] = seen["sha256"]
                    original["sha256_source"] = "run_inputs"
                if seen.get("source"):
                    original["source"] = seen["source"]
    # 运行实际读入的每个输入（含脚本字面量发现项）：一律按原图角色登记。
    for entry in entries:
        for observation in entry.get("input_images") or ():
            key = str(observation.get("path") or "")
            if not key or _evidence_key(key) in seen_paths:
                continue
            seen_paths.add(_evidence_key(key))
            originals.append(
                {
                    "role": "run_input",
                    "path": key,
                    "sha256": observation.get("sha256"),
                    "source": observation.get("source"),
                }
            )
    if golden is not None and golden.source_image_path:
        key = golden.source_image_path
        if _evidence_key(key) not in seen_paths:
            seen_paths.add(_evidence_key(key))
            originals.append(
                {
                    "role": "golden_source_image",
                    "path": key,
                    "sha256": golden.source_image_sha256,
                }
            )
    if request.golden_path is not None:
        originals.append(
            {
                "role": "golden_file",
                "path": str(request.golden_path),
                "sha256": _file_sha(request.golden_path),
            }
        )

    display: list[dict[str, Any]] = []
    if include_overlay:
        for entry in entries:
            overlay = entry.get("overlay") or {}
            path = overlay.get("path")
            if not path:
                continue
            display.append(
                {
                    "role": "overlay",
                    "candidate_index": entry.get("candidate_index"),
                    "path": str(path),
                    "sha256": _file_sha(Path(str(path))),
                    "note": "叠加图只画在副本上，不是原图；不得作为原图指纹引用",
                }
            )

    derived: list[dict[str, Any]] = [
        {"role": "sweep_json", "path": str(evidence_dir / "sweep.json")},
        {"role": "sweep_csv", "path": str(evidence_dir / "sweep.csv")},
    ]
    for entry in entries:
        if not entry.get("shapes_path"):
            continue
        derived.append(
            {
                "role": "shapes_json",
                "candidate_index": entry.get("candidate_index"),
                "path": str(entry["shapes_path"]),
            }
        )
    return {"originals": originals, "display": display, "derived": derived}


def _evidence_key(value: str) -> str:
    """证据清单里比较路径用的键（归一化，不要求文件存在）。"""
    import os

    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(os.path.expanduser(text))))
    except OSError:
        return os.path.normcase(text)


def _observed_index(
    entries: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """把全部 ``input_images`` 观测项按归一化路径汇总成一份索引。

    同一路径可能在多个候选里出现（来源相同），保留第一条即可；这份索引专供
    证据清单做「磁盘哈希缺失时的兜底指纹」与来源披露，不参与身份判定。
    """
    index: dict[str, dict[str, Any]] = {}
    for entry in entries:
        for item in entry.get("input_images") or ():
            key = _evidence_key(str(item.get("path") or ""))
            if not key or key in index:
                continue
            index[key] = {
                "sha256": item.get("sha256"),
                "source": item.get("source"),
            }
    return index


def _compare_evidence_artifacts(
    request: CompareRequest,
    loaded: Sequence[Mapping[str, Any]],
    *,
    golden: Golden | None,
    compare_path: Path | None = None,
) -> dict[str, Any]:
    """``compare_runs`` 的证据分类（Ticket #3 AC4，与 sweep 同一口径）。

    compare 不执行脚本、也不产叠加图，因此 ``display`` 为空；``originals`` 记录
    「本次比较用到的只读输入」（显式声明的来源原图、各 run 的输入图、Golden
    文件）；``derived`` 只登记**确实存在**的产物：落盘回执（给出 ``evidence_dir``
    时才有）与各 run 磁盘上的 ``shapes.json``（``worker_live`` 几何没有磁盘文件，
    不虚构路径）。
    """
    originals: list[dict[str, Any]] = []
    seen: set[str] = set()
    # run 观测索引要在 source_image 之前建好：显式声明的原图如果正是某个 run
    # 实际读过的输入，证据必须给出**执行来源与执行指纹**，而不是退回 declared。
    observed = _observed_index(loaded)
    if request.image_path is not None:
        key = str(request.image_path)
        hit = observed.get(_evidence_key(key)) or {}
        seen.add(_evidence_key(key))
        entry: dict[str, Any] = {
            "role": "source_image",
            "path": key,
            # 执行指纹优先（run 记录里那次运行实际读到的内容）；没有观测记录时
            # 才用磁盘当前内容，并用 sha256_source 讲清来源。
            "sha256": hit.get("sha256") or _file_sha(request.image_path),
            "sha256_source": "run_inputs" if hit.get("sha256") else "disk",
            "source": hit.get("source") or INPUT_SOURCE_DECLARED,
        }
        disk_sha = _file_sha(request.image_path)
        if disk_sha and hit.get("sha256") and disk_sha != hit["sha256"]:
            # 磁盘当前内容与执行时读到的不一致：单独留一个字段，不覆盖执行指纹。
            entry["disk_sha256"] = disk_sha
            entry["note"] = (
                "磁盘当前内容与运行记录里的执行指纹不同：sha256 是执行时读到的那份，"
                "disk_sha256 是当前磁盘内容"
            )
        originals.append(entry)
    for item in loaded:
        for raw in item.get("input_images") or ():
            key = _evidence_key(str(raw.get("path") or ""))
            if not key or key in seen:
                continue
            seen.add(key)
            originals.append(
                {
                    "role": "run_input",
                    "path": str(raw.get("path") or ""),
                    "sha256": raw.get("sha256"),
                    "source": raw.get("source"),
                }
            )
    if golden is not None and golden.source_image_path:
        key = golden.source_image_path
        if _evidence_key(key) not in seen:
            seen.add(_evidence_key(key))
            originals.append(
                {
                    "role": "golden_source_image",
                    "path": key,
                    "sha256": golden.source_image_sha256,
                }
            )
    if request.golden_path is not None:
        originals.append(
            {
                "role": "golden_file",
                "path": str(request.golden_path),
                "sha256": _file_sha(request.golden_path),
            }
        )
    derived: list[dict[str, Any]] = []
    if compare_path is not None:
        derived.append(
            {
                "role": "compare_json",
                "path": str(compare_path),
                # 这份文件正在写，自身摘要无法在内容确定前算出，保持 null；
                # 文件的实际 SHA-256 由外部字段 ``evidence.sha256`` 回传。
                "sha256": None,
                "note": "本文件自身的摘要见 evidence.sha256（写盘后回传）",
            }
        )
    for item in loaded:
        # 只登记磁盘上真的存在的那份；worker_live 抽取的几何没有落盘文件。
        if str(item.get("geometry_source") or "") != "shapes.json":
            continue
        shapes_path = Path(str(item.get("run_dir") or "")) / "shapes.json"
        if not shapes_path.is_file():
            continue
        derived.append(
            {
                "role": "shapes_json",
                "run_id": item.get("run_id"),
                "path": str(shapes_path),
                "sha256": _file_sha(shapes_path),
            }
        )
    return {"originals": originals, "display": [], "derived": derived}


def identity_conflict_error(identity: Mapping[str, Any]) -> dict[str, Any] | None:
    """整批身份冲突时的顶层错误块（Ticket #3 AC3 / ADR-0005 决策 4）。

    裁决：冲突必须让回执**明确拒绝**，与同票的 ``golden_source_replaced``
    保持同一套 ``ok=false`` 语义；但拒绝**不倒掉历史**——``entries`` /
    ``verdicts``、``identity`` 与落盘证据照常返回，调用方能看见到底哪一条冲突。
    """
    status = str(identity.get("status") or "")
    if status != IDENTITY_CONFLICT:
        return None
    errors = list(identity.get("errors") or ())
    first = errors[0] if errors else {}
    return {
        "code": str(first.get("code") or "image_identity_conflict"),
        "kind": str(first.get("kind") or first.get("code") or "image_identity_conflict"),
        "message": (
            "本次运行的原图与 Golden 声明的来源原图不一致：几何可能碰巧匹配，"
            f"但这不是同一张图的精度结论。共 {len(errors)} 条冲突，"
            "详见 identity.errors / entries[].identity 与落盘证据。"
        ),
        "field": first.get("field"),
        "expected": first.get("expected"),
        "actual": first.get("actual"),
        "expected_path": first.get("expected_path"),
        "actual_path": first.get("actual_path"),
        "conflict_entries": len(errors),
        "errors": errors,
    }


def _evidence_dir(request: SweepRequest, sweep_id: str) -> Path:
    if request.evidence_dir is not None:
        return Path(request.evidence_dir).expanduser().resolve() / sweep_id
    return (Path.cwd() / "tmp" / "m12-sweep").resolve() / sweep_id


def _schedule_policy() -> evidence.EvidencePolicy:
    """sweep 调度使用的空间策略：环境变量优先，最后默认 256 MiB。

    公开 MCP 契约不新增阈值参数（协调者裁决「无额外 ratio」）：MCP 侧只能通过
    ``HALCON_MCP_MIN_FREE_BYTES`` 调整；CLI 的 ``--min-free-bytes`` 只作用于
    ``runtime evidence status``。
    """
    return evidence.resolve_policy()


def _space_refusal(sweep_id: str, shortage: Mapping[str, Any]) -> dict[str, Any]:
    """空间不足的拒绝回执：与正常 sweep 同形（有 sweep_id/status），但不落盘。"""
    return {
        "ok": False,
        "schema_version": SWEEP_SCHEMA_VERSION,
        "sweep_id": sweep_id,
        "status": "rejected",
        "candidates_total": 0,
        "candidates_run": 0,
        "candidates_not_run": [],
        "stopped_early": True,
        "stop_reason": "磁盘余量不足，未启动任何候选",
        "entries": [],
        "evidence": {"dir": None, "json": None, "csv": None, "written": False},
        "error": {key: value for key, value in shortage.items() if key != "ok"},
        "note": "被拒绝的实验不产生证据目录；既有证据保持可读",
        "finished_at": _now(),
    }


def _sweep_id(name: str | None) -> str:
    import uuid

    stamp = time.strftime("%Y%m%dT%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    cleaned = "".join(char for char in (name or "sweep") if char.isalnum() or char in "-_")
    return f"sweep_{cleaned or 'sweep'}_{stamp}_{suffix}"


def _write_evidence(evidence_dir: Path, payload: Mapping[str, Any]) -> None:
    """先写临时文件再原子替换：中途失败不会留下截断的 sweep.json / sweep.csv。"""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    targets = {
        evidence_dir / "sweep.json": (
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            "utf-8",
        ),
        # utf-8-sig：Excel 直接打开中文/千分位不会乱码；字节口径由 sha256 固定。
        evidence_dir / "sweep.csv": (entries_to_csv(payload.get("entries") or ()), "utf-8-sig"),
    }
    for target, (text, encoding) in targets.items():
        # 临时文件必须留在 try 内：硬盘写满时 write_text 本身就会抛 OSError，
        # 那正是「中途写入故障」最真实的形态。
        temporary = target.with_suffix(target.suffix + ".tmp")
        try:
            temporary.write_text(text, encoding=encoding, newline="")
            os.replace(temporary, target)
        except OSError as exc:
            # 半截临时文件不留：它带着 .tmp 后缀，既不是证据也不该被当成证据。
            with contextlib.suppress(OSError):
                temporary.unlink()
            raise EvidenceWriteError(
                f"{target.name}: {type(exc).__name__}: {exc}"
            ) from exc


def _file_sha(path: Path) -> str | None:
    import hashlib

    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash_paths(paths: Sequence[Path]) -> dict[str, str | None]:
    """按绝对路径记录 SHA-256（去重、保持顺序）；读不到时值为 ``None``。"""
    result: dict[str, str | None] = {}
    for path in paths:
        try:
            key = str(Path(path).resolve())
        except OSError:
            key = str(path)
        result.setdefault(key, _file_sha(Path(path)))
    return result


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# compare_runs
# ---------------------------------------------------------------------------


@dataclass
class CompareRequest:
    """``compare_runs`` 的请求：至少两个 run，可选独立 Golden。"""

    run_ids: tuple[str, ...]
    golden: Golden | None = None
    golden_path: Path | None = None
    iou_threshold: float = 0.5
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE
    object_name: str = "SelectedRegions"
    image_name: str = "Image"
    timeout_seconds: float = DEFAULT_TIMEOUT_PER_RUN
    evidence_dir: Path | None = None
    # Ticket #3：与 sweep 同一语义——显式声明哪张输入图是 Golden 的来源原图。
    image_path: Path | None = None
    # Ticket #7：与 sweep 同一份目标契约；排序稳定序号按**输入 run 顺序**。
    objectives: tuple[Objective, ...] = ()


def _compare_metric_reader(item: Mapping[str, Any], verdict: Mapping[str, Any]) -> Any:
    """compare 侧的同类目标读取器（与 sweep 同口径，数据源是历史 run）。

    ``area_*`` 一律从 ``areas`` 原始值计算：``run.json`` 里的 ``area_mean`` 是
    落盘时三位小数的展示值，直接拿来排序会让两入口对同一测量给出不同次序。
    """
    geometry = verdict.get("geometry") or {}
    counts = geometry.get("counts") or {}
    areas = list(item.get("areas") or ())

    def read(metric: str) -> tuple[Any, str | None]:
        if metric == "count":
            return item.get("count"), None
        if metric in ("area_min", "area_max", "area_mean"):
            if not areas:
                return None, None
            if metric == "area_min":
                return min(areas), None
            if metric == "area_max":
                return max(areas), None
            return sum(areas) / len(areas), None
        if not counts:
            return None, KIND_NON_APPLICABLE
        if metric in ("matched", "missed", "merged", "split", "shifted", "false_positive"):
            return counts.get(metric), None
        if metric == "error_count":
            return geometry.get("error_count"), None
        return geometry.get(metric), None

    return read


def _compare_selection_block(
    request: CompareRequest,
    loaded: Sequence[Mapping[str, Any]],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    legacy_best: Mapping[str, Any] | None = None,
    missing: Sequence[Mapping[str, Any]] = (),
    golden_basis: str = SELECTION_EXPLORATION,
    golden_acceptance: str = ACCEPTANCE_EXPLORATION,
    golden_note: str = "",
) -> dict[str, Any]:
    """compare 的 ``selection``：目标、排序、约束、覆盖，与 sweep 同形同口径。"""
    # 稳定序号取调用方请求顺序（含无法加载的 run），不只取成功加载的那几个。
    stable_index = [str(run_id) for run_id in request.run_ids]
    loaded_ids = {str(item.get("run_id")) for item in loaded}
    base: dict[str, Any] = {
        "objectives": objectives_block(request.objectives),
        "ranking": [],
        "ranking_basis": None,
        "constraints": [],
        "stable_index": stable_index,
        "stable_index_status": [
            "loaded" if run_id in loaded_ids else "unavailable" for run_id in stable_index
        ],
        "stable_index_basis": "按调用方传入的 run_ids 顺序（无法加载的 run 同样占位并标注）",
        "objective_precision_note": _OBJECTIVE_PRECISION_NOTE,
        # 与 sweep 同形：正式空间精度的结论不被排序改写。
        "precision": {
            "acceptance": golden_acceptance,
            "basis": golden_basis,
            "note": golden_note,
            "affected_by_ranking": False,
        },
        "best_index": None,
        "best_run_id": None,
        "valid_count": 0,
        "invalid_count": 0,
    }
    # legacy 口径（``rank_key``）的最优 run 始终披露：调用方按同一批运行算出后传入；
    # 这里只披露，不改写，也不冒充目标排序。
    base["legacy"] = {
        "basis": "rank_key",
        "best_index": None,
        "best": None if legacy_best is None else dict(legacy_best),
        "note": "未声明 objectives：排序沿用既有的 rank_key 口径，不产生目标排序",
    }
    if not request.objectives:
        return base
    # 评价序号取**调用方 run_ids 的下标**，不是成功加载序列的下标：中间某个 run
    # 无法加载时，若用紧凑下标，排名里的 index 会与 stable_index 错位一位。
    # 同一 run_id 允许重复，因此按**每次出现的顺序**依次对位，不用 run_id→单一下标
    # 字典（重复 ID 会互相覆盖，两个条目都落到最后一次出现的下标）。
    request_positions = iter(
        position
        for position in range(1, len(stable_index) + 1)
        if stable_index[position - 1] in loaded_ids
    )
    indexed = [
        (next(request_positions), item, verdict)
        for item, verdict in zip(loaded, verdicts, strict=True)
    ]
    run_id_by_position = {position: str(item.get("run_id")) for position, item, _ in indexed}
    ordered, best = rank_candidates(
        [
            evaluate_candidate(
                position,
                request.objectives,
                _compare_metric_reader(item, verdict),
                run_status=str(verdict.get("status") or item.get("status") or ""),
            )
            for position, item, verdict in indexed
        ]
    )
    ranking = ranking_block(
        ordered,
        best=best,
        tie_break="调用方 run_ids 顺序",
        ranking_basis=ranking_basis("调用方 run_ids 顺序"),
    )
    # 每个排名项直接带 run_id，调用方不必再用下标反查。
    for entry in ranking["ranking"]:
        entry["run_id"] = run_id_by_position.get(int(entry["index"]))
    base.update(ranking)
    base["best_run_id"] = (
        None if best is None else run_id_by_position.get(int(best.index))
    )
    base["constraints"] = _constraint_block(ordered, request.objectives)
    # 无法加载的 run 不进入排序：与 sweep 的「预算未运行」同一实现、同一口径。
    base["objective_coverage"] = _coverage_block(
        request,
        golden_available=any(verdict.get("geometry") for verdict in verdicts),
        candidates_total=len(request.run_ids),
        candidates_run=len(loaded),
    )
    if best is None:
        base["best_note"] = "所有 run 在至少一个已声明目标上无效，没有可排序的最优 run"
    return base


def _count_mismatch_note(entry: Mapping[str, Any]) -> str:
    """按**实际判定**生成数量差说明（Ticket #4 / N3）。

    数量差只是披露项，本身不构成判定。文案必须让调用方看出这条 run 到底有没有
    因为几何问题被升级，而不是无条件复述一句「未审核时不升级」——那在已审核
    Golden 下是假话。

    ``not_evaluated`` 有多个来源（无检测结果 / 无 Golden / 无 Region 几何 /
    Golden 未 verified / 审核证据不全 / purpose=candidate / 图像身份缺失或冲突）。
    这里**复用该 run 自己的判定理由**，而不是新写一句归因——否则会把身份缺失、
    候选用途等情形一律误写成「Golden 未审核」。

    ``pass`` 不需要分支：判定为 ``pass`` 要求 ``count == golden_count``，此时
    ``count_delta`` 必为 0，该 run 根本不会进 ``count_mismatches``。写一个永不
    命中的分支只会让调用方误以为「数量差 + pass」是可能的组合。
    """
    verdict = str(entry.get("verdict") or "")
    reason = str(entry.get("reason") or "").strip()
    if verdict == VERDICT_GEOMETRY_FAILED:
        note = (
            "仅披露数量差异；本次判定已按空间归因升级为 geometry_failed，"
            "数量差只是同一事实的另一种呈现"
        )
    elif verdict == VERDICT_NOT_EVALUATED:
        note = (
            "仅披露数量差异；本次判定为 not_evaluated，"
            "数量差本身不构成通过或失败"
        )
    else:
        # 兜底分支显式点名：新增 verdict 时不会静默套用 not_evaluated 的文案。
        note = (
            f"仅披露数量差异；本次判定为 {verdict or '（未知）'}，"
            "数量差本身不构成通过或失败"
        )
    # 把该 run 的真实判定理由原样带上，避免用一句概括覆盖多种降级原因。
    if reason:
        note = f"{note}。判定理由：{reason}"
    return note


def compare_runs(
    controller: ExperimentController,
    request: CompareRequest,
    *,
    runs_dir: Path,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """比较多个 run 的分割结果：数量、面积/中心差异 + 空间一致性 + Golden 判定。

    **拒绝「数量正确即通过」**：每个 run 的 ``verdict`` 只由空间判定决定；
    数量相同但存在合并/拆分/位移/假阳性/漏检时，``verdict=geometry_failed``，
    并在 ``count_only_trap`` 里明确点名。
    """
    if len(request.run_ids) < 2:
        raise ExperimentError("compare_runs 至少需要两个 run_id", kind="invalid_request")
    golden = request.golden if request.golden is not None else (
        load_golden(request.golden_path) if request.golden_path is not None else None
    )
    if golden is not None:
        # 与 sweep 同一条门禁：Golden 声明了来源原图就核对磁盘内容未被替换。
        verify_golden_source_image(golden)
    loaded: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for run_id in request.run_ids:
        item = _load_run_geometry(
            controller, run_id, runs_dir=runs_dir, request=request, cancel_event=cancel_event
        )
        if item.get("ok"):
            loaded.append(item)
        else:
            missing.append(item)
    if not loaded:
        return {
            "ok": False,
            "status": "failed",
            "error": _error_payload(
                "geometry_unavailable",
                "所有 run 都没有可用的 Region 几何。引用只存在于创建它的 Worker "
                "进程内；跨会话比较请用 sweep_parameters（会把 shapes.json 落到 "
                "run 目录），或在同一 Worker 会话里重新 run_hdevelop 并捕获对象。",
            ),
            "runs": missing,
        }
    for index, item in enumerate(loaded, start=1):
        item["label"] = f"run{index}"
    comparisons = [_compare_pair(loaded[0], other, request) for other in loaded[1:]]
    verdicts = []
    for item in loaded:
        metrics = RunMetrics(
            status=str(item.get("status") or ""),
            count=item.get("count"),
            areas=tuple(int(value) for value in item.get("areas") or ()),
            centers=tuple(
                (float(pair[0]), float(pair[1])) for pair in item.get("centers") or ()
            ),
            shapes=tuple(item.get("shapes") or ()),
            shapes_reduced=any(shape.reduced for shape in item.get("shapes") or ()),
            image_sha256=str(item.get("image_sha256") or ""),
            input_images=tuple(item.get("input_images") or ()),
            truncated_roles=tuple(item.get("output_truncation") or ()),
            output_error=_hard_diagnostic(item.get("output_diagnostic")),
        )
        verdict = evaluate_against_golden(
            metrics,
            golden,
            iou_threshold=request.iou_threshold,
            center_tolerance=request.center_tolerance,
            source_image_path=request.image_path,
        )
        verdicts.append(
            {
                "label": item["label"],
                "run_id": item.get("run_id"),
                **verdict.as_dict(detail=True),
            }
        )
    count_only_trap = [
        {
            "label": entry["label"],
            "run_id": entry["run_id"],
            "count": entry["count"],
            "message": (
                "数量与 Golden 相同但空间判定失败：误拆分 + 漏检、位移或假阳性都可能"
                "让数量碰巧对上，compare_runs 不会因此判通过"
            ),
        }
        for entry in verdicts
        if entry.get("count_matches") and entry.get("verdict") == "geometry_failed"
    ]
    # 未审核 Golden 时判定会降级为 exploration，「数量陷阱」自然不会命中——但那
    # 不等于没比较过。这里把数量差异原样披露（只披露、不判定），避免调用方误以为
    # 连「5 vs 16」这种明显差异都被跳过了。
    #
    # Ticket #4（N3）：文案必须按**实际判定分支**生成。旧实现硬编码「Golden 未审核
    # 时判定不升级」，在已审核（含机制测试用途）Golden 下与 ``geometry_failed``
    # 自相矛盾——回执自己打自己的脸，调用方无从判断该信哪一句。
    count_mismatches = [
        {
            "label": entry["label"],
            "run_id": entry["run_id"],
            "count": entry.get("count"),
            "golden_count": entry.get("golden_count"),
            "count_delta": entry.get("count_delta"),
            "verdict": entry.get("verdict"),
            "note": _count_mismatch_note(entry),
        }
        for entry in verdicts
        if entry.get("count_delta") not in (None, 0)
    ]
    golden_basis, golden_acceptance, golden_note = _selection_story(
        golden,
        [str(entry.get("acceptance") or "") for entry in verdicts],
        objectives_declared=bool(request.objectives),
    )
    summary = {
        "runs": len(loaded),
        "missing_runs": len(missing),
        "acceptance": golden_acceptance,
        "selection_basis": golden_basis,
        "selection_note": golden_note,
        "passing": sum(1 for entry in verdicts if entry.get("passed")),
        "geometry_failed": sum(
            1 for entry in verdicts if entry.get("verdict") == "geometry_failed"
        ),
        "not_evaluated": sum(
            1 for entry in verdicts if entry.get("verdict") == "not_evaluated"
        ),
    }
    identity_summary = summarize_identities(verdicts)
    conflict_error = identity_conflict_error(identity_summary)
    # 未声明 objectives 时 selection.legacy 要披露既有 rank_key 口径选出的最优 run：
    # 只取 rank_key 读取的字段（items 在前、verdict 覆盖），序号按输入位置。
    legacy_candidates = [
        {
            "candidate_index": position,
            "run_id": verdict.get("run_id"),
            "status": item.get("status"),
            "geometry": verdict.get("geometry"),
        }
        for position, (item, verdict) in enumerate(
            zip(loaded, verdicts, strict=True), start=1
        )
    ]
    payload: dict[str, Any] = {
        "ok": conflict_error is None,
        "status": "ok",
        "schema_version": SWEEP_SCHEMA_VERSION,
        "object_name": request.object_name,
        "iou_threshold": request.iou_threshold,
        "center_tolerance": request.center_tolerance,
        "runs": [
            {
                "label": item["label"],
                "run_id": item.get("run_id"),
                "status": item.get("status"),
                "count": item.get("count"),
                "area_mean": item.get("area_mean"),
                "geometry_source": item.get("geometry_source"),
                "image_sha256": item.get("image_sha256"),
                "script_sha256": item.get("script_sha256"),
                # Ticket #5 AC2：每个 run 披露它实际被读取时用的映射
                # （旧记录没有映射时这里是生效的默认案例配置）。
                "output_mapping": item.get("output_mapping"),
                "output_diagnostic": item.get("output_diagnostic"),
                # Ticket #6：历史运行是怎么执行的（Procedure 固定输入随 run.json 保留）。
                "mode": item.get("mode"),
                # 旧记录没写 procedure 时如实给 null：旧 run 可能显式调了非 stem 的
                # 过程名，用文件 stem 反推就是编造。compare 不猜执行事实。
                "procedure": item.get("procedure"),
                "parameters": item.get("parameters", {}),
                "iconic_inputs": item.get("iconic_inputs", {}),
                # 协调者-1/3：count 来源与采样裁剪在 runs[] 上也必须可见。
                "count_derived": item.get("count_derived", False),
                "output_truncation": item.get("output_truncation") or {},
                "recorded_sample_limit": item.get("recorded_sample_limit"),
            }
            for item in loaded
        ],
        # 协调者-3 / M10：compare 的采样裁剪同样汇总进 budget（与 sweep 同形）。
        # 审查：历史 run 各自的采样上限可以不同，回执不能声明一个「本次生效的上限」
        # ——那会把没裁剪的 run 读成被裁剪到别的上限。按各 run 实际记录披露。
        "budget": {"recorded_limits": _recorded_limits(loaded), **_sample_budget(loaded)},
        "unavailable_runs": missing,
        "golden": None if golden is None else golden.evidence_block(),
        "golden_source": golden_provenance(request.golden_path),
        "golden_evidence": golden_evidence(request.golden_path, golden),
        # Ticket #3：sweep 与 compare 用同一套身份汇总（最坏情况）。
        "identity": identity_summary,
        "image_path": str(request.image_path) if request.image_path else None,
        "verdicts": verdicts,
        "comparisons": comparisons,
        "count_only_trap": count_only_trap,
        "count_mismatches": count_mismatches,
        # Ticket #7：与 sweep_parameters 同一份目标契约与排序依据；稳定序号按
        # **调用方传入的 run_ids 顺序**给出，不可加载的 run 同样占位并标注。
        "selection": _compare_selection_block(
            request,
            loaded,
            verdicts,
            # 未声明目标时沿用既有 rank_key 口径选出的最优 run（既有键值不变）。
            legacy_best=None if request.objectives else select_best(legacy_candidates),
            missing=missing,
            golden_basis=golden_basis,
            golden_acceptance=golden_acceptance,
            golden_note=golden_note,
        ),
        "summary": summary,
        "note": (
            "比较基于原始 Region 几何（游程），不是渲染图；"
            "数量相同不等于分割正确"
        ),
        "finished_at": _now(),
    }
    if conflict_error is not None:
        payload["error"] = conflict_error
    compare_path: Path | None = None
    if request.evidence_dir is not None:
        out = Path(request.evidence_dir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        compare_path = out / f"compare_{_sweep_id('compare').split('_', 2)[-1]}.json"
        payload["evidence"] = {"path": str(compare_path)}
    # AC4：compare 也要把「原图 / 显示图 / 派生材料」分开登记。放在落盘之后计算，
    # ``derived`` 才能写出真实的 compare 文件路径（而不是占位符）。
    payload["artifacts"] = _compare_evidence_artifacts(
        request, loaded, golden=golden, compare_path=compare_path
    )
    if compare_path is not None:
        compare_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        # 沿用 sweep 的既有惯例：落盘后把**文件摘要**回传给外部字段
        # ``evidence.sha256``。``artifacts.derived[compare_json].sha256`` 描述的是
        # 「这份文件自己的摘要」，写盘前无法得知，因此保持 ``null`` 并在
        # ``_compare_evidence_artifacts`` 的 ``note`` 里写明——磁盘与内存因此逐字段
        # 相同，不必在写盘后二次改写 payload（那会让两边不一致）。
        payload["evidence"]["sha256"] = _file_sha(compare_path)
    return payload


def _load_run_geometry(
    controller: ExperimentController,
    run_id: str,
    *,
    runs_dir: Path,
    request: CompareRequest,
    cancel_event: Any,
) -> dict[str, Any]:
    """优先读已落盘的 ``shapes.json``；否则尝试在**当前** Worker 里实时抽取。"""
    run_dir = Path(runs_dir) / run_id
    record_path = run_dir / "run.json"
    # Ticket #5：不可用的 run 同样给出映射字段（此处确实不知道它用过什么映射，
    # 因此是 null，而不是省略键——调用方按统一形状读 runs[]，不必写分支）。
    unavailable: dict[str, Any] = {
        # Ticket #6：拿不到执行事实时按 null/空披露，不猜它是不是 Procedure 运行。
        "mode": None,
        "procedure": None,
        "parameters": {},
        "iconic_inputs": {},
        "output_mapping": None,
        "output_diagnostic": None,
        "count_derived": False,
        "output_truncation": {},
    }
    if not record_path.is_file():
        return {
            "ok": False,
            "run_id": run_id,
            **unavailable,
            "error": _error_payload(
                "run_not_found", f"未知的 run_id: {run_id}（{record_path} 不存在）"
            ),
        }
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "run_id": run_id,
            **unavailable,
            "error": _error_payload("run_invalid", f"运行记录损坏: {exc}"),
        }
    shapes_path = run_dir / "shapes.json"
    shapes: list[Shape] = []
    source = ""
    if shapes_path.is_file():
        try:
            payload = json.loads(shapes_path.read_text(encoding="utf-8"))
            shapes = shapes_from_payload(payload.get("shapes") or ())
            source = "shapes.json"
        except (OSError, json.JSONDecodeError):
            shapes = []
    if not shapes:
        live = controller.experiment(
            "shapes",
            {"object_name": request.object_name, "image_name": request.image_name},
            run_id=run_id,
            timeout_seconds=request.timeout_seconds,
            cancel_event=cancel_event,
        )
        if live.get("ok"):
            shapes = shapes_from_payload(live.get("shapes") or ())
            source = "worker_live"
    # 与 Golden 侧同一条上限：AC1「两侧覆盖可逐项核对」成立的前提是两侧对象数
    # 都有界。shapes.json 由外部写入，shapes_from_payload 不做数量校验，这里补上
    # ——否则超限 run 会被原样接受并全量回显。
    if len(shapes) > MAX_SHAPES:
        return {
            "ok": False,
            "run_id": run_id,
            **unavailable,
            "error": _error_payload(
                "too_many_objects",
                f"run {run_id} 有 {len(shapes)} 个对象，超过单次评估上限 {MAX_SHAPES}；"
                "请先缩小检测范围或调整脚本参数",
            ),
        }
    variables = record.get("variables") or {}
    variable_errors = record.get("variable_errors") or {}
    # Ticket #5：比较与 sweep 用**同一套**映射契约。旧 run.json 没有
    # ``request.output_mapping`` 时按硬币案例配置读取，历史仍然可比；落盘的映射
    # 非法时如实报错，不静默换成硬币配置去冒充「实际生效的映射」。
    stored_request = record.get("request") or {}
    stored_mapping = stored_request.get("output_mapping")
    try:
        mapping = output_mapping_from_dict(stored_mapping)
    except ExperimentError as exc:
        return {
            "ok": False,
            "run_id": run_id,
            **unavailable,
            "error": {
                **_error_payload(exc.kind, str(exc)),
                "field": getattr(exc, "field", None),
                "expected": getattr(exc, "expected", None),
                "actual": getattr(exc, "actual", None),
            },
        }
    # ``strict`` 与 sweep 同一条规则：**该 run 是否显式声明过映射**。
    # 没声明（旧记录）用非严格模式——旧 run 可能只采集了 count，仍要能披露数量差，
    # count 缺失也照旧由数组长度推导；声明过就必须被验证，缺 count 不推导。
    # 严格语义看**显式声明身份**，不看映射内容是否非空：旧请求省略映射时 sweep
    # 也落盘了完整映射，若用「dict 非空」判断，会把隐式旧 sweep 历史误当显式声明，
    # 缺 count 时不推导、直接报 missing（与 sweep 当时的行为不一致）。
    declared = is_mapping_declared(stored_mapping, stored_request.get("mapping_declared"))
    values = read_output_values(
        variables, mapping, variable_errors=variable_errors, strict=declared
    )
    count = values.count
    areas = list(values.areas)
    centers = list(values.centers)
    inputs = record.get("inputs") or []
    # Ticket #3：这里不擅自选「第一张图」，只把观测项交出去，由 compare_runs
    # 依据显式 image_path 做统一映射（sweep 用同一套规则）。
    observed = observed_inputs(inputs)
    # 与 sweep 的 ``entry.image_sha256`` 复用同一份「唯一输入才给指纹」口径。
    image_sha = _single_input_sha(observed)
    return {
        "ok": True,
        "run_id": run_id,
        "run_dir": str(run_dir),
        "script": record.get("script"),
        "status": record.get("status"),
        "count": count,
        "areas": areas,
        "centers": centers,
        "area_mean": round(sum(areas) / len(areas), 3) if areas else None,
        "shapes": shapes,
        "geometry_source": source or "none",
        "image_sha256": image_sha,
        "input_images": observed,
        "script_sha256": record.get("script_sha256"),
        "source_unchanged": record.get("source_unchanged"),
        # Ticket #6：历史记录里的执行模式与 Procedure 固定输入（旧记录为 None/空，
        # 如实表示「当时没有记录」，不冒充 main 或 Procedure）。
        "mode": record.get("mode"),
        "procedure": record.get("procedure"),
        "parameters": dict(stored_request.get("parameters") or {}),
        "iconic_inputs": dict(stored_request.get("iconic_inputs") or {}),
        # Ticket #5 AC2：compare 同样披露本次实际使用的映射（sweep/compare 一致契约）。
        "output_mapping": mapping.as_dict(),
        "output_diagnostic": values.diagnostic_dict(),
        # 协调者-1：历史记录里的 count 是否由数组长度推导而来。
        "count_derived": values.derived_count,
        # Ticket #5 审查：该 run 落盘时的采样记录（旧记录没有 sample 时为 None）。
        "recorded_sample_limit": (record.get("sample") or {}).get("limit"),
        # 协调者-3 / M10：历史记录的采样裁剪事实（persisted 路径同样披露）。
        "output_truncation": sample_truncation_report(variables, mapping),
    }


def _recorded_limits(loaded: Sequence[Mapping[str, Any]]) -> list[int | None]:
    """compare 回执里的 ``budget.recorded_limits``：按**各 run 实际记录**披露。

    一次 compare 可以读采样上限各不相同的历史 run，回执不能声明一个「本次生效的
    上限」——那会让人把没裁剪的 run 读成被裁剪到别的上限。这里按 ``runs[]`` 同序
    给出每条记录自己的上限，旧记录没有 ``sample``/``limit`` 时为 ``None``：不拿
    常量冒充实际值，也不把某一档冒充全体。
    """
    return [
        int(limit) if isinstance(limit := item.get("recorded_sample_limit"), int) else None
        for item in loaded
    ]


def _compare_pair(
    base: Mapping[str, Any], other: Mapping[str, Any], request: CompareRequest
) -> dict[str, Any]:
    """两个 run 之间的一一匹配（不做 Golden 判定，只给相互一致性）。

    ``shapes`` 缺失时明确标 ``available=false``，而不是把「没有几何」当成
    「完全一致」。
    """
    left = list(base.get("shapes") or ())
    right = list(other.get("shapes") or ())
    if not left or not right:
        return {
            "left": base.get("label"),
            "right": other.get("label"),
            "available": False,
            "note": "至少一个 run 没有 Region 几何：只能比较数量/面积/中心摘要",
            "count_left": base.get("count"),
            "count_right": other.get("count"),
        }
    diff = diff_shapes(
        left,
        right,
        iou_threshold=request.iou_threshold,
        center_tolerance=request.center_tolerance,
    )
    return {
        "left": base.get("label"),
        "right": other.get("label"),
        "available": True,
        **diff.as_dict(detail=True),
        "identical": diff.error_count == 0 and len(diff.matches) == len(left) == len(right),
    }


def parse_inline_golden(raw: Mapping[str, Any] | None) -> Golden | None:
    """从 MCP 请求里的内联对象构造 Golden（``None`` 表示未提供）。"""
    if raw is None:
        return None
    return golden_from_dict(raw, source="inline")


def write_csv(path: Path, entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把任意条目表写成 CSV（供 CLI/测试复用同一列定义）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    buffer.write(entries_to_csv(entries))
    path.write_text(buffer.getvalue(), encoding="utf-8-sig", newline="")
    return {"path": str(path), "sha256": _file_sha(path)}


__all__ = [
    "CompareRequest",
    "ExperimentController",
    "SweepRequest",
    "compare_runs",
    "csv",
    "parse_inline_golden",
    "resolve_golden",
    "run_sweep",
    "write_csv",
]
