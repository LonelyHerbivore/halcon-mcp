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

from halcon_mcp.runtime import experiment_contract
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
# Ticket #8：增至 12（新增只读的 get_experiment_status —— 归属/终态/中断原因）。
# #40/#41：增至 14（read_hdevelop_code / edit_hdevelop_code），Knowledge 仍 7 工具。
# 既有工具的名称、参数与返回结构一字未改（见 M12 开发报告 §3、Ticket #8 报告）。
RUNTIME_TOOLS = [
    "build_golden",
    "capture_view",
    "compare_runs",
    "edit_hdevelop_code",
    "get_experiment_status",
    "get_run_variables",
    "inspect_runtime",
    "open_view",
    "read_hdevelop_code",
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
    """M12 十一工具，加 #8 实验状态、#40 读取与 #41 编辑，共十四工具。"""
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
    source = workdir / "saved.hdev"
    source.write_text(
        '<hdevelop><procedure name="main"><interface/><body>'
        '<c>* 中文</c><c/><l>    Value := 7</l>'
        '</body></procedure></hdevelop>', encoding="utf-8",
    )
    before = source.read_bytes()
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
        {
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "read_hdevelop_code",
                       "arguments": {"path": str(source), "limit": 2}},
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
            "--allow-root",
            str(workdir),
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
            if request_id == 4:
                first = json.loads(parsed["result"]["content"][0]["text"])
                assert first["ok"] is True
                requests.append({
                    "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "read_hdevelop_code", "arguments": {
                        "path": str(source), "start_line": first["next_line"],
                        "expected_sha256": first["file_sha256"], "search": "Value",
                    }},
                })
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
    read = json.loads(replies[4]["result"]["content"][0]["text"])
    assert [line["text"] for line in read["lines"]] == ["* 中文", ""]
    page = json.loads(replies[5]["result"]["content"][0]["text"])
    assert page["lines"] == [{"procedure": "main", "body_line": 3,
                              "kind": "statement", "text": "    Value := 7"}]
    assert source.read_bytes() == before
    assert not list((workdir / "runs").iterdir())
    assert proc.returncode == 0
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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

    def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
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


# ---------------------------------------------------------------------------
# Ticket #4：空间归因双侧完整、无重复（K2 / T06）
# ---------------------------------------------------------------------------


def _disk_payload(index: int, row: float, column: float, radius: float = 10.0) -> dict[str, Any]:
    """整数网格实心圆，作为公开入口的几何 fixture。"""
    runs: list[list[int]] = []
    r_int = int(radius)
    for dr in range(-r_int, r_int + 1):
        limit = int((radius**2 - dr**2) ** 0.5)
        center_row = int(round(row)) + dr
        left = int(round(column)) - limit
        right = int(round(column)) + limit
        if right >= left:
            runs.append([center_row, left, right])
    area = sum(end - begin + 1 for _, begin, end in runs)
    return {
        "index": index,
        "area": area,
        "row": float(row),
        "column": float(column),
        "bbox": [runs[0][0], min(r[1] for r in runs), runs[-1][0], max(r[2] for r in runs)],
        "runs": runs,
    }


def _attribution_cover(geometry: dict[str, Any]) -> tuple[list[int], list[int]]:
    """按侧统计归因覆盖：返回 (golden 侧出现序列, predicted 侧出现序列)。

    每个对象在**同一侧**只应出现一次；调用方据此检查「完整 + 无重复」。
    """
    golden_side: list[int] = [match["golden_index"] for match in geometry.get("matches") or ()]
    predicted_side: list[int] = [
        match["predicted_index"] for match in geometry.get("matches") or ()
    ]
    for item in geometry.get("split") or ():
        golden_side.append(item["golden_index"])
        predicted_side.extend(item.get("predicted_indices") or ())
    for item in geometry.get("merged") or ():
        predicted_side.append(item["index"])
        golden_side.extend(item.get("golden_indices") or ())
    for item in geometry.get("shifted") or ():
        predicted_side.append(item["index"])
        golden_side.append(item["golden_index"])
    for item in geometry.get("false_positive") or ():
        predicted_side.append(item["index"])
    for item in geometry.get("missed") or ():
        golden_side.append(item["index"])
    return golden_side, predicted_side


def test_mcp_sweep_attributes_every_golden_when_split_claims_predicted(tmp_path: Path) -> None:
    """公开入口：split 认领预测侧后，未被认领的 Golden 仍必须出现在归因桶里。

    M12 独立验收 N1：旧实现整条丢弃 ``shifted``，被 ``split``/``merged`` 认领的
    配对会让它的 ``golden_index`` 从所有桶消失——「哪几枚 Golden 没对上」因此漏报，
    ``error_count`` 少记。修法是按侧去重：预测侧交给 split/merged，Golden 侧未被
    认领的补进 ``missed``。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    # Golden：两枚相邻硬币（间距 12 px）。预测：整体右移 4 px 后再各自偏移，
    # 使 g2 被 p1/p2 共同覆盖（split），而 g1 只被 p1 部分覆盖后退出匹配。
    golden_shapes = [
        _disk_payload(1, 60, 60),
        _disk_payload(2, 60, 72),
    ]
    predicted_shapes = [
        _disk_payload(1, 60, 64),
        _disk_payload(2, 60, 78),
    ]
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted_shapes), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {
                "verified": True,
                "purpose": "mechanism_test",
                "shapes": golden_shapes,
            },
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )

    assert payload["ok"] is True
    geometry = payload["entries"][0]["geometry"]
    golden_side, predicted_side = _attribution_cover(geometry)

    # 两侧都必须逐项可核对：Golden 两枚、预测两枚，各出现且仅出现一次。
    assert sorted(golden_side) == [1, 2], geometry
    assert sorted(predicted_side) == [1, 2], geometry
    # 数量相同（2 vs 2）也必须判失败，并说明缺陷数量与归因一致。
    assert payload["entries"][0]["count"] == 2
    assert payload["entries"][0]["verdict"] == "geometry_failed"
    assert geometry["counts"]["split"] == 1
    assert geometry["counts"]["missed"] == 1
    assert geometry["error_count"] == 2


def _write_public_run(
    runs_dir: Path,
    run_id: str,
    shapes: list[dict[str, Any]],
    *,
    variables: dict[str, Any] | None = None,
    sample_limit: int | None = None,
) -> None:
    """按公开历史落盘格式写 run.json + shapes.json（compare_runs 的直接输入）。

    ``variables`` 用于构造「变量被裁剪」的历史记录；省略时按 ``shapes`` 生成完整变量。
    ``sample_limit`` 写进 ``sample``（历史 run 各自的采样上限）。
    """
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "run_id": run_id,
        "status": "ok",
        "exit_status": 0,
        "script_sha256": "a" * 64,
        "source_unchanged": True,
        "inputs": _bound_inputs("e" * 64),
        "variables": variables
        or {
            "CoinCount": {"items": [len(shapes)], "length": 1},
            "Area": {"items": [item["area"] for item in shapes], "length": len(shapes)},
            "Row": {"items": [item["row"] for item in shapes], "length": len(shapes)},
            "Column": {"items": [item["column"] for item in shapes], "length": len(shapes)},
        },
    }
    if sample_limit is not None:
        record["sample"] = {"limit": sample_limit, "offset": 0, "mode": "items"}
    (run_dir / "run.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "shapes.json").write_text(
        json.dumps({"run_id": run_id, "count": len(shapes), "shapes": shapes}),
        encoding="utf-8",
    )


def _coin_field_payload(count: int = 16) -> list[dict[str, Any]]:
    """4×4 网格、间距 40 px 的硬币场（与既有 fixture 同一几何）。"""
    shapes: list[dict[str, Any]] = []
    index = 1
    for row in range(4):
        for column in range(4):
            shapes.append(_disk_payload(index, 60 + row * 40, 60 + column * 40))
            index += 1
    return shapes[:count]


def _split_one_payload(golden: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把第 1 枚拆成左右两半，并漏掉最后一枚：总数不变。"""
    target = golden[0]
    middle = (target["bbox"][3] - target["bbox"][1]) // 2 + target["bbox"][1]
    left = [[r, b, min(e, middle)] for r, b, e in target["runs"]]
    right = [[r, max(b, middle + 1), e] for r, b, e in target["runs"] if e >= middle + 1]
    halves = [
        _payload_from_runs(1, [run for run in left if run[2] >= run[1]]),
        _payload_from_runs(2, [run for run in right if run[2] >= run[1]]),
    ]
    rest = [_payload_from_runs(i, s["runs"]) for i, s in enumerate(golden[2:], start=3)]
    return halves + rest


def _payload_from_runs(index: int, runs: list[list[int]]) -> dict[str, Any]:
    """由游程反推面积/质心/bbox，保持与生产 Shape 同一口径。"""
    area = sum(end - begin + 1 for _, begin, end in runs)
    row_sum = sum(r * (end - begin + 1) for r, begin, end in runs)
    col_sum = sum(((begin + end) / 2.0) * (end - begin + 1) for r, begin, end in runs)
    return {
        "index": index,
        "area": area,
        "row": row_sum / area,
        "column": col_sum / area,
        "bbox": [runs[0][0], min(r[1] for r in runs), runs[-1][0], max(r[2] for r in runs)],
        "runs": runs,
    }


