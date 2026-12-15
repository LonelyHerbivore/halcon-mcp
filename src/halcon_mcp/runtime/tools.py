"""M9 Runtime 工具层：``validate_hdevelop`` / ``run_hdevelop`` / ``get_run_variables``。

与只读知识 MCP 完全分离：执行类工具会启动 HALCON Worker，
``read_hdevelop_code`` 只读取已保存源码，执行关闭时仍可用。
这些工具只在 Runtime MCP（``halcon-mcp runtime serve``）或
``halcon-mcp runtime run|validate|variables`` 里被调用。知识 MCP 的七个工具
与 stdout 协议不受影响。

返回约定（与知识 MCP 一致，便于 Agent 复用解析习惯）：

- 成功 ``ok=true``，失败 ``ok=false`` + ``error: {code, message}``；
- **业务失败也是 ``ok=false`` 但仍是结构化 JSON**，不抛异常给协议层；
- 永远带 ``relocated`` 之类的可追溯字段（run_id / 哈希 / 版本 / 耗时）。
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from halcon_mcp.runtime.contract import (
    CAPTURE_POLICIES,
    CHANNEL_ALL,
    DEFAULT_CAPTURE_POLICY,
    DEFAULT_INSPECT_BYTES,
    DEFAULT_INSPECT_LIMIT,
    DEFAULT_RESPONSE_DETAIL,
    DEFAULT_SAMPLE_LIMIT,
    DEFAULT_TIME_BUDGET_MS,
    DEFAULT_TIMEOUT_SECONDS,
    DETAIL_SUMMARY,
    DETAILS,
    DOMAIN_INTERSECTION,
    DOMAIN_POLICIES,
    MAX_INSPECT_BYTES,
    MAX_INSPECT_LIMIT,
    MAX_SAMPLE_LIMIT,
    MAX_TIME_BUDGET_MS,
    MODE_ITEMS,
    MODE_SUMMARY,
    MODES,
    OBJECT_TYPES,
    REGION_STAT_METRICS,
    RESPONSE_DETAIL_COMPACT,
    RESPONSE_DETAILS,
    ContractError,
    InspectRequest,
    RunRequest,
    SampleSpec,
    ValidateRequest,
    compact_capture_result,
    compact_edit_result,
    compact_run_result,
    compact_validate_result,
    dumps,
    input_file_error,
    normalize_metrics,
    validate_response_detail,
)
from halcon_mcp.runtime.experiment_contract import (
    DEFAULT_CENTER_TOLERANCE,
    DEFAULT_IOU_THRESHOLD,
    DEFAULT_MAX_RUNS,
    DEFAULT_MAX_SECONDS,
    DEFAULT_TIMEOUT_PER_RUN,
    GOLDEN_PURPOSE_CANDIDATE,
    GOLDEN_SCHEMA_VERSION,
    MAX_SWEEP_RUNS,
    MAX_SWEEP_SAMPLE_LIMIT,
    MAX_SWEEP_SECONDS,
    SWEEP_SAMPLE_LIMIT,
    ExperimentError,
    parse_output_mapping,
)
from halcon_mcp.runtime.input_discovery import resolve_input_directory
from halcon_mcp.runtime.objectives import ObjectivesError, parse_objectives
from halcon_mcp.runtime.observe import (
    OBSERVE_KEYS,
    ObserveRequest,
    observe_run,
    plan_capture,
)
from halcon_mcp.runtime.sweep import (
    CompareRequest,
    SweepRequest,
    parse_inline_golden,
    run_sweep,
    validate_procedure_inputs,
)
from halcon_mcp.runtime.sweep import (
    compare_runs as _compare_runs,
)
from halcon_mcp.runtime.viewport_contract import (
    DEFAULT_VIEWPORT_HEIGHT,
    DEFAULT_VIEWPORT_WIDTH,
    DEFAULT_ZOOM,
    MAX_CAPTURE_PIXELS,
    MODE_DISPLAY,
    CaptureViewRequest,
    OpenViewRequest,
    UpdateViewRequest,
)

if TYPE_CHECKING:  # 仅类型检查期导入：运行期避免与契约层的导入顺序耦合
    from halcon_mcp.runtime.experiment_contract import Golden


class Controller(Protocol):
    """工具层依赖的最小控制器接口（便于用假实现做纯逻辑单测）。"""

    def validate(self, request: ValidateRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def read_variables(
        self, run_id: str, names: list[str], *, limit: int, offset: int, mode: str,
    ) -> dict[str, Any]:
        ...

    def inspect(self, request: InspectRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def release_objects(self, run_id: str, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def view(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        image_path: Path | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        ...

    def experiment(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        run_id: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cancel_event: Any = None,
        # Ticket #9：``sweep`` 的 ``ExperimentController`` 要求子作业也能拿到绝对
        # 截止；工具层的协议必须同形，否则 ``run_sweep`` / ``compare_runs`` 传进来
        # 的控制器在结构上不兼容（mypy strict 会直接报 arg-type）。
        deadline_at: float | None = None,
    ) -> dict[str, Any]:
        ...


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    """结构化拒绝。

    历史原因，工具层用 ``error.code``、实验/运行层用 ``error.kind``；调用方不得不
    同时兼容两种字段。这里同时给出 ``code`` 与 ``kind``（同一个值），深层
    ``sweep``/``compare`` 也照此对齐，保证一处失败只有一个错误标识。

    **字段级诊断**（``field`` / ``expected`` / ``actual`` / ``missing_review_fields``）
    一律放进 ``error`` 内部：调用方读一个错误对象就能定位问题，不必去顶层翻。
    """
    error: dict[str, Any] = {"code": code, "kind": code, "message": message}
    for name in _ERROR_DETAIL_KEYS:
        if name in extra:
            error[name] = extra.pop(name)
    payload: dict[str, Any] = {"ok": False, "error": error}
    payload.update(extra)
    return payload


# 结构化错误里允许出现的字段级诊断键。
_ERROR_DETAIL_KEYS = ("field", "expected", "actual", "missing_review_fields")


def _objectives_error(exc: ObjectivesError) -> dict[str, Any]:
    """``objectives`` 声明被拒绝的结构化回执（Ticket #7）。

    未知指标时 ``allowed_metrics`` 放在**顶层**，与 ``inspector`` 既有形状一致
    （见 ``test_inspect_rejects_unknown_region_stat_metric``）。
    """
    return _error(
        exc.kind,
        str(exc),
        **exc.extra,
        field=exc.field,
        expected=exc.expected,
        actual=exc.actual,
    )


def _error_from_exception(exc: Exception, *, fallback: str = "invalid_argument") -> dict[str, Any]:
    """把 ``ExperimentError`` 的字段级信息搬进结构化错误（Ticket #2）。

    调用方需要区分「Golden 不合法」的**哪一种**不合法：类型错误、指纹冲突、
    审核证据不全各有各的补救办法。因此 ``field`` / ``expected`` / ``actual``
    原样带到 ``error`` 里，不埋在 message 里让人去正则。
    """
    payload = _error(getattr(exc, "kind", fallback), str(exc))
    error = payload["error"]
    details = vars(exc)
    field = details.get("field")
    if field is not None:
        error["field"] = field
        expected = details.get("expected")
        if expected is not None:
            error["expected"] = expected
        # ``actual`` 允许本身就是 null（例如 ``verified: null``）：既然能定位到
        # 字段，就必须把实际值原样给出，否则调用方会把「显式 null」误认成缺字段。
        if "actual" in details:
            error["actual"] = details["actual"]
    return payload


def _clamp(value: int | None, default: int, maximum: int) -> int:
    if value is None:
        return default
    return max(1, min(int(value), maximum))


def _check_response_detail(detail: Any) -> dict[str, Any] | None:
    """校验五类 Runtime 工具共享的回执分层参数 ``detail``（``compact`` / ``full``）。"""
    try:
        validate_response_detail(detail)
    except ContractError as exc:
        return _error(
            "invalid_argument",
            str(exc),
            field="detail",
            expected="/".join(RESPONSE_DETAILS),
            actual=detail,
        )
    return None


@dataclass
class RuntimeToolContext:
    """Runtime 工具的运行上下文。

    ``controller`` 为 ``None`` 表示执行未启用：三个接口都返回结构化拒绝，
    而不是静默失败或退化成「假装执行过」。
    """

    controller: Controller | None
    runs_dir: Path
    disabled_reason: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    allowed_roots: tuple[Path, ...] = ()
    home: Path | None = None

    def space_policy(self) -> Any:
        """本次调用使用的空间策略（Ticket #10）：环境变量覆盖默认 256 MiB。"""
        from halcon_mcp.runtime import evidence

        return evidence.policy_from_env()

    def space_refusal(self) -> dict[str, Any] | None:
        """启动 Worker / 建 run 目录**之前**的余量检查；不足时返回结构化错误。

        与其余工具一致使用 ``ok=false`` + ``error{code,kind,message,...}`` 形状，
        调用方不必为「磁盘拒绝」单独写分支。
        """
        from halcon_mcp.runtime import evidence

        shortage = evidence.check_space(self.runs_dir, self.space_policy())
        if shortage is None:
            return None
        error = {key: value for key, value in shortage.items() if key != "ok"}
        return {"ok": False, "error": error}

    @property
    def enabled(self) -> bool:
        return self.controller is not None

    def disabled(self) -> dict[str, Any]:
        return _error(
            "runtime_disabled",
            self.disabled_reason
            or (
                "Runtime 执行未启用。执行 HALCON 脚本需要显式开启独立 Runtime MCP："
                "运行 `halcon-mcp runtime serve`（或 CLI `halcon-mcp runtime run`），"
                "并确保 HALCON_MCP_RUNTIME_PYTHON 指向装了 mvtec-halcon 的解释器。"
            ),
        )


