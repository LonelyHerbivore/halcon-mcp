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
    # 与 M12 真实用例同源的硬币脚本：读取显式输入图（绝对路径）并产出四个角色
    # 变量；两个字面量常量可由 sweep 网格覆盖，用来得到多个不同的真实测量。
    write_source(
        script,
        render_program(
            statements=(
                f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
                "MeanMaskSize := 51",
                "MinCircularity := 0.70",
                "mean_image (Image, MeanImage, MeanMaskSize, MeanMaskSize)",
                "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
                "closing_circle (RegionDyn, RegionClosed, 2.0)",
                "fill_up (RegionClosed, RegionFilled)",
                "opening_circle (RegionFilled, RegionOpened, 1.0)",
                "connection (RegionOpened, ConnectedRegions)",
                "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], "
                "'and', [900,MinCircularity], [1800,1.0])",
                "count_obj (SelectedRegions, CoinCount)",
                "area_center (SelectedRegions, Area, Row, Column)",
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


def test_stdio_compare_objectives_rank_real_measurements(tmp_path: Path) -> None:
    """真实 stdio：sweep 产出多个真实 run，公开 compare_runs 目标排序与 sweep 一致，
    省略 objectives 时 legacy 口径按 rank_key 披露最优 run。"""
    if not RUNTIME_PYTHON.is_file() or not COIN_IMAGE.is_file():
        pytest.skip("缺少 Runtime 解释器或硬币原图")
    home = tmp_path / "home"
    runs_dir = tmp_path / "runs"
    home.mkdir()
    sweep_args = {
        "script": str(_script(tmp_path)),
        # 两个常量各自改变真实测量（count 16/14、area_mean 不同）。
        "grid": {
            "MeanMaskSize": {"values": [21, 11, 31]},
            "MinCircularity": {"values": [0.70]},
        },
        "include_overlay": False,
        "evidence_dir": str(tmp_path / "ev"),
    }
    declared_objectives = [
        {"metric": "count", "direction": "maximize", "threshold": 15},
        {"metric": "area_mean", "direction": "minimize", "threshold": None},
    ]
    captured = asyncio.run(
        _call(
            home,
            runs_dir,
            [("sweep_parameters", {**sweep_args, "objectives": declared_objectives})],
        )
    )
    sweep = captured["results"][0]
    assert sweep["ok"] is True, sweep.get("error")
    selection = sweep["selection"]
    assert selection["objectives"]["mode"] == "declared"
    assert len(selection["ranking"]) >= 3, sweep
    assert selection["constraints"][0]["metric"] == "count"
    assert selection["precision"]["affected_by_ranking"] is False
    on_disk = json.loads(Path(sweep["evidence"]["json"]).read_text(encoding="utf-8"))
    assert selection["ranking"] == on_disk["selection"]["ranking"]
    # 真实测量不是全同：至少出现两种 count，排序才有可观察差异。
    counts_by_index = {
        entry["candidate_index"]: entry["count"] for entry in sweep["entries"]
    }
    assert len(set(counts_by_index.values())) >= 2, counts_by_index

    run_ids = [entry["run_id"] for entry in sweep["entries"] if entry.get("run_id")]
    assert len(run_ids) >= 3
    candidate_run_id = {
        entry["candidate_index"]: entry["run_id"] for entry in sweep["entries"]
    }
    # 公开 compare_runs：同一批真实 run，声明目标与省略目标（legacy）各一次。
    captured = asyncio.run(
        _call(
            home,
            runs_dir,
            [
                (
                    "compare_runs",
                    {
                        "run_ids": run_ids,
                        "objectives": declared_objectives,
                        "include_overlay": False,
                    },
                ),
                ("compare_runs", {"run_ids": run_ids, "include_overlay": False}),
            ],
        )
    )
    compared = captured["results"][0]
    assert compared["ok"] is True, compared.get("error")
    compare_selection = compared["selection"]
    assert compare_selection["objectives"]["mode"] == "declared"
    assert compare_selection["stable_index"] == run_ids
    # 每个排名项的 index 就是它在调用方 run_ids 中的位置，run_id 对得上。
    for item in compare_selection["ranking"]:
        assert item["run_id"] == run_ids[item["index"] - 1]
    # 两入口同一测量、同一给定清单：排名（按 run_id 展开）必须逐项一致。
    # sweep 的排名项只有候选序号，这里按 entries[].candidate_index 换成 run_id。
    sweep_order = [
        candidate_run_id[item["index"]] for item in selection["ranking"] if item["valid"]
    ]
    assert [item["run_id"] for item in compare_selection["ranking"]] == sweep_order
    assert compare_selection["best_run_id"] == selection["best"]["run_id"]
    assert compare_selection["precision"]["affected_by_ranking"] is False

    legacy = captured["results"][1]
    assert legacy["ok"] is True, legacy.get("error")
    assert legacy["selection"]["objectives"]["mode"] == "legacy"
    assert legacy["selection"]["ranking"] == []
    # legacy 的 best 仍是既有 rank_key 口径，与声明目标互不改写。
    legacy_block = legacy["selection"]["legacy"]
    assert legacy_block["basis"] == "rank_key"
    assert legacy_block["best"]["run_id"] in run_ids
    assert legacy["summary"]["selection_basis"] in ("exploration", "golden", "unverified")
