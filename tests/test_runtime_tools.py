"""M9：Runtime 工具层与 Runtime MCP 的协议契约测试。

T9-4 要求三件事，全部在这里守住：

1. ``initialize → tools/list → tools/call`` 真子进程往返成功；
2. Runtime MCP 的 stdout **只有** JSON-RPC（Worker/HALCON 日志一律 stderr）；
3. 未启用执行时，知识 MCP 仍是七工具只读——两个 server 的工具集合互不污染。

工具层的假控制器只回固定结果，因此这些用例不启动 HALCON。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.contract import (
    INPUT_SOURCE_ICONIC,
    STATUS_OK,
    RunRequest,
    SampleSpec,
    ValidateRequest,
)


def _bound_inputs(sha: str, path: str = "img.png") -> list[dict[str, Any]]:
    """受控 fixture：Worker 回执确认已加载，且执行前后指纹稳定。"""
    return [
        {
            "path": path,
            "exists": True,
            "sha256": sha,
            "sha256_before": sha,
            "source": INPUT_SOURCE_ICONIC,
        }
    ]


pytest.importorskip("mcp")

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# M12：Runtime 从 8 工具增至 11（新增 sweep_parameters / compare_runs / build_golden）。
# 原八工具的名称、参数与返回结构一字未改（见 M12 开发报告 §3 的兼容性证据）。
RUNTIME_TOOLS = [
    "build_golden",
    "capture_view",
    "compare_runs",
    "get_run_variables",
    "inspect_runtime",
    "open_view",
    "release_runtime_objects",
    "run_hdevelop",
    "sweep_parameters",
    "update_view",
    "validate_hdevelop",
]
KNOWLEDGE_TOOLS = [
    "get_guide_links",
    "get_operator",
    "halcon_usage_guide",
    "read_example",
    "read_guide_section",
    "search_examples",
    "search_knowledge",
]


class _FakeController:
    """记录收到的请求，返回固定的成功结果。"""

    def __init__(self) -> None:
        self.validated: list[ValidateRequest] = []
        self.ran: list[RunRequest] = []
        self.inspected: list[Any] = []
        self.released: list[str] = []
        self.views: list[tuple[str, dict[str, Any], Path | None]] = []

    def view(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        image_path: Path | None = None,
        timeout_seconds: float = 60.0,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        self.views.append((action, payload, image_path))
        if action == "open":
            return {
                "ok": True,
                "view_id": "view_abcdef123456",
                "status": STATUS_OK,
                "view": {"view_id": "view_abcdef123456"},
                "source": {"width": 300, "height": 300},
            }
        if action == "capture":
            return {
                "ok": True,
                "view_id": payload.get("view_id"),
                "status": STATUS_OK,
                "geometry": {"native_roi": {"row1": 0, "column1": 0, "row2": 9, "column2": 9}},
            }
        return {"ok": True, "status": STATUS_OK, "view_id": payload.get("view_id")}

    def inspect(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.inspected.append(request)
        return {
            "ok": True,
            "run_id": request.run_id,
            "object_type": request.object_type or "region",
            "allowed_metrics": ["area", "center"],
        }

    def release_objects(self, run_id: str, *, cancel_event: Any = None) -> dict[str, Any]:
        self.released.append(run_id)
        return {"ok": True, "run_id": run_id, "released": True}

    def validate(self, request: ValidateRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.validated.append(request)
        return {
            "ok": True,
            "run_id": "run_validate",
            "status": STATUS_OK,
            "exit_status": 0,
            "procedures": ["main"],
            "halcon_version": "24.11.1.0",
            "script_sha256": "abc",
        }

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        return {
            "ok": True,
            "run_id": "run_test",
            "status": STATUS_OK,
            "exit_status": 0,
            "mode": "procedure" if request.targets_procedure else "program",
            "variables": {"CoinCount": {"items": [16], "length": 1}},
            "constants_applied": {"DynOffset": {"new_literal": "12"}}
            if request.constants
            else {},
            "constants_skipped": {},
        }


@pytest.fixture()
def ctx(workdir: Path) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(controller=_FakeController(), runs_dir=workdir / "runs")


def _fake(ctx: runtime_tools.RuntimeToolContext) -> _FakeController:
    assert isinstance(ctx.controller, _FakeController)
    return ctx.controller


# ---------------------------------------------------------------------------
# 未启用时：结构化拒绝，而不是假装执行
# ---------------------------------------------------------------------------


def test_disabled_context_rejects_every_tool(workdir: Path) -> None:
    disabled = runtime_tools.RuntimeToolContext(
        controller=None, runs_dir=workdir / "runs", disabled_reason="测试：执行未启用"
    )
    for payload in (
        runtime_tools.validate_hdevelop(disabled, "x.hdev"),
        runtime_tools.run_hdevelop(disabled, "x.hdev"),
        runtime_tools.get_run_variables(disabled, "run_x"),
    ):
        assert payload["ok"] is False
        assert payload["error"]["code"] == "runtime_disabled"
        assert "测试：执行未启用" in payload["error"]["message"]


def test_disabled_context_has_default_actionable_message(workdir: Path) -> None:
    disabled = runtime_tools.RuntimeToolContext(controller=None, runs_dir=workdir / "runs")
    message = runtime_tools.run_hdevelop(disabled, "x.hdev")["error"]["message"]
    assert "halcon-mcp runtime serve" in message
    assert "HALCON_MCP_RUNTIME_PYTHON" in message


# ---------------------------------------------------------------------------
# 参数校验与透传
# ---------------------------------------------------------------------------


def test_validate_passes_request_through(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.validate_hdevelop(ctx, "a.hdev", procedure="p", timeout_seconds=5)
    assert payload["ok"] is True
    request = _fake(ctx).validated[0]
    assert request.script == Path("a.hdev")
    assert request.procedure == "p"
    assert request.timeout_seconds == 5


def test_validate_rejects_empty_path(ctx: runtime_tools.RuntimeToolContext) -> None:
    assert runtime_tools.validate_hdevelop(ctx, "  ")["error"]["code"] == "invalid_argument"


def test_validate_rejects_bad_timeout(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.validate_hdevelop(ctx, "a.hdev", timeout_seconds=-1)
    assert payload["error"]["code"] == "invalid_argument"


def test_run_passes_every_argument(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        "lib.hdvp",
        procedure="lib",
        parameters={"Offset": 12},
        constants={"MinArea": 900},
        outputs=["Count", "Areas"],
        limit=7,
        offset=2,
        mode="items",
        timeout_seconds=30,
    )
    assert payload["ok"] is True
    request = _fake(ctx).ran[0]
    assert request.parameters == {"Offset": 12}
    assert request.constants == {"MinArea": 900}
    assert request.outputs == ("Count", "Areas")
    assert request.sample.limit == 7
    assert request.sample.offset == 2
    assert request.sample.mode == "items"
    assert request.timeout_seconds == 30


def test_run_clamps_limit_and_offset(ctx: runtime_tools.RuntimeToolContext) -> None:
    runtime_tools.run_hdevelop(ctx, "a.hdev", limit=10_000, offset=-5)
    request = _fake(ctx).ran[0]
    assert request.sample.limit == 500
    assert request.sample.offset == 0


def test_run_rejects_bad_mode(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(ctx, "a.hdev", mode="full")
    assert payload["error"]["code"] == "invalid_argument"


def test_run_rejects_unsupported_parameter_type(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(ctx, "a.hdev", parameters={"X": [1, 2]})
    assert payload["error"]["code"] == "invalid_argument"
    assert "类型" in payload["error"]["message"]


def test_run_warns_when_parameters_ignored_for_main_program(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """main 程序没有输入参数：传了 parameters 必须显式提示被忽略。"""
    payload = runtime_tools.run_hdevelop(ctx, "main.hdev", parameters={"Offset": 5})
    assert any("只在 Procedure 执行路径生效" in note for note in payload["notes"])


def test_run_does_not_warn_for_procedure_path(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(ctx, "lib.hdvp", procedure="lib", parameters={"X": 1})
    assert "notes" not in payload


def test_run_warns_when_constants_not_applied(ctx: runtime_tools.RuntimeToolContext) -> None:
    class _NoApply(_FakeController):
        def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
            self.ran.append(request)
            return {
                "ok": True,
                "status": STATUS_OK,
                "constants_applied": {},
                "constants_skipped": {"Missing": "脚本中没有找到该名称的 := 字面量赋值"},
            }

    local = runtime_tools.RuntimeToolContext(controller=_NoApply(), runs_dir=Path("runs"))
    payload = runtime_tools.run_hdevelop(local, "a.hdev", constants={"Missing": 1})
    assert any("constants 未生效" in note for note in payload["notes"])


def test_get_run_variables_rejects_unknown_run(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.get_run_variables(ctx, "run_missing")
    assert payload["error"]["code"] == "not_found"


def test_get_run_variables_rejects_empty_id(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.get_run_variables(ctx, "  ")
    assert payload["error"]["code"] == "not_found"


def test_inspect_passes_request_through(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.inspect_runtime(
        ctx,
        "run_x",
        object_ref="Boxes",
        metrics=["area", "center"],
        detail="items",
        limit=4,
        offset=1,
    )
    assert payload["ok"] is True
    request = _fake(ctx).inspected[0]
    assert request.run_id == "run_x"
    assert request.object_ref == "Boxes"
    assert request.metrics == ("area", "center")
    assert request.detail == "items"
    assert (request.limit, request.offset) == (4, 1)


def test_inspect_requires_one_mode(ctx: runtime_tools.RuntimeToolContext) -> None:
    """两种模式必须二选一；拒绝时保留请求校验的具体类别。"""
    payload = runtime_tools.inspect_runtime(ctx, "run_x")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_request"
    assert "二选一" in payload["error"]["message"]


def test_inspect_rejects_unknown_region_stat_metric(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.inspect_runtime(
        ctx, "run_x", region_ref="Boxes", image_ref="Image", metrics=["area"]
    )
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unsupported_metric"
    assert "mean" in payload["allowed_metrics"]


def test_inspect_rejects_bad_channel_and_type(ctx: runtime_tools.RuntimeToolContext) -> None:
    bad_channel = runtime_tools.inspect_runtime(
        ctx, "run_x", object_ref="Boxes", channel="abc"
    )
    assert bad_channel["error"]["code"] == "invalid_argument"
    bad_type = runtime_tools.inspect_runtime(
        ctx, "run_x", object_ref="Boxes", object_type="mesh"
    )
    assert bad_type["error"]["code"] == "invalid_argument"


def test_inspect_clamps_pagination_and_budget(ctx: runtime_tools.RuntimeToolContext) -> None:
    runtime_tools.inspect_runtime(
        ctx, "run_x", object_ref="Boxes", limit=100000, offset=-3, max_bytes=10**9
    )
    request = _fake(ctx).inspected[-1]
    from halcon_mcp.runtime.contract import MAX_INSPECT_BYTES, MAX_INSPECT_LIMIT

    assert request.limit == MAX_INSPECT_LIMIT
    assert request.offset == 0
    assert request.max_bytes == MAX_INSPECT_BYTES


def test_inspect_rejects_budget_below_floor(ctx: runtime_tools.RuntimeToolContext) -> None:
    """极小 max_bytes 必须在启动 Worker 前被拒绝，而不是返回越界的伪成功。"""
    from halcon_mcp.runtime.contract import MIN_INSPECT_BYTES

    for bad in (1, 8, 16, MIN_INSPECT_BYTES - 1):
        payload = runtime_tools.inspect_runtime(ctx, "run_x", object_ref="Boxes", max_bytes=bad)
        assert payload["ok"] is False
        assert payload["error"]["code"] == "invalid_request"
        assert str(MIN_INSPECT_BYTES) in payload["error"]["message"]
    assert _fake(ctx).inspected == []


def test_release_calls_controller(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.release_runtime_objects(ctx, "run_x")
    assert payload["ok"] is True
    assert _fake(ctx).released == ["run_x"]


def test_get_run_variables_reads_record(
    ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    from halcon_mcp.runtime.controller import RuntimeWorkerConfig, load_run

    run_dir = ctx.runs_dir / "run_demo"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_demo",
                "status": STATUS_OK,
                "exit_status": 0,
                "script": "a.hdev",
                "halcon_version": "24.11.1.0",
                "variables": {
                    "Area": {
                        "length": 16,
                        "items": list(range(1, 17)),
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    payload = runtime_tools.get_run_variables(ctx, "run_demo", names=["Area"], limit=3, offset=0)
    assert payload["variables"]["Area"]["items"] == [1, 2, 3]
    assert payload["variables"]["Area"]["truncated"] is True
    # load_run 与工具层必须指向同一目录。
    record = load_run(RuntimeWorkerConfig(runs_dir=ctx.runs_dir), "run_demo")
    assert record["run_id"] == "run_demo"


# ---------------------------------------------------------------------------
# Runtime MCP：tools/list 与 schema
# ---------------------------------------------------------------------------


def _runtime_server(ctx: runtime_tools.RuntimeToolContext) -> Any:
    from halcon_mcp.server.runtime_mcp_server import create_server

    return create_server(ctx)


def test_runtime_server_lists_exactly_expected_tools(ctx: runtime_tools.RuntimeToolContext) -> None:
    """M12 起是十一工具（M10 五 + M11 三 + M12 三）。"""
    server = _runtime_server(ctx)
    listed = asyncio.run(server.list_tools())
    assert sorted(tool.name for tool in listed) == RUNTIME_TOOLS


def test_runtime_server_schemas_expose_pagination(ctx: runtime_tools.RuntimeToolContext) -> None:
    server = _runtime_server(ctx)
    schemas = {
        tool.name: tool.input_schema for tool in asyncio.run(server.list_tools())
    }
    run_props = schemas["run_hdevelop"]["properties"]
    assert {
        "path",
        "parameters",
        "iconic_inputs",
        "constants",
        "outputs",
        "capture_iconic",
        "capture_control",
        "limit",
        "offset",
        "mode",
    } <= set(run_props)
    vars_props = schemas["get_run_variables"]["properties"]
    assert {"run_id", "names", "limit", "offset", "mode"} <= set(vars_props)
    inspect_props = schemas["inspect_runtime"]["properties"]
    assert {
        "run_id",
        "object_ref",
        "object_type",
        "metrics",
        "region_ref",
        "image_ref",
        "channel",
        "object_indices",
        "domain_policy",
        "detail",
        "limit",
        "offset",
        "point_offset",
        "max_bytes",
    } <= set(inspect_props)
    assert schemas["validate_hdevelop"]["required"] == ["path"]
    assert schemas["inspect_runtime"]["required"] == ["run_id"]


def test_runtime_server_call_returns_json(ctx: runtime_tools.RuntimeToolContext) -> None:
    server = _runtime_server(ctx)
    result = asyncio.run(server.call_tool("run_hdevelop", {"path": "a.hdev"}))
    text = "".join(block.text for block in result.content)  # type: ignore[union-attr]
    payload = json.loads(text)
    assert payload["run_id"] == "run_test"


def test_runtime_server_disabled_returns_rejection(workdir: Path) -> None:
    from halcon_mcp.server.runtime_mcp_server import create_server

    disabled = runtime_tools.RuntimeToolContext(
        controller=None, runs_dir=workdir / "runs", disabled_reason="未启用"
    )
    server = create_server(disabled)
    result = asyncio.run(server.call_tool("validate_hdevelop", {"path": "a.hdev"}))
    payload = json.loads("".join(block.text for block in result.content))  # type: ignore[union-attr]
    assert payload["error"]["code"] == "runtime_disabled"


def test_knowledge_server_still_has_only_seven_tools(workdir: Path) -> None:
    """T9-4：知识 MCP 不因为新增 Runtime 而多出执行工具。"""
    from halcon_mcp.server.mcp_server import create_server
    from halcon_mcp.server.tools import ToolContext

    server = create_server(ToolContext(config=None, kb=None, unavailable_reason="测试"))  # type: ignore[arg-type]
    listed = asyncio.run(server.list_tools())
    assert sorted(tool.name for tool in listed) == KNOWLEDGE_TOOLS


# ---------------------------------------------------------------------------
# 真子进程：stdout 纯协议
# ---------------------------------------------------------------------------


def _runtime_serve_env(workdir: Path) -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        # 用一个不存在解释器逼出「执行未启用」的降级路径：服务仍须能启动、
        # stdout 仍须纯协议，且 tools/call 返回结构化拒绝。
        "HALCON_MCP_RUNTIME_PYTHON": str(workdir / "no-such-python.exe"),
    }


def test_runtime_stdio_stdout_contains_only_protocol(workdir: Path) -> None:
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "probe", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "validate_hdevelop", "arguments": {"path": "a.hdev"}},
        },
    ]
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "halcon_mcp.cli.main",
            "--home",
            str(workdir / "home"),
            "runtime",
            "serve",
            "--runs-dir",
            str(workdir / "runs"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env=_runtime_serve_env(workdir),
    )
    replies: dict[int, Any] = {}
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for message in requests:
            proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            proc.stdin.flush()
            request_id = message.get("id")
            if request_id is None:
                continue
            line = proc.stdout.readline()
            parsed = json.loads(line)  # 任何非 JSON 行都会在这里失败
            assert parsed.get("jsonrpc") == "2.0"
            assert parsed.get("id") == request_id
            replies[int(str(request_id))] = parsed
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait(timeout=120)

    names = sorted(tool["name"] for tool in replies[2]["result"]["tools"])
    assert names == RUNTIME_TOOLS
    payload = json.loads(replies[3]["result"]["content"][0]["text"])
    # 解释器不可用时降级为结构化拒绝，但**服务本身仍正常**。
    assert payload["ok"] is False
    assert payload["error"]["code"] == "runtime_disabled"
    # 诊断只能出现在 stderr。
    assert b"halcon-runtime" in stderr


def test_knowledge_stdio_still_seven_tools(workdir: Path) -> None:
    """未启用执行时旧知识 MCP 仍只读且恰好七个工具（T9-4 回归）。"""
    from halcon_mcp.discovery import discover
    from halcon_mcp.knowledge.build import build_index
    from tests.test_knowledge_index import _build_tree

    base = workdir / "kb"
    halcon = _build_tree(base)
    result = discover(explicit_root=halcon, explicit_examples=base / "AppData" / "examples")
    assert result.layout is not None
    home = base / "home"
    build_index(result.layout, home / "data" / "knowledge.db")
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "config" / "config.toml").write_text(
        "[halcon]\n"
        f'root = "{halcon.as_posix()}"\n'
        f'examples = "{(base / "AppData" / "examples").as_posix()}"\n',
        encoding="utf-8",
    )
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "probe", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    proc = subprocess.Popen(
        [sys.executable, "-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for message in requests:
            proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            proc.stdin.flush()
            if message.get("id") is None:
                continue
            line = proc.stdout.readline()
            assert json.loads(line).get("jsonrpc") == "2.0"
            if message["id"] == 2:
                names = sorted(tool["name"] for tool in json.loads(line)["result"]["tools"])
                assert names == KNOWLEDGE_TOOLS
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        proc.wait(timeout=120)


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------


def test_dumps_tool_is_stable_utf8_json() -> None:
    text = runtime_tools.dumps_tool({"ok": True, "note": "中文"})
    assert "中文" in text
    assert json.loads(text) == {"ok": True, "note": "中文"}


def test_sample_spec_defaults_are_documented() -> None:
    spec = SampleSpec()
    assert spec.limit == 16
    assert spec.offset == 0
    assert spec.mode == "summary"


# ---------------------------------------------------------------------------
# M12 返修：错误字段统一 / build_golden 回执
# ---------------------------------------------------------------------------


def test_tool_errors_carry_both_code_and_kind(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """工具层与实验层的错误字段必须同值，调用方不必兼容两套命名。

    M12 独立验收 §7.2-5：``compare_runs`` 参数不足返回 ``error.code``，深层
    比较返回 ``error.kind``，同一层 API 出现两种字段。
    """
    payload = runtime_tools.compare_runs(ctx, ["only_one"])
    assert payload["ok"] is False
    assert payload["error"]["code"] == payload["error"]["kind"] == "invalid_argument"


def test_build_golden_no_dead_name_parameter(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """``build_golden`` 不再接受从未被使用的 ``name`` 参数（§7.2-7 死参数）。"""
    from halcon_mcp.server import runtime_mcp_server

    server = _runtime_server(ctx)
    schemas = {tool.name: tool.input_schema for tool in asyncio.run(server.list_tools())}
    assert "name" not in schemas["build_golden"]["properties"]
    # 工具函数本身也不再声明该参数
    import inspect

    assert "name" not in inspect.signature(runtime_tools.build_golden).parameters
    assert runtime_mcp_server is not None


def test_build_golden_reports_golden_file_sha256(ctx: runtime_tools.RuntimeToolContext, tmp_path: Path) -> None:
    """回执必须区分「输入图 sha」与「Golden 文件 sha」，且后者对应真实文件。

    M12 独立验收 §7.2-6：证据里曾把输入图 sha 标成 Golden 的 ``golden_sha256``。
    """
    golden_shapes = [
        {
            "index": 1,
            "area": 100,
            "row": 10.0,
            "column": 20.0,
            "bbox": [5, 15, 15, 25],
            "runs": [[r, 15, 25] for r in range(5, 16)],
        }
    ]

    class _GoldenController(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            assert action == "golden"
            return {
                "ok": True,
                "image_sha256": "f" * 64,
                "method": "median_background_dyn_threshold",
                "shapes": golden_shapes,
                "image_width": 300,
                "image_height": 300,
            }

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    target = tmp_path / "golden.json"
    golden_ctx = runtime_tools.RuntimeToolContext(
        controller=_GoldenController(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(golden_ctx, str(image), output_path=str(target))
    assert payload["ok"] is True
    assert payload["verified"] is False
    assert payload["image_sha256"] == "f" * 64
    # Golden 文件 sha 指向真实文件，且与输入图 sha 不同
    assert payload["golden_sha256"] != payload["image_sha256"]
    import hashlib

    assert payload["golden_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert payload["golden_file"] == str(target)


def test_build_golden_warns_when_marked_verified_without_reviewer(
    ctx: runtime_tools.RuntimeToolContext, tmp_path: Path
) -> None:
    """Ticket #2 改了规则：没有审核证据时不再落盘 verified=true，而是结构化拒绝。

    旧行为（写 ``auto:mark_verified`` + warning）让生成管线可以自我认证，
    ADR-0005 与 #2 要求审核证据可追溯，因此这里改为拒绝。候选路径
    （``mark_verified=false``）保持原样，仍给出不含糊的说明。
    """
    shapes = [
        {
            "index": 1,
            "area": 100,
            "row": 10.0,
            "column": 20.0,
            "bbox": [5, 15, 15, 25],
            "runs": [[r, 15, 25] for r in range(5, 16)],
        }
    ]

    class _GoldenController(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    golden_ctx = runtime_tools.RuntimeToolContext(
        controller=_GoldenController(), runs_dir=tmp_path / "runs"
    )
    rejected = runtime_tools.build_golden(golden_ctx, str(image), mark_verified=True)
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "golden_review_incomplete"
    assert "reviewer" in rejected["error"]["missing_review_fields"]
    # 候选路径不变：不标 verified，明确说明只能探索
    candidate = runtime_tools.build_golden(golden_ctx, str(image))
    assert candidate["ok"] is True
    assert candidate["verified"] is False
    assert candidate["purpose"] == "candidate"
    assert "候选真值" in candidate["verification_note"]


# ---------------------------------------------------------------------------
# Ticket #2：build_golden 的写入门禁（不得自我认证）
# ---------------------------------------------------------------------------


def _sha256_text_shape(index: int) -> dict[str, Any]:
    return {
        "index": index,
        "area": 9,
        "row": 5.0,
        "column": 5.0,
        "bbox": [4, 4, 6, 6],
        "runs": [[row, 4, 6] for row in range(4, 7)],
    }


def test_build_golden_mark_verified_without_review_is_rejected(
    tmp_path: Path,
) -> None:
    """mark_verified=true 缺审核证据时必须结构化拒绝，且不落盘任何 Golden 文件。"""
    shapes = [_sha256_text_shape(1)]

    class _Controller(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    target = tmp_path / "golden.json"
    golden_ctx = runtime_tools.RuntimeToolContext(
        controller=_Controller(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(
        golden_ctx, str(image), output_path=str(target), mark_verified=True
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == error["kind"] == "golden_review_incomplete"
    assert "reviewer" in error["message"] or "review" in error["message"]
    assert error["missing_review_fields"]
    assert not target.exists(), "被拒绝的审核声明不得写出 Golden 文件"


def test_build_golden_mark_verified_with_full_review_writes_evidence(
    tmp_path: Path,
) -> None:
    """证据齐全时写出 v2 Golden，并把审核块与实际标注指纹一起落盘。"""
    from halcon_mcp.runtime import experiment_contract as ec

    shapes = [_sha256_text_shape(1)]
    fingerprint = ec.annotation_fingerprint(ec.shapes_from_payload(shapes))

    class _Controller(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    target = tmp_path / "golden.json"
    golden_ctx = runtime_tools.RuntimeToolContext(
        controller=_Controller(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(
        golden_ctx,
        str(image),
        output_path=str(target),
        mark_verified=True,
        purpose="formal_review",
        review={
            "reviewer": "林爷",
            "reviewed_at": "2026-10-24T19:30:00-07:00",
            "method": "逐枚对照原图",
            "annotation_sha256": fingerprint,
            "record": "tmp/local-loop/ticket-02/review.json",
        },
    )
    assert payload["ok"] is True
    assert payload["verified"] is True
    assert payload["purpose"] == "formal_review"
    assert payload["review"]["annotation_sha256"] == fingerprint
    assert target.is_file()
    stored = json.loads(target.read_text(encoding="utf-8"))
    assert stored["schema_version"] == ec.GOLDEN_SCHEMA_VERSION
    assert stored["review"]["reviewer"] == "林爷"
    # 落盘后还能被读回（加载时重新核对指纹）
    assert ec.load_golden(target).review is not None


# ---------------------------------------------------------------------------
# Ticket #2：公开 MCP 入口（sweep/compare）的审核状态与证据校验
# ---------------------------------------------------------------------------


class _ShapeController(_FakeController):
    """run/experiment 都返回固定 16 枚几何，用于纯协议层校验。"""

    def __init__(self, shapes: list[dict[str, Any]]) -> None:
        super().__init__()
        self.shapes = shapes

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        return {
            "ok": True,
            "run_id": f"run_shape_{len(self.ran):03d}",
            "status": STATUS_OK,
            "exit_status": 0,
            "script_sha256": "a" * 64,
            "source_unchanged": True,
            "inputs": _bound_inputs("e" * 64),
            "object_refs": {"iconic": list(request.capture_iconic)},
            "run_dir": str(Path("tmp") / "runs"),
            "variables": {
                "CoinCount": {"items": [len(self.shapes)], "length": 1},
                "Area": {"items": [item["area"] for item in self.shapes],
                         "length": len(self.shapes)},
                "Row": {"items": [item["row"] for item in self.shapes],
                        "length": len(self.shapes)},
                "Column": {"items": [item["column"] for item in self.shapes],
                           "length": len(self.shapes)},
            },
        }

    def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
        if action == "shapes":
            return {"ok": True, "count": len(self.shapes), "shapes": self.shapes}
        if action == "overlay":
            return {"ok": False, "error": {"kind": "unavailable", "message": "测试不绘图"}}
        return {"ok": True, "image_sha256": "e" * 64, "method": "m", "shapes": self.shapes}


def _grid_shapes() -> list[dict[str, Any]]:
    shapes = []
    index = 1
    for row in range(4):
        for column in range(4):
            center_row = 60 + row * 40
            center_column = 60 + column * 40
            shapes.append(
                {
                    "index": index,
                    "area": 121,
                    "row": float(center_row),
                    "column": float(center_column),
                    "bbox": [center_row - 5, center_column - 5, center_row + 5, center_column + 5],
                    "runs": [[r, center_column - 5, center_column + 5]
                             for r in range(center_row - 5, center_row + 6)],
                }
            )
            index += 1
    return shapes


def _mcp_call(server: Any, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = asyncio.run(server.call_tool(tool, arguments))
    return json.loads("".join(block.text for block in result.content))  # type: ignore[union-attr]


def test_mcp_sweep_rejects_string_verified_with_structured_error(tmp_path: Path) -> None:
    """公开入口：``verified="false"`` 不再被读成真，而是字段级结构化错误。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {"verified": "false", "shapes": shapes},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == error["kind"] == "golden_invalid"
    assert error["field"] == "verified"
    assert error["expected"] == "boolean"
    assert error["actual"] == "false"
    # 请求被拒绝时不产生证据目录（不假装跑过）
    assert not (tmp_path / "sweep").exists()


