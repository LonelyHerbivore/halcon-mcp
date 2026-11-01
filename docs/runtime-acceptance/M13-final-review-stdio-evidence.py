"""#34 独立复审 E2E：真实 runtime serve + 真实 HALCON 24.11。

本脚本由独立 Reviewer 自行编写，不复用开发者/集成 worker 的断言与结论。
临时产物全部落在 worktree 的 tmp/i34-final-review/（gitignored）。

用法：
    PYTHONPATH="D:/Halcon MCP/.venv-runtime/Lib/site-packages;src" \
      "D:/Halcon MCP/.venv/Scripts/python.exe" tmp/i34-final-review/review_e2e.py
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
WORK = ROOT / "tmp" / "i34-final-review" / "e2e"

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

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_of(result) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def env() -> dict[str, str]:
    e = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(ROOT / "src"),
        "HALCON_MCP_RUNTIME_PYTHON": str(RUNTIME_PYTHON),
    }
    return e


async def main() -> int:
    home = WORK / "home"
    runs = WORK / "runs"
    for d in (home, runs):
        d.mkdir(parents=True, exist_ok=True)
    script = WORK / "detect_coins.hdev"
    write_source(script, render_program(statements=STATEMENTS), overwrite=True)
    script_sha, image_sha = sha(script), sha(COIN_IMAGE)
    runs_before = len(list(runs.iterdir()))

    args = [
        "-m", "halcon_mcp.cli.main", "--home", str(home), "runtime", "serve",
        "--allow-root", str(ROOT), "--runs-dir", str(runs),
        "--runtime-python", str(RUNTIME_PYTHON),
    ]
    params = StdioServerParameters(command=sys.executable, args=args, env=env(), cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {t.name: t for t in (await session.list_tools()).tools}
        names = sorted(tools)
        check("工具集仍是 12 个（observe 是参数）", len(names) == 12, str(names))
        schema = tools["run_hdevelop"].input_schema
        check("run_hdevelop 含可选 observe", "observe" in schema.get("properties", {}),
              str(sorted(schema.get("properties", {}))))
        check("required 仍只有 path", schema.get("required") == ["path"],
              str(schema.get("required")))

        # --- 1. 正常路径：一次执行拿统计 + XLD + 灰度 + 预览图 ---
        res = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "outputs": ["CoinCount", "Area"],
            "observe": {
                "image": "Image",
                "regions": "SelectedRegions",
                "xld": "CoinsXld",
                "metrics": ["count", "area", "center"],
                "region_stats": ["mean", "min", "max"],
                "preview": True,
                "viewport_width": 300,
                "viewport_height": 300,
            },
        })
        kinds = [b.type for b in res.content]
        check("响应内容块 = text + image", kinds == ["text", "image"], str(kinds))
        imgs = [b for b in res.content if b.type == "image"]
        if imgs:
            check("图片为 image/png 且非空", imgs[0].mime_type == "image/png" and len(imgs[0].data) > 1000,
                  f"{imgs[0].mime_type} base64len={len(imgs[0].data)}")
        payload = json.loads(text_of(res))
        check("执行 ok/status=ok", payload.get("ok") is True and payload.get("status") == "ok",
              str(payload.get("failure")))
        obs = payload.get("observation") or {}
        check("observation.status=ok", obs.get("status") == "ok", str(obs.get("errors")))
        check("acceptance=not_evaluated", obs.get("acceptance") == "not_evaluated",
              str(obs.get("acceptance")))
        check("single_execution.hdevelop_runs=1",
              (obs.get("single_execution") or {}).get("hdevelop_runs") == 1,
              str(obs.get("single_execution")))
        check("observation.run_id 与 run 一致", obs.get("run_id") == payload.get("run_id"),
              f"{obs.get('run_id')} vs {payload.get('run_id')}")

        regions = (obs.get("results") or {}).get("regions") or {}
        check("Region count = 16", regions.get("count") == 16, str(regions.get("count")))
        areas = [o["area"] for o in regions.get("objects", [])]
        check("面积与同 run 的 Area 逐项一致", areas == payload["variables"]["Area"]["items"],
              f"{len(areas)} items")
        xld = (obs.get("results") or {}).get("xld") or {}
        check("XLD 统计可用", xld.get("ok") is True and xld.get("count") == 16, str(xld.get("count")))
        stats = (obs.get("results") or {}).get("region_stats") or {}
        check("Region×Image 灰度统计可用",
              stats.get("ok") is True and len(stats.get("items") or []) == 16,
              f"{len(stats.get('items') or [])} items")
        preview = (obs.get("results") or {}).get("preview") or {}
        display = preview.get("display") or {}
        check("预览 exact_native_1to1 300x300",
              display.get("fidelity") == "exact_native_1to1"
              and display.get("width") == 300 and display.get("height") == 300,
              f"{display.get('fidelity')} {display.get('width')}x{display.get('height')}")
        check("预览 diagnostic=True", preview.get("diagnostic") is True, str(preview.get("diagnostic")))
        timing = obs.get("timing") or {}
        check("timing 分离披露 execution/observation/preview",
              all(k in timing for k in ("execution_ms", "observation_ms", "preview_ms")),
              str(sorted(timing)))
        plan = payload.get("capture_plan") or {}
        check("capture_plan 披露 from_observe", plan.get("from_observe") == ["Image", "SelectedRegions", "CoinsXld"],
              str(plan.get("from_observe")))

        # --- 2. 只执行一次：run 目录只 +1 ---
        runs_after = len(list(runs.iterdir()))
        check("一次 observe 只产生 1 个 run", runs_after - runs_before == 1,
              f"{runs_before} -> {runs_after}")
        check("源脚本与图片指纹不变", sha(script) == script_sha and sha(COIN_IMAGE) == image_sha)

        # --- 3. 旧接口：省略 observe ---
        legacy = await session.call_tool("run_hdevelop", {
            "path": str(script), "outputs": ["CoinCount"],
        })
        lkinds = [b.type for b in legacy.content]
        lpayload = json.loads(text_of(legacy))
        check("省略 observe 仅 text", lkinds == ["text"], str(lkinds))
        check("省略 observe 无 observation/capture_plan",
              "observation" not in lpayload and "capture_plan" not in lpayload)
        check("省略 observe 仍正常执行",
              lpayload.get("variables", {}).get("CoinCount", {}).get("items") == [16],
              str(lpayload.get("variables", {}).get("CoinCount")))

        # --- 4. 执行前拒绝 ---
        before_bad = len(list(runs.iterdir()))
        bad = await session.call_tool("run_hdevelop", {
            "path": str(script), "observe": {"regions": "SelectedRegions", "bogus": 1},
        })
        bpayload = json.loads(text_of(bad))
        check("非法 observe 被拒（invalid_request）",
              bpayload.get("ok") is False
              and (bpayload.get("error") or {}).get("kind") == "invalid_request",
              str(bpayload.get("error")))
        check("非法 observe 不产生 run 目录", len(list(runs.iterdir())) == before_bad,
              f"{before_bad} -> {len(list(runs.iterdir()))}")

        # --- 5. 未知指标 ---
        badm = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"regions": "SelectedRegions", "metrics": ["nonsense"]},
        })
        mb = json.loads(text_of(badm))
        check("未知指标 → unsupported_metric",
              (mb.get("error") or {}).get("kind") == "unsupported_metric",
              str(mb.get("error")))

        # --- 6. 缺变量：执行 ok / observation failed / 无图片 ---
        missing = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {"regions": "NoSuchRegion", "metrics": ["count"]},
        })
        mkinds = [b.type for b in missing.content]
        mp = json.loads(text_of(missing))
        check("缺变量：执行仍 ok", mp.get("ok") is True, str(mp.get("failure")))
        check("缺变量：observation=failed",
              (mp.get("observation") or {}).get("status") == "failed",
              str((mp.get("observation") or {}).get("status")))
        check("缺变量：响应不含图片", mkinds == ["text"], str(mkinds))

        # --- 7. image-only（只给 image，无任何观察动作）---
        img_only = await session.call_tool("run_hdevelop", {
            "path": str(script), "observe": {"image": "Image"},
        })
        iop = json.loads(text_of(img_only))
        iobs = iop.get("observation") or {}
        print(f"[INFO] image-only observe → status={iobs.get('status')!r} "
              f"requested={sorted((iobs.get('requested') or {}).items())} "
              f"results={sorted((iobs.get('results') or {}))} "
              f"succeeded={iobs.get('succeeded')} failed={iobs.get('failed')}", flush=True)
        check("image-only：执行 ok 且不报错", iop.get("ok") is True and not iobs.get("errors"),
              str(iobs.get("errors")))
        check("image-only：observation 没有伪造统计结果", not (iobs.get("results") or {}),
              str(sorted((iobs.get("results") or {}))))

        # --- 8. 预览失败但统计成功 → partial ---
        partial = await session.call_tool("run_hdevelop", {
            "path": str(script),
            "observe": {
                "image": "Image", "regions": "SelectedRegions",
                "metrics": ["count"], "preview": True,
                "viewport_width": 16, "viewport_height": 16,
            },
        })
        pp = json.loads(text_of(partial))
        pobs = pp.get("observation") or {}
        print(f"[INFO] 16x16 预览 → observation.status={pobs.get('status')!r} "
              f"succeeded={pobs.get('succeeded')} failed={pobs.get('failed')} "
              f"errors={[e.get('item') for e in (pobs.get('errors') or [])]}", flush=True)
        check("小视口下统计项仍成功", "regions" in (pobs.get("succeeded") or []),
              str(pobs.get("succeeded")))

    print()
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)} PASS / {len(failed)} FAIL")
    for name in failed:
        print(f"  FAILED: {name}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
