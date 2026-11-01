"""#34 latest-integration 独立 stdio 验收：真实 runtime serve + run_hdevelop(observe=...)。

典型调用（临时产物落在 worktree 的 tmp/i34-latest-stdio/，不写 docs/）：

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe \
      docs/runtime-acceptance/M13-observe-latest-stdio-evidence.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PYTHON = Path(r"D:\Halcon MCP\.venv-runtime\Scripts\python.exe")
COIN_IMAGE = Path(r"D:\Halcon MCP\halcon test\test img.png")
# 临时产物一律落在 worktree 的 tmp/ 下（gitignored），不写进受控的 docs/。
WORK = ROOT / "tmp" / "i34-latest-stdio"

sys.path.insert(0, str(ROOT / "src"))
from halcon_mcp.writers.hdevelop import render_program, write_source  # noqa: E402

STATEMENTS = (
    f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
    "mean_image (Image, MeanImage, 51, 51)",
    "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
    "closing_circle (RegionDyn, RegionClosed, 2.0)",
    "fill_up (RegionClosed, RegionFilled)",
    "opening_circle (RegionFilled, RegionOpened, 1.0)",
    "connection (RegionOpened, ConnectedRegions)",
    "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], "
    "'and', [900, 0.70], [1800, 1.0])",
    "gen_contour_region_xld (SelectedRegions, CoinsXld, 'border')",
    "count_obj (SelectedRegions, CoinCount)",
    "area_center (SelectedRegions, Area, Row, Column)",
)

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_of(result) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def env() -> dict[str, str]:
    e = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT / "src")}
    e["HALCON_MCP_RUNTIME_PYTHON"] = str(RUNTIME_PYTHON)
    return e


async def main() -> int:
    home = WORK / "home"
    runs = WORK / "runs"
    WORK.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    script = WORK / "detect_coins.hdev"
    write_source(script, render_program(statements=STATEMENTS), overwrite=True)
    script_sha, image_sha = sha(script), sha(COIN_IMAGE)
    runs_before = len(list(runs.iterdir())) if runs.is_dir() else 0

    args = [
        "-m", "halcon_mcp.cli.main", "--home", str(home), "runtime", "serve",
        "--allow-root", str(ROOT), "--runs-dir", str(runs),
        "--runtime-python", str(RUNTIME_PYTHON),
    ]
    params = StdioServerParameters(
        command=sys.executable, args=args, env=env(), cwd=str(ROOT)
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        names = sorted(t.name for t in listed.tools)
        schema = next(t.input_schema for t in listed.tools if t.name == "run_hdevelop")
        check("工具数仍为 12（observe 是参数不是新工具）", len(names) == 12, f"{len(names)}: {names}")
        check("run_hdevelop schema 含可选 observe", "observe" in schema["properties"],
              str(sorted(schema["properties"])))
        check("observe 不在 required 中", "observe" not in schema.get("required", []),
              str(schema.get("required")))

        # 1. 正常路径：一次调用拿 16 枚统计 + 真图
        res = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "outputs": ["CoinCount", "Area"],
            "observe": {
                "image": "Image", "regions": "SelectedRegions",
                "metrics": ["count", "area", "center"],
                "preview": True, "viewport_width": 300, "viewport_height": 300,
            },
        })
        kinds = [block.type for block in res.content]
        check("响应含 text + image", kinds == ["text", "image"], str(kinds))
        imgs = [b for b in res.content if b.type == "image"]
        if imgs:
            check("图片是 PNG", imgs[0].mime_type == "image/png",
                  f"{imgs[0].mime_type} base64={len(imgs[0].data)}")
        payload = json.loads(text_of(res))
        obs = payload.get("observation") or {}
        check("执行 ok", payload.get("ok") is True and payload.get("status") == "ok",
              str(payload.get("failure")))
        check("observation=ok 且四项成功", obs.get("status") == "ok", str(obs.get("errors")))
        regions = (obs.get("results") or {}).get("regions") or {}
        check("Region 数量 = 16", regions.get("count") == 16, str(regions.get("count")))
        areas = [o["area"] for o in regions.get("objects", [])]
        check("面积与同 run 的 Area 逐项一致",
              areas == (payload.get("variables") or {}).get("Area", {}).get("items"),
              f"{len(areas)} items")
        check("acceptance=not_evaluated", obs.get("acceptance") == "not_evaluated")
        check("单次执行 hdevelop_runs=1",
              (obs.get("single_execution") or {}).get("hdevelop_runs") == 1)
        check("observation.run_id 与 run 一致", obs.get("run_id") == payload.get("run_id"))
        check("worker_epoch 已披露", isinstance(obs.get("worker_epoch"), str),
              str(obs.get("worker_epoch")))
        preview = (obs.get("results") or {}).get("preview") or {}
        check("预览 ok 且为诊断图",
              preview.get("ok") is True and preview.get("diagnostic") is True,
              str(preview.get("error")))
        display = preview.get("display") or {}
        check("预览 fidelity=exact_native_1to1 且 300x300",
              display.get("fidelity") == "exact_native_1to1"
              and display.get("width") == 300 and display.get("height") == 300,
              f"{display.get('fidelity')} {display.get('width')}x{display.get('height')}")
        layers = {e["layer"]: e for e in display.get("layers", [])}
        check("regions 图层画出 16 个对象", (layers.get("regions") or {}).get("objects") == 16,
              str((layers.get("regions") or {}).get("objects")))
        timing = obs.get("timing") or {}
        check("耗时分离披露",
              all(k in timing for k in ("execution_ms", "observation_ms", "preview_ms")),
              str(sorted(timing)))
        check("源脚本与图片指纹不变", sha(script) == script_sha and sha(COIN_IMAGE) == image_sha)
        runs_after = len(list(runs.iterdir()))
        check("一次 observe 只产生 1 个 run", runs_after == runs_before + 1,
              f"{runs_before} -> {runs_after}")

        # 2. 旧版兼容：省略 observe
        legacy = await session.call_tool("run_hdevelop", {
            "path": str(script), "outputs": ["CoinCount"], "capture_iconic": ["Image"],
        })
        legacy_kinds = [b.type for b in legacy.content]
        legacy_payload = json.loads(text_of(legacy))
        check("省略 observe 仅返回 text", legacy_kinds == ["text"], str(legacy_kinds))
        check("省略 observe 无 observation/capture_plan",
              "observation" not in legacy_payload and "capture_plan" not in legacy_payload)
        check("省略 observe 仍正常执行", legacy_payload.get("ok") is True
              and legacy_payload["variables"]["CoinCount"]["items"] == [16])

        # 3. 非法 observe：执行前拒绝
        bad = await session.call_tool("run_hdevelop", {
            "path": str(script), "observe": {"bogus": 1},
        })
        bad_payload = json.loads(text_of(bad))
        check("非法 observe 被拒且 ok=false", bad_payload.get("ok") is False,
              str(bad_payload.get("error")))
        check("非法 observe 不产生 run 目录",
              len(list(runs.iterdir())) == runs_after + 1,
              f"{len(list(runs.iterdir()))} (legacy 新增 1)")

        # 4. 缺变量：observation 失败但执行仍 ok
        missing = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"regions": "NoSuchRegion", "metrics": ["count"]},
        })
        miss_payload = json.loads(text_of(missing))
        check("缺变量时执行仍 ok", miss_payload.get("ok") is True)
        check("缺变量时 observation=failed",
              (miss_payload.get("observation") or {}).get("status") == "failed",
              str((miss_payload.get("observation") or {}).get("errors")))
        check("缺变量响应不含图片",
              [b.type for b in missing.content] == ["text"])

        # 5. 错误指标：执行前拒绝
        bad_metric = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"regions": "SelectedRegions", "metrics": ["nonsense"]},
        })
        bm = json.loads(text_of(bad_metric))
        check("未知指标执行前拒绝",
              bm.get("ok") is False
              and (bm.get("error") or {}).get("kind") == "unsupported_metric",
              str(bm.get("error")))

        # 6. XLD 观察
        xld = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"xld": "CoinsXld", "metrics": ["count", "length"]},
        })
        xp = json.loads(text_of(xld))
        xld_res = ((xp.get("observation") or {}).get("results") or {}).get("xld") or {}
        check("XLD 一次调用可取统计", xld_res.get("count") == 16, str(xld_res.get("count")))

        # 7. Region×Image 灰度统计
        stats = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"image": "Image", "regions": "SelectedRegions",
                        "region_stats": ["mean", "stddev"]},
        })
        sp = json.loads(text_of(stats))
        st = ((sp.get("observation") or {}).get("results") or {}).get("region_stats") or {}
        check("Region×Image 灰度统计按契约",
              st.get("region_count") == 16 and st.get("domain_policy") == "intersection",
              f"{st.get('region_count')} {st.get('domain_policy')}")

    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} PASS / {len(failed)} FAIL")
    if failed:
        print("FAILED:", failed)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
