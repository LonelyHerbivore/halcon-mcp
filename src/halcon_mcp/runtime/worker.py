"""M9 Runtime Worker 子进程入口（需要 ``halcon`` 绑定）。

角色：**只执行、只采集，不做策略判断**。超时/取消/重启/清理全部由父进程
:mod:`halcon_mcp.runtime.controller` 负责，因为一个被 HALCON 卡住的进程只能
被外部杀死。

协议（父进程 ↔ Worker）：

- 父进程每行写一个 JSON 请求 ``{"job_id", "job_path", "result_path"}`` 到 stdin；
- Worker 从 ``job_path`` 读作业、执行、把结果原子写入 ``result_path``；
- 完成后向 stdout 打印 ``WORKER_DONE <job_id>`` 一行。
- stdout 其余内容（HALCON 自身可能打印的东西）被父进程忽略，不参与协议。

**实测约束（违反会导致原生崩溃或错误结论）**：

1. ``execute()`` 失败后**绝不读 iconic**：``get_iconic_var_by_name`` 会触发
   ``OSError: access violation``（M8 D3）。失败路径只读控制变量与错误信息。
2. 控制变量一律是 ``list``，单值也是长度 1 的 list；Iconic 是 ``HObject``，
   多对象统计禁用 ``*_s`` 算子。
3. ``HDevProgram`` 构造本身就会解析并编译语法，纯文本/语法错会在这里就抛。
4. ``dev_*`` 必须由 ``HDevOperatorBase`` 全量覆盖（17 个方法），否则 HALCON 包成
   ``#5``；``dev_close_window`` 必须**真正** ``close_window``（M8 N1：只记录会
   让窗口帧缓冲随引用一起滞留，800×800 每窗约 5 MB）。
5. 一个 Worker 进程内可以连续执行多个作业；父进程在作业失败或被杀后回收进程，
   下次执行再拉起新进程——这就是「Worker 重启」。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import traceback
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_SRC = PROJECT_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from halcon_mcp.runtime.contract import (  # noqa: E402
    CAPTURE_POLICY_LIGHTWEIGHT,
    DEFAULT_CAPTURE_POLICY,
    DEFAULT_TIMEOUT_SECONDS,
    KIND_INVALID_REQUEST,
    KIND_UNKNOWN,
    LIGHTWEIGHT_MAX_STRING_BYTES,
    LIGHTWEIGHT_MAX_TOTAL_BYTES,
    LIGHTWEIGHT_MAX_TOTAL_ITEMS,
    LIGHTWEIGHT_MAX_TUPLE_ITEMS,
    LIGHTWEIGHT_MAX_VARIABLE_BYTES,
    LIGHTWEIGHT_MAX_VARIABLES,
    STATUS_FAILED,
    STATUS_OK,
    ContractError,
    classify_runtime_error,
    describe_diagnostic_error,
    describe_value,
    lightweight_capture_budget_seconds,
    map_error_locations,
    parse_error_location,
    parse_operator_name,
    runtime_error_code,
)
from halcon_mcp.versioning import (  # noqa: E402
    RuntimeIdentity,
    VersionPolicyError,
    halcon_bin_from_path,
    knowledge_compatibility,
    parse_version,
    read_install_version,
)

DONE_MARKER = "WORKER_DONE"
# 本进程的对象引用表（M10）。epoch 是**进程级**随机值：controller 用它区分
# 「同一个 Worker」与「重启后的新 Worker」，从而把失效原因说成 worker_restarted。
WORKER_EPOCH = os.environ.get("HALCON_MCP_WORKER_EPOCH") or uuid.uuid4().hex
_STORE: Any = None
_RUNTIME_IDENTITY: RuntimeIdentity | None = None


def object_store() -> Any:
    """惰性创建本进程的对象引用存储（只有真正执行过作业的进程才会加载）。"""
    global _STORE
    if _STORE is None:
        from halcon_mcp.runtime.inspector import ObjectStore

        _STORE = ObjectStore(epoch=WORKER_EPOCH)
    return _STORE


# 与 halcon.hdev_operator.HDevOperatorBase 声明的 17 个方法一一对应（M8 D2）。
DEV_OPERATOR_NAMES = (
    "dev_clear_window",
    "dev_close_window",
    "dev_disp_text",
    "dev_display",
    "dev_get_window",
    "dev_open_window",
    "dev_set_color",
    "dev_set_colored",
    "dev_set_contour_style",
    "dev_set_draw",
    "dev_set_line_width",
    "dev_set_lut",
    "dev_set_paint",
    "dev_set_part",
    "dev_set_shape",
    "dev_set_window",
    "dev_set_window_extents",
)


class SilentDevOperators:
    """``dev_*`` 的不可见实现：记录调用、真关窗口、绝不冒充图形窗口。

    M8 N1 的修复点：``dev_close_window`` 调 ``halcon.close_window`` 并置空，
    而不是只 append 一条记录。窗口帧缓冲只有在真正关闭后才释放；只要
    recorder（及其 ``_window``）还被引用，``HHandle.__del__`` 兜底也救不回来。
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self._window: Any = None
        self._closed_windows = 0

    def _record(self, name: str) -> None:
        self.calls.append(name)

    def dev_clear_window(self) -> None:
        self._record("dev_clear_window")

    def dev_close_window(self) -> None:
        ha = _halcon()
        self._record("dev_close_window")
        if self._window is not None:
            with contextlib.suppress(Exception):
                ha.close_window(self._window)
                self._closed_windows += 1
            self._window = None

    def dev_open_window(
        self, row: Any, column: Any, width: Any, height: Any, background: Any
    ) -> Any:
        ha = _halcon()
        self._record("dev_open_window")
        # 先关掉上一个，避免"重复 open 而不 close"的程序堆积窗口。
        if self._window is not None:
            with contextlib.suppress(Exception):
                ha.close_window(self._window)
                self._closed_windows += 1
            self._window = None
        self._window = ha.open_window(
            int(_scalar(row)),
            int(_scalar(column)),
            int(_scalar(width)),
            int(_scalar(height)),
            0,
            "invisible",
            "",
        )
        return self._window

    def dev_set_window(self, _window: Any) -> None:
        self._record("dev_set_window")

    def dev_get_window(self) -> Any:
        self._record("dev_get_window")
        return self._window

    def dev_display(self, _obj: Any) -> None:
        self._record("dev_display")

    def dev_disp_text(self, _string: Any, *_args: Any) -> None:
        self._record("dev_disp_text")

    def dev_set_draw(self, _mode: Any) -> None:
        self._record("dev_set_draw")

    def dev_set_contour_style(self, _style: Any) -> None:
        self._record("dev_set_contour_style")

    def dev_set_shape(self, _shape: Any) -> None:
        self._record("dev_set_shape")

    def dev_set_colored(self, _num_colors: Any) -> None:
        self._record("dev_set_colored")

    def dev_set_color(self, _color: Any) -> None:
        self._record("dev_set_color")

    def dev_set_lut(self, _lut: Any) -> None:
        self._record("dev_set_lut")

    def dev_set_paint(self, _mode: Any) -> None:
        self._record("dev_set_paint")

    def dev_set_part(self, *_args: Any) -> None:
        self._record("dev_set_part")

    def dev_set_line_width(self, _width: Any) -> None:
        self._record("dev_set_line_width")

    def dev_set_window_extents(self, *_args: Any) -> None:
        self._record("dev_set_window_extents")

    def close(self) -> None:
        """作业结束兜底：残留窗口立即释放（不让它随进程/引用滞留）。"""
        if self._window is None:
            return
        ha = _halcon()
        with contextlib.suppress(Exception):
            ha.close_window(self._window)
            self._closed_windows += 1
        self._window = None