@pytest.mark.parametrize(
    ("disturbance", "expected"),
    [
        # 每类扰动都保持总数 16：数量相同不能成为通过的依据。
        ("split", {"split": 1, "missed": 1, "error_count": 2}),
        ("merged", {"merged": 1, "false_positive": 1, "error_count": 2}),
        ("shifted", {"shifted": 1, "error_count": 1}),
        ("false_positive_only", {"false_positive": 1, "missed": 1, "error_count": 2}),
    ],
)
def test_mcp_compare_attributes_same_count_disturbances(
    tmp_path: Path, disturbance: str, expected: dict[str, int]
) -> None:
    """公开入口：同数量的拆分/粘连/位移/假阳性都必须给出正确空间归因。

    父规格 T06：总数仍为 16 的扰动必须得到正确的空间判定与归因，两侧覆盖
    可逐项核对。这里经真实 MCP 入口 ``compare_runs`` 读取公开历史落盘。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    golden = _coin_field_payload()
    if disturbance == "split":
        predicted = _split_one_payload(golden)
    elif disturbance == "merged":
        # 第 1、2 枚粘连（-1），再用一个假阳性补足（+1）
        merged_runs = list(golden[0]["runs"]) + list(golden[1]["runs"])
        predicted = [_payload_from_runs(1, merged_runs)]
        predicted += [_payload_from_runs(i, s["runs"]) for i, s in enumerate(golden[2:], start=2)]
        predicted.append(_disk_payload(16, 260, 260))
    elif disturbance == "shifted":
        predicted = [_payload_from_runs(s["index"], s["runs"]) for s in golden]
        predicted[2] = _disk_payload(3, golden[2]["row"], golden[2]["column"] + 4)
    else:  # false_positive_only：漏掉一枚 + 补一个假阳性
        predicted = [_payload_from_runs(s["index"], s["runs"]) for s in golden[:-1]]
        predicted.append(_disk_payload(16, 260, 260))

    assert len(predicted) == len(golden) == 16

    runs_dir = tmp_path / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_under_test", predicted)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted), runs_dir=runs_dir
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_under_test"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "evidence_dir": str(tmp_path / "compare"),
            "include_overlay": False,
        },
    )

    assert payload["ok"] is True
    verdict = payload["verdicts"][1]
    assert verdict["count"] == 16
    assert verdict["count_matches"] is True
    assert verdict["verdict"] == "geometry_failed"
    geometry = verdict["geometry"]
    for key, value in expected.items():
        if key == "error_count":
            assert geometry["error_count"] == value, geometry
        else:
            assert geometry["counts"][key] == value, geometry

    # 两侧覆盖：每个 Golden 与每个预测对象都恰好被归因一次。
    golden_side, predicted_side = _attribution_cover(geometry)
    assert sorted(golden_side) == list(range(1, 17)), geometry
    assert sorted(predicted_side) == list(range(1, 17)), geometry
    # 数量相同但空间不符：必须被 count_only_trap 点名。
    assert [item["label"] for item in payload["count_only_trap"]] == ["run2"]


def test_mcp_compare_attributes_golden_when_split_claims_predicted(tmp_path: Path) -> None:
    """公开入口：同数量下 split 认领预测侧，未被认领的 Golden 必须仍可核对。

    这是 M12 独立验收 N1 在 ``compare_runs`` 公开链路上的同数量形态：两枚
    Golden 对两枚预测，``split`` 认领了预测侧，旧实现会让 Golden#1 从所有
    归因桶消失，``error_count`` 由 2 少记为 1。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    golden = [_disk_payload(1, 60, 60), _disk_payload(2, 60, 72)]
    predicted = [_disk_payload(1, 60, 64), _disk_payload(2, 60, 78)]
    assert len(predicted) == len(golden) == 2

    runs_dir = tmp_path / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_under_test", predicted)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted), runs_dir=runs_dir
    )
    server = create_server(ctx)
    payload = _mcp_call(
        server,
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_under_test"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "evidence_dir": str(tmp_path / "compare"),
            "include_overlay": False,
        },
    )

    assert payload["ok"] is True
    verdict = payload["verdicts"][1]
    assert verdict["count"] == 2
    assert verdict["count_matches"] is True
    assert verdict["verdict"] == "geometry_failed"
    geometry = verdict["geometry"]
    assert geometry["counts"]["split"] == 1
    assert geometry["counts"]["missed"] == 1
    assert geometry["error_count"] == 2
    golden_side, predicted_side = _attribution_cover(geometry)
    assert sorted(golden_side) == [1, 2], geometry
    assert sorted(predicted_side) == [1, 2], geometry
    # 落盘回执与内存回执同构：历史文件里同样能逐项核对。
    stored = json.loads(
        (Path(payload["evidence"]["path"])).read_text(encoding="utf-8")
    )
    stored_geometry = stored["verdicts"][1]["geometry"]
    assert stored_geometry["counts"]["missed"] == 1
    assert stored_geometry["error_count"] == 2


def test_mcp_compare_keeps_every_attribution_detail_beyond_32(tmp_path: Path) -> None:
    """公开入口：差异项超过 32 个时，每个对象仍必须能逐项核对（AC1）。

    协调者反证 ``msg_0beac8efa944``：33 个 Golden 对 1 个远处预测时，
    ``counts.missed=33`` 而 ``missed`` 明细只有 index 1..32——第 33 枚在任何
    桶里都看不到，回执也没有任何裁剪披露。AC1 要求「预测侧与 Golden 侧覆盖
    可逐项核对」，计数完整而明细缺项不满足这一条。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    golden = [
        _disk_payload(index, 60 + (index // 10) * 40, 60 + (index % 10) * 40)
        for index in range(1, 34)
    ]
    assert len(golden) == 33
    predicted = [_disk_payload(1, 900, 900)]

    runs_dir = tmp_path / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_under_test", predicted)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_under_test"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "evidence_dir": str(tmp_path / "compare"),
            "include_overlay": False,
        },
    )

    assert payload["ok"] is True
    geometry = payload["verdicts"][1]["geometry"]
    assert geometry["counts"]["missed"] == 33
    assert geometry["counts"]["false_positive"] == 1
    missed_indices = [item["index"] for item in geometry["missed"]]
    assert sorted(missed_indices) == list(range(1, 34)), missed_indices
    assert [item["index"] for item in geometry["false_positive"]] == [1]


def test_mcp_compare_rejects_run_geometry_beyond_object_limit(tmp_path: Path) -> None:
    """公开入口：compare 载入的 run 几何同样受对象数上限约束。

    AC1「两侧覆盖可逐项核对」能无条件成立，前提是**两侧**都受 ``MAX_SHAPES``
    约束。Golden 侧由 ``golden_from_dict`` 校验，预测侧原先只在
    ``experiment.extract_shapes`` 校验——``compare_runs`` 读 ``shapes.json``
    走 ``shapes_from_payload``，完全没有数量校验。600 个预测对象因此被原样
    接受并全量回显，回执膨胀，上限承诺落空。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    def _field(count: int) -> list[dict[str, Any]]:
        return [
            _disk_payload(index, 60 + (index // 10) * 40, 60 + (index % 10) * 40)
            for index in range(1, count + 1)
        ]

    golden = _field(16)
    over_limit = _field(experiment_contract.MAX_SHAPES + 88)
    assert len(over_limit) > experiment_contract.MAX_SHAPES

    runs_dir = tmp_path / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_over", over_limit)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(over_limit), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_over"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "evidence_dir": str(tmp_path / "compare"),
            "include_overlay": False,
        },
    )

    # 复用既有的「部分 run 不可用」机制（与 run_not_found / run_invalid 同一形状）：
    # 超限 run 被排除并逐条披露，不静默接受、也不放弃其余 run 的比较。
    assert payload["ok"] is True
    assert payload["summary"]["missing_runs"] == 1
    unavailable = {item["run_id"]: item for item in payload["unavailable_runs"]}
    assert set(unavailable) == {"run_over"}, payload["unavailable_runs"]
    error = unavailable["run_over"]["error"]
    assert error["kind"] == "too_many_objects", error
    assert error["code"] == error["kind"], error
    assert str(experiment_contract.MAX_SHAPES) in error["message"], error
    # 超限 run 不参与判定：verdicts 里只有 Golden 自身。
    assert [verdict["run_id"] for verdict in payload["verdicts"]] == ["run_golden"]


def _compare_with_count_delta(
    tmp_path: Path, golden: dict[str, Any], *, tag: str
) -> dict[str, Any]:
    """跑一次「16 枚 vs 5 枚」的公开 compare，返回回执。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    full = _coin_field_payload()
    short = full[:5]
    runs_dir = tmp_path / tag / "runs"
    _write_public_run(runs_dir, "run_full", full)
    _write_public_run(runs_dir, "run_short", short)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(full), runs_dir=runs_dir
    )
    return _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_full", "run_short"],
            "golden": {**golden, "shapes": full},
            "evidence_dir": str(tmp_path / tag / "compare"),
            "include_overlay": False,
        },
    )


def test_mcp_compare_count_mismatch_note_matches_actual_verdict(tmp_path: Path) -> None:
    """公开入口：``count_mismatches[].note`` 必须与实际判定一致。

    M12 独立验收 N3：旧文案硬编码「Golden 未审核时判定不升级为
    geometry_failed」，在已审核（含机制测试用途）Golden 下与
    ``verdict=geometry_failed`` 自相矛盾。
    """
    payload = _compare_with_count_delta(
        tmp_path,
        {"verified": True, "purpose": "mechanism_test"},
        tag="mechanism",
    )
    assert payload["ok"] is True
    mismatch = {item["label"]: item for item in payload["count_mismatches"]}["run2"]
    assert mismatch["count"] == 5
    assert mismatch["golden_count"] == 16
    assert mismatch["count_delta"] == -11
    # 判定确实升级了：文案不能再声称「不升级」。
    assert mismatch["verdict"] == "geometry_failed"
    assert "不升级" not in mismatch["note"]
    # 文案必须点名实际结论，调用方不必再去猜。
    assert "geometry_failed" in mismatch["note"]
    # 数量差本身只是披露项，不能冒充「数量陷阱」。
    assert payload["count_only_trap"] == []


def test_mcp_compare_count_mismatch_note_explains_unverified(tmp_path: Path) -> None:
    """公开入口：未审核 Golden 时文案必须说明「未审核」，而非泛泛而谈。"""
    payload = _compare_with_count_delta(
        tmp_path, {"verified": False}, tag="unverified"
    )
    assert payload["ok"] is True
    mismatch = {item["label"]: item for item in payload["count_mismatches"]}["run2"]
    assert mismatch["verdict"] == "not_evaluated"
    # 文案必须点名「未标记 verified / 审核证据不足」这一真实原因。
    assert "未标记 verified" in mismatch["note"]
    # 并且必须给出实际结论 not_evaluated，不能只留一句泛泛的说明。
    assert "not_evaluated" in mismatch["note"]


def test_mcp_compare_omits_count_mismatch_when_counts_equal(tmp_path: Path) -> None:
    """数量相等时不得出现在 ``count_mismatches``；数量差不是判定依据。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    full = _coin_field_payload()
    runs_dir = tmp_path / "equal" / "runs"
    _write_public_run(runs_dir, "run_a", full)
    _write_public_run(runs_dir, "run_b", full)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(full), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_a", "run_b"],
            "golden": {
                "verified": True,
                "purpose": "mechanism_test",
                "shapes": full,
            },
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    assert payload["count_mismatches"] == []
    assert payload["count_only_trap"] == []
    assert all(verdict["verdict"] == "pass" for verdict in payload["verdicts"])


