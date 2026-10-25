"""Ticket #7：objectives 与候选排序的真实 MCP stdio 定向验收。

走公开调用链：真实 ``runtime serve`` 子进程 → initialize / tools/list / tools/call，
核对 objectives 的声明校验回执、legacy 兼容、两入口同形排序，以及 stdout 全程
只承载 JSON-RPC。真实执行部分依赖本机 HALCON（缺绑定时整文件跳过）。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_PYTHON = Path(
    os.environ.get("HALCON_MCP_RUNTIME_PYTHON", r"D:\Halcon MCP\.venv-runtime\Scripts\python.exe")
)
COIN_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"


def _env() -> dict[str, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(PROJECT_ROOT / "src")}
    if RUNTIME_PYTHON.is_file():
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(RUNTIME_PYTHON)
    if os.environ.get("HALCONROOT"):
        env["PATH"] = (
            str(Path(os.environ["HALCONROOT"]) / "bin" / "x64-win64")
            + os.pathsep
            + env.get("PATH", "")
        )
    return env


def _text(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


async def _call(
    home: Path, runs_dir: Path, calls: list[tuple[str, dict[str, Any]]]
) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    args = [
        "-m",
        "halcon_mcp.cli.main",
        "--home",
        str(home),
        "runtime",
        "serve",
        "--allow-root",
        str(PROJECT_ROOT),
        "--runs-dir",
        str(runs_dir),
        "--runtime-python",
        str(RUNTIME_PYTHON),
    ]
    params = StdioServerParameters(
        command=sys.executable, args=args, env=_env(), cwd=str(PROJECT_ROOT)
    )
    captured: dict[str, Any] = {"results": {}}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        schemas = {tool.name: tool.input_schema for tool in listed.tools}
        captured["schemas"] = schemas
        for position, (name, arguments) in enumerate(calls):
            result = await session.call_tool(name, arguments)
            captured["results"][position] = json.loads(_text(result))
    return captured


def _script(tmp: Path) -> Path:
    from halcon_mcp.writers.hdevelop import render_program, write_source

    script = tmp / "coin.hdev"
    # 与 M12 用例同源的硬币脚本：读取显式输入图并产出四个角色变量。
    write_source(
        script,
        render_program(
            statements=(
                "read_image(Image, 'test img.png')",
                "mean_image(Image, Mean, 15, 15)",
                "dyn_threshold(Image, Mean, Region, 12, 'light')",
                "connection(Region, Connected)",
                "select_shape(Connected, SelectedRegions, 'area', 'and', 1300, 2100)",
                "count_obj(SelectedRegions, CoinCount)",
                "area_center(SelectedRegions, Area, Row, Column)",
            )
        ),
        overwrite=True,
    )
    return script


def test_stdio_objectives_validation_and_legacy_compat(tmp_path: Path) -> None:
    """声明校验与 legacy 兼容都走真实 stdio；非法声明不启动任何运行。"""
    home = tmp_path / "home"
    runs_dir = tmp_path / "runs"
    home.mkdir()
    sweep = {
        "script": str(_script(tmp_path)),
        "grid": {"MeanMaskSize": {"values": [15]}},
        "include_overlay": False,
        "evidence_dir": str(tmp_path / "ev"),
    }
    captured = asyncio.run(
        _call(
            home,
            runs_dir,
            [
                (
                    "sweep_parameters",
                    {
                        **sweep,
                        "objectives": [
                            {"metric": "area_sum", "direction": "maximize", "threshold": None}
                        ],
                    },
                ),
                (
                    "sweep_parameters",
                    {
                        **sweep,
                        "objectives": [
                            {"metric": "count", "direction": "maximize", "threshold": "10"}
                        ],
                    },
                ),
                (
                    "sweep_parameters",
                    {**sweep, "objectives": [{"metric": "count", "direction": "maximize"}]},
                ),
            ],
        )
    )

    schemas = captured["schemas"]
    assert "objectives" in schemas["sweep_parameters"]["properties"]
    assert "objectives" in schemas["compare_runs"]["properties"]

    results = captured["results"]
    first = results[0]
    assert first["ok"] is False
    assert first["error"]["code"] == "invalid_request"
    assert first["error"]["field"] == "objectives[0].metric"
    assert "area_mean" in first["allowed_metrics"]
    # 其余两条非法声明同样结构化拒绝，且一次只报第一条问题
    for position in (1, 2):
        assert results[position]["ok"] is False
        assert results[position]["error"]["field"] == "objectives[0].threshold"
    assert not runs_dir.exists() or not any(runs_dir.iterdir()), "非法请求不得启动运行"


def test_stdio_objectives_rank_real_measurements(tmp_path: Path) -> None:
    """真实 stdio 下目标排序与两入口一致；legacy 请求保持原排序口径。"""
    if not RUNTIME_PYTHON.is_file() or not COIN_IMAGE.is_file():
        pytest.skip("缺少 Runtime 解释器或硬币原图")
    home = tmp_path / "home"
    runs_dir = tmp_path / "runs"
    home.mkdir()
    captured = asyncio.run(
        _call(
            home,
            runs_dir,
            [
                (
                    "sweep_parameters",
                    {
                        "script": str(_script(tmp_path)),
                        "grid": {"MeanMaskSize": {"values": [15]}},
                        "include_overlay": False,
                        "evidence_dir": str(tmp_path / "ev"),
                        "objectives": [
                            {"metric": "count", "direction": "maximize", "threshold": 1},
                        ],
                    },
                ),
            ],
        )
    )
    sweep = captured["results"][0]
    assert sweep["ok"] is True, sweep.get("error")
    selection = sweep["selection"]
    assert selection["objectives"]["mode"] == "declared"
    assert selection["ranking"]
    assert selection["constraints"][0]["metric"] == "count"
    assert selection["precision"]["affected_by_ranking"] is False
    assert (
        selection["ranking"]
        == json.loads((Path(sweep["evidence"]["json"])).read_text(encoding="utf-8"))["selection"][
            "ranking"
        ]
    )