def _halcon() -> Any:
    import halcon  # type: ignore

    return halcon


def _scalar(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return value[0] if value else 0
    return value


def _dev_impl(recorder: SilentDevOperators) -> Any:
    """把 recorder 包成 ``HDevOperatorBase`` 子类实例（覆盖全部 17 个方法）。"""
    from halcon.hdev_operator import HDevOperatorBase  # type: ignore

    missing = [name for name in DEV_OPERATOR_NAMES if not callable(getattr(recorder, name, None))]
    if missing:
        raise TypeError(f"SilentDevOperators 缺少 dev_* 实现: {missing}")
    return type(
        "_SilentDevImpl",
        (HDevOperatorBase,),
        {name: staticmethod(getattr(recorder, name)) for name in DEV_OPERATOR_NAMES},
    )()


def _runtime_identity() -> RuntimeIdentity:
    global _RUNTIME_IDENTITY
    if _RUNTIME_IDENTITY is not None:
        return _RUNTIME_IDENTITY
    try:
        ha = _halcon()
        image = ha.gen_image_const("byte", 4, 4)
        # Python 绑定拥有 HObject；显式 clear_obj 会与 __del__ 二次释放（#4051）。
        del image
        halcon_bin = os.environ.get("HALCON_MCP_HALCON_BIN")
        root = Path(halcon_bin).parent.parent if halcon_bin else None
        if root is None:
            raw_root = os.environ.get("HALCONROOT")
            if raw_root:
                root = Path(raw_root)
        if root is None:
            from halcon_mcp.config import load_config

            root = load_config().halcon_root
        if root is None:
            path_bin = halcon_bin_from_path(os.environ.get("PATH", ""))
            root = path_bin.parent.parent if path_bin is not None else None
        if root is None:
            raise VersionPolicyError("halcon_root_unavailable", "无法确定 Runtime 使用的 HALCON 安装根目录。")
        install_version = str(read_install_version(root))
        binding_version = str(ha.meta.halcon_version)
        native_version = str(ha.get_system_s("file_version"))
        try:
            from importlib.metadata import version

            distribution_version = version("mvtec-halcon")
        except Exception:
            distribution_version = None
        _RUNTIME_IDENTITY = RuntimeIdentity.validate(
            install_version, binding_version, native_version, distribution_version
        )
    except VersionPolicyError:
        raise
    except Exception as exc:
        raise VersionPolicyError(
            "binding_smoke_failed", f"halcon 导入或 gen_image_const smoke test 失败: {exc}"
        ) from exc
    return _RUNTIME_IDENTITY


def _runtime_identity_payload(*, strict_knowledge: bool = True) -> dict[str, Any]:
    identity = _runtime_identity()
    result: dict[str, Any] = identity.as_dict()
    knowledge_version = ""
    knowledge_error: str | None = None
    try:
        from halcon_mcp.config import load_config
        from halcon_mcp.knowledge.query import read_knowledge_version

        knowledge_version = read_knowledge_version(load_config().db_path)
    except Exception as exc:
        knowledge_error = f"知识索引不可用: {type(exc).__name__}: {exc}"
        print(f"[halcon-runtime] {knowledge_error}", file=sys.stderr)
    compatibility = knowledge_compatibility(knowledge_version, identity.native_version)
    result.update(
        knowledge_available=knowledge_error is None,
        knowledge_version=knowledge_version,
        knowledge_compatibility=compatibility.compatibility,
        knowledge_warnings=[*compatibility.warnings, *([knowledge_error] if knowledge_error else [])],
    )
    if (
        strict_knowledge
        and os.environ.get("HALCON_MCP_STRICT_KNOWLEDGE_VERSION", "").strip().lower()
        in {"1", "true", "yes"}
        and compatibility.compatibility != "VERIFIED"
    ):
        raise ContractError(
            "知识索引不可用或版本与 Runtime 不兼容；严格版本模式已启用。",
            kind="knowledge_version_mismatch",
            details={"knowledge_version": knowledge_version, "runtime_version": identity.native_version},
        )
    return result


def _assert_source_runtime_version(script_text: str, runtime_version: str) -> list[str]:
    from halcon_mcp.readers.source import SourceError, parse_source

    try:
        document = parse_source(script_text.encode("utf-8-sig"))
    except SourceError:
        return []  # Structural validation reports malformed source with its native diagnostics.
    source_version = parse_version(document.root.get("halcon_version", ""))
    actual_version = parse_version(runtime_version)
    if source_version is None or actual_version is None:
        return []
    source_release = (source_version.major, source_version.minor)
    runtime_release = (actual_version.major, actual_version.minor)
    if source_release > runtime_release:
        raise ContractError(
            f"源码 HALCON 版本 {source_version} 高于 Runtime 版本 {actual_version}。",
            kind="source_runtime_version_mismatch",
            details={"source_version": str(source_version), "runtime_version": str(actual_version)},
        )
    warnings: list[str] = []
    if source_release != runtime_release:
        warnings.append(
            f"源码 HALCON 版本 {source_version} 与 Runtime 版本 {actual_version} 的 major.minor 不同。"
        )
    elif source_version.release != actual_version.release:
        warnings.append(
            f"源码 HALCON 版本 {source_version} 与 Runtime 版本 {actual_version} 的 patch 不同；已放行。"
        )
    if (source_version.build is not None and actual_version.build is not None
            and source_version.build != actual_version.build):
        warnings.append(
            f"源码 HALCON build 版本 {source_version} 与 Runtime build 版本 {actual_version} 不同；已放行。"
        )
    return warnings


def _halcon_version() -> str:
    try:
        return str(_halcon().get_system_s("file_version"))
    except Exception:
        return ""


def _write_result(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


# ---------------------------------------------------------------------------
# 作业执行
# ---------------------------------------------------------------------------


def _failure_from_exception(
    exc: BaseException,
    *,
    script_text: str,
    relative_path_used: bool,
    cwd_before: str,
    location_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # 先保存主错误，各项附加诊断独立降级，避免再次抛错覆盖 HDevEngine 原因。
    message = str(exc)
    failure: dict[str, Any] = {
        "kind": KIND_UNKNOWN,
        "message": message,
        "detail": "原始运行时异常；附加归因未完成",
        "error_code": None,
        "error_type": type(exc).__name__,
        "operator": None,
        "procedure": None,
        "body_line": None,
        "physical_line": None,
        "statement": None,
        "process_alive": True,
        "errors": [],
        "errors_meta": {},
        "location_source": {
            key: value for key, value in (location_source or {}).items()
            if key not in ("candidate_sources", "source_calls", "prior_loaded_procedures")
        },
    }
    diagnostics = []
    try:
        failure["error_code"] = runtime_error_code(exc)
    except Exception as diagnostic:
        diagnostics.append(describe_diagnostic_error(diagnostic, stage="error_code"))
    try:
        failure["kind"], failure["detail"] = classify_runtime_error(
            exc,
            relative_path_used=relative_path_used,
            cwd_changed=os.getcwd() != cwd_before,
        )
    except Exception as diagnostic:
        diagnostics.append(describe_diagnostic_error(diagnostic, stage="classification"))
    try:
        failure["operator"] = None if "--protected--" in message else parse_operator_name(message)
    except Exception as diagnostic:
        diagnostics.append(describe_diagnostic_error(diagnostic, stage="operator_name"))
    try:
        failure["procedure"], failure["body_line"] = parse_error_location(message)
    except Exception as diagnostic:
        diagnostics.append(describe_diagnostic_error(diagnostic, stage="error_location"))
    try:
        errors, scalar, meta = map_error_locations(script_text, message)
        if location_source:
            from halcon_mcp.runtime.source_location import resolve_error_sources

            scalar = resolve_error_sources(errors, scalar, location_source)
        failure.update(
            errors=errors,
            errors_meta=meta,
            procedure=scalar["procedure"],
            body_line=scalar["body_line"],
            physical_line=scalar["physical_line"],
            statement=scalar["statement"],
            source_file=scalar.get("source_file"),
            source_sha256=scalar.get("source_sha256"),
            resolved=scalar["resolved"],
            reason=scalar.get("reason"),
        )
    except Exception as diagnostic:
        diagnostics.append(describe_diagnostic_error(diagnostic, stage="source_mapping"))
    if "--protected--" in message or any(item.get("reason") == "protected_source" for item in failure["errors"]):
        failure["operator"] = None
        failure["detail"] = "HALCON 返回受保护 Procedure 的公开错误；正文与算子保持隐藏"
    if diagnostics:
        failure["errors_meta"]["diagnostic_status"] = "degraded"
        failure["errors_meta"].setdefault("diagnostics", []).extend(diagnostics)
    return failure


def _read_control_vars(
    reader: Any,
    names: list[str],
    sample: dict[str, Any],
    *,
    after_failure: bool,
    continuation: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    variables: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    for name in names:
        try:
            raw = reader(name)
        except Exception as exc:  # 变量不存在本身是证据，不是崩溃
            errors[name] = f"{type(exc).__name__}: {str(exc)[:200]}"
            continue
        entry = describe_value(
            raw,
            limit=int(sample.get("limit", 16)),
            offset=int(sample.get("offset", 0)) if sample.get("mode") == "items" else 0,
            mode=str(sample.get("mode", "summary")),
        )
        entry.setdefault("offset", 0)
        if continuation is not None and entry["length"] > entry["limit"]:
            _retain_truncated_output(name, raw, continuation)
        if after_failure:
            entry["available_after_failure"] = True
        if raw == []:
            entry["note"] = "空 Tuple：变量已声明但本次执行没有赋值（HALCON 返回 []）"
        variables[name] = entry
    return variables, errors


def _retain_truncated_output(name: str, raw: Any, capture: dict[str, Any]) -> None:
    """自动托管完整 Tuple，单独限额，不占显式 outputs 豁免的轻量预算。

    轻量捕获契约明确显式 outputs 不占其预算；本池仍受相同总项数、总字节数和时间上限约束。
    """
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    reason = None
    size = sys.getsizeof(values)
    if capture.get("disabled"):
        reason = "capture_disabled"
    elif len(values) + capture.get("used_items", 0) > LIGHTWEIGHT_MAX_TOTAL_ITEMS:
        reason = "total_item_budget_exceeded"
    else:
        for value in values:
            if time.monotonic() - capture["started"] >= capture["budget_seconds"]:
                reason = "capture_time_budget_exceeded"
                break
            if not isinstance(value, (int, float, str, bool)):
                reason = "unsupported_type"
                break
            if isinstance(value, str) and (
                len(value) > LIGHTWEIGHT_MAX_STRING_BYTES
                or len(value.encode("utf-8")) > LIGHTWEIGHT_MAX_STRING_BYTES
            ):
                reason = "string_too_long"
                break
            size += sys.getsizeof(value)
            if size + capture.get("used_bytes", 0) > LIGHTWEIGHT_MAX_TOTAL_BYTES:
                reason = "total_byte_budget_exceeded"
                break
    if reason:
        capture.setdefault("skipped", {})[name] = {"reason": reason}
        return
    capture.setdefault("values", {})[name] = values
    capture["used_items"] = capture.get("used_items", 0) + len(values)
    capture["used_bytes"] = capture.get("used_bytes", 0) + size


def _read_lightweight_vars(
    reader: Any, names: list[str], outputs: list[str], *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """成功后有界读取控制值；单次 getter 不可中断，超时即停止后续读取。"""
    clock = clock or time.monotonic
    budget_seconds = lightweight_capture_budget_seconds(timeout_seconds)
    started = clock()
    variables: dict[str, Any] = {}
    skipped: dict[str, Any] = {}
    used_bytes = 0
    used_items = 0
    stopped_reason = None
    candidates = sorted(set(names).difference(outputs))
    for _index, name in enumerate(candidates):
        if clock() - started >= budget_seconds:
            stopped_reason = "capture_time_budget_exceeded"
            break
        reason = None
        if len(variables) >= LIGHTWEIGHT_MAX_VARIABLES or used_bytes >= LIGHTWEIGHT_MAX_TOTAL_BYTES:
            skipped[name] = {"reason": "total_budget_exceeded"}
            continue
        try:
            raw = reader(name)
        except Exception:
            raw = None
            skipped[name] = {"reason": "read_error"}
        if clock() - started >= budget_seconds:
            stopped_reason = "capture_time_budget_exceeded"
            break
        if name in skipped:
            continue
        values = raw if isinstance(raw, (list, tuple)) else [raw]
        if len(values) > LIGHTWEIGHT_MAX_TUPLE_ITEMS:
            reason = "tuple_too_large"
        else:
            for value in values:
                if not isinstance(value, (int, float, str, bool)):
                    reason = "unsupported_type"
                    break
                if isinstance(value, str) and (
                    len(value) > LIGHTWEIGHT_MAX_STRING_BYTES
                    or len(value.encode("utf-8")) > LIGHTWEIGHT_MAX_STRING_BYTES
                ):
                    reason = "string_too_long"
                    break
        if reason:
            skipped[name] = {"reason": reason}
            continue
        entry = describe_value(values, limit=LIGHTWEIGHT_MAX_TUPLE_ITEMS, offset=0, mode="items")
        # 按 run.json 的 indent=2 编码计费，额外缩进和分隔符取保守上界。
        encoded = json.dumps({name: entry}, ensure_ascii=False, indent=2, allow_nan=False)
        size = len(encoded.encode("utf-8")) + 2 * len(encoded.splitlines()) + 2
        if size > LIGHTWEIGHT_MAX_VARIABLE_BYTES:
            reason = "variable_too_large"
        elif (used_bytes + size > LIGHTWEIGHT_MAX_TOTAL_BYTES
              or used_items + len(values) > LIGHTWEIGHT_MAX_TOTAL_ITEMS):
            reason = "total_budget_exceeded"
        if reason:
            skipped[name] = {"reason": reason}
            continue
        variables[name] = entry
        used_bytes += size
        used_items += len(values)
    if stopped_reason:
        skipped.update({name: {"reason": stopped_reason} for name in candidates[_index:]})
    return {
        "variables": variables,
        "skipped": skipped,
        "budget": {
            "max_string_bytes": LIGHTWEIGHT_MAX_STRING_BYTES,
            "max_tuple_items": LIGHTWEIGHT_MAX_TUPLE_ITEMS,
            "max_variable_bytes": LIGHTWEIGHT_MAX_VARIABLE_BYTES,
            "max_variables": LIGHTWEIGHT_MAX_VARIABLES,
            "max_total_items": LIGHTWEIGHT_MAX_TOTAL_ITEMS,
            "max_total_bytes": LIGHTWEIGHT_MAX_TOTAL_BYTES,
            "captured": len(variables),
            "skipped": len(skipped),
            "used_items": used_items,
            "used_bytes": used_bytes,
            "budget_ms": round(budget_seconds * 1000, 2),
            "spent_ms": round((clock() - started) * 1000, 2),
            "stopped_reason": stopped_reason,
        },
    }


def _read_iconic(ha: Any, reader: Any, names: list[str]) -> dict[str, dict[str, Any]]:
    """只在**执行成功后**调用：读取失败也绝不重试（原生访问违例）。"""
    iconic: dict[str, dict[str, Any]] = {}
    for name in names:
        try:
            obj = reader(name)
        except Exception as exc:
            iconic[name] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            continue
        entry: dict[str, Any] = {}
        try:
            entry["count"] = int(ha.count_obj(obj))
        except Exception as exc:
            entry["count"] = None
            entry["count_error"] = str(exc)[:160]
        try:
            entry["classes"] = sorted({str(item) for item in ha.get_obj_class(obj)})
        except Exception as exc:
            entry["classes"] = None
            entry["classes_error"] = str(exc)[:160]
        iconic[name] = entry
    return iconic


def _procedure_names(ha: Any, script: Path) -> list[str]:
    """``.hdvp`` 的 procedure 名 = 文件 stem（M7/M8 实测）。"""
    if script.suffix.lower() != ".hdvp":
        return []
    return [script.stem]


def _load_program(ha: Any, script: Path) -> Any:
    """构造 ``HDevProgram``：语法/格式错误在这里抛（不进 execute）。"""
    return ha.HDevProgram(str(script))


def _run_source_context(engine: Any, job: dict[str, Any]) -> dict[str, Any]:
    context = dict(job.get("location_source") or {})
    try:
        context["prior_loaded_procedures"] = list(engine.get_loaded_procedure_names() or [])
    except Exception:
        context["runtime_provenance_reason"] = "runtime_binding_unconfirmed"
    return context


def _run_program_call(
    job: dict[str, Any], script: Path, script_text: str
) -> dict[str, Any]:
    ha = _halcon()
    recorder = SilentDevOperators()
    engine = ha.HDevEngine()
    engine.set_hdev_operator_impl(_dev_impl(recorder))
    source_context = _run_source_context(engine, job)
    result: dict[str, Any] = {"dev_calls": recorder.calls}
    cwd_before = os.getcwd()
    relative_path_used = not Path(job["script"]).is_absolute()
    sample = dict(job.get("sample") or {})
    outputs = list(job.get("outputs") or [])
    iconic_names = list(job.get("iconic") or [])

    started = time.perf_counter()
    # ``call`` 可能根本建不起来（``HDevProgram`` 构造期就报语法错）：这种失败
    # 路径下读控制变量必然失败，不能直接拿未绑定的名字去取（会把自己的
    # UnboundLocalError 冒充成 HALCON 失败，M12 候选失败历史因此丢过原因）。
    call: Any = None
    try:
        program = _load_program(ha, script)
        call = ha.HDevProgramCall(program)
        call.execute()
    except Exception as exc:
        result.update(
            status=STATUS_FAILED,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            failure=_failure_from_exception(
                exc,
                script_text=script_text,
                relative_path_used=relative_path_used,
                cwd_before=cwd_before,
                location_source=source_context,
            ),
        )
        # 失败后只读控制变量：绝不对这个 call 读 iconic（M8 D3）。
        if outputs and call is not None:
            variables, errors = _read_control_vars(
                call.get_control_var_by_name, outputs, sample, after_failure=True
            )
            result["variables"] = variables
            if errors:
                result["variable_errors"] = errors
        with contextlib.suppress(Exception):
            engine.unset_hdev_operator_impl()
        recorder.close()
        result["dev_calls"] = recorder.calls
        result["dev_closed_windows"] = recorder._closed_windows
        return result

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    available: list[str] = []
    with contextlib.suppress(Exception):
        available = list(getattr(program, "control_var_names", []) or [])
    continuation = {
        "disabled": job.get("capture_policy", DEFAULT_CAPTURE_POLICY) == "none",
        "started": time.monotonic(),
        "budget_seconds": lightweight_capture_budget_seconds(
            job.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
        ),
    }
    variables, errors = _read_control_vars(
        call.get_control_var_by_name, outputs, sample, after_failure=False,
        continuation=continuation,
    )
    result["capture_skipped"] = continuation.get("skipped", {})
    result.update(
        status=STATUS_OK,
        duration_ms=duration_ms,
        variables=variables,
        available_control_vars=available,
        dev_calls=recorder.calls,
        dev_closed_windows=recorder._closed_windows,
    )
    if errors:
        result["variable_errors"] = errors
    if job.get("capture_policy", DEFAULT_CAPTURE_POLICY) == CAPTURE_POLICY_LIGHTWEIGHT:
        result["lightweight_capture"] = _read_lightweight_vars(
            call.get_control_var_by_name, available, outputs,
            timeout_seconds=job.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS),
        )
    if iconic_names:
        result["iconic"] = _read_iconic(ha, call.get_iconic_var_by_name, iconic_names)
    with contextlib.suppress(Exception):
        engine.unset_hdev_operator_impl()
    recorder.close()
    result["dev_closed_windows"] = recorder._closed_windows

    # M10：把引用留在本进程。只在成功路径执行；捕获失败不改变执行结论。
    capture_spec = dict(job.get("capture") or {})
    if capture_spec:
        try:
            captured = _capture_objects(
                ha,
                job,
                iconic={
                    "getter": call.get_iconic_var_by_name,
                    "errors": {},
                    "runtime_capture_names": list(continuation.get("values", {})),
                },
                variables={
                    **_control_values(
                        call.get_control_var_by_name,
                        [str(name) for name in (capture_spec.get("control") or ())
                         if name not in continuation.get("values", {})],
                    ),
                    **continuation.get("values", {}),
                },
            )
            result["objects"] = captured
        except Exception as exc:
            result["objects"] = {
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                "note": "对象引用捕获失败；本次执行结果仍然有效，只是无法后续 inspect",
            }
    return result


def _control_values(reader: Any, names: list[str]) -> dict[str, Any]:
    """读取用于对象表的控制变量原始值（读不到就跳过，不让捕获失败影响执行结论）。"""
    values: dict[str, Any] = {}
    for name in names:
        try:
            values[name] = reader(name)
        except Exception:
            continue
    return values


def _capture_objects(
    ha: Any, job: dict[str, Any], *, iconic: dict[str, Any], variables: dict[str, Any]
) -> dict[str, Any]:
    """执行成功后把 iconic / 控制变量放进本进程的对象表（M10，T10-4）。

    只在成功路径调用：失败后读 iconic 会触发原生访问违例（M8 D3）。捕获本身
    失败也只记在 ``capture_errors`` 里，不影响本次执行的结论。
    """
    from halcon_mcp.runtime.inspector import capture_run

    spec = dict(job.get("capture") or {})
    run_id = str(spec.get("run_id") or job.get("job_id") or "")
    if not run_id:
        return {}
    store = object_store()
    names = [str(name) for name in (spec.get("iconic") or ())]
    errors = dict(iconic.get("errors") or {})
    # 输入图标参数（Procedure 的 Image 等）不是「输出变量」，HALCON 没有按名读取
    # 它们的接口；但调用方显式要求捕获它们时，用 Worker 已持有的对象引用登记。
    preset = {str(name): value for name, value in (iconic.get("preset") or {}).items() if name in names}
    stored = capture_run(
        ha,
        store,
        run_id=run_id,
        iconic_getter=iconic.get("getter"),
        iconic_names=names,
        control_values={name: variables[name] for name in variables},
        preset_objects=preset,
    )
    for key, value in errors.items():
        stored.capture_errors.setdefault(key, value)
    return {
        "epoch": store.epoch,
        "stored_objects": sorted(stored.objects),
        "stored_tuples": sorted(stored.tuples),
        "tuple_lengths": {name: len(value.values) for name, value in stored.tuples.items()},
        "runtime_capture_tuples": sorted(
            set(variables).intersection(stored.tuples)
        ) if iconic.get("runtime_capture_names") else [],
        "store_runs": store.run_ids(),
        "capture_errors": dict(stored.capture_errors),
    }


def _run_procedure_call(
    job: dict[str, Any], script: Path, script_text: str
) -> dict[str, Any]:
    ha = _halcon()
    recorder = SilentDevOperators()
    engine = ha.HDevEngine()
    engine.set_hdev_operator_impl(_dev_impl(recorder))
    source_context = _run_source_context(engine, job)
    result: dict[str, Any] = {}
    cwd_before = os.getcwd()
    relative_path_used = not Path(job["script"]).is_absolute()
    sample = dict(job.get("sample") or {})
    procedure_name = str(job.get("procedure") or script.stem)
    parameters = dict(job.get("parameters") or {})
    outputs = list(job.get("outputs") or [])
    iconic_names = list(job.get("iconic") or [])

    iconic_inputs = dict(job.get("iconic_inputs") or {})
    # Procedure 路径的输入图标参数同样要能被 inspect 到（例如 Region×Image 统计
    # 需要 image_ref）。它们不是输出参数，因此单独留一份引用。
    input_objects: dict[str, Any] = {}

    started = time.perf_counter()
    try:
        engine.set_procedure_path(str(script.parent))
        procedure = ha.HDevProcedure.load_external(procedure_name)
        call = ha.HDevProcedureCall(procedure)
        # 图标输入先于控制输入设置：与 HDevelop 生成的调用顺序一致，也避免
        # 「参数已设但对象未就绪」的中途状态被误判为失败。
        for name, path in iconic_inputs.items():
            image = ha.read_image(str(path))
            input_objects[name] = image
            call.set_input_iconic_param_by_name(name, image)
        for name, value in parameters.items():
            call.set_input_control_param_by_name(name, value)
        call.execute()
    except Exception as exc:
        result.update(
            status=STATUS_FAILED,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            failure=_failure_from_exception(
                exc,
                script_text=script_text,
                relative_path_used=relative_path_used,
                cwd_before=cwd_before,
                location_source=source_context,
            ),
        )
        with contextlib.suppress(Exception):
            engine.unset_hdev_operator_impl()
        recorder.close()
        result["dev_calls"] = recorder.calls
        result["dev_closed_windows"] = recorder._closed_windows
        return result

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    declared_outputs: list[str] = []
    with contextlib.suppress(Exception):
        declared_outputs = list(procedure.output_control_param_names or [])
    payload: dict[str, Any] = {
        "status": STATUS_OK,
        "duration_ms": duration_ms,
        "procedure": procedure_name,
        "declared_output_control_params": declared_outputs,
        "applied_parameters": parameters,
        "applied_iconic_inputs": {
            name: str(path) for name, path in iconic_inputs.items()
        },
    }
    continuation = {
        "disabled": job.get("capture_policy", DEFAULT_CAPTURE_POLICY) == "none",
        "started": time.monotonic(),
        "budget_seconds": lightweight_capture_budget_seconds(
            job.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
        ),
    }
    variables, errors = _read_control_vars(
        call.get_output_control_param_by_name, outputs, sample, after_failure=False,
        continuation=continuation,
    )
    payload["capture_skipped"] = continuation.get("skipped", {})
    payload["variables"] = variables
    if errors:
        payload["variable_errors"] = errors
    if job.get("capture_policy", DEFAULT_CAPTURE_POLICY) == CAPTURE_POLICY_LIGHTWEIGHT:
        payload["lightweight_capture"] = _read_lightweight_vars(
            call.get_output_control_param_by_name, declared_outputs, outputs,
            timeout_seconds=job.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS),
        )
    if iconic_names:
        payload["iconic"] = _read_iconic(
            ha, call.get_output_iconic_param_by_name, iconic_names
        )
    with contextlib.suppress(Exception):
        engine.unset_hdev_operator_impl()
    recorder.close()
    payload["dev_calls"] = recorder.calls
    payload["dev_closed_windows"] = recorder._closed_windows

    capture_spec = dict(job.get("capture") or {})
    if capture_spec:
        try:
            payload["objects"] = _capture_objects(
                ha,
                job,
                iconic={
                    "getter": call.get_output_iconic_param_by_name,
                    "errors": {},
                    "preset": input_objects,
                    "runtime_capture_names": list(continuation.get("values", {})),
                },
                variables={
                    **_control_values(
                        call.get_output_control_param_by_name,
                        [str(name) for name in (capture_spec.get("control") or ())
                         if name not in continuation.get("values", {})],
                    ),
                    **continuation.get("values", {}),
                },
            )
        except Exception as exc:
            payload["objects"] = {
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                "note": "对象引用捕获失败；本次执行结果仍然有效，只是无法后续 inspect",
            }
    return payload


def _validate(job: dict[str, Any], script: Path, script_text: str) -> dict[str, Any]:
    """只加载、不执行：HALCON 会在这里报格式/语法错误。"""
    ha = _halcon()
    started = time.perf_counter()
    payload: dict[str, Any] = {}
    target_loading = False
    program_loaded = False
    cwd_before = os.getcwd()
    relative_path_used = not Path(job["script"]).is_absolute()
    try:
        validation = job.get("validation")
        if validation:
            from halcon_mcp.runtime.validation import verify_candidate_snapshot

            payload.update({key: validation[key] for key in (
                "target", "dependencies", "imports", "coverage", "validation_level", "body_verified", "executed")})
            payload["environment"] = {"python_executable": sys.executable,
                                      "python_version": sys.version.split()[0],
                                      "halcon_version": _halcon_version(),
                                      "halcon_root_env": os.environ.get("HALCONROOT"),
                                      "worker_pid": os.getpid(), "worker_epoch": WORKER_EPOCH}
            verify_candidate_snapshot(validation)
            payload["snapshot_verified"] = True
            level = validation["validation_level"]
            payload["kind"] = script.suffix.lower().lstrip(".")
            payload["procedures"] = validation["procedures"]
            if level != "structure":
                engine = ha.HDevEngine()
                engine.set_procedure_path("")
                payload["environment"]["initial_available_procedures"] = list(engine.get_procedure_names() or [])
                payload["environment"]["initial_loaded_procedures"] = list(engine.get_loaded_procedure_names() or [])
                import_only = level == "load" and script.suffix.lower() != ".hdev"
                target_loading = not import_only
                program = _load_program(ha, Path(validation["engine_file"]))
                program_loaded = True
                if validation.get("structural_failure"):
                    target_loading = False
                    raise ContractError("共享源码结构校验失败；HALCON 加载回执仅作诊断", kind="program_format")
                if validation.get("driver_procedure"):
                    loaded_target = ha.HDevProcedure.load_local(program, validation["driver_procedure"])
                elif script.suffix.lower() == ".hdev" and job["procedure"] != "main":
                    loaded_target = ha.HDevProcedure.load_local(program, job["procedure"])
                else:
                    loaded_target = program
                payload["coverage"]["target_load"] = {
                    "status": "UNVERIFIED" if import_only else "PASS",
                    "evidence": "import_statement_load_only" if import_only else "HDevProgram.load",
                    "scope": "driver_import_declaration" if import_only else "requested_target"}
                target_loading = False
                native_used = list(loaded_target.get_used_procedure_names() or [])
                payload["used_procedures"] = [name for name in native_used
                                              if name != validation.get("driver_procedure")]
                payload["local_procedures"] = list(program.get_local_procedure_names() or [])
                payload["control_var_names"] = list(program.control_var_names or [])
                payload["entry_procedure"] = job["procedure"]
                if script.suffix.lower() == ".hdvp":
                    interface = validation["target"]["interface"]
                    payload["input_control_params"] = interface["control_inputs"]
                    payload["output_control_params"] = interface["control_outputs"]
                bindings = []
                identities = [validation["target"], *validation["dependencies"]]
                available_procedures = set(payload["environment"]["initial_available_procedures"])
                for name in dict.fromkeys(payload["used_procedures"]):
                    sites = [site for site in validation.get("source_calls", [])
                             if site["called_procedure"] == name]
                    if name == validation["target"]["procedure"]:
                        sites.append({"candidate_sources": [validation["target"]["source_file"]],
                                      "scope": "requested_target"})
                    for site in sites or [{}]:
                        candidates = [{"source_file": item["source_file"], "file_sha256": item["file_sha256"]}
                                      for item in identities
                                      if item["source_file"] in site.get("candidate_sources", [])]
                        builtin_dev = (not site.get("candidate_sources") and name.startswith("dev_")
                                       and name in available_procedures)
                        bindings.append({"procedure": name, "candidate_sources": candidates,
                                         "call_site": {key: value for key, value in site.items()
                                                       if key != "candidate_sources"},
                                         "status": "PASS" if len(candidates) == 1 or builtin_dev else "UNVERIFIED",
                                         "basis": ("halcon_available_dev_procedure" if builtin_dev else
                                                   "native_used_names_and_lexical_call_scope")})
                payload["dependency_bindings"] = bindings
                unresolved = [item for item in bindings if item["status"] != "PASS"]
                if unresolved:
                    payload["candidate_sources"] = [source for item in unresolved for source in item["candidate_sources"]]
                    payload["coverage"]["dependencies"] = {"status": "FAIL", "reason": "实际来源尚未唯一证实"}
                    names = list(dict.fromkeys(item["procedure"] for item in unresolved))
                    raise ContractError(
                        "HALCON 已解析调用，但过程来源尚未唯一绑定: " + ", ".join(names),
                        kind="dependency_ambiguous" if any(item["candidate_sources"] for item in unresolved)
                        else "dependency_unresolved",
                        details={"unresolved_procedures": names, "dependency_bindings": unresolved},
                    )
                payload["coverage"]["dependencies"] = {
                    "status": "UNVERIFIED" if any(edge.get("status") == "UNVERIFIED"
                                                  for edge in validation["imports"]) else "PASS",
                    "scope": "native_used_procedures_in_import_snapshot_or_available_dev_procedures",
                    "binding_details": "原生 used name 已从显式来源或 HALCON 可用 dev Procedure 核验；"
                    "未使用缺失声明仍在 imports 保留 UNVERIFIED"}
                if level == "body":
                    payload["body_verified"] = True
                    payload["coverage"]["body_parse"] = {
                        "status": "PASS", "evidence": "HDevProgram.load_with_target_call",
                        "scope": "target_and_native_reachable_procedures"}
            verify_candidate_snapshot(validation)
            payload["coverage"]["execution"]["reason"] = "validate 未调用 execute；执行须显式 run_hdevelop"
        elif script.suffix.lower() == ".hdvp":
            engine = ha.HDevEngine()
            engine.set_procedure_path(str(script.parent))
            name = str(job.get("procedure") or script.stem)
            procedure = ha.HDevProcedure.load_external(name)
            payload["procedures"] = [name]
            payload["kind"] = "hdvp"
            with contextlib.suppress(Exception):
                payload["input_control_params"] = list(procedure.input_control_param_names)
                payload["output_control_params"] = list(procedure.output_control_param_names)
        else:
            program = _load_program(ha, script)
            # 实测：`.hdev` 的 entry procedure（main）**不会**出现在
            # get_local_procedure_names() 里（本机恒为 []），可执行入口是隐式的。
            # 因此分别报告「执行入口」与「文件内其它 procedure」，不把空列表
            # 说成「文件没有 procedure」。
            local = list(program.get_local_procedure_names() or [])
            payload["kind"] = "hdev"
            payload["entry_procedure"] = "main"
            payload["local_procedures"] = local
            payload["procedures"] = ["main", *local]
            with contextlib.suppress(Exception):
                payload["control_var_names"] = list(getattr(program, "control_var_names", []) or [])
            with contextlib.suppress(Exception):
                payload["used_procedures"] = list(program.get_used_procedure_names() or [])
        payload.update(
            status=STATUS_OK,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            loaded=True,
        )
    except Exception as exc:
        if "coverage" in payload and target_loading:
            payload["coverage"]["target_load"] = {"status": "FAIL", "reason": "HALCON 目标加载失败"}
        if getattr(exc, "kind", None) == "stale_source":
            payload["snapshot_verified"] = False
        payload.update(
            status=STATUS_FAILED,
            loaded=program_loaded,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            failure=_failure_from_exception(
                exc,
                script_text=script_text,
                relative_path_used=relative_path_used,
                cwd_before=cwd_before,
                location_source=job.get("location_source"),
            ),
        )
        if hasattr(exc, "kind"):
            payload["failure"]["kind"] = exc.kind
        if isinstance(exc, ContractError) and exc.details:
            payload["failure"]["details"] = dict(exc.details)
        if job.get("validation"):
            native_procedure = getattr(exc, "procedure_name", None) or payload["failure"].get("procedure")
            missing = [edge for edge in job["validation"]["imports"]
                       if edge.get("status") == "UNVERIFIED" and edge["procedure"] == native_procedure]
            if missing and any(token in str(exc) for token in ("unresolved procedure call", "No external procedure")):
                payload["failure"]["kind"] = "dependency_missing"
                payload["coverage"]["dependencies"] = {"status": "FAIL", "reason": "原生调用无法解析，所在过程有缺失 import"}
            payload["failure"]["location_source"].update(
                resolved=payload["failure"].get("resolved", False),
                reason=payload["failure"].get("reason"),
            )
    finally:
        # HDevEngine 加载会改变进程 CWD；Windows 会占用该目录直到恢复或退出。
        try:
            os.chdir(cwd_before)
        except OSError as exc:
            payload["cwd_restore"] = {
                "status": "failed", "path": cwd_before,
                "error": {"type": type(exc).__name__, "message": str(exc),
                          "errno": exc.errno, "winerror": getattr(exc, "winerror", None)},
            }
            payload["status"] = STATUS_FAILED
            payload.setdefault("failure", {
                "kind": "cwd_restore_failed", "message": str(exc),
                "error_type": type(exc).__name__,
            })
    return payload


_VIEWS: Any = None


def view_store() -> Any:
    """本进程的视图表（惰性创建；与对象表同 epoch，一起随进程失效）。"""
    global _VIEWS
    if _VIEWS is None:
        from halcon_mcp.runtime.viewport import ViewStore

        _VIEWS = ViewStore(epoch=WORKER_EPOCH)
    return _VIEWS


def _view_job(job: dict[str, Any], result_path: Path | None) -> dict[str, Any]:
    """M11：处理 ``kind=view`` 的 open/update/capture/close 作业。

    PNG 落在作业目录的 ``images/`` 下——Worker 自己不决定对外路径，由父进程
    的 job_dir 决定，这样重跑同一个 view 不会覆盖其它 run 的产物。
    """
    from halcon_mcp.runtime.viewport import handle_view_job

    ha = _halcon()
    store = object_store()
    base = result_path.parent if result_path is not None else Path.cwd()
    output_dir = base / "images"
    payload = handle_view_job(
        ha, store, view_store(), job, output_dir=output_dir
    )
    payload.setdefault("worker_epoch", WORKER_EPOCH)
    # 作业协议要求顶层 status：成功=ok，业务拒绝=failed，但仍保留 ok=false 与
    # 结构化 error（父进程据此区分「作业没跑完」与「跑完了但业务拒绝」）。
    payload.setdefault(
        "status", STATUS_OK if payload.get("ok") else STATUS_FAILED
    )
    return payload


def _experiment_job(job: dict[str, Any], result_path: Path | None) -> dict[str, Any]:
    """M12：在已捕获对象上抽取 Region 几何 / 生成证据叠加图（不执行脚本）。"""
    from halcon_mcp.runtime.experiment import handle_experiment_job
    from halcon_mcp.runtime.experiment_contract import ExperimentError

    ha = _halcon()
    store = object_store()
    base = result_path.parent if result_path is not None else Path.cwd()
    try:
        payload = handle_experiment_job(ha, store, job, output_dir=base / "images")
    except ExperimentError as exc:
        # 实验层的拒绝自带类别（object_expired / object_not_found / too_many_objects …），
        # 必须原样上抛；交给 classify_runtime_error 只会退化成 unknown。
        return {
            "status": STATUS_FAILED,
            "ok": False,
            "error": {"kind": exc.kind, "message": str(exc)},
            "run_id": job.get("run_id"),
            "worker_epoch": WORKER_EPOCH,
        }
    payload.setdefault("worker_epoch", WORKER_EPOCH)
    payload.setdefault("status", STATUS_OK if payload.get("ok") else STATUS_FAILED)
    return payload


def _inspect_job(job: dict[str, Any]) -> dict[str, Any]:
    """M10：处理 ``inspect`` / ``release`` 作业（不执行脚本）。"""
    from halcon_mcp.runtime.inspector import (
        inspect_objects,
        release_objects,
    )

    ha = _halcon()
    store = object_store()
    kind = str(job.get("kind") or "inspect")
    if kind == "release":
        return {"status": STATUS_OK, **release_objects(store, job)}
    if kind == "read_variables":
        from halcon_mcp.runtime.inspector import read_captured_variables

        return {"status": STATUS_OK, **read_captured_variables(store, job)}
    try:
        payload = inspect_objects(ha, store, job)
    except Exception as exc:  # 结构性错误也必须是结构化结果，不能变成 Worker 崩溃
        return {
            "status": STATUS_FAILED,
            "ok": False,
            "error": {
                "kind": classify_runtime_error(exc)[0],
                "message": f"{type(exc).__name__}: {str(exc)[:300]}",
            },
            "run_id": job.get("run_id"),
        }
    payload["worker_epoch"] = store.epoch
    # 失败时保留 Inspector 自己给出的状态（expired 等），不要一律压成 failed：
    # 「引用已失效」与「这次检查出错」是两件不同的事。
    payload["status"] = STATUS_OK if payload.get("ok") else str(payload.get("status") or STATUS_FAILED)
    return payload


def execute_job(
    job: dict[str, Any], *, result_path: Path | None = None
) -> dict[str, Any]:
    """执行一个作业字典，返回结果字典（永不抛，所有异常都变成结构化失败）。

    ``result_path`` 只用于把生成的 PNG 放进本次作业目录（``images/``）；不传时
    退回当前工作目录，便于 ``--once`` 手工调试。
    """
    started_at = time.time()
    payload: dict[str, Any] = {
        "job_id": job.get("job_id"),
        "halcon_version": "",
        "python_version": sys.version.split()[0],
        "pid": os.getpid(),
    }
    try:
        kind = str(job.get("kind") or "run")
        runtime_identity = _runtime_identity_payload(strict_knowledge=kind != "release")
        payload.update(runtime_identity)
        payload["halcon_version"] = str(runtime_identity["native_version"])
        if kind == "experiment":
            # M12：几何抽取与叠加图只在已捕获的对象上工作，不执行 HDevEngine。
            payload["halcon_version"] = _halcon_version()
            result = _experiment_job(job, result_path)
        elif kind == "view":
            # M11：Viewport 作业同样不读脚本、不执行 HDevEngine，只在本进程里做
            # 裁剪/缩放/叠加与 PNG 输出。
            payload["halcon_version"] = _halcon_version()
            result = _view_job(job, result_path)
        elif kind in ("inspect", "release", "read_variables"):
            # M10：对象检查/统计不读脚本、不重新执行，只在本进程的引用表上工作。
            payload["halcon_version"] = _halcon_version()
            result = _inspect_job(job)
        else:
            script = Path(str(job["script"]))
            payload["halcon_version"] = _halcon_version()
            script_text = script.read_text(encoding="utf-8-sig")
            source_warnings = _assert_source_runtime_version(
                script_text, str(runtime_identity["native_version"])
            )
            if kind == "validate":
                result = _validate(job, script, script_text)
            elif str(job.get("procedure") or "") not in ("", "main") or script.suffix.lower() == ".hdvp":
                result = _run_procedure_call(job, script, script_text)
            else:
                result = _run_program_call(job, script, script_text)
            if source_warnings:
                result["source_version_warnings"] = source_warnings
    except Exception as exc:
        from halcon_mcp.runtime.contract import ContractError

        # 契约错误自带类别（roi_out_of_range / layer_required / view_expired …），
        # 必须原样上抛。交给 classify_runtime_error 只会退化成 unknown，让调用方
        # 按文档写的纠错分支全部落空。
        if isinstance(exc, ContractError):
            kind_name = exc.kind
            detail = "请求在契约层被拒绝（未进入 HALCON 渲染）"
        elif isinstance(exc, VersionPolicyError):
            kind_name = exc.code
            detail = "Runtime HALCON 版本身份校验失败"
        else:
            kind_name = KIND_UNKNOWN
            detail = "Worker 内部异常（作业本身尚未进入 HALCON 执行阶段）"
            try:
                from halcon_mcp.runtime.contract import classify_runtime_error

                kind_name = classify_runtime_error(exc)[0]
            except Exception:
                pass
        result = {
            "status": STATUS_FAILED,
            "failure": {
                "kind": kind_name,
                "message": str(exc),
                "detail": detail,
                "error_type": type(exc).__name__,
                "error_code": getattr(exc, "error_code", None),
                "traceback": traceback.format_exc(),
            },
        }
    # 在各项诊断使用完整原消息后统一限长；普通错误不增加字段或改变消息。
    failure = result.get("failure")
    if isinstance(failure, dict):
        text_limits = {}
        for field_name, limit in (("message", 4000), ("detail", 4000), ("traceback", 2000)):
            text = failure.get(field_name)
            if isinstance(text, str) and len(text) > limit:
                failure[field_name] = text[-limit:] if field_name == "traceback" else text[:limit]
                text_limits[field_name] = {
                    "truncated": True,
                    "original_chars": len(text),
                    "kept_chars": limit,
                    "limit": limit,
                }
        if text_limits:
            failure.setdefault("errors_meta", {})["text_limits"] = text_limits
    payload.update(result)
    payload["worker_started_at"] = started_at
    payload["cwd_after"] = os.getcwd()
    return payload


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------


def serve(stdin: Any, stdout: Any) -> int:
    """作业循环：每行一个请求，结果写文件，stdout 只打印完成标记。"""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            print(f"WORKER_ERROR bad_request: {line[:120]}", file=sys.stderr, flush=True)
            continue
        job_id = request.get("job_id")
        job_path = Path(str(request["job_path"]))
        result_path = Path(str(request["result_path"]))
        try:
            job = json.loads(job_path.read_text(encoding="utf-8"))
            payload = execute_job(job, result_path=result_path)
            _write_result(result_path, payload)
        except Exception as exc:  # 作业文件读不到/写不进：也要让父进程拿到结论
            _write_result(
                result_path,
                {
                    "job_id": job_id,
                    "status": STATUS_FAILED,
                    "failure": {
                        "kind": KIND_INVALID_REQUEST,
                        "message": f"{type(exc).__name__}: {exc}",
                        "detail": "Worker 无法读取作业或写入结果",
                    },
                    "pid": os.getpid(),
                },
            )
        # 显式写传入的 stdout：直接 print 会走 sys.stdout，测试与嵌入场景下
        # 完成标记就会落到别处，父进程只看到「无标记」而误判为崩溃。
        stdout.write(f"{DONE_MARKER} {job_id}\n")
        stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--once":
        # 单次模式：便于人工复现单个作业（调试用）。
        if len(args) != 3:
            print("usage: worker.py --once <job.json> <result.json>", file=sys.stderr)
            return 2
        job = json.loads(Path(args[1]).read_text(encoding="utf-8"))
        _write_result(Path(args[2]), execute_job(job, result_path=Path(args[2])))
        return 0
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(ValueError, OSError):
                reconfigure(encoding="utf-8", errors="replace")
    return serve(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