def test_mcp_sweep_discloses_purpose_and_acceptance(tmp_path: Path) -> None:
    """公开入口：回执与落盘证据同时给出用途、审核证据与结论性质。"""
    from halcon_mcp.runtime import experiment_contract as ec
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    parsed = ec.shapes_from_payload(shapes)
    golden = {
        "purpose": "formal_review",
        "verified": True,
        "shapes": shapes,
        # ADR-0005 决策 1：正式精度要求运行原图与 Golden 来源原图一致；
        # _ShapeController 的输入 SHA-256 固定为 "e" * 64。
        "source_image_sha256": "e" * 64,
        "review": {
            "reviewer": "林爷",
            "reviewed_at": "2026-10-24T19:30:00-07:00",
            "method": "逐枚对照原图",
            "annotation_sha256": ec.annotation_fingerprint(parsed),
            "record": "tmp/local-loop/ticket-02/review.json",
        },
    }
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": golden,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    assert payload["golden"]["purpose"] == "formal_review"
    assert payload["golden"]["review"]["reviewer"] == "林爷"
    assert payload["golden"]["missing_review_fields"] == []
    assert payload["selection"]["acceptance"] == "precision"
    assert payload["entries"][0]["acceptance"] == "precision"
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["golden"]["purpose"] == "formal_review"
    assert stored["selection"]["acceptance"] == "precision"