# ---------------------------------------------------------------------------
# Ticket #4：公开失败路径的 code/kind 实际覆盖（K4）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("sweep_parameters", {"script": "", "grid": {"a": {"values": [1]}}}),
        ("sweep_parameters", {"script": "x.hdev", "grid": {"a": {"values": [1]}},
                              "iou_threshold": 0}),
        ("compare_runs", {"run_ids": ["only_one"]}),
        ("compare_runs", {"run_ids": ["a", "b"], "iou_threshold": 2}),
    ],
)
def test_m12_public_failures_carry_code_and_kind(
    tmp_path: Path, tool: str, arguments: dict[str, Any]
) -> None:
    """公开入口：M12 三工具的参数级拒绝必须同时给出 ``code`` 与 ``kind``。

    Ticket #4（K4）：文档承诺的范围必须与实现一致。M12 工具层（``_error``）与
    实验层（``_error_payload``）确实同值，这里用公开 MCP 入口守住这一条。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(_coin_field_payload()), runs_dir=tmp_path / "runs"
    )
    payload = _mcp_call(create_server(ctx), tool, arguments)
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == error["kind"], error
    assert isinstance(error["code"], str) and error["code"]


def test_m12_golden_errors_carry_code_and_kind(tmp_path: Path) -> None:
    """公开入口：Golden 相关拒绝同样同值（含字段级诊断字段）。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _coin_field_payload()
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)

    invalid = _mcp_call(
        server,
        "sweep_parameters",
        {
            "script": str(tmp_path / "coin.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {"verified": "false", "shapes": shapes},
            "include_overlay": False,
        },
    )
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == invalid["error"]["kind"] == "golden_invalid"
    assert invalid["error"]["field"] == "verified"

    missing = _mcp_call(
        server,
        "compare_runs",
        {"run_ids": ["a", "b"], "golden_path": str(tmp_path / "nope.json")},
    )
    assert missing["ok"] is False
    assert missing["error"]["code"] == missing["error"]["kind"] == "golden_missing"


def test_m9_m11_tool_layer_validation_carries_code_and_kind(tmp_path: Path) -> None:
    """公开入口：**工具层前置校验**对 M9–M11 同样是双字段。

    Ticket #4（K4）：字段是否同值取决于失败层级，而非工具归属。空路径、非法
    ``mode`` / ``detail`` 等请求级拒绝在进入 Worker 之前发生，统一由工具层
    ``_error`` 产出 ``code`` + ``kind``。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)

    cases = [
        ("validate_hdevelop", {"path": "   "}),
        ("run_hdevelop", {"path": "   "}),
        ("run_hdevelop", {"path": "x.hdev", "mode": "bogus"}),
        ("inspect_runtime", {"run_id": "   ", "object_ref": "r:1:Image"}),
        ("inspect_runtime", {"run_id": "r", "object_ref": "r:1:Image", "detail": "bogus"}),
        ("capture_view", {"view_id": "v", "mode": "bogus"}),
    ]
    for tool, arguments in cases:
        payload = _mcp_call(server, tool, arguments)
        assert payload["ok"] is False, (tool, arguments, payload)
        error = payload["error"]
        assert error["code"] == error["kind"], (tool, arguments, error)
        assert isinstance(error["code"], str) and error["code"]


def test_m9_m11_deep_worker_failures_remain_kind_only(tmp_path: Path) -> None:
    """公开入口：**深层 Worker 回传**仍只有 ``kind``——文档必须如实标注。

    Ticket #4（K4）：执行失败与对象检查失败由 Worker 进程回报，经 controller /
    inspector 原样上抛，只带 ``kind``。本用例把这一层的实际形状钉死，避免文档
    再次写成「总是同值」或「M9–M11 全部只有 kind」。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    class _DeepKindOnlyController(_FakeController):
        def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            # 真实 controller.run 的失败形状是 ``failure``（RuntimeFailure），
            # 不是 ``error``；这里按实际结构返回，避免用假形状钉住错误契约。
            return {
                "ok": False,
                "run_id": "run_x",
                "status": "failed",
                "exit_status": 1,
                "failure": {"kind": "program_missing", "message": "深层：程序缺失"},
            }

        def inspect(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            return {
                "ok": False,
                "status": "failed",
                "error": {"kind": "object_not_found", "message": "深层：对象不存在"},
            }

    ctx = runtime_tools.RuntimeToolContext(
        controller=_DeepKindOnlyController(), runs_dir=tmp_path / "runs"
    )
    server = create_server(ctx)

    executed = _mcp_call(server, "run_hdevelop", {"path": "x.hdev"})
    assert executed["ok"] is False
    # 执行失败走 ``failure.kind``，不产生 ``error.code``。
    assert executed["failure"]["kind"] == "program_missing"
    assert "error" not in executed, executed

    inspected = _mcp_call(
        server, "inspect_runtime", {"run_id": "run_x", "object_ref": "run_x:1:Image"}
    )
    assert inspected["ok"] is False
    assert inspected["error"]["kind"] == "object_not_found"
    assert "code" not in inspected["error"], inspected["error"]


def test_mcp_compare_count_mismatch_note_reuses_identity_reason(tmp_path: Path) -> None:
    """公开入口：审核齐全但缺来源原图指纹时，文案必须给出身份原因。

    协调者验收跟进（msg_d4263afbdd22）：``not_evaluated`` 至少还有「审核齐全但
    图像身份缺失」这一来源，把它写成「Golden 未标记 verified」是新引入的误归因。

    本用例的 review 元数据是**合成的契约测试数据**，不代表任何人工审核。
    """
    from halcon_mcp.runtime import experiment_contract as ec

    full = _coin_field_payload()
    golden_full = {
        "verified": True,
        "purpose": "formal_review",
        # 刻意不给 source_image_sha256：身份无法与运行输入对应 → unverified。
        "review": {
            "reviewer": "契约测试（合成，非人工审核）",
            "reviewed_at": "2026-10-25T10:00:00+08:00",
            "method": "合成元数据，仅用于契约测试",
            "record": "tmp/local-loop/ticket-04/synthetic-review.json",
            "annotation_sha256": ec.annotation_fingerprint(ec.shapes_from_payload(full)),
        },
        "shapes": full,
    }
    payload = _compare_with_count_delta(tmp_path, golden_full, tag="identity_missing")
    assert payload["ok"] is True
    mismatch = {item["label"]: item for item in payload["count_mismatches"]}["run2"]
    assert mismatch["verdict"] == "not_evaluated"
    assert mismatch["note"].startswith("仅披露数量差异")
    assert "判定理由：" in mismatch["note"]
    # 关键：不得把身份缺失误写成「未标记 verified」。
    assert "未标记 verified" not in mismatch["note"], mismatch["note"]
    assert "原图" in mismatch["note"] or "身份" in mismatch["note"], mismatch["note"]


def test_mcp_compare_count_mismatch_note_reuses_candidate_reason(tmp_path: Path) -> None:
    """公开入口：``purpose=candidate`` 的降级原因必须如实带出。

    candidate 分支要求审核证据齐全才会命中（否则先落到「证据不全」），因此这里
    补齐合成 review 记录，验证文案给出的是**用途**原因而不是别的。
    """
    from halcon_mcp.runtime import experiment_contract as ec

    full = _coin_field_payload()
    golden_full = {
        "verified": True,
        "purpose": "candidate",
        "source_image_sha256": "e" * 64,
        "review": {
            "reviewer": "契约测试（合成，非人工审核）",
            "reviewed_at": "2026-10-25T10:00:00+08:00",
            "method": "合成元数据，仅用于契约测试",
            "annotation_sha256": ec.annotation_fingerprint(ec.shapes_from_payload(full)),
        },
        "shapes": full,
    }
    payload = _compare_with_count_delta(tmp_path, golden_full, tag="candidate_purpose")
    assert payload["ok"] is True
    mismatch = {item["label"]: item for item in payload["count_mismatches"]}["run2"]
    assert mismatch["verdict"] == "not_evaluated"
    assert "判定理由：" in mismatch["note"]
    assert "未标记 verified" not in mismatch["note"], mismatch["note"]
    assert "candidate" in mismatch["note"], mismatch["note"]


def test_mcp_compare_count_mismatch_note_when_geometry_missing(tmp_path: Path) -> None:
    """公开入口：无 Region 几何时同样复用真实原因，不得归因为「未审核」。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    full = _coin_field_payload()
    runs_dir = tmp_path / "nogeo" / "runs"
    _write_public_run(runs_dir, "run_full", full)
    # 只写 run.json（有 CoinCount=5）但不写 shapes.json；控制器也无法实时抽取。
    short_dir = runs_dir / "run_short"
    short_dir.mkdir(parents=True)
    (short_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_short",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": {"CoinCount": {"items": [5], "length": 1}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    class _NoLiveGeometry(_ShapeController):
        def experiment(self, action, payload, *, run_id, timeout_seconds=30.0,
                       cancel_event=None):
            if action == "shapes" and run_id == "run_short":
                return {"ok": False, "error": {"kind": "object_expired",
                                               "message": "引用已失效"}}
            return super().experiment(
                action, payload, run_id=run_id,
                timeout_seconds=timeout_seconds, cancel_event=cancel_event,
            )

    ctx = runtime_tools.RuntimeToolContext(
        controller=_NoLiveGeometry(full), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_full", "run_short"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": full},
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    mismatch = {item["label"]: item for item in payload["count_mismatches"]}["run2"]
    assert mismatch["verdict"] == "not_evaluated"
    assert "判定理由：" in mismatch["note"]
    # 无几何的真实原因必须被带出来，而不是「Golden 未标记 verified」。
    assert "未标记 verified" not in mismatch["note"], mismatch["note"]
    assert "几何" in mismatch["note"], mismatch["note"]


def test_mcp_compare_attributes_low_iou_without_duplicate_golden(tmp_path: Path) -> None:
    """公开入口：低 IoU 阈值下 Golden 侧不得重复归因。

    协调者只读反证（msg_9b493288c8fa）：``iou_threshold=0.1`` 是公开允许的参数。
    此时一个预测可同时进入 ``merged``，而另一条 ``shifted`` 的 Golden 已被该
    ``merged`` 认领——旧实现只按预测侧去重，导致同一 Golden 同时出现在
    ``merged`` 与 ``shifted`` 中（Golden 侧 ``[1, 1, 2]``）。

    修复要求：两侧都恰好一次。预测侧未被认领而 Golden 侧已被认领时，
    该预测对象应归入 ``false_positive``，不得连带重复 Golden。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    predicted = [
        _payload_from_runs(1, [[0, 0, 19]]),
        _payload_from_runs(2, [[0, 60, 99], [0, 260, 299], [0, 1000, 1999]]),
    ]
    golden = [
        _payload_from_runs(1, [[0, 0, 99]]),
        _payload_from_runs(2, [[0, 200, 299]]),
    ]

    runs_dir = tmp_path / "lowiou" / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_under_test", predicted)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_under_test"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "iou_threshold": 0.1,
            "include_overlay": False,
        },
    )

    assert payload["ok"] is True
    geometry = payload["verdicts"][1]["geometry"]
    golden_side, predicted_side = _attribution_cover(geometry)

    # 两侧各恰好一次：Golden 两个对象、预测两个对象。
    assert sorted(golden_side) == [1, 2], geometry
    assert sorted(predicted_side) == [1, 2], geometry
    assert len(golden_side) == len(set(golden_side)) == 2, geometry
    assert len(predicted_side) == len(set(predicted_side)) == 2, geometry
    # merged 认领 Golden[1,2]；预测 1 未被认领 → 必须是 false_positive。
    assert geometry["counts"]["merged"] == 1, geometry
    assert geometry["counts"]["false_positive"] == 1, geometry
    assert geometry["counts"]["shifted"] == 0, geometry
    assert geometry["error_count"] == 2, geometry


