"""M13（#34）：``run_hdevelop(observe=...)`` 的契约测试（假控制器，不启动 HALCON）。

真实 HALCON 端到端在 ``tests/test_runtime_observe_halcon.py``；这里只守住
「执行前校验 / 捕获计划合并 / 状态分离 / 旧接口不变」这些纯逻辑。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.contract import (
    STATUS_FAILED,
    STATUS_OK,
    ContractError,
    InspectRequest,
    RunRequest,
)
from halcon_mcp.runtime.observe import (
    OBSERVATION_FAILED,
    OBSERVATION_OK,
    OBSERVATION_PARTIAL,
    OBSERVATION_SKIPPED,
    ObserveRequest,
    plan_capture,
)


class _FakeController:
    """记录请求；可配置执行状态与逐项观察失败。"""

    def __init__(self) -> None:
        self.ran: list[RunRequest] = []
        self.inspected: list[InspectRequest] = []
        self.view_calls: list[tuple[str, dict[str, Any]]] = []
        self.run_status = STATUS_OK
        self.fail_items: set[str] = set()
        self.preview_ok = True
        # 记录每次 inspect/view 收到的 cancel_event，用于断言取消被透传。
        self.inspect_cancel_events: list[Any] = []
        self.view_cancel_events: list[Any] = []
        # view() 抛 ContractError 的路径：error 里没有 item 键，曾把全失败误判为 partial。
        self.view_raises_contract_error = False
        self.run_count = 0

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        self.run_count += 1
        ok = self.run_status == STATUS_OK
        payload: dict[str, Any] = {
            "ok": ok,
            "run_id": "run_observe",
            "status": self.run_status,
            "exit_status": 0 if ok else 1,
            "duration_ms": 12.5,
            "object_refs": {"run_id": "run_observe", "worker_epoch": "epoch_abc"},
        }
        if not ok:
            payload["failure"] = {"kind": "program_syntax", "message": "boom"}
        return payload

    def inspect(self, request: InspectRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        self.inspected.append(request)
        self.inspect_cancel_events.append(cancel_event)
        item = "region_stats" if request.is_region_stats else (
            "xld" if request.object_ref and request.object_type == "xld" else "regions"
        )
        if item in self.fail_items:
            return {"ok": False, "error": {"kind": "object_not_found", "message": f"缺 {item}"}}
        if item == "region_stats":
            return {"ok": True, "mode": "region_stats", "items": [{"mean": 1.0}]}
        return {
            "ok": True,
            "object_type": request.object_type,
            "count": 16,
            "objects": [{"index": 1, "area": 1600, "center": [10.0, 20.0]}],
        }

    def view(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        image_path: Path | None = None,
        timeout_seconds: float = 60.0,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        self.view_calls.append((action, dict(payload)))
        self.view_cancel_events.append(cancel_event)
        if self.view_raises_contract_error:
            raise ContractError("viewport 内部契约错误", kind="invalid_request")
        if action == "open":
            return {"ok": True, "view_id": "view_0123456789ab", "status": STATUS_OK}
        if not self.preview_ok:
            return {"ok": False, "error": {"kind": "capture_too_large", "message": "太大"}}
        return {
            "ok": True,
            "view_id": payload.get("view_id"),
            "display": {"path": "x.png", "fidelity": "exact_native_1to1"},
            "geometry": {"zoom": 1.0},
        }


@pytest.fixture()
def ctx(workdir: Path) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=_FakeController(), runs_dir=workdir / "runs"
    )


def _fake(ctx: runtime_tools.RuntimeToolContext) -> _FakeController:
    assert isinstance(ctx.controller, _FakeController)
    return ctx.controller


# ---------------------------------------------------------------------------
# 旧接口完全不变
# ---------------------------------------------------------------------------


def test_without_observe_returns_unchanged_shape(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(ctx, "a.hdev", capture_iconic=["Image"])
    assert payload["ok"] is True
    assert "observation" not in payload
    assert "capture_plan" not in payload
    request = _fake(ctx).ran[0]
    assert request.capture_iconic == ("Image",)
    assert _fake(ctx).inspected == []
    assert _fake(ctx).view_calls == []


# ---------------------------------------------------------------------------
# 执行前捕获计划
# ---------------------------------------------------------------------------


def test_observe_merges_capture_plan_without_duplicates(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        capture_iconic=["Image", "Other"],
        capture_control=["CoinCount"],
        observe={"image": "Image", "regions": "SelectedRegions", "metrics": ["count"]},
    )
    request = _fake(ctx).ran[0]
    assert request.capture_iconic == ("Image", "Other", "SelectedRegions")
    assert request.capture_control == ("CoinCount",)


def test_observe_only_runs_hdevelop_once(ctx: runtime_tools.RuntimeToolContext) -> None:
    runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "metrics": ["count", "area"],
            "region_stats": ["mean"],
            "preview": True,
        },
    )
    assert _fake(ctx).run_count == 1
    observation = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={"regions": "SelectedRegions", "metrics": ["count"]},
    )["observation"]
    assert observation["single_execution"]["hdevelop_runs"] == 1


@pytest.mark.parametrize(
    "observe",
    [
        {},
        {"metrics": ["count"]},
        {"regions": "SelectedRegions", "metrics": ["nope"]},
        {"regions": "SelectedRegions", "metrics": ["count"], "bogus": 1},
        {"regions": "1bad", "metrics": ["count"]},
        {"regions": "SelectedRegions", "metrics": ["count"], "limit": 0},
        {"regions": "SelectedRegions", "region_stats": ["mean"]},
        {"preview": True},
        {"regions": "SelectedRegions", "metrics": ["count"], "layers": {"regions": {"region_ref": "x:y"}}},
    ],
)
def test_invalid_observe_is_rejected_before_execution(
    ctx: runtime_tools.RuntimeToolContext, observe: dict[str, Any]
) -> None:
    payload = runtime_tools.run_hdevelop(ctx, "a.hdev", observe=observe)
    assert payload["ok"] is False
    assert payload["error"]["code"] in (
        "invalid_argument",
        "invalid_request",
        "unsupported_metric",
    )
    assert _fake(ctx).run_count == 0


def test_capture_plan_rejects_overflow() -> None:
    with pytest.raises(ContractError):
        plan_capture(None, [f"V{index}" for index in range(65)], [])
    with pytest.raises(ContractError):
        plan_capture(ObserveRequest(regions="R", metrics=("count",)), [f"V{i}" for i in range(64)], [])


# ---------------------------------------------------------------------------
# 状态分离
# ---------------------------------------------------------------------------


def test_execution_failure_marks_observation_skipped(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    _fake(ctx).run_status = STATUS_FAILED
    payload = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={"image": "Image", "regions": "SelectedRegions", "metrics": ["count"], "preview": True},
    )
    assert payload["status"] == STATUS_FAILED
    assert payload["ok"] is False
    assert payload["failure"]["kind"] == "program_syntax"
    observation = payload["observation"]
    assert observation["status"] == OBSERVATION_SKIPPED
    assert observation["reason"] == "execution_failed"
    assert _fake(ctx).inspected == []
    assert _fake(ctx).view_calls == []


def test_partial_success_keeps_execution_result(ctx: runtime_tools.RuntimeToolContext) -> None:
    _fake(ctx).preview_ok = False
    payload = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "metrics": ["count", "area"],
            "preview": True,
        },
    )
    assert payload["ok"] is True
    assert payload["status"] == STATUS_OK
    observation = payload["observation"]
    assert observation["status"] == OBSERVATION_PARTIAL
    assert observation["succeeded"] == ["regions"]
    assert observation["failed"] == ["preview"]
    assert observation["results"]["regions"]["count"] == 16
    assert observation["acceptance"] == "not_evaluated"


def test_preview_contract_error_is_failed_not_partial(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """view() 抛 ContractError 时 error 没有 item 键。

    旧实现把它原样塞进 errors，导致 failed={"None"}、requested=("preview",)
    不在其中 → 全失败被判 partial 且 succeeded 里出现实际失败项。
    """
    _fake(ctx).view_raises_contract_error = True
    payload = runtime_tools.run_hdevelop(
        ctx, "a.hdev", observe={"image": "Image", "regions": "Coins", "preview": True}
    )
    assert payload["ok"] is True
    observation = payload["observation"]
    assert observation["status"] == OBSERVATION_FAILED
    assert observation["succeeded"] == []
    assert observation["failed"] == ["preview"]
    assert observation["errors"][0]["item"] == "preview"
    assert observation["errors"][0]["kind"] == "invalid_request"


def test_all_items_failing_is_failed_not_ok(ctx: runtime_tools.RuntimeToolContext) -> None:
    _fake(ctx).fail_items = {"regions"}
    payload = runtime_tools.run_hdevelop(
        ctx, "a.hdev", observe={"regions": "SelectedRegions", "metrics": ["count"]}
    )
    assert payload["ok"] is True
    assert payload["observation"]["status"] == OBSERVATION_FAILED


def test_metrics_only_observation_is_ok(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx, "a.hdev", observe={"regions": "SelectedRegions", "metrics": ["count"]}
    )
    observation = payload["observation"]
    assert observation["status"] == OBSERVATION_OK
    assert observation["worker_epoch"] == "epoch_abc"
    assert observation["timing"]["observation_ms"] >= 0


def test_preview_layers_use_run_id_and_stay_diagnostic(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={"image": "Image", "regions": "Coins", "xld": "CoinsXld", "preview": True},
    )
    action, open_payload = _fake(ctx).view_calls[0]
    assert action == "open"
    assert open_payload["image_ref"] == "run_observe:Image"
    layers = open_payload["layers"]
    assert layers["regions"]["region_ref"] == "run_observe:Coins"
    assert layers["regions"]["enabled"] is True
    assert layers["indices"]["region_ref"] == "run_observe:Coins"
    assert layers["xld"]["xld_ref"] == "run_observe:CoinsXld"
    preview = payload["observation"]["results"]["preview"]
    assert preview["diagnostic"] is True
    assert preview["view_id"] == "view_0123456789ab"
    assert preview["display"]["path"] == "x.png"


def test_observe_content_wraps_image_in_call_tool_result(tmp_path: Path) -> None:
    """预览成功时必须返回 ``CallToolResult``，不能返回裸内容列表。

    ``run_hdevelop`` 挂了 ``tool_with_watch``，它会把 ``-> Any`` 解析成真类型，SDK 据此
    生成结构化输出模型；裸列表里的 ``Image`` 会在 ``model_dump`` 时抛
    ``Unable to serialize unknown type: Image``，真实 stdio 直接报
    ``Error executing tool run_hdevelop``。这里守住「结构化输出仍是那段 JSON 文本、
    图片只走内容块」这个形状。
    """
    from mcp.types import CallToolResult

    from halcon_mcp.server.runtime_mcp_server import _observe_content

    png = tmp_path / "preview.png"
    png.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c6300010000050001"
            "0d0a2db40000000049454e44ae426082"
        )
    )
    payload = {
        "ok": True,
        "run_id": "run_observe",
        "observation": {
            "status": OBSERVATION_OK,
            "results": {"preview": {"ok": True, "display": {"path": str(png)}}},
        },
    }
    result = _observe_content(payload)
    assert isinstance(result, CallToolResult)
    assert [block.type for block in result.content] == ["text", "image"]
    assert result.structured_content == {"result": result.content[0].text}  # type: ignore[union-attr]


def test_observe_content_stays_text_only_without_preview(tmp_path: Path) -> None:
    """没有预览产物时仍是纯 JSON 文本（旧接口形态）。"""
    from halcon_mcp.server.runtime_mcp_server import _observe_content

    payload = {
        "ok": True,
        "observation": {"status": OBSERVATION_FAILED, "results": {"preview": {"ok": False}}},
    }
    result = _observe_content(payload)
    assert isinstance(result, str)
    assert '"ok": true' in result


class _Signal:
    """最小取消信号替身：与 CancellationSignal 一样只暴露 is_set()。"""

    def __init__(self, *, is_set: bool = False) -> None:
        self._set = is_set

    def is_set(self) -> bool:
        return self._set


def test_observe_passes_cancel_event_to_every_observation_job(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """观察阶段必须把 cancel_event 透传给 inspect / view。

    不透传时，取消要等全部观察项跑完才生效（观察同样阻塞在 Worker 上），
    与 Ticket #8 的取消语义不一致。
    """
    fake = _fake(ctx)
    signal = _Signal()
    runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={
            "image": "Image",
            "regions": "R",
            "xld": "X",
            "metrics": ["count"],
            "region_stats": ["mean"],
            "preview": True,
        },
        cancel_event=signal,
    )
    assert fake.inspect_cancel_events == [signal, signal, signal]
    assert fake.view_cancel_events == [signal, signal]


def test_observe_stops_remaining_items_after_cancel(
    ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """取消置位后不得继续跑剩余观察项，且未跑的项必须明确列进 ``not_run``。"""
    fake = _fake(ctx)
    signal = _Signal(is_set=True)
    payload = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={
            "image": "Image",
            "regions": "R",
            "xld": "X",
            "metrics": ["count"],
            "region_stats": ["mean"],
            "preview": True,
        },
        cancel_event=signal,
    )
    observation = payload["observation"]
    assert fake.inspected == [], "取消已置位时不应再发起 inspect"
    assert fake.view_calls == [], "取消已置位时不应再发起 view"
    # 一项都没跑成时用 skipped：没有任何项「失败」，它们只是没执行。
    assert observation["status"] == OBSERVATION_SKIPPED
    assert observation["succeeded"] == []
    assert observation["failed"] == []
    assert observation["errors"] == []
    assert observation["not_run"] == ["regions", "xld", "region_stats", "preview"]
    assert observation["reason"] == "cancelled"
    # 执行本身的结果不被观察阶段改写。
    assert payload["ok"] is True


def _tools_list(server: Any) -> dict[str, Any]:
    """真实走 MCP ``tools/list``，取出 run_hdevelop 的 schema 片段。"""
    import asyncio

    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    async def scenario() -> dict[str, Any]:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def serve() -> None:
                await server._lowlevel_server.run(
                    server_streams[0],
                    server_streams[1],
                    server._lowlevel_server.create_initialization_options(),
                )

            async def client() -> dict[str, Any]:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    run = tools["run_hdevelop"]
                    return {
                        "run_hdevelop": run.output_schema,
                        "run_hdevelop_params": run.input_schema.get("properties", {}),
                        "run_hdevelop_required": run.input_schema.get("required", []),
                    }

            async with asyncio.TaskGroup() as group:
                group.create_task(serve())
                task = group.create_task(client())
        return task.result()

    return asyncio.run(scenario())


def test_run_hdevelop_output_schema_keeps_result_as_string() -> None:
    """``run_hdevelop`` 的 outputSchema 必须仍是 ``{"result": {"type": "string"}}``。

    注解一旦改成 ``Any``，SDK 就丢掉 ``result`` 的类型，``tools/list`` 里的
    outputSchema 退化为 ``{"result": {"title": "Result"}}``——这是旧客户端可观测的
    契约变化。而 ``-> str`` 本身完全能返回 ``CallToolResult``（与 ``capture_view``
    同一模式），所以没有任何理由退化。
    """
    from halcon_mcp.server import runtime_mcp_server as server_mod

    captured = _tools_list(server_mod.create_server(server_mod.build_context()))
    schema = captured["run_hdevelop"]
    assert schema["properties"]["result"] == {"title": "Result", "type": "string"}
    assert schema["required"] == ["result"]
    # 参数只新增 observe，其余保持不变。
    assert "observe" in captured["run_hdevelop_params"]
    assert captured["run_hdevelop_required"] == ["path"]


def test_region_stats_requires_image_and_regions(ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        "a.hdev",
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "region_stats": ["mean", "stddev"],
        },
    )
    assert payload["ok"] is True
    stats_request = [request for request in _fake(ctx).inspected if request.is_region_stats][0]
    assert stats_request.region_ref == "SelectedRegions"
    assert stats_request.image_ref == "Image"
    assert payload["observation"]["results"]["region_stats"]["mode"] == "region_stats"