def read_hdevelop_code(
    ctx: RuntimeToolContext,
    path: str,
    procedure: str | None = None,
    start_line: int = 1,
    limit: int | None = None,
    search: str | None = None,
    expected_sha256: str | None = None,
    detail: str = DEFAULT_RESPONSE_DETAIL,
    format: str | None = None,
) -> dict[str, Any]:
    """读取纯代码；执行关闭时仍可用，全程不访问控制器。

    ``detail``（Issue #65 / #70）：可选 ``compact``（默认）/ ``full``；
    ``format``（Issue #70）：可选 ``text`` / ``json``，省略时跟随 ``detail``
    （``compact`` 默认 ``text``，``full`` 默认 ``json``）。

    - ``text``（默认）：返回紧凑行文本 ``code``（格式 ``<body_line>:<l|c>|<text>``，
      ``l`` 为语句、``c`` 为注释，首个 ``|`` 后原样保留缩进）及 ``format="text"`` /
      ``line_format``；``detail="compact"`` 同时精简 ``procedures[]`` 空字段，
      ``detail="full"`` 保留完整 ``procedures[]`` 元数据。
    - ``json``（含 ``detail="full"`` 默认）：逐字段保持既有 ``lines[]`` JSON 行对象
      与完整 ``procedures[]`` 结构，供现有调用方兼容使用。
    - ``limit`` 省略时按行数上限（text 1000 / json 500）与字节预算（128 KiB）自适应读取，
      中等规模（约 500 行）Procedure 可一次完整返回；显式传 ``start_line`` / ``limit``
      与 ``expected_sha256`` / ``file_changed`` / ``search`` 语义保持不变。
    """
    from halcon_mcp.readers.code import CODE_FORMATS, read_code

    invalid = _check_response_detail(detail)
    if invalid is not None:
        return invalid
    if format is not None and (not isinstance(format, str) or format not in CODE_FORMATS):
        return _error(
            "invalid_argument",
            f"format 必须是 {'/'.join(CODE_FORMATS)}: {format!r}",
            field="format",
            expected="/".join(CODE_FORMATS),
            actual=format,
        )
    return read_code(
        path,
        procedure=procedure,
        start_line=start_line,
        limit=limit,
        search=search,
        expected_sha256=expected_sha256,
        allowed_roots=ctx.allowed_roots,
        detail=detail,
        format=format,
    )


def edit_hdevelop_code(
    ctx: RuntimeToolContext,
    path: str,
    expected_sha256: str | None = None,
    edits: list[dict[str, Any]] | None = None,
    dry_run: bool = False,
    mode: str = "edit",
    code: str | None = None,
    procedure: str | None = None,
    parameters: list[dict[str, Any]] | None = None,
    detail: str = DEFAULT_RESPONSE_DETAIL,
    procedures: list[dict[str, Any]] | None = None,
    halcon_version: str | None = None,
) -> dict[str, Any]:
    """显式创建或按原始源码快照精准编辑；保留旧参数位置。

    create 支持 .hdev/.hdvp 的单 Procedure code 与 .hdpl 的 procedures 列表；
    edit 沿用原始源码 SHA 快照执行多编辑。
    执行能力可用时，候选源码还会走一次 ``validate_hdevelop`` 的非执行加载；
    执行未启用或候选无变化时只做 XML 结构校验，并在 ``validation`` 里如实写明
    层级——不会把「只解析了 XML」说成「HALCON 已确认可加载」。

    编辑拒绝（Issue #67）的诊断在 ``error`` 内原样透传：文本不匹配含 ``procedure``、
    ``start_line/end_line``、``expected_text/actual_text``、目标前后各三行 ``context`` 与
    ``closest_match``；Procedure 级正文由 ``actual_text`` 完整返回，``context=[]`` 去重。
    类型冲突含逐行 ``lines``（``body_line/kind/text``）及修正建议。
    insert 和 replace 的 ``kind="auto"`` 按新文本逐行识别语句、注释和空行。
    省略 kind 时 insert 默认 auto，replace 继承同类选区的类型并拒绝混选。
    显式 ``statement/comment`` 仍严格校验新文本。替换会删除选区内未写回的注释和空行。

    ``detail``（Issue #65 / #71）：``compact``（默认）在成功提交时以 ``diff_summary``
    替代全文 ``diff``（create 模式替代 ``preview``），保留全部哈希、``validation`` 与
    ``edits_applied``；``full`` 逐字段保持既有完整回执，``dry_run=true`` 始终保留预览。
    """
    from halcon_mcp.readers.edit import edit_hdevelop_code as _edit

    invalid = _check_response_detail(detail)
    if invalid is not None:
        return invalid
    if mode not in ("edit", "create"):
        return _error("invalid_argument", "mode 须为 edit 或 create")
    validator = _load_validator(ctx) if ctx.enabled else None
    if mode == "create":
        if expected_sha256 is not None or edits is not None:
            return _error("invalid_argument", "create 模式请省略 expected_sha256 和 edits")
        from halcon_mcp.writers.create import create_hdevelop_source

        result = create_hdevelop_source(
            path, code, procedure=procedure, parameters=parameters, procedures=procedures,
            dry_run=dry_run, allowed_roots=ctx.allowed_roots, validator=validator,
            home=ctx.home, halcon_version=halcon_version, detail=detail,
        )
        return compact_edit_result(result) if detail == RESPONSE_DETAIL_COMPACT else result
    if (
        code is not None
        or procedure is not None
        or parameters is not None
        or procedures is not None
    ):
        return _error(
            "invalid_argument", "edit 模式请省略 code、procedure、parameters 和 procedures"
        )
    if expected_sha256 is None or edits is None:
        return _error("invalid_argument", "edit 模式须提供 expected_sha256 和 edits")
    result = _edit(
        path,
        expected_sha256,
        edits,
        dry_run=dry_run,
        allowed_roots=ctx.allowed_roots,
        validator=validator,
        detail=detail,
    )
    return compact_edit_result(result) if detail == RESPONSE_DETAIL_COMPACT else result