def test_mcp_compare_unavailable_run_invalid_carries_code_and_kind(tmp_path: Path) -> None:
    """公开入口：``unavailable_runs[].run_invalid`` 是双字段（实验层构造）。

    协调者反证（msg_60221a49cebc）：``sweep.py::_load_run_geometry`` 用
    ``_error_payload('run_invalid', ...)`` 构造该错误，而 ``_error_payload``
    同时写 ``code`` 与 ``kind``。文档曾把它错列为 kind-only。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    full = _coin_field_payload()
    runs_dir = tmp_path / "runinvalid" / "runs"
    _write_public_run(runs_dir, "run_a", full)
    _write_public_run(runs_dir, "run_b", full)
    bad = runs_dir / "run_bad"
    bad.mkdir(parents=True)
    (bad / "run.json").write_text("{corrupt", encoding="utf-8")

    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(full), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_a", "run_b", "run_bad"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": full},
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    unavailable = {item["run_id"]: item for item in payload["unavailable_runs"]}
    assert "run_bad" in unavailable, payload["unavailable_runs"]
    error = unavailable["run_bad"]["error"]
    assert error["code"] == error["kind"] == "run_invalid", error


def test_mcp_compare_reports_iou_and_center_distance_values(tmp_path: Path) -> None:
    """公开入口：回执必须给出可核对的 IoU 与中心距离数值。

    父规格 T06 与票据 AC2 要求「说明空间一一对应、IoU/中心距离及归因」。
    这里断言：matched 条目带真实 iou/center_distance；shifted 条目带超容差的
    中心距离与仍达阈值的 IoU，而不是只给一个分类标签。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    golden = _coin_field_payload()
    # 第 3 枚右移 4 px：IoU≈0.605（≥0.5），中心距离 4.0（>3.0 容差）→ shifted。
    predicted = [_payload_from_runs(s["index"], s["runs"]) for s in golden]
    predicted[2] = _disk_payload(3, golden[2]["row"], golden[2]["column"] + 4)

    runs_dir = tmp_path / "geom" / "runs"
    _write_public_run(runs_dir, "run_golden", golden)
    _write_public_run(runs_dir, "run_under_test", predicted)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(predicted), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_golden", "run_under_test"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": golden},
            "iou_threshold": 0.5,
            "center_tolerance": 3.0,
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True
    geometry = payload["verdicts"][1]["geometry"]

    # 15 个 matched：每个都带 iou 与 center_distance，且满足双阈值。
    assert geometry["counts"]["matched"] == 15
    for match in geometry["matches"]:
        assert 0.5 <= match["iou"] <= 1.0
        assert 0.0 <= match["center_distance"] <= 3.0
    assert geometry["min_iou"] is not None and geometry["min_iou"] >= 0.5
    assert geometry["mean_iou"] is not None and geometry["mean_iou"] >= 0.5

    # 1 个 shifted：IoU 仍达标，但中心距离确实超过容差。
    assert geometry["counts"]["shifted"] == 1
    shifted = geometry["shifted"][0]
    assert shifted["golden_index"] == 3
    assert shifted["iou"] >= 0.5
    assert shifted["center_distance"] > 3.0
    assert geometry["max_center_distance"] is not None


# ---------------------------------------------------------------------------
# Ticket #5：自定义输出映射（R3 / K11 / 父规格 T02）
# ---------------------------------------------------------------------------


class _MappedController(_FakeController):
    """按角色→变量名映射返回真实命名的控制变量。

    用于验证「任意合法变量名」能经公开请求进入执行、采集与评价，而不是只有
    硬币案例的 ``CoinCount/Area/Row/Column`` 能被识别。
    """

    def __init__(self, shapes: list[dict[str, Any]], mapping: dict[str, str]) -> None:
        super().__init__()
        self.shapes = shapes
        self.mapping = dict(mapping)

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        count = len(self.shapes)
        per_role: dict[str, list[Any]] = {
            "count": [count],
            "areas": [item["area"] for item in self.shapes],
            "rows": [item["row"] for item in self.shapes],
            "columns": [item["column"] for item in self.shapes],
        }
        variables: dict[str, dict[str, Any]] = {}
        for role, name in self.mapping.items():
            items = per_role[role]
            variables[name] = {"items": list(items), "length": len(items)}
        return {
            "ok": True,
            "run_id": f"run_mapped_{len(self.ran):03d}",
            "status": STATUS_OK,
            "exit_status": 0,
            "script_sha256": "a" * 64,
            "source_unchanged": True,
            "inputs": _bound_inputs("e" * 64),
            "object_refs": {"iconic": list(request.capture_iconic)},
            "run_dir": str(Path("tmp") / "runs"),
            "variables": variables,
        }

    def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
        if action == "shapes":
            return {"ok": True, "count": len(self.shapes), "shapes": self.shapes}
        return {"ok": False, "error": {"kind": "unavailable", "message": "测试不绘图"}}


