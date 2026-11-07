"""验证发行包中的独立 HALCON Python Worker 与一次执行 observe 端到端链路。

示例：
    .venv/Scripts/python.exe scripts/probe_frozen_runtime.py

仅运行冻结目录中的 halcon-mcp.exe，MVTec 绑定来自用户指定解释器。
所有日志和测试脚本写入项目 tmp/frozen-runtime-release-probe。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = PROJECT_ROOT / "build/pyinstaller/dist/halcon-mcp/halcon-mcp.exe"
DEFAULT_PYTHON = PROJECT_ROOT / ".venv-runtime/Scripts/python.exe"
DEFAULT_TEST = PROJECT_ROOT / "tmp/frozen-runtime-release-probe"
EXPECTED_RUNTIME_TOOL_NAMES = frozenset({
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
})



def _payload(result: object) -> dict[str, object]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict) and isinstance(structured.get("result"), str):
        data = json.loads(structured["result"])
        if isinstance(data, dict):
            return data
    for block in getattr(result, "content", []):
        if getattr(block, "type", None) == "text":
            data = json.loads(block.text)
            if isinstance(data, dict):
                return data
    raise AssertionError("MCP 结果缺少有效 JSON payload")


def _write_script(path: Path) -> None:
    # 源码只用于构造一个无外部图片依赖的固定 HDevelop 测试案例，
    # 执行环节只走独立冻结 EXE 与外部 Runtime Python。
    from halcon_mcp.writers.hdevelop import render_program

    statements = (
        "gen_image_const (Image, 'byte', 128, 128)",
        "gen_circle (SelectedRegions, 64.0, 64.0, 20.0)",
        "count_obj (SelectedRegions, Count)",
        "area_center (SelectedRegions, Area, Row, Column)",
    )
    path.write_text(render_program(statements=statements), encoding="utf-8")


async def probe(exe: Path, runtime_python: Path, workspace: Path) -> dict[str, object]:
    assert exe.is_file(), f"冻结 EXE 缺失: {exe}"
    assert runtime_python.is_file(), f"Runtime Python 缺失: {runtime_python}"
    workspace.mkdir(parents=True, exist_ok=True)
    script = workspace / "release-runtime-smoke.hdev"
    _write_script(script)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # 防止开发项目源码掩盖缺失的发行模块。
    env["HALCON_MCP_RUNTIME_PYTHON"] = str(runtime_python)
    env["TEMP"] = env["TMP"] = str(PROJECT_ROOT / "tmp")
    env["PYTHONPYCACHEPREFIX"] = str(PROJECT_ROOT / ".cache/pycache")
    env["PYTHONIOENCODING"] = "utf-8"
    params = StdioServerParameters(
        command=str(exe),
        args=["--home", str(workspace / "home"), "runtime", "serve"],
        env=env,
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        names = [tool.name for tool in tools]
        actual_names = set(names)
        assert actual_names == EXPECTED_RUNTIME_TOOL_NAMES, {
            "missing": sorted(EXPECTED_RUNTIME_TOOL_NAMES - actual_names),
            "extra": sorted(actual_names - EXPECTED_RUNTIME_TOOL_NAMES),
        }
        run_tool = next(t for t in tools if t.name == "run_hdevelop")
        assert "observe" in run_tool.input_schema["properties"]
        assert "observe" not in run_tool.input_schema.get("required", [])
        assert run_tool.output_schema["properties"]["result"]["type"] == "string"

        validate = _payload(await session.call_tool("validate_hdevelop", {"path": str(script)}))
        assert validate.get("ok") is True, f"validate_hdevelop: {validate}"
        call = await session.call_tool(
            "run_hdevelop",
            {
                "path": str(script),
                "outputs": ["Count", "Area"],
                "observe": {
                    "image": "Image",
                    "regions": "SelectedRegions",
                    "metrics": ["count", "area", "center"],
                    "preview": True,
                    "viewport_width": 128,
                    "viewport_height": 128,
                },
            },
        )
        result = _payload(call)
        assert result.get("ok") is True, f"run_hdevelop: {result}"
        assert result.get("observation", {}).get("status") == "ok", result.get("observation")
        assert result["variables"]["Count"]["items"] == [1], result.get("variables")
        assert result["observation"]["results"]["regions"]["count"] == 1
        assert any(getattr(block, "type", None) == "image" for block in call.content), [
            getattr(block, "type", None) for block in call.content
        ]
        display = result["observation"]["results"]["preview"]["display"]
        assert Path(display["path"]).is_file(), display
        assert display["width"] == 128 and display["height"] == 128
        return {
            "exe": str(exe),
            "runtime_python": str(runtime_python),
            "tools": len(names),
            "validated": True,
            "run_id": result.get("run_id"),
            "execution_status": result.get("status"),
            "observation_status": result["observation"]["status"],
            "region_count": result["observation"]["results"]["regions"]["count"],
            "count": result["variables"]["Count"]["items"],
            "image_content": True,
            "preview_path": display["path"],
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--runtime-python", type=Path, default=DEFAULT_PYTHON)
    parser.add_argument("--workspace", type=Path, default=DEFAULT_TEST)
    args = parser.parse_args()
    report = asyncio.run(probe(args.exe.resolve(), args.runtime_python.resolve(), args.workspace.resolve()))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("FROZEN_RUNTIME_E2E: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
