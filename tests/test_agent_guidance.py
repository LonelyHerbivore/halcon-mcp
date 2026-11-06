"""#36：Agent 使用指导文案的回归测试。

本票只改「指导文本」，不改工具数量、参数、返回结构或执行逻辑。因此这里的断言
全部落在 MCP 客户端可读到的三处文字上：Runtime 服务级 instructions、Runtime
``tools/list`` 里的工具描述、知识 MCP 的 ``halcon_usage_guide`` 正文与工具描述；
再加一组兼容性断言，确认这些文案改动没有顺带改动协议契约。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from halcon_mcp.server import runtime_mcp_server, tools
from halcon_mcp.server.mcp_server import create_server as create_knowledge_server
from halcon_mcp.server.tools import ToolContext

KNOWLEDGE_TOOLS = [
    "get_guide_links",
    "get_operator",
    "halcon_usage_guide",
    "read_example",
    "read_guide_section",
    "search_examples",
    "search_knowledge",
]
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


def _runtime_tools() -> dict[str, Any]:
    server = runtime_mcp_server.create_server(runtime_mcp_server.build_context())
    return {tool.name: tool for tool in asyncio.run(server.list_tools())}


def _knowledge_ctx() -> ToolContext:
    # 指南不依赖索引，降级上下文即可；避免测试去读本机安装的 HALCON 索引。
    return ToolContext(config=None, kb=None, unavailable_reason="测试")  # type: ignore[arg-type]


# ---- Runtime 服务级 instructions ----


def test_runtime_instructions_teach_batch_then_xml_then_numeric_then_observe() -> None:
    text = runtime_mcp_server.INSTRUCTIONS
    # 1) 批量 + compact 先核对算子，full 只用于个别算子。
    assert "batch=" in text and 'detail="compact"' in text
    assert 'detail="full"' in text
    # 2) 先用 hdev new / generating 生成合法 XML，并校验一次。
    assert "halcon-mcp hdev new" in text
    assert 'halcon_usage_guide(topic="generating")' in text
    assert "validate_hdevelop" in text
    # 3) 先数值试探，再决定要不要看图。
    assert "数值试探" in text
    assert "count" in text and "area" in text
    # 回执里没有顶层 outputs：outputs 是入参，数值在 variables 里。
    assert "outputs" in text and "variables" in text
    assert "看 outputs" not in text
    # 4) 首次有效对象后默认一次 observe 拿统计 + 预览。
    assert "observe={" in text
    assert "preview:true" in text or "preview: true" in text
    assert "只执行一次" in text or "一次执行" in text
    # 5) 局部细看才用 Viewport，且不为同一结果重复执行。
    assert "capture_view" in text
    assert "重复执行" in text


def test_runtime_instructions_keep_precision_layering_and_failure_convergence() -> None:
    text = runtime_mcp_server.INSTRUCTIONS
    # 执行 / 观察 / Golden 三层要分开表述，不能把跑通当正确。
    assert "执行成功" in text and "算法正确" in text
    assert "Golden" in text and "UNVERIFIED" in text
    assert "IoU" in text
    # 失败要据实归因，同因失败不得无限重试。
    assert "failure.kind" in text
    assert "两轮" in text


def test_runtime_instructions_keep_negative_boundary() -> None:
    """原有边界必须保留：可选执行服务、只报真实数值、不做图像推理。"""
    text = runtime_mcp_server.INSTRUCTIONS
    assert "可选" in text
    assert "不做图像推理" in text
    assert "取消" in text and "断连" in text


# ---- run_hdevelop 工具描述 ----


def test_run_hdevelop_description_marks_observe_optional_and_default_after_first_result() -> None:
    described = _runtime_tools()["run_hdevelop"].description or ""
    assert "observe" in described
    assert "可选" in described
    assert "数值试探" in described
    assert "variables" in described and "看 outputs" not in described
    assert "preview: true" in described or "preview:true" in described
    assert "一次执行" in described or "只执行一次" in described
    # 只允许在需要细看 ROI 时用 Viewport，并禁止重复执行同一结果。
    assert "capture_view" in described
    assert "重复执行" in described
    # 精度边界：预览不是 PASS。
    assert "不构成 PASS" in described
    assert "Golden" in described


def test_validate_hdevelop_description_still_says_load_only() -> None:
    described = _runtime_tools()["validate_hdevelop"].description or ""
    assert "不执行任何语句" in described
    assert "run_hdevelop" in described


# ---- 知识 MCP 指南 ----


def test_usage_guide_overview_points_to_batch_and_optional_runtime() -> None:
    content = tools.halcon_usage_guide(_knowledge_ctx(), "overview")["content"]
    assert 'get_operator(batch=[' in content
    assert 'detail="compact"' in content
    # 批量优先只是默认建议，顺序依赖/分支时可以用 for。
    assert "for" in content
    # 执行能力属于独立可选的 Runtime MCP，知识服务本身不执行。
    assert "Runtime MCP" in content
    assert "不执行代码" in content


def test_usage_guide_workflow_covers_error_attribution_and_delivery() -> None:
    content = tools.halcon_usage_guide(_knowledge_ctx(), "workflow")["content"]
    # 批量 compact 与 full 的分工仍在。
    assert 'detail="compact"' in content
    assert 'detail="full"' in content
    # compact 的字段清单必须与 _compact_operator 的真实返回一致。
    assert "name/kind/status/signature/one_liner/version/source" in content
    # 不臆造签名，按真实回执归因，并给出两轮收敛要求。
    assert "不要臆造签名" in content
    assert "failure.kind" in content
    assert "两轮" in content
    # 交付直接用 Runtime 返回的数值，不为导出再写算子链。
    assert "CSV" in content and "JSON" in content
    assert "不需要为导出结果再写一段 HDevelop 算子链" in content
    # 原有「不声称已运行过」的负向边界不得丢失。
    assert "不要声称已运行过这些代码" in content


def test_usage_guide_generating_mentions_optional_runtime_execution() -> None:
    content = tools.halcon_usage_guide(_knowledge_ctx(), "generating")["content"]
    assert "Runtime MCP" in content
    assert "validate_hdevelop" in content
    assert "run_hdevelop" in content
    assert "observe" in content
    # 原有 XML 规则与「未运行不得称 PASS」保持。
    assert "<hdevelop" in content
    assert "未真实运行不得称 PASS" in content
    # 仍未把执行能力说成知识服务自带。
    assert "独立" in content


def test_usage_guide_halcon_tool_description_mentions_new_topics() -> None:
    server = create_knowledge_server(
        ToolContext(config=None, kb=None, unavailable_reason="测试")  # type: ignore[arg-type]
    )
    listed = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    described = listed["halcon_usage_guide"].description or ""
    assert "批量核对" in described
    assert "据实归因" in described
    assert "Runtime MCP" in described


# ---- 兼容性：只有文案变化 ----


def test_tool_counts_and_schemas_unchanged() -> None:
    runtime = _runtime_tools()
    assert sorted(runtime) == RUNTIME_TOOLS
    run_schema = runtime["run_hdevelop"].input_schema
    assert run_schema["required"] == ["path"]
    assert "observe" in run_schema["properties"]
    # 旧版参数集合不因文案改动而增删。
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
    } <= set(run_schema["properties"])
    assert runtime["run_hdevelop"].output_schema["properties"]["result"] == {
        "title": "Result",
        "type": "string",
    }

    knowledge = create_knowledge_server(
        ToolContext(config=None, kb=None, unavailable_reason="测试")  # type: ignore[arg-type]
    )
    assert sorted(t.name for t in asyncio.run(knowledge.list_tools())) == KNOWLEDGE_TOOLS


class _RunOnlyController:
    """只实现 ``run``：够跑通「不带 observe」的旧调用链。"""

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        return {
            "ok": True,
            "run_id": "run_test",
            "status": "ok",
            "exit_status": 0,
            "mode": "program",
            "variables": {"CoinCount": {"items": [16], "length": 1}},
        }


def test_run_hdevelop_without_observe_keeps_legacy_json_text(tmp_path: Any) -> None:
    """旧版调用（不带 observe）必须仍返回一段 JSON 文本，形态不变。"""
    from halcon_mcp.runtime.tools import RuntimeToolContext
    from halcon_mcp.server import runtime_mcp_server as server_mod

    ctx = RuntimeToolContext(
        controller=_RunOnlyController(),  # type: ignore[arg-type]
        runs_dir=tmp_path / "runs",
    )
    server = server_mod.create_server(ctx)
    result = asyncio.run(server.call_tool("run_hdevelop", {"path": "a.hdev"}))
    text = "".join(block.text for block in result.content)  # type: ignore[union-attr]
    payload = json.loads(text)
    assert isinstance(payload, dict)
    assert payload["run_id"] == "run_test"
    # 没有 observe 就没有 observation 块。
    assert "observation" not in payload


@pytest.mark.parametrize("topic", ["overview", "workflow", "version_policy", "examples", "generating"])
def test_usage_guide_topics_still_available(topic: str) -> None:
    payload = tools.halcon_usage_guide(_knowledge_ctx(), topic)
    assert payload["ok"] is True
    assert payload["content"]