def test_mcp_sweep_custom_output_mapping_reaches_execution_and_receipt(tmp_path: Path) -> None:
    """公开入口：任意合法变量名经显式映射进入执行、采集、评价与回执。

    父规格 T02 / 票据 AC1-AC2：实验引擎不得再绑定硬币专属命名；调用方声明
    ``output_mapping`` 后，Worker 必须按映射名采集，回执必须披露实际映射。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    controller = _MappedController(shapes, mapping)
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    # 1) 执行层：Worker 按映射名采集，且 count 变量进入 M10 捕获清单。
    request = controller.ran[0]
    assert set(mapping.values()) <= set(request.outputs)
    assert mapping["count"] in request.capture_control
    assert request.output_mapping == mapping
    # 2) 采集层：条目用的是映射变量的真实值。
    entry = payload["entries"][0]
    assert entry["count"] == len(shapes)
    assert entry["area_mean"] is not None
    assert len(entry["centers"]) == len(shapes)
    # 3) 回执披露实际映射（不是让调用方去猜）。
    assert payload["output_mapping"] == mapping
    assert entry["output_mapping"] == mapping
    # 4) 落盘证据同样披露。
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["output_mapping"] == mapping
    assert stored["entries"][0]["output_mapping"] == mapping


@pytest.mark.parametrize(
    ("mapping", "expected_field", "expected_kind"),
    [
        # 角色缺失：四个角色必须显式给全。
        ({"count": "BlobCount"}, "output_mapping", "output_mapping_invalid"),
        # 显式传空映射 = 声明了但一个角色都没给：必须拒绝。历史记录里同样的 ``{}``
        # 表示「从没声明过」（见 compare 侧的历史兼容用例），两者语义相反，
        # 因此这里必须守住「公开请求显式声明」这一侧。
        ({}, "output_mapping", "output_mapping_invalid"),
        # 非法变量名：不是合法标识符。
        (
            {"count": "1Blob", "areas": "A", "rows": "R", "columns": "C"},
            "output_mapping.count",
            "output_mapping_invalid",
        ),
        # 变量名重复：同一变量不能兼任两个角色。
        (
            {"count": "Same", "areas": "Same", "rows": "R", "columns": "C"},
            "output_mapping",
            "output_mapping_invalid",
        ),
        # 未知角色：拼错的角色名必须被指出，而不是静默忽略。
        (
            {"count": "N", "areas": "A", "rows": "R", "columns": "C", "centre": "X"},
            "output_mapping",
            "output_mapping_invalid",
        ),
    ],
)
def test_mcp_sweep_rejects_invalid_output_mapping(
    tmp_path: Path, mapping: dict[str, Any], expected_field: str, expected_kind: str
) -> None:
    """票据 AC3：非法映射在启动 Worker 之前就被结构化拒绝。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    controller = _MappedController(_grid_shapes(), {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == error["kind"] == expected_kind
    assert error["field"] == expected_field
    # 请求被拒绝时不启动 Worker、不产生证据目录。
    assert controller.ran == []
    assert not (tmp_path / "sweep").exists()


class _VariableController(_FakeController):
    """返回调用方指定的 ``variables`` 与 ``variable_errors``，用于失败路径。

    ``shapes`` 非空时模拟「HALCON 真实跑完并捕获了几何」：裁剪用例需要几何才能
    验证「降级后仍保留 diff/identity」，没有几何时判定会先走「无几何」分支。
    """

    def __init__(
        self,
        variables: dict[str, Any],
        variable_errors: dict[str, str] | None = None,
        *,
        shapes: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__()
        self.variables = variables
        self.variable_errors = variable_errors or {}
        self.shapes = shapes

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        result: dict[str, Any] = {
            "ok": True,
            "run_id": f"run_var_{len(self.ran):03d}",
            "status": STATUS_OK,
            "exit_status": 0,
            "script_sha256": "a" * 64,
            "source_unchanged": True,
            "inputs": _bound_inputs("e" * 64),
            "object_refs": {"iconic": list(request.capture_iconic)},
            "run_dir": str(Path("tmp") / "runs"),
            "variables": self.variables,
        }
        if self.variable_errors:
            result["variable_errors"] = self.variable_errors
        return result

    def experiment(self, action, payload, *, run_id, timeout_seconds=30.0, cancel_event=None, deadline_at=None):
        if action == "shapes":
            if self.shapes:
                return {"ok": True, "run_id": run_id, "shapes": self.shapes}
            return {"ok": False, "error": {"kind": "unavailable", "message": "测试不抽几何"}}
        return {"ok": False, "error": {"kind": "unavailable", "message": "测试不绘图"}}


def _var_payload(name: str, items: list[Any]) -> dict[str, Any]:
    return {"items": list(items), "length": len(items)}


@pytest.mark.parametrize(
    ("variables", "variable_errors", "expected_kind", "expected_field"),
    [
        # 缺变量：映射名根本没出现在采集结果里。
        (
            {
                "BlobArea": _var_payload("BlobArea", [121]),
                "BlobRow": _var_payload("BlobRow", [60.0]),
                "BlobColumn": _var_payload("BlobColumn", [60.0]),
            },
            {"BlobCount": "RuntimeError: unknown variable"},
            "output_variable_missing",
            "output_mapping.count",
        ),
        # 类型不符：count 不是整数标量。
        (
            {
                "BlobCount": _var_payload("BlobCount", ["sixteen"]),
                "BlobArea": _var_payload("BlobArea", [121]),
                "BlobRow": _var_payload("BlobRow", [60.0]),
                "BlobColumn": _var_payload("BlobColumn", [60.0]),
            },
            {},
            "output_variable_type_mismatch",
            "output_mapping.BlobCount",
        ),
        # 维度不一致：三个数组长度不同。
        (
            {
                "BlobCount": _var_payload("BlobCount", [2]),
                "BlobArea": _var_payload("BlobArea", [121, 122]),
                "BlobRow": _var_payload("BlobRow", [60.0]),
                "BlobColumn": _var_payload("BlobColumn", [60.0, 61.0]),
            },
            {},
            "output_variable_length_mismatch",
            "output_mapping",
        ),
        # 维度不一致：数组长度与 count 不同。
        (
            {
                "BlobCount": _var_payload("BlobCount", [5]),
                "BlobArea": _var_payload("BlobArea", [121, 122]),
                "BlobRow": _var_payload("BlobRow", [60.0, 61.0]),
                "BlobColumn": _var_payload("BlobColumn", [60.0, 61.0]),
            },
            {},
            "output_variable_length_mismatch",
            "output_mapping.BlobCount",
        ),
        # 空结果：count=0 且三个数组全空。
        (
            {
                "BlobCount": _var_payload("BlobCount", [0]),
                "BlobArea": _var_payload("BlobArea", []),
                "BlobRow": _var_payload("BlobRow", []),
                "BlobColumn": _var_payload("BlobColumn", []),
            },
            {},
            "output_empty",
            "output_mapping",
        ),
    ],
)
def test_mcp_sweep_diagnoses_output_mapping_failures(
    tmp_path: Path,
    variables: dict[str, Any],
    variable_errors: dict[str, str],
    expected_kind: str,
    expected_field: str,
) -> None:
    """票据 AC3：缺变量/类型不符/维度不一致/空结果各有准确结构化诊断。

    这些都不是「运行失败」：HALCON 可能正常跑完，只是评价输入不成立。因此诊断
    落在条目上，运行状态与历史仍然保留。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    controller = _VariableController(variables, variable_errors)
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    # 运行本身没失败：历史保留，状态仍是 ok。
    assert entry["status"] == "ok"
    diagnostic = entry["output_diagnostic"]
    assert diagnostic["kind"] == expected_kind
    assert diagnostic["code"] == expected_kind
    assert diagnostic["field"] == expected_field
    # 诊断必须可操作：给出期望与实际，而不是只留一句「失败」。
    assert "expected" in diagnostic
    assert "message" in diagnostic and diagnostic["message"]
    # 落盘证据同样带诊断。
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["entries"][0]["output_diagnostic"]["kind"] == expected_kind


def _write_mapped_run(
    runs_dir: Path,
    run_id: str,
    shapes: list[dict[str, Any]],
    mapping: dict[str, str] | None,
) -> None:
    """按给定映射写 run.json + shapes.json；``mapping=None`` 模拟**旧记录**。"""
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    names = mapping or {
        "count": "CoinCount",
        "areas": "Area",
        "rows": "Row",
        "columns": "Column",
    }
    record: dict[str, Any] = {
        "run_id": run_id,
        "status": "ok",
        "exit_status": 0,
        "script_sha256": "a" * 64,
        "source_unchanged": True,
        "inputs": _bound_inputs("e" * 64),
        "variables": {
            names["count"]: _var_payload(names["count"], [len(shapes)]),
            names["areas"]: _var_payload(names["areas"], [s["area"] for s in shapes]),
            names["rows"]: _var_payload(names["rows"], [s["row"] for s in shapes]),
            names["columns"]: _var_payload(names["columns"], [s["column"] for s in shapes]),
        },
    }
    if mapping is not None:
        record["request"] = {"output_mapping": dict(mapping)}
    (run_dir / "run.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "shapes.json").write_text(
        json.dumps({"run_id": run_id, "count": len(shapes), "shapes": shapes}),
        encoding="utf-8",
    )


def test_mcp_compare_reads_custom_output_mapping_from_history(tmp_path: Path) -> None:
    """票据 AC2：compare 读历史时用与 sweep **同一套**映射契约。

    run.json 里记了 ``request.output_mapping``，比较就必须按映射名取 count/面积，
    而不是回头猜硬币命名。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    runs_dir = tmp_path / "mapped" / "runs"
    _write_mapped_run(runs_dir, "run_a", shapes, mapping)
    _write_mapped_run(runs_dir, "run_b", shapes, mapping)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_a", "run_b"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": shapes},
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    for run in payload["runs"]:
        assert run["count"] == len(shapes)
        assert run["output_mapping"] == mapping
    # 两个 run 完全一致 → 空间判定通过。
    assert payload["verdicts"][0]["verdict"] == "pass"


def test_mcp_compare_legacy_run_without_mapping_still_reads(tmp_path: Path) -> None:
    """票据 AC1：旧请求/旧记录兼容——没有 output_mapping 时按硬币案例配置读。

    这是「硬币命名降级为案例配置」的可观察证据：默认行为一字未变。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "legacy" / "runs"
    _write_mapped_run(runs_dir, "run_a", shapes, None)
    _write_mapped_run(runs_dir, "run_b", shapes, None)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_a", "run_b"],
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": shapes},
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    assert payload["runs"][0]["count"] == len(shapes)
    # 旧记录没有映射可披露时，回执给出的是生效的默认映射（不是 null）。
    assert payload["runs"][0]["output_mapping"]["count"] == "CoinCount"
    assert payload["verdicts"][0]["verdict"] == "pass"


def test_cli_output_map_keeps_variable_names_as_strings(tmp_path: Path) -> None:
    """CLI ``--output-map`` 的值必须保持字符串。

    ``--constant`` 的解析会把 ``5`` 转成整数、``true`` 转成布尔；变量名是标识符，
    若复用同一份解析，``count=16`` 这类名字会被转成整数而直接判非法。
    """
    from halcon_mcp.cli.main import _parse_name_assignments

    parsed = _parse_name_assignments(
        ["count=BlobCount", "areas=BlobArea", "rows=BlobRow", "columns=BlobColumn"],
        "--output-map",
    )
    assert parsed == {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    # 纯数字形式的名字同样是字符串（不会被当成整数）。
    numeric = _parse_name_assignments(["count=16"], "--output-map")
    assert numeric["count"] == "16"
    with pytest.raises(ValueError):
        _parse_name_assignments(["noequals"], "--output-map")


# ---------------------------------------------------------------------------
# Ticket #5 返修回归（双轴审查发现）
# ---------------------------------------------------------------------------


def test_mcp_compare_unavailable_runs_still_carry_mapping_fields(tmp_path: Path) -> None:
    """返修（Standards-1）：不可用的 run 也必须有 ``output_mapping`` 键。

    接口文档承诺「每条 entries[] / runs[] 都披露实际生效的映射」；省略键会让
    按统一形状读表的调用方在 run 缺失时 KeyError，而不是读到「未知」。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "unavail" / "runs"
    _write_public_run(runs_dir, "run_ok", shapes)
    # 不写 run_missing 的 run.json；写一个损坏的 run_broken。
    broken_dir = runs_dir / "run_broken"
    broken_dir.mkdir(parents=True)
    (broken_dir / "run.json").write_text("{not json", encoding="utf-8")

    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_ok", "run_missing", "run_broken"], "include_overlay": False},
    )
    unavailable = {item["run_id"]: item for item in payload["unavailable_runs"]}
    assert set(unavailable) == {"run_missing", "run_broken"}
    for item in unavailable.values():
        # 键必须存在（值为 null：确实不知道它用过什么映射）。
        assert "output_mapping" in item
        assert item["output_mapping"] is None
        assert "output_diagnostic" in item


def test_mcp_compare_rejects_corrupt_stored_mapping(tmp_path: Path) -> None:
    """返修（Standards-2 / Spec-c3）：落盘映射非法时如实报错，不静默换默认值。

    旧实现会退回硬币配置，于是回执把 CoinCount/Area/Row/Column 当成该 run
    「实际生效的映射」披露——那是在编造证据。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "corrupt" / "runs"
    _write_mapped_run(runs_dir, "run_ok", shapes, None)
    bad_dir = runs_dir / "run_bad"
    bad_dir.mkdir(parents=True)
    (bad_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_bad",
                "status": "ok",
                "inputs": _bound_inputs("e" * 64),
                "variables": {"CoinCount": _var_payload("CoinCount", [len(shapes)])},
                # 缺角色：不是合法映射。
                "request": {"output_mapping": {"count": "CoinCount"}},
            }
        ),
        encoding="utf-8",
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_ok", "run_bad"], "include_overlay": False},
    )
    unavailable = {item["run_id"]: item for item in payload["unavailable_runs"]}
    assert "run_bad" in unavailable, payload
    error = unavailable["run_bad"]["error"]
    assert error["kind"] == "output_mapping_invalid"
    assert error["field"] == "output_mapping"
    # 绝不能用硬币默认值冒充。
    assert unavailable["run_bad"]["output_mapping"] is None


def test_read_output_values_flags_truncated_arrays_as_such() -> None:
    """返修（Standards-3）：采样裁剪必须标 output_truncated，不能误诊为长度不一致。

    ``sweep`` 用 ``limit=128`` 采集；对象多于上限时数组被裁剪而 count 仍真实。
    旧实现会拿裁剪后的长度去比 count，把正常运行判成维度错误。
    """
    variables = {
        "BlobCount": _var_payload("BlobCount", [200]),
        "BlobArea": {
            "items": [121] * 128,
            "length": 200,
            "returned": 128,
            "truncated": True,
        },
        "BlobRow": {"items": [60.0] * 128, "length": 200, "returned": 128, "truncated": True},
        "BlobColumn": {
            "items": [60.0] * 128,
            "length": 200,
            "returned": 128,
            "truncated": True,
        },
    }
    mapping = experiment_contract.parse_output_mapping(
        {"count": "BlobCount", "areas": "BlobArea", "rows": "BlobRow", "columns": "BlobColumn"}
    )
    values = experiment_contract.read_output_values(variables, mapping)
    diagnostic = values.diagnostic()
    assert diagnostic is not None
    assert diagnostic.kind == experiment_contract.ERROR_OUTPUT_TRUNCATED
    assert diagnostic.kind != experiment_contract.ERROR_OUTPUT_LENGTH_MISMATCH
    # count 仍是真实值，调用方知道「对象有 200 个，只是没看全」。
    assert values.count == 200
    assert set(values.truncated_roles) == {"areas", "rows", "columns"}


def test_read_output_values_derives_count_from_areas_for_legacy_runs() -> None:
    """返修（Spec-c1）：只采集 Area 的旧记录仍可用，count 由数组长度推导并披露。

    #5 之前 sweep 与 compare 都有 `if count is None and areas: count = len(areas)`；
    不能因为引入映射就把这类历史记录变成硬失败。
    """
    variables = {
        "Area": _var_payload("Area", [121, 122, 123]),
        "Row": _var_payload("Row", [60.0, 61.0, 62.0]),
        "Column": _var_payload("Column", [60.0, 61.0, 62.0]),
    }
    mapping = experiment_contract.default_output_mapping()
    # 历史路径（strict=False）推导；实时路径（strict=True）仍然要求 count 真实存在。
    legacy = experiment_contract.read_output_values(variables, mapping, strict=False)
    assert legacy.error is None, legacy.diagnostic()
    assert legacy.count == 3
    assert legacy.derived_count is True
    strict = experiment_contract.read_output_values(variables, mapping, strict=True)
    assert strict.error is not None
    assert strict.error.kind == experiment_contract.ERROR_OUTPUT_VARIABLE_MISSING


def test_read_output_values_flags_empty_arrays_even_when_count_positive() -> None:
    """返修（Spec-c2）：count>0 但逐对象数组全空，必须给 output_empty 诊断。

    旧实现的空结果分支要求 ``count in (None, 0)``，于是「脚本报告了对象却没有
    任何逐对象结果」这一组合静默通过，diagnostic=None 而 centers 为空。
    """
    variables = {
        "BlobCount": _var_payload("BlobCount", [5]),
        "BlobArea": _var_payload("BlobArea", []),
        "BlobRow": _var_payload("BlobRow", []),
        "BlobColumn": _var_payload("BlobColumn", []),
    }
    mapping = experiment_contract.parse_output_mapping(
        {"count": "BlobCount", "areas": "BlobArea", "rows": "BlobRow", "columns": "BlobColumn"}
    )
    for strict in (True, False):
        values = experiment_contract.read_output_values(variables, mapping, strict=strict)
        diagnostic = values.diagnostic()
        assert diagnostic is not None, f"strict={strict} 时不应静默通过"
        assert diagnostic.kind == experiment_contract.ERROR_OUTPUT_EMPTY
        assert values.centers == ()


def test_run_request_rejects_non_identifier_output_mapping_values() -> None:
    """返回修（Standards-1）：RunRequest 只守「值必须是合法变量名」。

    角色集合、四角色齐全、名字互不重复属于**评价契约**，由
    ``parse_output_mapping`` 单点定义。本层重复一套规则会让两份判断在
    ``run.json`` 与 sweep 之间悄悄分叉，所以这里只保留本层真正需要的检查：
    名字能直接交给 Worker 采集。
    """
    from halcon_mcp.runtime.contract import ContractError

    with pytest.raises(ContractError, match="不是合法的 HALCON 变量名"):
        RunRequest(
            script=Path("coin.hdev"),
            output_mapping={"count": "1Bad", "areas": "A", "rows": "R", "columns": "C"},
        )


def test_parse_output_mapping_is_the_single_source_of_contract() -> None:
    """返回修（Standards-1）：重名与未知角色由 ``parse_output_mapping`` 判定。

    这是公开入口 ``sweep_parameters`` 实际走的校验；让 RunRequest 也判一遍
    只会制造两套规则。这里锁定「单点判定」这一事实。
    """
    with pytest.raises(experiment_contract.ExperimentError) as duplicated:
        experiment_contract.parse_output_mapping(
            {"count": "Same", "areas": "Same", "rows": "R", "columns": "C"}
        )
    assert duplicated.value.kind == "output_mapping_invalid"
    assert duplicated.value.field == "output_mapping"

    with pytest.raises(experiment_contract.ExperimentError) as unknown:
        experiment_contract.parse_output_mapping({"centre": "X"})
    assert unknown.value.kind == "output_mapping_invalid"


def test_mcp_sweep_legacy_request_without_count_still_derives_from_areas(
    tmp_path: Path,
) -> None:
    """返修（协调者-1）：旧请求语义必须保留——未声明映射时 count 缺失由面积推导。

    基线 ``sweep.py`` 的实时路径有 ``if count is None and areas: count = len(areas)``。
    只采集 ``Area/Row/Column``（脚本没做 ``count_obj``）的旧脚本因此一直可用。
    引入映射后不能把这种旧请求变成硬失败：**调用方没声明映射**就等于走旧路径，
    推导结果必须在条目上如实披露（``derived_count``），而不是悄悄顶替。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    # 旧脚本只赋值 Area/Row/Column，没有 CoinCount。
    variables = {
        "Area": _var_payload("Area", [121, 122, 123]),
        "Row": _var_payload("Row", [60.0, 61.0, 62.0]),
        "Column": _var_payload("Column", [60.0, 61.0, 62.0]),
    }
    controller = _VariableController(variables, {"CoinCount": "no ctrl variable"})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "legacy.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    # 1) 旧行为保留：count 由面积长度推导，条目可用。
    assert entry["count"] == 3
    assert entry["area_mean"] == 122.0
    # 2) 推导来源如实披露，调用方知道这个 3 不是 HALCON 报的。
    assert entry["count_derived"] is True
    assert entry["output_diagnostic"] is None
    # 3) 落盘证据同样带推导标记（历史可复核）。
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["entries"][0]["count_derived"] is True


def test_mcp_sweep_explicit_mapping_still_rejects_missing_count(tmp_path: Path) -> None:
    """返修（协调者-1）：显式声明映射时，缺 count 必须仍是准确诊断。

    旧请求兼容不能靠「一律推导」实现：调用方刚声明的映射必须被真实执行验证，
    缺 ``count`` 就报 ``output_variable_missing``，不能拿数组长度顶替。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    variables = {
        "BlobArea": _var_payload("BlobArea", [121, 122, 123]),
        "BlobRow": _var_payload("BlobRow", [60.0, 61.0, 62.0]),
        "BlobColumn": _var_payload("BlobColumn", [60.0, 61.0, 62.0]),
    }
    controller = _VariableController(variables, {"BlobCount": "no ctrl variable"})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    assert entry["output_diagnostic"]["kind"] == "output_variable_missing"
    assert entry["output_diagnostic"]["field"] == "output_mapping.count"
    assert entry["count"] is None
    assert entry["count_derived"] is False


@pytest.mark.parametrize(
    ("variables", "expected_kind", "expected_field", "why"),
    [
        # count 采集到多项：它不是数组，读第一项等于悄悄丢掉后面的值。
        (
            {
                "BlobCount": _var_payload("BlobCount", [1, 2]),
                "BlobArea": _var_payload("BlobArea", [10, 20]),
                "BlobRow": _var_payload("BlobRow", [1.0, 2.0]),
                "BlobColumn": _var_payload("BlobColumn", [1.0, 2.0]),
            },
            "output_variable_type_mismatch",
            "output_mapping.BlobCount",
            "count 是标量，多项说明映射指错了变量",
        ),
        # 部分逐对象数组为空、其余非空：长度合同不成立，不能只看非空的那几个。
        (
            {
                "BlobCount": _var_payload("BlobCount", [1]),
                "BlobArea": _var_payload("BlobArea", [10]),
                "BlobRow": _var_payload("BlobRow", []),
                "BlobColumn": _var_payload("BlobColumn", [2.0]),
            },
            "output_variable_length_mismatch",
            "output_mapping",
            "rows 空而 columns 有值：无法建立逐对象一一对应",
        ),
    ],
)
def test_mcp_sweep_count_scalar_and_array_dimension_contract(
    tmp_path: Path,
    variables: dict[str, Any],
    expected_kind: str,
    expected_field: str,
    why: str,
) -> None:
    """返修（协调者-4）：count 必须整数标量，逐对象数组必须同维。

    旧实现只读 ``count_items[0]``，于是 ``count=[1,2]`` 被当成 1 静默通过；
    维度比对又只挑非空数组，于是 ``count=1/areas=[10]/rows=[]/columns=[2]``
    在「一个空、两个不等」时逃过判定。两种情形都必须结构化诊断。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    controller = _VariableController(variables, {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    diagnostic = payload["entries"][0]["output_diagnostic"]
    assert diagnostic is not None, why
    assert diagnostic["kind"] == expected_kind, why
    assert diagnostic["field"] == expected_field, why


@pytest.mark.parametrize(
    ("variables", "expected_kind", "expected_field", "why"),
    [
        # count=1 而三个数组各 2 项：个数与逐对象结果不同维，不能靠「非空数组彼此等长」放行。
        (
            {
                "BlobCount": _var_payload("BlobCount", [1]),
                "BlobArea": _var_payload("BlobArea", [10, 11]),
                "BlobRow": _var_payload("BlobRow", [1.0, 2.0]),
                "BlobColumn": _var_payload("BlobColumn", [1.0, 2.0]),
            },
            "output_variable_length_mismatch",
            "output_mapping.BlobCount",
            "count=1 而逐对象数组 2 项：个数与数组必须同维",
        ),
        # 三个数组全空而 count=2：脚本报告了对象却没有任何逐对象结果。
        (
            {
                "BlobCount": _var_payload("BlobCount", [2]),
                "BlobArea": _var_payload("BlobArea", []),
                "BlobRow": _var_payload("BlobRow", []),
                "BlobColumn": _var_payload("BlobColumn", []),
            },
            "output_empty",
            "output_mapping",
            "count=2 而逐对象数组全空：空结果必须结构化诊断",
        ),
    ],
)
def test_mcp_sweep_count_vs_array_contract_without_truncation(
    tmp_path: Path,
    variables: dict[str, Any],
    expected_kind: str,
    expected_field: str,
    why: str,
) -> None:
    """返修（协调者-R4-4）：未裁剪时 count 与逐对象数组的维度合同必须成立。

    以上两条是协调者点名的边界：它们与「count 多项 / 部分数组为空」是不同分支，
    必须在公开 ``sweep_parameters`` 回执上得到结构化诊断，而不是静默放行。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    controller = _VariableController(variables, {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    diagnostic = entry["output_diagnostic"]
    assert diagnostic is not None, why
    assert diagnostic["kind"] == expected_kind, why
    assert diagnostic["field"] == expected_field, why
    assert entry["ok"] is False, why


def test_mcp_compare_count_vs_array_contract_uses_same_rule(tmp_path: Path) -> None:
    """``compare_runs`` 与 ``sweep_parameters`` 同一契约：维度不符的历史 run 同样降级。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "runs"
    shapes = [_sha256_text_shape(1), _sha256_text_shape(2)]
    _write_public_run(runs_dir, "run_good", shapes)
    _write_public_run(
        runs_dir,
        "run_bad",
        shapes,
        variables={
            "CoinCount": _var_payload("CoinCount", [1]),
            "Area": _var_payload("Area", [10, 11]),
            "Row": _var_payload("Row", [1.0, 2.0]),
            "Column": _var_payload("Column", [1.0, 2.0]),
        },
    )
    ctx = runtime_tools.RuntimeToolContext(controller=_FakeController(), runs_dir=runs_dir)
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_good", "run_bad"]},
    )
    assert payload["ok"] is True, payload
    runs = {run["run_id"]: run for run in payload["runs"]}
    bad = runs["run_bad"]
    assert bad["output_diagnostic"]["kind"] == "output_variable_length_mismatch"
    assert bad["output_diagnostic"]["field"] == "output_mapping.CoinCount"


def test_mcp_compare_budget_sample_limit_reflects_recorded_runs(tmp_path: Path) -> None:
    """返修（R4 审查）：``compare_runs`` 的采样上限必须按各 run 的实际记录披露。

    历史 run 各自的采样上限可以不同；回执写死常量、或只报其中一档，都会让调用方
    以为用的是那一档。没有裁剪时也照实给出上限，不留空。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "runs"
    shapes = [_sha256_text_shape(1), _sha256_text_shape(2)]
    _write_public_run(runs_dir, "run_tight", shapes, sample_limit=8)
    _write_public_run(runs_dir, "run_wide", shapes, sample_limit=256)
    ctx = runtime_tools.RuntimeToolContext(controller=_FakeController(), runs_dir=runs_dir)
    payload = _mcp_call(
        create_server(ctx), "compare_runs", {"run_ids": ["run_tight", "run_wide"]}
    )
    assert payload["ok"] is True, payload
    budget = payload["budget"]
    # 两个历史 run 的上限不同：逐条披露，不用某一档冒充「本次生效的上限」。
    assert "sample_limit" not in budget
    assert budget["recorded_limits"] == [8, 256]
    assert [run["recorded_sample_limit"] for run in payload["runs"]] == [8, 256]
    # 兼容键保留：旧调用方仍能按 truncated / trimmed_outputs 读。
    assert budget["truncated"] is False
    assert budget["trimmed"] == []
    assert budget["trimmed_outputs"] == {}


def test_mcp_sweep_programming_error_is_not_reported_as_mapping_invalid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """返修（R4 审查）：``parse_output_mapping`` 内的编程错误不得伪装成映射非法。

    收窄为 ``ExperimentError`` 之后，真正的缺陷不会再被包装成
    ``output_mapping_invalid``。MCP 服务层把未预期异常统一包成
    ``UnexpectedToolError``，测试按这一层验证「不再伪装」的结果。
    """
    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    from halcon_mcp.runtime import tools as tools_mod
    from halcon_mcp.server.runtime_mcp_server import create_server

    def broken(_raw: Any, **_kwargs: Any) -> Any:
        raise AttributeError("内部缺陷")

    monkeypatch.setattr(tools_mod, "parse_output_mapping", broken)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_FakeController(), runs_dir=tmp_path / "runs"
    )
    with pytest.raises(UnexpectedToolError) as raised:
        _mcp_call(
            create_server(ctx),
            "sweep_parameters",
            {
                "script": str(tmp_path / "x.hdev"),
                "grid": {"DynOffset": {"values": [5]}},
                "output_mapping": {
                    "count": "A",
                    "areas": "B",
                    "rows": "C",
                    "columns": "D",
                },
            },
        )
    assert "output_mapping_invalid" not in str(raised.value)
    # 正面锁住「缺陷原样冒泡」：直接调工具层，异常类型必须仍是原始缺陷。
    with pytest.raises(AttributeError, match="内部缺陷"):
        runtime_tools.sweep_parameters(
            ctx,
            str(tmp_path / "x.hdev"),
            {"DynOffset": {"values": [5]}},
            output_mapping={"count": "A", "areas": "B", "rows": "C", "columns": "D"},
        )


def _truncated_variables(count: int, returned: int) -> dict[str, Any]:
    """模拟 ``SampleSpec(limit=128)`` 采集：数组被裁剪，count 仍是真实值。"""
    return {
        "CoinCount": _var_payload("CoinCount", [count]),
        "Area": {"items": [121] * returned, "length": count,
                 "returned": returned, "truncated": True},
        "Row": {"items": [60.0] * returned, "length": count,
                "returned": returned, "truncated": True},
        "Column": {"items": [60.0] * returned, "length": count,
                   "returned": returned, "truncated": True},
    }


def test_mcp_sweep_sample_truncation_is_disclosed_in_budget(tmp_path: Path) -> None:
    """返修（协调者-3 / AGENTS.md M10）：采样裁剪必须写进 ``budget``。

    实验引擎用 ``SampleSpec(limit=128)`` 采集逐对象数组；对象多于上限时数组被
    裁剪而 ``count`` 仍是真实值。M10 要求「任何分页/字节/时间预算裁剪都必须写进
    ``budget``，不得静默截断」——只给一条 ``output_truncated`` 诊断不够：调用方
    还需要知道**裁剪上限是多少、每个角色实际取回多少**。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    controller = _VariableController(_truncated_variables(200, 128), {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    # 1) 诊断如实：不是长度错误，是「看不全」。
    assert entry["output_diagnostic"]["kind"] == "output_truncated"
    assert entry["count"] == 200
    # 2) M10：裁剪事实进 budget，含上限与实际/应有长度。
    budget = payload["budget"]
    assert budget["sample_limit"] == 128
    assert budget["truncated"] is True
    trimmed = budget["trimmed_outputs"]
    assert set(trimmed) == {"areas", "rows", "columns"}
    for role in ("areas", "rows", "columns"):
        assert trimmed[role]["returned"] == 128
        assert trimmed[role]["available"] == 200
        assert trimmed[role]["limit"] == 128
    # 3) 落盘证据同样带 budget（历史可复核）。
    stored = json.loads(
        (Path(payload["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8")
    )
    assert stored["budget"]["truncated"] is True
    assert set(stored["budget"]["trimmed_outputs"]) == {"areas", "rows", "columns"}


def test_read_output_values_surfaces_worker_error_when_count_derived(
    tmp_path: Path,
) -> None:
    """R3：count 缺失时，逐对象数组的 Worker 读取错误优先于「按长度猜」。

    历史路径（``strict=False``）允许缺 count 时用面积长度推导；但只要逐对象
    数组本身读失败，推导出来的个数就没有依据——必须先报出 Worker 原文。
    """
    mapping = experiment_contract.default_output_mapping()
    values = experiment_contract.read_output_values(
        {"Area": _var_payload("Area", [121, 122])},
        mapping,
        variable_errors={"Row": "HoperatorException: type mismatch"},
        strict=False,
    )
    assert values.count is None
    assert values.error is not None
    assert values.error.kind == "output_variable_missing"
    assert "type mismatch" in values.error.message
    assert values.error.field == "output_mapping.rows"
    assert "rows" in values.missing_roles

    # 对照：数组齐全时仍是旧路径——count 由面积长度推导，不报错。
    derived = experiment_contract.read_output_values(
        {
            "Area": _var_payload("Area", [121, 122]),
            "Row": _var_payload("Row", [1.0, 2.0]),
            "Column": _var_payload("Column", [1.0, 2.0]),
        },
        mapping,
        strict=False,
    )
    assert derived.error is None
    assert derived.count == 2
    assert derived.derived_count is True


def test_mcp_sweep_truncated_run_keeps_golden_diff_and_identity(
    tmp_path: Path,
) -> None:
    """R3（协调者门禁）：裁剪降级时不得丢弃 #2-#4 已结算的 Golden 字段。

    裁剪分支只应改写 ``verdict`` / ``acceptance`` / ``reason``；``geometry``
    （diff）、``golden_count``、``golden_purpose`` 与 ``selection_basis`` 仍要如实
    披露，否则调用方失去「看全的那部分差在哪」的线索。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    controller = _VariableController(
        _truncated_variables(len(shapes), 8), {}, shapes=shapes
    )
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {
                "verified": True,
                "purpose": "mechanism_test",
                "shapes": shapes,
            },
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    assert entry["verdict"] == "not_evaluated"
    assert entry["acceptance"] == "unverified"
    assert entry["golden_count"] == len(shapes)
    assert entry["golden_purpose"] == "mechanism_test"
    # 差分仍按「看全的那部分」给出，不因降级而消失。
    assert entry["geometry"] is not None
    assert "diff" not in entry["geometry"] or entry["geometry"]["diff"]
    assert entry["truncated_roles"] == ["areas", "rows", "columns"]


def test_mcp_compare_truncated_run_keeps_golden_fields(tmp_path: Path) -> None:
    """R3：compare 侧裁剪降级同样保留 Golden 字段与差分。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "trunc_golden" / "runs"
    truncated = _truncated_variables(len(shapes), 8)
    _write_public_run(runs_dir, "run_cut", shapes, variables=truncated)
    _write_public_run(runs_dir, "run_ok", shapes)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {
            "run_ids": ["run_cut", "run_ok"],
            "golden": {
                "verified": True,
                "purpose": "mechanism_test",
                "shapes": shapes,
            },
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    cut = payload["verdicts"][0]
    assert cut["verdict"] == "not_evaluated"
    assert cut["acceptance"] == "unverified"
    assert cut["golden_count"] == len(shapes)
    assert cut["geometry"] is not None
    # 没被裁剪的 run 照常判定（机制测试用途 → 几何一致即 pass）。
    assert payload["verdicts"][1]["verdict"] == "pass"


def test_mcp_sweep_budget_reports_no_truncation_when_complete(tmp_path: Path) -> None:
    """返修（协调者-3）：没有裁剪时 budget 也必须给出明确否定，而不是缺键。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    variables = {
        "CoinCount": _var_payload("CoinCount", [3]),
        "Area": _var_payload("Area", [121, 122, 123]),
        "Row": _var_payload("Row", [60.0, 61.0, 62.0]),
        "Column": _var_payload("Column", [60.0, 61.0, 62.0]),
    }
    controller = _VariableController(variables, {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "few.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    budget = payload["budget"]
    assert budget["sample_limit"] == 128
    assert budget["truncated"] is False
    assert budget["trimmed_outputs"] == {}


def test_mcp_compare_discloses_sample_truncation_from_persisted_run(
    tmp_path: Path,
) -> None:
    """返修（协调者-3）：persisted compare 路径同样披露采样裁剪。

    ``sweep`` 的实时路径与 ``compare`` 的历史路径是两条独立代码路径；M10 要求
    「任何预算裁剪都必须写进 ``budget``」，两条都必须做到，不能只有一条合规。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "trunc" / "runs"
    # run_big：count=200 但数组只保存了 128 项（旧 run 已裁剪）。
    big_dir = runs_dir / "run_big"
    big_dir.mkdir(parents=True)
    (big_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_big",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": _truncated_variables(200, 128),
                "sample": {"limit": 128, "offset": 0, "mode": "items"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    shapes = _grid_shapes()
    _write_public_run(runs_dir, "run_small", shapes)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_big", "run_small"], "include_overlay": False},
    )
    assert payload["ok"] is True, payload
    big = payload["runs"][0]
    assert big["output_diagnostic"]["kind"] == "output_truncated"
    assert set(big["output_truncation"]) == {"areas", "rows", "columns"}
    # budget 与 sweep 同形：裁剪种类 + 逐角色上限与实际/应有长度。
    budget = payload["budget"]
    assert budget["recorded_limits"] == [128, None]
    assert budget["trimmed"] == ["sample_items"]
    assert budget["truncated"] is True
    assert budget["trimmed_outputs"]["areas"]["returned"] == 128
    assert budget["trimmed_outputs"]["areas"]["available"] == 200
    # 没被裁剪的 run 贡献空表，budget 取最坏情况。
    assert payload["runs"][1]["output_truncation"] == {}


def test_mcp_never_reports_min_recorded_limit_as_the_applied_limit(
    tmp_path: Path,
) -> None:
    """历史 run 的采样上限各不相同。

    回执不得把本批里**最紧**的那档写成「本次生效的上限」：128 那档根本没裁剪，
    却会因此被读成「被裁剪到 200 项」。旧记录没有 ``sample`` 时给 ``null`` ，
    不拿常量冒充实际值。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    runs_dir = tmp_path / "varied" / "runs"
    _write_public_run(runs_dir, "run_128", shapes, sample_limit=128)
    _write_public_run(runs_dir, "run_200", shapes, sample_limit=200)
    _write_public_run(runs_dir, "run_legacy", shapes)
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(shapes), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_128", "run_200", "run_legacy"], "include_overlay": False},
    )
    assert payload["ok"] is True, payload
    budget = payload["budget"]
    assert "sample_limit" not in budget, budget
    assert budget["recorded_limits"] == [128, 200, None], budget
    limits = [run["recorded_sample_limit"] for run in payload["runs"]]
    assert limits == [128, 200, None]


def test_mcp_budget_trimmed_names_the_sample_kind_not_roles(tmp_path: Path) -> None:
    """``budget.trimmed`` 与既有分页契约同名，取值必须是裁剪**种类**。

    接口文档把它定义成「被裁剪的容器名」，调用方会拿它判定分页容器；实验侧却
    写角色名，同一个字段名跨工具含义不同。角色明细留在 ``trimmed_outputs``。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    variables = _truncated_variables(200, 128)
    controller = _VariableController(variables, {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    budget = payload["budget"]
    assert budget["trimmed"] == ["sample_items"], budget
    assert budget["truncated"] is True
    assert set(budget["trimmed_outputs"]) == {"areas", "rows", "columns"}


def test_mcp_compare_respects_declared_mapping_when_count_missing(
    tmp_path: Path,
) -> None:
    """返修（Spec-c1）：历史记录**声明过**映射时，compare 不得推导 count。

    ``sweep`` 与 ``compare`` 必须用同一条规则：缺 count 是否推导，取决于该 run
    当时**有没有显式声明映射**，而不是「是不是历史记录」。旧实现让 compare 一律
    ``strict=False``，于是声明过映射、却缺 count 的记录会被数组长度悄悄顶替，
    与 sweep 的严格语义不一致。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "declared" / "runs"
    # run_declared：显式声明了映射，但脚本没产出 count 变量（只有 Area/Row/Column）。
    declared = runs_dir / "run_declared"
    declared.mkdir(parents=True)
    (declared / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_declared",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": {
                    "BlobArea": _var_payload("BlobArea", [121, 122, 123]),
                    "BlobRow": _var_payload("BlobRow", [60.0, 61.0, 62.0]),
                    "BlobColumn": _var_payload("BlobColumn", [60.0, 61.0, 62.0]),
                },
                "request": {
                    "output_mapping": {
                        "count": "BlobCount",
                        "areas": "BlobArea",
                        "rows": "BlobRow",
                        "columns": "BlobColumn",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    # run_legacy：没有声明映射，同样缺 CoinCount —— 旧语义应推导。
    legacy = runs_dir / "run_legacy"
    legacy.mkdir(parents=True)
    (legacy / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_legacy",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "b" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": {
                    "Area": _var_payload("Area", [121, 122, 123]),
                    "Row": _var_payload("Row", [60.0, 61.0, 62.0]),
                    "Column": _var_payload("Column", [60.0, 61.0, 62.0]),
                },
            }
        ),
        encoding="utf-8",
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(_grid_shapes()), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_declared", "run_legacy"], "include_overlay": False},
    )
    runs = {item["run_id"]: item for item in payload["runs"]}
    # 声明过映射：缺 count 是硬诊断，**不推导**。
    assert runs["run_declared"]["count"] is None
    assert runs["run_declared"]["count_derived"] is False
    assert runs["run_declared"]["output_diagnostic"]["kind"] == "output_variable_missing"
    # 没声明：保留旧语义，count 由数组长度推导并披露。
    assert runs["run_legacy"]["count"] == 3
    assert runs["run_legacy"]["count_derived"] is True
    assert runs["run_legacy"]["output_diagnostic"] is None


def test_mcp_sweep_truncated_run_does_not_claim_complete_centers(tmp_path: Path) -> None:
    """返修（协调者-3）：裁剪之后评价状态必须准确——不得声称中心齐全。

    ``count=200`` 但只取回 128 个中心时，``centers_complete`` 必须为 False，
    否则调用方会以为拿到了全部逐对象结果。判定本身仍由 Region 几何决定，
    这里只守「披露是否诚实」。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    controller = _VariableController(_truncated_variables(200, 128), {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {"verified": True, "purpose": "mechanism_test", "shapes": shapes},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    assert entry["count"] == 200
    assert len(entry["centers"]) == 128
    # 128 != 200：绝不能标成「中心齐全」。
    assert entry["centers_complete"] is False
    # 裁剪事实在条目与 budget 两处都在。
    assert entry["output_diagnostic"]["kind"] == "output_truncated"
    assert payload["budget"]["truncated"] is True


# ---------------------------------------------------------------------------
# R3 返修（协调者跟进-01）：裁剪后的评价状态、stderr 错误、动态采样上限
# ---------------------------------------------------------------------------


def test_mcp_compare_truncated_run_is_not_evaluated_for_geometry(
    tmp_path: Path,
) -> None:
    """R3-3：被裁剪的 run 不得因「面积合计碰巧对上」被判 pass。

    ``areas`` 只取回 128 项时 ``area_mean`` 仍是完整 200 个对象的均值（HALCON 在
    Worker 端算），但几何（centers）只覆盖前 128 个。旧实现把这些不完整的输入
    原样喂给判定，命中「未审核 Golden」分支时退回探索，看起来像正常结果；命中
    已审核分支时则可能误判。裁剪后必须先降级为不可评价，再在
    ``acceptance`` / ``verdict`` 上如实披露原因。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "trunc" / "runs"
    big_dir = runs_dir / "run_big"
    big_dir.mkdir(parents=True)
    (big_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_big",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variables": _truncated_variables(200, 128),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    _write_public_run(runs_dir, "run_small", _grid_shapes())
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(_grid_shapes()), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_big", "run_small"], "include_overlay": False},
    )
    assert payload["ok"] is True, payload
    big = payload["runs"][0]
    assert big["output_diagnostic"]["kind"] == "output_truncated"
    # runs[] 与 verdicts[] 是两种形状：runs[] 披露事实，verdicts[] 才是判定。
    verdict = payload["verdicts"][0]
    assert verdict["truncated_roles"] == ["areas", "rows", "columns"]
    assert verdict["verdict"] == "not_evaluated", verdict
    assert verdict["acceptance"] == "unverified", verdict
    assert "采样上限裁剪" in verdict["reason"], verdict


def test_mcp_sweep_truncated_run_verdict_reports_truncation(tmp_path: Path) -> None:
    """R3-3：sweep 侧裁剪同样让评价状态准确（verdict/acceptance/reason）。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    shapes = _grid_shapes()
    controller = _VariableController(
        _truncated_variables(len(shapes), 8), {}, shapes=shapes
    )
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "golden": {
                "verified": True,
                "purpose": "mechanism_test",
                "shapes": shapes,
            },
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    entry = payload["entries"][0]
    assert entry["verdict"] == "not_evaluated", entry
    assert entry["acceptance"] == "unverified", entry
    assert "采样上限裁剪" in entry["verdict_reason"]


def test_mcp_sweep_reports_worker_output_errors(tmp_path: Path) -> None:
    """R3-3/R3-4：Worker 读取变量时的错误必须逐字披露。

    ``read_output_values`` 的缺变量诊断写明「附上 Worker 的读取错误原文（若有）」，
    但 sweep 从未把 ``variable_errors`` 交给它——于是「变量没赋值」与「Worker
    读失败」在回执里长得一样。``stderr`` 是 HALCON 算子级错误通道（变量不存在 /
    数据类型错），同样必须可见。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    variables = {
        "Area": _var_payload("Area", [121, 122, 123]),
        "Row": _var_payload("Row", [60.0, 61.0, 62.0]),
    }
    controller = _VariableController(
        variables,
        {
            "CoinCount": "HoperatorException: object number cannot be determined",
            "Column": "HoperatorException: control parameter type mismatch",
        },
    )
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "coins.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    diagnostic = payload["entries"][0]["output_diagnostic"]
    # count 缺失时不再「按面积长度猜」：逐对象数组有 Worker 原文，要报原文。
    assert diagnostic["kind"] == "output_variable_missing"
    assert "control parameter type mismatch" in diagnostic["message"]


def test_mcp_compare_reports_worker_output_errors(tmp_path: Path) -> None:
    """R3-4：compare 读历史时同样披露 ``variable_errors`` 原文。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    runs_dir = tmp_path / "err" / "runs"
    bad_dir = runs_dir / "run_err"
    bad_dir.mkdir(parents=True)
    (bad_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": "run_err",
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "a" * 64,
                "source_unchanged": True,
                "inputs": _bound_inputs("e" * 64),
                "variable_errors": {"CoinCount": "HoperatorException: bad type"},
                "variables": {
                    "Area": _var_payload("Area", [121]),
                    "Column": _var_payload("Column", [60.0]),
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    _write_public_run(runs_dir, "run_ok", _grid_shapes())
    ctx = runtime_tools.RuntimeToolContext(
        controller=_ShapeController(_grid_shapes()), runs_dir=runs_dir
    )
    payload = _mcp_call(
        create_server(ctx),
        "compare_runs",
        {"run_ids": ["run_err", "run_ok"], "include_overlay": False},
    )
    assert payload["ok"] is True, payload
    diagnostic = payload["runs"][0]["output_diagnostic"]
    assert diagnostic["kind"] == "output_variable_missing"
    assert "bad type" in diagnostic["message"]


def test_mcp_sweep_declared_mapping_marks_missing_arrays_ok_false(
    tmp_path: Path,
) -> None:
    """R3-3：声明映射后缺逐对象数组是硬失败，条目 ``ok`` 必须随之变 False。

    严格读取返回 ``output_variable_missing``，但 ``entry.ok`` 只反映 HALCON 退出
    状态——回执同时说「运行成功」和「输出缺变量」，调用方无从判断。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    mapping = {
        "count": "BlobCount",
        "areas": "BlobArea",
        "rows": "BlobRow",
        "columns": "BlobColumn",
    }
    controller = _VariableController({"BlobCount": _var_payload("BlobCount", [3])}, {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "blobs.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "output_mapping": mapping,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    entry = payload["entries"][0]
    assert entry["output_diagnostic"]["kind"] == "output_variable_missing"
    assert entry["ok"] is False, entry
    assert entry["verdict"] == "not_evaluated"


def test_mcp_sweep_budget_sample_limit_is_configurable(tmp_path: Path) -> None:
    """R3-3：采样上限是预算参数，必须可由调用方声明并在 budget 中回显。

    128 是隐藏常量：对象数多于此的实验一律被裁剪，而调用方无法提高上限，
    只能看「看不全」的诊断。开放为请求参数后，budget 必须如实回显**本次实际
    生效**的值（与 ``max_runs`` / ``max_seconds`` 同一约定）。
    """
    from halcon_mcp.server.runtime_mcp_server import create_server

    controller = _VariableController(_truncated_variables(200, 128), {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    payload = _mcp_call(
        create_server(ctx),
        "sweep_parameters",
        {
            "script": str(tmp_path / "many.hdev"),
            "grid": {"DynOffset": {"values": [5]}},
            "sample_limit": 256,
            "evidence_dir": str(tmp_path / "sweep"),
            "include_overlay": False,
        },
    )
    assert payload["ok"] is True, payload
    assert payload["budget"]["sample_limit"] == 256
    assert controller.ran[0].sample.limit == 256
    # 上限被请求参数覆盖后，实际的裁剪事实仍按 Worker 回报的原样披露。
    assert payload["budget"]["trimmed_outputs"]["areas"]["available"] == 200


def test_mcp_sweep_rejects_out_of_range_sample_limit(tmp_path: Path) -> None:
    """R3-3：采样上限越界必须结构化拒绝，不能静默夹到某个值。"""
    from halcon_mcp.server.runtime_mcp_server import create_server

    controller = _VariableController(_truncated_variables(200, 128), {})
    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")
    for bad in (0, -1, 100_000):
        payload = _mcp_call(
            create_server(ctx),
            "sweep_parameters",
            {
                "script": str(tmp_path / "many.hdev"),
                "grid": {"DynOffset": {"values": [5]}},
                "sample_limit": bad,
                "evidence_dir": str(tmp_path / "sweep"),
                "include_overlay": False,
            },
        )
        assert payload["ok"] is False, (bad, payload)
        assert payload["error"]["field"] == "sample_limit"
    assert controller.ran == []