def test_mcp_compare_reports_unverified_when_review_missing(tmp_path: Path) -> None:
    """公开入口：bare verified=true 缺审核证据 → UNVERIFIED，但仍给出空间比较。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "runs"
    run_dir = runs_dir / "run_a"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_a",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": {
                    "CoinCount": {"items": [len(shapes)], "length": 1},
                    "Area": {"items": [item["area"] for item in shapes],
                             "length": len(shapes)},
                    "Row": {"items": [item["row"] for item in shapes],
                            "length": len(shapes)},
                    "Column": {"items": [item["column"] for item in shapes],
                               "length": len(shapes)},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "shapes.json").write_text(
        json.dumps({"run_id": "run_a", "count": len(shapes), "shapes": shapes}),
        encoding="utf-8",
    )
    (runs_dir / "run_b").mkdir(parents=True)
    (runs_dir / "run_b" / "run.json").write_text(
        (run_dir / "run.json").read_text(encoding="utf-8").replace("run_a", "run_b"),
        encoding="utf-8",
    )
    (runs_dir / "run_b" / "shapes.json").write_text(
        (run_dir / "shapes.json").read_text(encoding="utf-8").replace("run_a", "run_b"),
        encoding="utf-8",
    )

    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "compare_runs",
        {
            "run_ids": ["run_a", "run_b"],
            "golden": {"verified": True, "shapes": shapes},
        },
    )
    assert payload["ok"] is True
    assert payload["golden"]["verified"] is True
    assert payload["golden"]["review"] is None
    assert payload["golden"]["missing_review_fields"]
    assert payload["summary"]["acceptance"] == "unverified"
    assert payload["summary"]["selection_basis"] == "unverified"
    for verdict in payload["verdicts"]:
        assert verdict["verdict"] == "not_evaluated"
        assert verdict["acceptance"] == "unverified"
        assert verdict["geometry"] is not None  # 空间比较结果仍然保留


def test_build_golden_formal_review_requires_record(tmp_path: Path) -> None:
    """formal_review 写入必须带 record；缺它结构化拒绝且不落盘。"""
    from halcon_mcp.runtime import experiment_contract as ec

    shapes = [_sha256_text_shape(1)]
    fingerprint = ec.annotation_fingerprint(ec.shapes_from_payload(shapes))

    class _Controller(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    target = tmp_path / "formal.json"
    ctx2 = runtime_tools.RuntimeToolContext(
        controller=_Controller(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(
        ctx2,
        str(image),
        output_path=str(target),
        mark_verified=True,
        purpose="formal_review",
        review={
            "reviewer": "林爷",
            "reviewed_at": "2026-10-24T19:30:00-07:00",
            "method": "逐枚对照原图",
            "annotation_sha256": fingerprint,
        },
    )
    assert payload["ok"] is False
    assert payload["error"]["code"] == "golden_review_incomplete"
    assert payload["error"]["missing_review_fields"] == ["record"]
    assert not target.exists()


def test_build_golden_rejects_conflicting_verified_by(tmp_path: Path) -> None:
    """verified_by 与 review.reviewer 冲突时必须拒绝，而不是静默二选一。"""
    from halcon_mcp.runtime import experiment_contract as ec

    shapes = [_sha256_text_shape(1)]
    fingerprint = ec.annotation_fingerprint(ec.shapes_from_payload(shapes))

    class _Controller(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    ctx2 = runtime_tools.RuntimeToolContext(
        controller=_Controller(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(
        ctx2,
        str(image),
        mark_verified=True,
        purpose="formal_review",
        verified_by="someone-else",
        review={
            "reviewer": "林爷",
            "reviewed_at": "2026-10-24T19:30:00-07:00",
            "method": "逐枚对照原图",
            "annotation_sha256": fingerprint,
            "record": "tmp/local-loop/ticket-02/review.json",
        },
    )
    assert payload["ok"] is False
    assert payload["error"]["field"] == "verified_by"
    assert payload["error"]["expected"] == "林爷"


def test_build_golden_review_without_reviewer_does_not_crash(tmp_path: Path) -> None:
    """候选路径（mark_verified=false）传不完整 review 也不能 KeyError。"""
    shapes = [_sha256_text_shape(1)]

    class _Controller(_FakeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None):
            return {"ok": True, "image_sha256": "f" * 64, "method": "m", "shapes": shapes}

    image = tmp_path / "img.png"
    image.write_bytes(b"fake-image")
    ctx2 = runtime_tools.RuntimeToolContext(
        controller=_Controller(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.build_golden(ctx2, str(image), review={"method": "draft"})
    assert payload["ok"] is True
    assert payload["verified"] is False
    assert payload["verified_by"] is None


def test_golden_path_errors_keep_field_level_diagnostics(tmp_path: Path) -> None:
    """golden_path 加载失败必须与内联一样带 field/expected/actual。"""
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps({"verified": "false", "shapes": [_sha256_text_shape(1)]}),
        encoding="utf-8",
    )
    ctx2 = runtime_tools.RuntimeToolContext(
        controller=_FakeController(), runs_dir=tmp_path / "runs"
    )
    payload = runtime_tools.sweep_parameters(
        ctx2,
        str(tmp_path / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        golden_path=str(bad),
        include_overlay=False,
        evidence_dir=str(tmp_path / "sweep"),
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == "golden_invalid"
    assert error["field"] == "verified"
    assert error["expected"] == "boolean"
    assert error["actual"] == "false"


def test_cli_golden_rejects_malformed_review_json(tmp_path: Path) -> None:
    """CLI ``--review-json`` 不是 JSON 对象时结构化拒绝，不进入执行路径。"""
    import argparse

    from halcon_mcp.cli.main import _cmd_runtime_experiment

    ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    args = argparse.Namespace(
        runtime_action="golden",
        image=tmp_path / "img.png",
        output=None,
        background_mask=41,
        offset=4.0,
        min_area=1300,
        max_area=2100,
        mark_verified=False,
        verified_by=None,
        purpose="candidate",
        review_json="{not json",
    )
    payload = _cmd_runtime_experiment(ctx, args)
    assert payload["ok"] is False
    assert payload["error"]["kind"] == "invalid_argument"
    args.review_json = "[]"
    payload = _cmd_runtime_experiment(ctx, args)
    assert payload["ok"] is False
    assert "JSON 对象" in payload["error"]["message"]


def test_mcp_sweep_keeps_null_verified_diagnostic(tmp_path: Path) -> None:
    """``verified: null`` 是类型错误而非缺字段：回执必须带 actual=null。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {"verified": None, "shapes": shapes},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == "golden_invalid"
    assert error["field"] == "verified"
    assert error["expected"] == "boolean"
    assert "actual" in error and error["actual"] is None