def convert_hdevelop_source(
    ctx: RuntimeToolContext, path: str, action: str, expected_sha256: str,
    work_dir: str, protection_scope: list[str], password: str | None = None,
    candidate_path: str | None = None, candidate_sha256: str | None = None,
    procedures: list[str] | None = None, verification_code: str | None = None,
    verification_check: str | None = None, timeout_seconds: float = 60,
    *, added_procedures: list[str] | None = None,
    renamed_procedures: dict[str, str] | None = None,
    interface_procedures: list[str] | None = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """官方受保护源码转换；密码仅用于本次命令，候选通过普通路径交接。"""
    from halcon_mcp.runtime.protection import convert_hdevelop_source as convert

    if password and action != "discard" and not ctx.enabled:
        result = ctx.disabled()
        if action == "reprotect" and candidate_path is not None:
            result["candidate_cleanup"] = convert(
                path,
                "discard",
                expected_sha256,
                work_dir,
                protection_scope,
                candidate_path=candidate_path,
                allowed_roots=ctx.allowed_roots,
            )
        return result
    controller_config = getattr(ctx.controller, "config", None)
    with ctx.lock:
        return convert(
            path,
            action,
            expected_sha256,
            work_dir,
            protection_scope,
            password,
            candidate_path=candidate_path,
            candidate_sha256=candidate_sha256,
            procedures=procedures,
            verification_code=verification_code,
            verification_check=verification_check,
            timeout_seconds=timeout_seconds,
            added_procedures=added_procedures,
            renamed_procedures=renamed_procedures,
            interface_procedures=interface_procedures,
            allowed_roots=ctx.allowed_roots,
            cancel_event=cancel_event,
            home=ctx.home,
            runtime_python=getattr(controller_config, "python", None),
            halcon_bin=getattr(controller_config, "halcon_bin", None),
        )


def _load_validator(ctx: RuntimeToolContext) -> Any:
    """把 ``controller.validate`` 包成 edit 层的候选加载校验器（不执行语句）。"""
    from halcon_mcp.runtime.contract import ContractError, ValidateRequest

    controller = ctx.controller
    assert controller is not None

    def validate(candidate: Path) -> dict[str, Any]:
        if candidate.suffix.lower() == ".hdpl":
            # #59 仅校验导入声明；指定库内 Procedure 的加载入口由后续票提供。
            import tempfile

            from halcon_mcp.readers.source import parse_source
            from halcon_mcp.writers.hdevelop import render_program

            library_version = parse_source(candidate.read_bytes()).root.get("halcon_version")
            with tempfile.TemporaryDirectory(prefix=".library-import-", dir=candidate.parent) as folder:
                driver = Path(folder) / "library_import.hdev"
                literal = candidate.as_posix().replace("\\", "\\\\").replace("'", "\\'")
                driver.write_text(
                    render_program(statements=(f"import '{literal}'",), halcon_version=library_version),
                    encoding="utf-8",
                )
                result = validate(driver)
            result.update(
                scope="library_import_statement_only",
                body_verified=False,
                validation_level="hdevengine_import_statement_load",
                note="仅加载引用候选库的 import 声明；库内 Procedure 正文仍未验证，须显式 driver 实际调用。",
            )
            return result
        try:
            with ctx.lock:
                result = controller.validate(ValidateRequest(script=candidate))
        except ContractError as exc:
            return {
                "ok": False,
                "status": "FAIL",
                "validation_level": "hdevengine_load",
                "executed": False,
                "error": {
                    "code": exc.kind,
                    "kind": exc.kind,
                    "message": str(exc),
                    "details": dict(exc.details),
                },
            }
        return {
            # HALCON 能构造 HDevProgram 只说明格式/语法可解析，不等于算法执行成功。
            "ok": bool(result.get("ok")),
            "status": "PASS" if result.get("ok") else "FAIL",
            "validation_level": "hdevengine_load",
            "executed": False,
            "run_id": result.get("run_id"),
            "script_sha256": result.get("script_sha256"),
            "halcon_version": result.get("halcon_version"),
            "loaded": result.get("loaded"),
            "failure": result.get("failure"),
            **({"cwd_restore": result["cwd_restore"]} if "cwd_restore" in result else {}),
            "note": (
                "HDevEngine 非执行加载：只确认格式与语句语法可解析，"
                "未执行任何语句；外部 Procedure 的 body 可能不被 import 阶段解析。"
            ),
        }

    return validate


def validate_hdevelop(
    ctx: RuntimeToolContext,
    path: str,
    procedure: str | None = None,
    timeout_seconds: float | None = None,
    *,
    cancel_event: Any = None,
    validation_level: str = "body",
    expected_sha256: str | None = None,
    detail: str = DEFAULT_RESPONSE_DETAIL,
) -> dict[str, Any]:
    """按文件与过程做分层验证，返回快照身份，**不执行**任何语句。

    ``cancel_event``（Ticket #8）：MCP 客户端发 ``notifications/cancelled`` 时
    服务端把它桥接成取消信号；控制器在等待 Worker 的轮询里检查它，命中即结束
    整棵进程树并返回 ``cancelled``。

    ``detail``（Issue #65 / #69）：可选 ``compact``（默认）/ ``full``。``compact`` 将
    ``environment`` 中的内置 procedure 全量清单替换为计数并精简 ``worker`` 内部调度明细，
    保留版本、关键路径、``coverage``、脚本 SHA 与 procedure 信息；``full`` 逐字段保持完整
    结构，磁盘 ``run.json`` 始终完整。
    """
    invalid = _check_response_detail(detail)
    if invalid is not None:
        return invalid
    if not ctx.enabled:
        return ctx.disabled()
    if not (path or "").strip():
        return _error("invalid_argument", "path 不能为空")
    try:
        request = ValidateRequest(
            script=Path(path).expanduser(),
            procedure=procedure,
            timeout_seconds=float(DEFAULT_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds),
            validation_level=validation_level,
            expected_sha256=expected_sha256,
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error("invalid_argument", str(exc))
    shortage = ctx.space_refusal()
    if shortage is not None:
        return shortage
    assert ctx.controller is not None
    with ctx.lock:
        try:
            result = ctx.controller.validate(request, cancel_event=cancel_event)
        except ContractError as exc:
            from halcon_mcp.runtime.validation import coverage

            layers = coverage(validation_level)
            layers["structure"] = {
                "status": "FAIL" if exc.kind == "program_format" else "UNVERIFIED"
            }
            if exc.kind in (
                "protected_source",
                "dependency_unresolved",
                "semantic_unsupported",
                "source_encoding_unsupported",
            ):
                layers["body_parse"] = {"status": "UNSUPPORTED", "reason": str(exc)}
            status = exc.kind if exc.kind in ("cancelled", "timeout") else "rejected"
            failure = {"kind": exc.kind, "message": str(exc), "details": dict(exc.details)}
            if exc.field is not None:
                failure["field"] = exc.field
            result = _error(
                "invalid_argument" if exc.kind == "invalid_request" else exc.kind,
                str(exc),
                status=status,
                exit_status={"cancelled": 130, "timeout": 124}.get(status, 1),
                coverage=layers,
                **exc.details,
            )
            result["failure"] = failure
            result["error"]["details"] = dict(exc.details)
            if exc.field is not None:
                result["error"]["field"] = exc.field
            return result
    return compact_validate_result(result) if detail == RESPONSE_DETAIL_COMPACT else result


def run_hdevelop(
    ctx: RuntimeToolContext,
    path: str,
    procedure: str | None = None,
    parameters: Mapping[str, Any] | None = None,
    iconic_inputs: Mapping[str, str] | None = None,
    constants: Mapping[str, Any] | None = None,
    outputs: list[str] | None = None,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_SUMMARY,
    timeout_seconds: float | None = None,
    *,
    extra_inputs: list[str] | None = None,
    extra_input_dirs: list[str] | None = None,
    capture_iconic: list[str] | None = None,
    capture_control: list[str] | None = None,
    capture_policy: str = DEFAULT_CAPTURE_POLICY,
    observe: Mapping[str, Any] | None = None,
    cancel_event: Any = None,
    detail: str = DEFAULT_RESPONSE_DETAIL,
) -> dict[str, Any]:
    """真实执行 HDevelop 脚本并采集变量。

    参数化顺序（v0.2 计划 §M9 第 4 条）：``parameters`` / ``iconic_inputs``
    优先作为 Procedure 的输入控制/图标参数；对没有输入参数的 ``main`` 程序只能
    用 ``constants``，后者只在**隔离目录的临时 XML 副本**里改写，原文件保持
    字节不变。

    ``extra_inputs`` 显式声明输入/资源文件；``extra_input_dirs`` 默认非递归、按文件名排序
    展开目录（最多 200 个文件 / 256 MiB）。复用执行前后指纹核对；目录文件记录相对路径与
    ``declared_via``，静态目录发现标记 ``discovery="list_files"`` 且仅为 best-effort。
    目录声明无效时 Worker 启动前返回字段级错误。动态目录/图像路径缺少声明时，回执返回
    ``inputs_untracked`` / ``input_warnings``，不改变执行状态。重复路径合并并保留最强来源。

    ``outputs`` 默认空集合，只对显式声明的名字即时采样并写入回执。
    ``capture_policy="lightweight"`` 默认在成功后把其余标量/小元组写入 run.json，
    通过 get_run_variables 读取；超预算以 skipped 原因披露，值与 skipped 均不内联回执。
    时间预算从 timeout_seconds 派生（见 contract.lightweight_capture_budget_seconds），
    每次读取前后检查，耗尽即记 capture_time_budget_exceeded 并停止后续读取。
    显式 outputs 优先且不占轻量预算；单次 getter 本身不可中断。
    ``capture_policy="none"`` 关闭轻量捕获；失败路径沿用显式 outputs 的行为。

    M10：``capture_iconic`` / ``capture_control`` 指定「执行成功后把哪些原始对象
    留在 Worker 里」，供之后的 ``inspect_runtime`` 按 run_id/object_ref 使用。
    不指定就不捕获——引用会占 Worker 内存，不能默认全留。

    M13（#34）：``observe`` 是**可选**请求对象。给出时在执行前把它的变量并入
    捕获计划（与显式 capture 去重），执行成功后在同一 Worker epoch 上复用
    Inspector/Viewport 取统计与诊断预览；脚本**只执行一次**。省略时行为与返回
    结构与旧版逐字一致。

    ``detail``（Issue #65 / #69）：可选 ``compact``（默认）/ ``full``。``compact`` 将
    ``dev_calls`` 聚合为键序稳定的频次字典，省略 ``request`` / ``sample`` 回显、
    ``available_control_vars`` 与重复引用说明，并精简 ``worker`` 内部调度明细；
    保留 Issue #66 的 ``warnings``、``failure``、变量采样与关键 SHA/耗时/路径。
    ``full`` 逐字段保持完整结构，磁盘 ``run.json`` 始终完整。
    """
    invalid = _check_response_detail(detail)
    if invalid is not None:
        return invalid
    if capture_policy not in CAPTURE_POLICIES:
        return _error(
            "invalid_argument",
            "capture_policy 必须是 lightweight/none",
            field="capture_policy",
            expected="/".join(CAPTURE_POLICIES),
            actual=capture_policy,
        )
    if not ctx.enabled:
        return ctx.disabled()
    if not (path or "").strip():
        return _error("invalid_argument", "path 不能为空")
    if mode not in MODES:
        return _error("invalid_argument", f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    if extra_inputs is not None and (
        not isinstance(extra_inputs, list)
        or any(not isinstance(value, str) or not value.strip() for value in extra_inputs)
    ):
        return _error(
            "invalid_argument",
            "extra_inputs 必须是非空文件路径字符串组成的列表",
            field="extra_inputs",
            expected="list[str]",
            actual=extra_inputs,
        )
    declared_paths: list[Path] = []
    for index, value in enumerate(extra_inputs or ()):
        try:
            declared_paths.append(Path(value).expanduser().resolve())
        except (OSError, RuntimeError, ValueError) as exc:
            return {
                "ok": False,
                "error": input_file_error(value, f"extra_inputs[{index}]", "resolve", exc),
            }
    if extra_input_dirs is not None and (
        not isinstance(extra_input_dirs, list)
        or any(not isinstance(value, str) or not value.strip() for value in extra_input_dirs)
    ):
        return _error(
            "invalid_argument",
            "extra_input_dirs 必须是非空目录路径字符串组成的列表",
            field="extra_input_dirs",
            expected="list[str]",
            actual=extra_input_dirs,
        )
    declared_dirs: list[Path] = []
    for index, value in enumerate(extra_input_dirs or ()):
        try:
            declared_dirs.append(resolve_input_directory(value, f"extra_input_dirs[{index}]"))
        except ContractError as exc:
            error = {
                "code": exc.kind,
                "kind": exc.kind,
                "message": str(exc),
                "field": exc.field,
                **exc.details,
            }
            return {"ok": False, "error": error}
    observe_request: ObserveRequest | None = None
    capture_plan: dict[str, Any] | None = None
    if observe is not None:
        # 执行前拒绝非法请求：绝不「先跑一遍再看参数对不对」。
        try:
            if not isinstance(observe, Mapping):
                raise ContractError("observe 必须是对象")
            unknown = [str(key) for key in observe if key not in OBSERVE_KEYS]
            if unknown:
                raise ContractError(
                    f"observe 含未知字段: {unknown}；可用字段: {list(OBSERVE_KEYS)}"
                )
            observe_request = ObserveRequest(**dict(observe))
            capture_plan = plan_capture(
                observe_request, list(capture_iconic or ()), list(capture_control or ())
            )
        except (ContractError, ValueError, TypeError) as exc:
            return _error(getattr(exc, "kind", "invalid_argument"), str(exc))
    try:
        sample = SampleSpec(
            limit=_clamp(limit, DEFAULT_SAMPLE_LIMIT, MAX_SAMPLE_LIMIT),
            offset=max(0, int(offset or 0)),
            mode=mode,
        )
        request = RunRequest(
            script=Path(path).expanduser(),
            procedure=procedure or None,
            parameters=dict(parameters or {}),
            iconic_inputs={name: Path(value) for name, value in (iconic_inputs or {}).items()},
            constants=dict(constants or {}),
            outputs=tuple(outputs or ()),
            capture_policy=capture_policy,
            sample=sample,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
            extra_inputs=tuple(declared_paths),
            extra_input_dirs=tuple(declared_dirs),
            capture_iconic=(
                capture_plan["iconic"] if capture_plan else tuple(capture_iconic or ())
            ),
            capture_control=(
                capture_plan["control"] if capture_plan else tuple(capture_control or ())
            ),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error("invalid_argument", str(exc))
    shortage = ctx.space_refusal()
    if shortage is not None:
        return shortage
    assert ctx.controller is not None
    with ctx.lock:
        try:
            result = ctx.controller.run(request, cancel_event=cancel_event)
        except ContractError as exc:
            if exc.details:
                return {
                    "ok": False,
                    "error": {
                        "code": exc.kind,
                        "kind": exc.kind,
                        "message": str(exc),
                        "field": exc.field,
                        **exc.details,
                    },
                }
            return _error(exc.kind, str(exc), field=exc.field)
        # 参数被忽略时必须显式提示：Agent 常以为 "传了就会生效"。
        if request.parameters and not request.targets_procedure:
            result.setdefault("notes", []).append(
                "parameters 只在 Procedure 执行路径生效；本次执行的是 main 程序，"
                "这些输入被忽略。要改老程序里的常量请用 constants（隔离副本改写）。"
            )
        if request.constants and not result.get("constants_applied"):
            result.setdefault("notes", []).append(
                "constants 未生效：" + "；".join(f"{k}: {v}" for k, v in (
                    result.get("constants_skipped") or {}
                ).items())
                if result.get("constants_skipped")
                else "constants 未生效（脚本里没有匹配的字面量赋值）"
            )
        if observe_request is None:
            return compact_run_result(result) if detail == RESPONSE_DETAIL_COMPACT else result
        run_id = str(result.get("run_id") or "")
        assert capture_plan is not None
        observation = observe_run(
            ctx.controller,
            observe_request,
            run_result=result,
            run_id=run_id,
            timeout_seconds=request.timeout_seconds,
            # 观察阶段同样阻塞在 Worker 上：取消必须能打断它，否则「取消」要等
            # 全部观察项跑完才生效。
            cancel_event=cancel_event,
        )
    # 观察是附加信息：execution 的 status/ok/exit_status 保持执行本身的语义。
    result["capture_plan"] = {
        "iconic": list(capture_plan["iconic"]),
        "control": list(capture_plan["control"]),
        "from_observe": list(capture_plan["from_observe"]),
        "explicit_iconic": list(capture_plan["explicit_iconic"]),
        "deduped": capture_plan["deduped"],
        "note": "observe 声明的变量在执行前并入捕获计划，不会在事后重跑脚本补捕获",
    }
    result["observation"] = observation
    return compact_run_result(result) if detail == RESPONSE_DETAIL_COMPACT else result


def get_run_variables(
    ctx: RuntimeToolContext,
    run_id: str,
    names: list[str] | None = None,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_ITEMS,
) -> dict[str, Any]:
    """读取 outputs 采样或成功后的轻量控制值；超预算名字返回 skipped 与原因。"""
    if not ctx.enabled:
        return ctx.disabled()
    if mode not in MODES:
        return _error("invalid_argument", f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    from halcon_mcp.runtime.controller import RuntimeWorkerConfig, load_run, select_variables

    config = RuntimeWorkerConfig(runs_dir=ctx.runs_dir)
    try:
        record = load_run(config, run_id)
    except ContractError as exc:
        return _error(
            "run_expired",
            f"运行记录已过期或不存在：{exc}；未自动重新执行脚本。",
            run_id=run_id,
            run_expired=True,
            available_from_record=False,
        )
    selected = list(names or []) or None
    requested_limit = _clamp(limit, DEFAULT_SAMPLE_LIMIT, MAX_SAMPLE_LIMIT)
    requested_offset = max(0, int(offset or 0))
    result = select_variables(
        record, selected, limit=requested_limit, offset=requested_offset, mode=mode
    )
    needs_live = [
        name for name, entry in result["variables"].items()
        if not entry.get("available_from_record")
    ]
    if needs_live and ctx.controller is not None and hasattr(ctx.controller, "read_variables"):
        with ctx.lock:
            live = ctx.controller.read_variables(
                run_id, needs_live, limit=requested_limit, offset=requested_offset, mode=mode
            )
        live_names = []
        for name in needs_live:
            if name in live.get("variables", {}):
                result["variables"][name] = live["variables"][name]
                if live["variables"][name].get("source") == "runtime_capture":
                    live_names.append(name)
        if live_names:
            result["source"] = "runtime_capture" if len(live_names) == len(needs_live) else "mixed"
        if live.get("error", {}).get("kind") == "run_expired":
            result.update(
                ok=False,
                error=live["error"],
                run_expired=True,
                available_from_record=False,
                note="运行结果不可续读；未自动重新执行脚本。调用方可自行决定是否重新运行。",
            )
    return result


def inspect_runtime(
    ctx: RuntimeToolContext,
    run_id: str,
    object_ref: str | None = None,
    object_type: str | None = None,
    metrics: list[str] | None = None,
    region_ref: str | None = None,
    image_ref: str | None = None,
    channel: int | str | None = None,
    object_indices: list[int] | None = None,
    domain_policy: str = DOMAIN_INTERSECTION,
    detail: str = DETAIL_SUMMARY,
    limit: int = DEFAULT_INSPECT_LIMIT,
    offset: int = 0,
    point_offset: int = 0,
    pixels: list[list[int]] | None = None,
    percentiles: list[float] | None = None,
    max_bytes: int = DEFAULT_INSPECT_BYTES,
    time_budget_ms: float = DEFAULT_TIME_BUDGET_MS,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """M10：统一对象检查 + M10.1 Region×Image 灰度/颜色统计。

    两种模式二选一：

    - ``object_ref``：检查 HTuple / Image / Region / XLD 的属性（按 object_type
      自动给出 allowed_metrics；不适用指标返回 allowed_metrics，不编造结果）；
    - ``region_ref`` + ``image_ref``：按对象索引返回灰度/颜色统计。
    """
    if not ctx.enabled:
        return ctx.disabled()
    if not (run_id or "").strip():
        return _error("invalid_argument", "run_id 不能为空")
    if object_type is not None and object_type not in OBJECT_TYPES:
        return _error(
            "invalid_argument", f"object_type 必须是 {'/'.join(OBJECT_TYPES)}: {object_type!r}"
        )
    if detail not in DETAILS:
        return _error("invalid_argument", f"detail 必须是 {'/'.join(DETAILS)}: {detail!r}")
    if domain_policy not in DOMAIN_POLICIES:
        return _error(
            "invalid_argument",
            f"domain_policy 必须是 {'/'.join(DOMAIN_POLICIES)}: {domain_policy!r}",
        )
    normalized = normalize_metrics(metrics)
    if region_ref:
        unknown = [name for name in normalized if name not in REGION_STAT_METRICS]
        if unknown:
            return _error(
                "unsupported_metric",
                f"Region×Image 统计不支持这些指标: {unknown}；可用: {list(REGION_STAT_METRICS)}",
                allowed_metrics=list(REGION_STAT_METRICS),
            )
    if channel is not None and channel != CHANNEL_ALL:
        if isinstance(channel, str):
            try:
                channel = int(channel)
            except ValueError:
                return _error("invalid_argument", f"channel 必须是 >=1 的整数或 'all': {channel!r}")
        if isinstance(channel, bool) or not isinstance(channel, int) or channel < 1:
            return _error("invalid_argument", f"channel 必须是 >=1 的整数或 'all': {channel!r}")
    try:
        request = InspectRequest(
            run_id=run_id.strip(),
            object_ref=object_ref or None,
            object_type=object_type,
            metrics=normalized,
            region_ref=region_ref or None,
            image_ref=image_ref or None,
            channel=channel,
            object_indices=tuple(object_indices or ()) or None,
            domain_policy=domain_policy,
            detail=detail,
            limit=_clamp(limit, DEFAULT_INSPECT_LIMIT, MAX_INSPECT_LIMIT),
            offset=max(0, int(offset or 0)),
            point_offset=max(0, int(point_offset or 0)),
            pixels=tuple((int(pair[0]), int(pair[1])) for pair in (pixels or ())),
            percentiles=tuple(float(value) for value in (percentiles or (50.0,))),
            # 只夹上限：下界必须由 InspectRequest 显式拒绝（见 MIN_INSPECT_BYTES），
            # 否则「把 1 B 悄悄抬成 17 B」会让调用方以为预算被满足了。
            max_bytes=(
                DEFAULT_INSPECT_BYTES
                if max_bytes is None
                else min(int(max_bytes), MAX_INSPECT_BYTES)
            ),
            time_budget_ms=min(float(time_budget_ms or DEFAULT_TIME_BUDGET_MS), MAX_TIME_BUDGET_MS),
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except ContractError as exc:
        return _error(exc.kind, str(exc))
    except (ValueError, TypeError, IndexError) as exc:
        return _error("invalid_argument", str(exc))
    assert ctx.controller is not None
    with ctx.lock:
        try:
            return ctx.controller.inspect(request)
        except ContractError as exc:
            # 保留具体类别（cross_run_reference / object_not_found / image_required ...），
            # 否则 Agent 只能看到笼统的 invalid_argument。
            return _error(exc.kind, str(exc))


def open_view(
    ctx: RuntimeToolContext,
    image_path: str | None = None,
    image_ref: str | None = None,
    run_id: str | None = None,
    viewport_width: int = DEFAULT_VIEWPORT_WIDTH,
    viewport_height: int = DEFAULT_VIEWPORT_HEIGHT,
    zoom: float = DEFAULT_ZOOM,
    center_row: float | None = None,
    center_column: float | None = None,
    layers: Mapping[str, Any] | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """M11：打开一个持久视图（``view_id``），绑定图像文件或已捕获的 Image 对象。

    只建立状态并读取图像元数据/引用，**不写任何 PNG**；像素在 ``capture_view``
    时按当前视野生成。原始图像对象与文件都不被修改。
    """
    if not ctx.enabled:
        return ctx.disabled()
    try:
        request = OpenViewRequest(
            image_path=image_path,
            image_ref=image_ref,
            run_id=run_id,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            zoom=zoom,
            center_row=center_row,
            center_column=center_column,
            layers=layers,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error(getattr(exc, "kind", "invalid_argument"), str(exc))
    payload: dict[str, Any] = {
        "image_path": request.image_path,
        "image_ref": request.image_ref,
        "run_id": request.run_id,
        "viewport_width": request.viewport_width,
        "viewport_height": request.viewport_height,
        "zoom": request.zoom,
        "center_row": request.center_row,
        "center_column": request.center_column,
        "layers": dict(request.layers) if request.layers else None,
    }
    return _view_call(
        ctx,
        "open",
        payload,
        image_path=Path(request.image_path).expanduser() if request.image_path else None,
        timeout_seconds=request.timeout_seconds,
    )


def update_view(
    ctx: RuntimeToolContext,
    view_id: str,
    center_row: float | None = None,
    center_column: float | None = None,
    pan_row: float | None = None,
    pan_column: float | None = None,
    zoom: float | None = None,
    zoom_factor: float | None = None,
    focus_object_ref: str | None = None,
    focus_index: int | None = None,
    focus_padding: float = 0.1,
    focus_run_id: str | None = None,
    viewport_width: int | None = None,
    viewport_height: int | None = None,
    layers: Mapping[str, Any] | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """M11：调整已有视图（center / pan / zoom / zoom_factor / focus / 图层）。

    ``pan`` 与 ``focus_padding`` 的单位都是**显示像素/比例**：pan 按当前 zoom
    换算回原图坐标，focus 让目标 bbox（含 padding）铺满视野。
    """
    if not ctx.enabled:
        return ctx.disabled()
    try:
        request = UpdateViewRequest(
            view_id=view_id,
            center_row=center_row,
            center_column=center_column,
            pan_row=pan_row,
            pan_column=pan_column,
            zoom=zoom,
            zoom_factor=zoom_factor,
            focus_object_ref=focus_object_ref,
            focus_index=focus_index,
            focus_padding=focus_padding,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            layers=layers,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error(getattr(exc, "kind", "invalid_argument"), str(exc))
    payload: dict[str, Any] = {
        "view_id": request.view_id,
        "center_row": request.center_row,
        "center_column": request.center_column,
        "pan_row": request.pan_row,
        "pan_column": request.pan_column,
        "zoom": request.zoom,
        "zoom_factor": request.zoom_factor,
        "focus_object_ref": request.focus_object_ref,
        "focus_index": request.focus_index,
        "focus_padding": request.focus_padding,
        "focus_run_id": focus_run_id,
        "viewport_width": request.viewport_width,
        "viewport_height": request.viewport_height,
        "layers": dict(request.layers) if request.layers else None,
    }
    return _view_call(ctx, "update", payload, timeout_seconds=request.timeout_seconds)


def capture_view(
    ctx: RuntimeToolContext,
    view_id: str,
    mode: str = MODE_DISPLAY,
    roi: list[int] | None = None,
    include_layers: bool = True,
    layers: Mapping[str, Any] | None = None,
    max_pixels: int = MAX_CAPTURE_PIXELS,
    timeout_seconds: float | None = None,
    detail: str = DEFAULT_RESPONSE_DETAIL,
) -> dict[str, Any]:
    """M11：输出当前视野（display）与/或原尺寸 ROI（native_roi）。

    ``mode=native_roi`` 给原采样网格的无损裁剪（可给 ``roi=[r1,c1,r2,c2]``
    直接按原图坐标取块）；``mode=display`` 给当前 zoom/pan 的呈现图，附
    ``fidelity`` 与双向坐标映射。

    ``detail``（Issue #65 / #71）：``compact``（默认）省略顶层 ``source``、
    ``display.row_column_transform``、``native_roi`` 重复坐标与重复的图层配置；
    完整源信息位于 ``view.source``，坐标映射位于 ``geometry``。``full`` 逐字段保留
    既有结构；两者均保留路径、SHA、保真度及源对象未变证据，像素与内部结果保持完整。
    """
    invalid = _check_response_detail(detail)
    if invalid is not None:
        return invalid
    if not ctx.enabled:
        return ctx.disabled()
    try:
        request = CaptureViewRequest(
            view_id=view_id,
            mode=mode,
            roi=roi,
            include_layers=include_layers,
            layers=layers,
            max_pixels=max_pixels,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error(getattr(exc, "kind", "invalid_argument"), str(exc))
    payload: dict[str, Any] = {
        "view_id": request.view_id,
        "mode": request.mode,
        "roi": list(request.roi) if request.roi else None,
        "include_layers": request.include_layers,
        "layers": dict(request.layers) if request.layers else None,
        "max_pixels": request.max_pixels,
    }
    result = _view_call(ctx, "capture", payload, timeout_seconds=request.timeout_seconds)
    return compact_capture_result(result) if detail == RESPONSE_DETAIL_COMPACT else result


def close_views(ctx: RuntimeToolContext, view_id: str | None = None) -> dict[str, Any]:
    """关闭视图（``view_id`` 省略时关闭全部）；不释放 run 的对象引用。"""
    if not ctx.enabled:
        return ctx.disabled()
    payload: dict[str, Any] = {"view_id": view_id} if view_id else {}
    return _view_call(ctx, "close", payload, timeout_seconds=DEFAULT_TIMEOUT_SECONDS)


def _view_call(
    ctx: RuntimeToolContext,
    action: str,
    payload: dict[str, Any],
    *,
    image_path: Path | None = None,
    timeout_seconds: float,
) -> dict[str, Any]:
    if not ctx.enabled:
        return ctx.disabled()
    assert ctx.controller is not None
    with ctx.lock:
        try:
            view = getattr(ctx.controller, "view", None)
            if not callable(view):
                return _error(
                    "runtime_unavailable",
                    "当前控制器不支持 Viewport（缺少 view 方法）",
                )
            result: dict[str, Any] = view(
                action,
                payload,
                image_path=image_path,
                timeout_seconds=timeout_seconds,
            )
            return result
        except ContractError as exc:
            return _error(exc.kind, str(exc))


def sweep_parameters(
    ctx: RuntimeToolContext,
    script: str,
    grid: Mapping[str, Any],
    base_constants: Mapping[str, Any] | None = None,
    outputs: list[str] | None = None,
    output_mapping: Mapping[str, Any] | None = None,
    object_name: str = "SelectedRegions",
    image_name: str = "Image",
    golden: Mapping[str, Any] | None = None,
    golden_path: str | None = None,
    max_runs: int | None = None,
    max_seconds: float | None = None,
    timeout_seconds: float | None = None,
    sample_limit: int | None = None,
    stop_on_pass: bool = True,
    iou_threshold: float = DEFAULT_IOU_THRESHOLD,
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE,
    name: str | None = None,
    evidence_dir: str | None = None,
    include_overlay: bool = True,
    input_paths: list[str] | None = None,
    image_path: str | None = None,
    *,
    procedure: str | None = None,
    parameters: Mapping[str, Any] | None = None,
    iconic_inputs: Mapping[str, str] | None = None,
    objectives: list[dict[str, Any]] | None = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """M12：受限网格搜索参数，用真实运行指标 + 独立 Golden 判优。

    与 M9 的执行路径完全一致：每个候选都走 ``RuntimeController.run()``（隔离
    副本改写常量、原脚本字节不变、超时/取消照常生效），并把 ``run.json`` 落盘，
    因此每行实验表都能回指一次真实运行。**数量相同不判通过**：判定只看与
    Golden 的空间一一对应与差异归因。

    ``image_path``（Ticket #3）显式声明**哪一张输入图是 Golden 的来源原图**：
    多图脚本缺了它就只能得到 ``unverified``（附 ``ambiguous_inputs`` 与候选清单），
    不会被悄悄当成「第一张图」。

    ``output_mapping``（Ticket #5）显式声明评价所需的四个角色各对应程序里的哪个
    变量名；省略时沿用硬币案例配置，**省略映射的旧请求**行为不变（隐式映射走
    软缺失）。显式声明即启用严格校验：四个角色缺一即 ``output_variable_missing``，
    这是 #5 的兼容性变更，见开发报告风险表。

    ``sample_limit`` 是逐对象数组的采样上限（默认 128，范围 1..
    ``MAX_SWEEP_SAMPLE_LIMIT``）：对象多于它时数组被裁剪，``budget.sample_limit`` /
    ``budget.trimmed``（种类，本票为 ``["sample_items"]``）/ ``budget.trimmed_outputs``
    与条目的 ``output_truncated`` 会如实披露，判定随之降级为 ``unverified``。越界
    直接拒绝，不静默夹值。
    """
    if not ctx.enabled:
        return ctx.disabled()
    if not (script or "").strip():
        return _error("invalid_argument", "script 不能为空")
    if iou_threshold <= 0 or iou_threshold > 1:
        return _error("invalid_argument", "iou_threshold 必须在 (0, 1]")
    if center_tolerance < 0:
        return _error("invalid_argument", "center_tolerance 必须 >= 0")
    if sample_limit is not None:
        # bool 是 int 的子类：``sample_limit=true`` 必须拒绝，不能被读成 1。
        if isinstance(sample_limit, bool) or not isinstance(sample_limit, int):
            return _error(
                "invalid_argument",
                f"sample_limit 必须是整数，收到 {sample_limit!r}",
                field="sample_limit",
                expected=f"1..{MAX_SWEEP_SAMPLE_LIMIT}",
                actual=sample_limit,
            )
        if not 1 <= sample_limit <= MAX_SWEEP_SAMPLE_LIMIT:
            return _error(
                "invalid_argument",
                f"sample_limit 必须在 1..{MAX_SWEEP_SAMPLE_LIMIT}，收到 {sample_limit}",
                field="sample_limit",
                expected=f"1..{MAX_SWEEP_SAMPLE_LIMIT}",
                actual=sample_limit,
            )
    try:
        mapping_value = parse_output_mapping(output_mapping)
    except ExperimentError as exc:
        # 只收窄到 ``parse_output_mapping`` 真正会抛的那一种：它内部的编程错误
        # （AttributeError/TypeError 等）必须冒泡成缺陷，而不是伪装成用户请求非法。
        return _error_from_exception(exc, fallback="output_mapping_invalid")
    try:
        golden_value = parse_inline_golden(golden)
    except Exception as exc:
        return _error_from_exception(exc, fallback="golden_invalid")
    try:
        objective_values = parse_objectives(objectives)
    except ObjectivesError as exc:
        # Ticket #7：声明非法（未知指标/方向/阈值类型）整单拒绝，附结构化字段与
        # allowed_metrics；不猜一个默认目标继续跑。
        return _objectives_error(exc)
    sweep_controller = ctx.controller
    assert sweep_controller is not None
    run_limit = max(1, min(int(max_runs or DEFAULT_MAX_RUNS), MAX_SWEEP_RUNS))
    time_limit = max(1.0, min(float(max_seconds or DEFAULT_MAX_SECONDS), MAX_SWEEP_SECONDS))
    request = SweepRequest(
        script=Path(script).expanduser(),
        grid=dict(grid or {}),
        base_constants=dict(base_constants or {}),
        output_mapping=mapping_value,
        # 是否显式声明映射决定缺 count 时的语义：没声明走旧路径（推导），
        # 声明了必须被真实执行验证。见 ``read_output_values(strict=...)``。
        mapping_declared=output_mapping is not None,
        outputs=tuple(outputs or ()),
        sample_limit=SWEEP_SAMPLE_LIMIT if sample_limit is None else sample_limit,
        object_name=object_name,
        image_name=image_name,
        # 不管调用方怎么配，几何比较的两个对象都必须捕获，否则无法判定。
        capture_iconic=tuple(dict.fromkeys((object_name, image_name))),
        name=name,
        max_runs=run_limit,
        max_seconds=time_limit,
        timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_PER_RUN),
        stop_on_pass=bool(stop_on_pass),
        iou_threshold=float(iou_threshold),
        center_tolerance=float(center_tolerance),
        evidence_dir=Path(evidence_dir).expanduser() if evidence_dir else None,
        golden=golden_value,
        golden_path=Path(golden_path).expanduser() if golden_path else None,
        include_overlay=bool(include_overlay),
        input_paths=tuple(Path(path).expanduser() for path in (input_paths or ())),
        image_path=Path(image_path).expanduser() if image_path else None,
        procedure=procedure or None,
        parameters=dict(parameters or {}),
        iconic_inputs={name: Path(value) for name, value in (iconic_inputs or {}).items()},
        objectives=objective_values,
    )
    if request.golden_path is not None and not request.golden_path.is_file():
        return _error(
            "golden_missing",
            f"golden_path 指向的文件不存在: {request.golden_path}",
        )
    # Ticket #6：Procedure 输入组合错误必须在**任何副作用之前**拒绝（不建证据目录、
    # 不写所有权标记、不启动候选），因此和 golden_missing 一样放在锁外的前置校验里。
    try:
        validate_procedure_inputs(request)
    except (ContractError, ExperimentError) as exc:
        return _error_from_exception(exc)
    with ctx.lock:
        try:
            return run_sweep(sweep_controller, request, cancel_event=cancel_event)
        except ContractError as exc:
            return _error(exc.kind, str(exc))
        except ExperimentError as exc:
            # 输出映射 / Procedure 输入组合的结构化诊断在编排深处才可能抛出。
            return _error_from_exception(exc)
        except ValueError as exc:
            # golden_path 的文件在 run_sweep 里才被读入，因此字段级诊断必须同样
            # 从这里透出——否则「内联 Golden 有 field，文件 Golden 没有」。
            return _error_from_exception(exc, fallback="invalid_argument")


def compare_runs(
    ctx: RuntimeToolContext,
    run_ids: list[str],
    golden: Mapping[str, Any] | None = None,
    golden_path: str | None = None,
    object_name: str = "SelectedRegions",
    image_name: str = "Image",
    iou_threshold: float = DEFAULT_IOU_THRESHOLD,
    center_tolerance: float = DEFAULT_CENTER_TOLERANCE,
    evidence_dir: str | None = None,
    timeout_seconds: float | None = None,
    image_path: str | None = None,
    objectives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """M12：比较多个 run 的分割轮廓与指标，**拒绝「数量正确即通过」**。

    几何优先读 ``<run_dir>/shapes.json``（``sweep_parameters`` 会落盘），
    否则在**当前** Worker 会话里实时抽取；引用跨进程会返回 ``object_expired``，
    此时明确说明「请在同一会话运行或改用 sweep_parameters」，不假装比较过。

    ``image_path``（Ticket #3）与 ``sweep_parameters`` 同义：显式指定哪一张输入图
    是 Golden 的来源原图，两个工具共用同一套身份判定。
    """
    if not ctx.enabled:
        return ctx.disabled()
    cleaned = [str(run_id).strip() for run_id in (run_ids or []) if str(run_id).strip()]
    if len(cleaned) < 2:
        return _error("invalid_argument", "compare_runs 至少需要两个 run_id")
    if iou_threshold <= 0 or iou_threshold > 1:
        return _error("invalid_argument", "iou_threshold 必须在 (0, 1]")
    try:
        golden_value = parse_inline_golden(golden)
    except Exception as exc:
        return _error_from_exception(exc, fallback="golden_invalid")
    try:
        compare_objectives = parse_objectives(objectives)
    except ObjectivesError as exc:
        return _objectives_error(exc)
    compare_controller = ctx.controller
    assert compare_controller is not None
    request = CompareRequest(
        run_ids=tuple(cleaned),
        golden=golden_value,
        golden_path=Path(golden_path).expanduser() if golden_path else None,
        object_name=object_name,
        image_name=image_name,
        iou_threshold=float(iou_threshold),
        center_tolerance=float(center_tolerance),
        timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_PER_RUN),
        evidence_dir=Path(evidence_dir).expanduser() if evidence_dir else None,
        image_path=Path(image_path).expanduser() if image_path else None,
        objectives=compare_objectives,
    )
    if request.golden_path is not None and not request.golden_path.is_file():
        return _error(
            "golden_missing",
            f"golden_path 指向的文件不存在: {request.golden_path}",
        )
    with ctx.lock:
        try:
            return _compare_runs(compare_controller, request, runs_dir=ctx.runs_dir)
        except ContractError as exc:
            return _error(exc.kind, str(exc))
        except ValueError as exc:
            # 同 sweep：golden_path 的加载发生在深处，诊断字段要一并透出。
            return _error_from_exception(exc, fallback="invalid_argument")


def build_golden(
    ctx: RuntimeToolContext,
    image_path: str,
    output_path: str | None = None,
    background_mask: int = 41,
    offset: float = 4.0,
    min_area: int = 1300,
    max_area: int = 2100,
    mark_verified: bool = False,
    verified_by: str | None = None,
    purpose: str = GOLDEN_PURPOSE_CANDIDATE,
    review: Mapping[str, Any] | None = None,
    evidence_dir: str | None = None,
) -> dict[str, Any]:
    """用独立管线从图像生成 **候选** Golden，并可落盘成 JSON。

    这是开发/验收工具，不是判定工具：``mark_verified`` 默认关闭，只有人工或
    独立验收方审核后才应置为 true。未标 verified 的 Golden 只会让
    ``sweep_parameters``/``compare_runs`` 走探索模式。

    **不自我认证**（Ticket #2 / ADR-0005）：``mark_verified=true`` 必须同时给出
    完整审核证据 ``review={reviewer, reviewed_at, method, annotation_sha256}``，
    否则结构化拒绝 ``golden_review_incomplete`` 且不落盘。``purpose`` 声明这份
    Golden 的用途（candidate / mechanism_test / formal_review）；mechanism_test
    只验证判定逻辑，不构成人工精度验收。
    """
    if not ctx.enabled:
        return ctx.disabled()
    if not (image_path or "").strip():
        return _error("invalid_argument", "image_path 不能为空")
    if min_area <= 0 or max_area <= min_area:
        return _error("invalid_argument", "需要 0 < min_area < max_area")
    image = Path(image_path).expanduser()
    if not image.is_file():
        return _error("input_missing", f"图像文件不存在: {image}")
    controller = ctx.controller
    assert controller is not None
    with ctx.lock:
        try:
            payload = controller.experiment(
                "golden",
                {
                    "image_path": str(image.resolve()),
                    "background_mask": int(background_mask),
                    "offset": float(offset),
                    "min_area": int(min_area),
                    "max_area": int(max_area),
                },
                run_id="",
                timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
            )
        except ContractError as exc:
            return _error(exc.kind, str(exc))
    if not payload.get("ok"):
        return payload
    from halcon_mcp.runtime.experiment_contract import (
        GOLDEN_PIPELINE_NOTE,
        ExperimentError,
        golden_from_dict,
        save_golden,
    )

    review_payload: dict[str, Any] | None = None
    if isinstance(review, Mapping):
        review_payload = dict(review)
    elif review is not None:
        return _error(
            "golden_invalid",
            f"review 必须是对象，实际是 {type(review).__name__}",
            field="review",
            expected="object",
        )
    if mark_verified:
        rejection = _verify_review_completeness(
            review_payload, purpose=purpose, verified_by=verified_by
        )
        if rejection is not None:
            return rejection
    candidate = {
        "schema_version": GOLDEN_SCHEMA_VERSION,
        "kind": "m12_coin_golden",
        "source_image_sha256": payload.get("image_sha256"),
        # Ticket #3：写下生成这份 Golden 的原图路径，后续才能检测「同路径内容替换」。
        "source_image_path": str(image.expanduser().resolve()),
        "method": payload.get("method"),
        "note": GOLDEN_PIPELINE_NOTE,
        "purpose": purpose,
        "verified": mark_verified,
        "verified_by": verified_by or _reviewer_of(review_payload),
        "shapes": payload.get("shapes"),
    }
    if review_payload is not None:
        candidate["review"] = review_payload
    try:
        golden = golden_from_dict(candidate, source="build_golden")
    except ExperimentError as exc:
        # 指纹冲突/类型错误：明确拒绝，不写半个 Golden 文件。
        return _error_from_exception(exc, fallback="golden_invalid")
    result: dict[str, Any] = {
        "ok": True,
        "image_path": str(image),
        "image_sha256": payload.get("image_sha256"),
        "source_image_path": golden.source_image_path,
        "image_width": payload.get("image_width"),
        "image_height": payload.get("image_height"),
        "count": len(golden.shapes),
        "purpose": golden.purpose,
        "verified": golden.verified,
        "verified_by": golden.verified_by,
        "review": golden.review.as_dict() if golden.review is not None else None,
        "method": golden.method,
        "note": golden.note,
        "golden": golden.as_dict(include_runs=True),
        "verification_note": _verification_note(golden),
        # 明确区分「输入图 sha」与「Golden 文件 sha」：报告里曾把前者当作后者引用。
        "golden_sha256": None,
        "golden_file": None,
    }
    if output_path:
        target = Path(output_path).expanduser()
        if not target.is_absolute() and evidence_dir:
            target = Path(evidence_dir).expanduser() / target
        saved = save_golden(golden, target)
        result["saved"] = saved
        result["golden_sha256"] = saved.get("sha256")
        result["golden_file"] = saved.get("path")
    return result


def _reviewer_of(review: Mapping[str, Any] | None) -> str | None:
    """从 review 块里取审核人，**不假设字段存在**（mark_verified=false 时可能缺）。"""
    if not review:
        return None
    reviewer = review.get("reviewer")
    return str(reviewer) if reviewer else None


def _verify_review_completeness(
    review: Mapping[str, Any] | None,
    *,
    purpose: str,
    verified_by: str | None = None,
) -> dict[str, Any] | None:
    """写入门禁：``mark_verified=true`` 时审核证据必须齐全（Ticket #2）。

    返回 ``None`` 表示可以写；否则返回结构化拒绝。注意这里只管**新写入**：
    读取旧文件时 ``verified=true`` 缺证据仍按票据降级为 UNVERIFIED，不改读入行为。

    ``purpose=formal_review`` 额外要求 ``record``（可追溯的审核记录位置/标识），
    并要求 ``verified_by`` 与 ``review.reviewer`` 不冲突——同一份 Golden 不能有两个
    互相矛盾的「审核人」。
    """
    from halcon_mcp.runtime.experiment_contract import (
        GOLDEN_PURPOSE_FORMAL,
        REVIEW_FIELDS,
    )

    required = (*REVIEW_FIELDS, "record") if purpose == GOLDEN_PURPOSE_FORMAL else REVIEW_FIELDS
    if review is None:
        return _error(
            "golden_review_incomplete",
            "mark_verified=true 但未提供 review 审核证据：生成管线不得自我认证。"
            "请先完成独立人工审核，再传 review={reviewer, reviewed_at, method, "
            "annotation_sha256}。（formal_review 还需 record）",
            missing_review_fields=list(required),
        )
    missing = [name for name in required if not str(review.get(name) or "").strip()]
    if missing:
        return _error(
            "golden_review_incomplete",
            "mark_verified=true 但审核证据不完整，缺：" + "、".join(missing)
            + "。审核必须可追溯到人、带时区的时间、方法与实际标注指纹"
            + "（formal_review 还需 record）。",
            missing_review_fields=missing,
        )
    reviewer = str(review.get("reviewer") or "").strip()
    if verified_by and verified_by.strip() and verified_by.strip() != reviewer:
        return _error(
            "golden_invalid",
            f"verified_by={verified_by!r} 与 review.reviewer={reviewer!r} 不一致："
            "同一份 Golden 只能有一个审核人，请统一后再写。",
            field="verified_by",
            expected=reviewer,
            actual=verified_by,
        )
    return None


def _verification_note(golden: Golden) -> str:
    """按用途与审核证据给出准确的结论性质说明。"""
    from halcon_mcp.runtime.experiment_contract import (
        GOLDEN_PURPOSE_FORMAL,
        GOLDEN_PURPOSE_MECHANISM,
    )

    if not golden.verified:
        return (
            "mark_verified=false：这是候选真值，只能作为探索依据；"
            "独立审核后再置 true 才能用于精度验收"
        )
    if golden.purpose == GOLDEN_PURPOSE_MECHANISM:
        return (
            "mechanism_test：本 Golden 仅用于验证判定逻辑本身，"
            "不构成人工精度验收；正式精度仍需独立人工审核证据"
        )
    if golden.purpose == GOLDEN_PURPOSE_FORMAL and not golden.missing_review_fields:
        return "formal_review：审核证据齐全，可作为精度验收依据（仍需同图 SHA-256 一致）"
    if golden.purpose == GOLDEN_PURPOSE_FORMAL:
        return (
            "formal_review 的审核证据不全（缺 "
            + "、".join(f"review.{name}" for name in golden.missing_review_fields)
            + "）：结论为 UNVERIFIED"
        )
    return (
        f"verified=true 但 purpose={golden.purpose}：几何判定可用，"
        "精度结论仍需 purpose=formal_review 且有完整审核证据（含 record）"
    )


def release_runtime_objects(
    ctx: RuntimeToolContext,
    run_id: str | None = None,
    *,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """释放 Worker 里的对象引用（run_id 为空释放全部）。"""
    if not ctx.enabled:
        return ctx.disabled()
    assert ctx.controller is not None
    with ctx.lock:
        try:
            return ctx.controller.release_objects((run_id or "").strip(), cancel_event=cancel_event)
        except ContractError as exc:
            return _error("invalid_argument", str(exc))


def dumps_tool(payload: Mapping[str, Any]) -> str:
    """与知识 MCP 的 ``tools.dumps`` 保持一致的序列化格式。"""
    return dumps(payload)


__all__ = [
    "Controller",
    "RuntimeToolContext",
    "build_golden",
    "capture_view",
    "close_views",
    "compare_runs",
    "dumps_tool",
    "get_run_variables",
    "inspect_runtime",
    "open_view",
    "release_runtime_objects",
    "run_hdevelop",
    "sweep_parameters",
    "update_view",
    "validate_hdevelop",
]
