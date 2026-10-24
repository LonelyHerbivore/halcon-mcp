#!/usr/bin/env python
"""M12 端到端验证：真实指标驱动的自动参数迭代（sweep_parameters / compare_runs）。

必须在装了官方绑定的 Runtime 环境里跑::

    .venv-runtime/Scripts/python.exe scripts/e2e_m12_experiment.py --workdir tmp/m12-e2e

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED，并写 JSON 证据；缺 HALCON 时
记 SKIP 并以退出码 0 结束（不伪造 PASS），断言失败时退出码 1。

覆盖：

- T12-1 DynOffset=12（5 枚）→ 预算内找到 3–7 且 16 枚、与独立 Golden 一一对应；
- T12-2 粘连/拆分/位移/假阳性四类扰动使数量仍为 16，compare_runs 必须拒绝；
- T12-3 重复输入可复现；超时/失败/取消后历史保留、Worker 可恢复；
- T12-4 原图与脚本 SHA-256 不变，叠加图是独立副本、不参与判定；
- M12-CLI 三个子命令（golden / sweep / compare）在真实环境可运行。

独立 Golden 由 ``build_golden`` 的独立管线生成；本脚本**不**把它标成
``verified``，因此精度判定只会显示 ``exploration``——「Golden 是否已人工审核」
是独立验收方的事，见 ``docs/runtime-acceptance/M12-development.md`` §7.1。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime import contract  # noqa: E402
from halcon_mcp.runtime import experiment_contract as ec  # noqa: E402
from halcon_mcp.runtime import sweep as sweep_mod  # noqa: E402
from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402
from halcon_mcp.runtime.contract import RunRequest, SampleSpec  # noqa: E402
from halcon_mcp.runtime.controller import (  # noqa: E402
    RuntimeController,
    RuntimeWorkerConfig,
    find_worker_python,
)
from halcon_mcp.writers.hdevelop import render_program  # noqa: E402

DEFAULT_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
DEFAULT_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_COUNT = 16

_results: list[dict[str, Any]] = []


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def record(name: str, ok: bool, detail: str, **evidence: Any) -> bool:
    status = "PASS" if ok else "FAIL"
    _results.append({"name": name, "status": status, "detail": detail, "evidence": evidence})
    print(f"[{status}] {name} — {detail}")
    return ok


def skip(name: str, detail: str) -> None:
    _results.append({"name": name, "status": "SKIP", "detail": detail, "evidence": {}})
    print(f"[SKIP] {name} — {detail}")


def unverified(name: str, detail: str) -> None:
    _results.append({"name": name, "status": "UNVERIFIED", "detail": detail, "evidence": {}})
    print(f"[UNVERIFIED] {name} — {detail}")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


PIPELINE = (
    "read_image (Image, '{image}')",
    "mean_image (Image, MeanImage, 51, 51)",
    "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
    "closing_circle (RegionDyn, RegionClosed, 2.0)",
    "fill_up (RegionClosed, RegionFilled)",
    "opening_circle (RegionFilled, RegionOpened, 1.0)",
    "connection (RegionOpened, ConnectedRegions)",
    "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], "
    "'and', [900,0.70], [1800,1.0])",
)

# 四类扰动都保持 16 个对象；构造全部用真实 HALCON 算子。
PERTURBATIONS: dict[str, tuple[str, ...]] = {
    "split_plus_missed": (
        "select_obj (SelectedRegions, Coin1, 1)",
        "smallest_rectangle1 (Coin1, R1, C1, R2, C2)",
        "MidCol := (C1 + C2) / 2",
        "gen_rectangle1 (Cut, R1, MidCol, R2, MidCol)",
        "difference (Coin1, Cut, Coin1Parts)",
        "connection (Coin1Parts, Halves)",
        "select_obj (SelectedRegions, Rest, [2,3,4,5,6,7,8,9,10,11,12,13,14,15])",
        "concat_obj (Rest, Halves, SelectedRegions)",
    ),
    "merged_plus_false_positive": (
        "select_obj (SelectedRegions, Coin1, 1)",
        "select_obj (SelectedRegions, Coin2, 2)",
        "union2 (Coin1, Coin2, Merged)",
        "select_obj (SelectedRegions, Rest, [3,4,5,6,7,8,9,10,11,12,13,14,15,16])",
        "gen_circle (Blob, 20.0, 20.0, 9.0)",
        "concat_obj (Rest, Merged, Tmp)",
        "concat_obj (Tmp, Blob, SelectedRegions)",
    ),
    "shifted": (
        "select_obj (SelectedRegions, Coin1, 1)",
        "move_region (Coin1, Moved, 8, 8)",
        "select_obj (SelectedRegions, Rest, [2,3,4,5,6,7,8,9,10,11,12,13,14,15,16])",
        "concat_obj (Rest, Moved, SelectedRegions)",
    ),
    "missed_plus_false_positive": (
        "select_obj (SelectedRegions, Rest, [2,3,4,5,6,7,8,9,10,11,12,13,14,15,16])",
        "gen_circle (Blob, 15.0, 285.0, 8.0)",
        "concat_obj (Rest, Blob, SelectedRegions)",
    ),
}


def _write_perturbed(workdir: Path, name: str) -> Path:
    statements = [line.format(image=DEFAULT_IMAGE.as_posix()) for line in PIPELINE]
    statements.extend(PERTURBATIONS[name])
    statements.extend(
        (
            "count_obj (SelectedRegions, CoinCount)",
            "area_center (SelectedRegions, Area, Row, Column)",
        )
    )
    path = workdir / f"e2e_m12_{name}.hdev"
    path.write_text(render_program(statements=tuple(statements)), encoding="utf-8", newline="\n")
    return path


class _CancelAfter:
    """跑满 N 个候选后置位 cancel_event，模拟调用方取消。"""

    def __init__(self, inner: Any, event: threading.Event, limit: int) -> None:
        self.inner, self.event, self.limit, self.calls = inner, event, limit, 0

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.calls += 1
        if self.calls > self.limit:
            self.event.set()
            raise AssertionError("取消后不应继续执行候选")
        result = self.inner.run(request, cancel_event=cancel_event)
        if self.calls >= self.limit:
            self.event.set()
        return result

    def experiment(self, action: str, payload: Any, **kwargs: Any) -> dict[str, Any]:
        return self.inner.experiment(action, payload, **kwargs)


# ---------------------------------------------------------------------------
# T12-1
# ---------------------------------------------------------------------------


def check_t12_1(
    ctl: RuntimeController,
    ctx: runtime_tools.RuntimeToolContext,
    workdir: Path,
    golden: ec.Golden,
    golden_file: Path,
) -> dict[str, Any] | None:
    baseline = ctl.run(
        RunRequest(
            script=DEFAULT_SCRIPT,
            constants={"DynOffset": 12},
            outputs=("CoinCount",),
            sample=SampleSpec(limit=4, mode="items"),
        )
    )
    if not record(
        "T12-1a 基线 DynOffset=12 检出 5 枚",
        baseline["status"] == contract.STATUS_OK
        and baseline["variables"]["CoinCount"]["items"] == [5]
        and baseline["source_unchanged"] is True,
        f"status={baseline['status']} count={baseline['variables']['CoinCount']['items']}",
        run_id=baseline["run_id"],
    ):
        return None

    result = runtime_tools.sweep_parameters(
        ctx,
        str(DEFAULT_SCRIPT),
        {"DynOffset": {"values": [12, 11, 10, 9, 8, 7, 6, 5, 4, 3]}},
        golden_path=str(golden_file),
        input_paths=[str(DEFAULT_IMAGE)],
        max_runs=10,
        max_seconds=120.0,
        timeout_seconds=60.0,
        stop_on_pass=True,
        evidence_dir=str(workdir / "sweep"),
        name="t12-1",
    )
    if not record(
        "T12-1b sweep 真实执行并落盘证据",
        result.get("ok") is True and result["candidates_run"] >= 1,
        f"runs={result.get('candidates_run')}/{result.get('candidates_total')} "
        f"stop={result.get('stop_reason')}",
        evidence=result.get("evidence"),
    ):
        return None

    first = result["entries"][0]
    record(
        "T12-1c 起点候选（5 枚）判 geometry_failed 而非按数量放行",
        first["parameters"] == {"DynOffset": 12}
        and first["count"] == 5
        and first["verdict"] == ec.VERDICT_GEOMETRY_FAILED,
        f"params={first['parameters']} count={first['count']} verdict={first['verdict']}",
        reason=first["verdict_reason"],
    )
    best = result["selection"]["best"]
    geometry = (best or {}).get("geometry") or {}
    record(
        "T12-1d 预算内找到 DynOffset∈[3,7]、16 枚、与 Golden 一一对应",
        best is not None
        and 3 <= int(best["parameters"]["DynOffset"]) <= 7
        and best["count"] == EXPECTED_COUNT
        and best["verdict"] == ec.VERDICT_PASS
        and (geometry.get("counts") or {}).get("matched") == EXPECTED_COUNT
        and geometry.get("error_count") == 0,
        f"params={best['parameters'] if best else None} count={(best or {}).get('count')} "
        f"matched={(geometry.get('counts') or {}).get('matched')} "
        f"min_iou={geometry.get('min_iou')}",
        run_id=(best or {}).get("run_id"),
    )
    record(
        "T12-1e 每次候选都有真实 run 证据（run.json + shapes.json）",
        all(
            (Path(entry["run_dir"]) / "run.json").is_file()
            and (entry["status"] != "ok" or (Path(entry["run_dir"]) / "shapes.json").is_file())
            for entry in result["entries"]
        ),
        f"entries={len(result['entries'])}",
    )
    record(
        "T12-1f 无 Golden 时只给探索结论，不声称最优",
        _exploration_check(ctx, workdir),
        "basis 必须为 exploration 且注明不构成精度验收",
    )
    return result


def _exploration_check(ctx: runtime_tools.RuntimeToolContext, workdir: Path) -> bool:
    result = runtime_tools.sweep_parameters(
        ctx,
        str(DEFAULT_SCRIPT),
        {"DynOffset": {"values": [12, 5]}},
        max_runs=2,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(workdir / "explore"),
        name="explore",
    )
    return (
        result.get("ok") is True
        and result["selection"]["basis"] == "exploration"
        and "不构成精度验收" in result["selection"]["note"]
        and all(entry["verdict"] == "not_evaluated" for entry in result["entries"])
    )


# ---------------------------------------------------------------------------
# T12-2
# ---------------------------------------------------------------------------


def check_t12_2(
    ctl: RuntimeController,
    ctx: runtime_tools.RuntimeToolContext,
    workdir: Path,
    golden_file: Path,
) -> None:
    good = ctl.run(
        RunRequest(
            script=DEFAULT_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("SelectedRegions", "Image"),
        )
    )
    if not record(
        "T12-2a 正常脚本（DynOffset=5）基线 16 枚且可作对照",
        good["status"] == contract.STATUS_OK
        and good["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT],
        f"count={good['variables']['CoinCount']['items']}",
        run_id=good["run_id"],
    ):
        return

    for name in PERTURBATIONS:
        script = _write_perturbed(workdir, name)
        run = ctl.run(
            RunRequest(
                script=script,
                outputs=("CoinCount", "Area", "Row", "Column"),
                sample=SampleSpec(limit=32, mode="items"),
                capture_iconic=("SelectedRegions", "Image"),
            )
        )
        count = (run.get("variables") or {}).get("CoinCount", {}).get("items")
        if run["status"] != contract.STATUS_OK or count != [EXPECTED_COUNT]:
            record(
                f"T12-2[{name}] 扰动脚本执行且数量仍为 16",
                False,
                f"status={run['status']} count={count} failure={run.get('failure')}",
            )
            continue
        compared = runtime_tools.compare_runs(
            ctx,
            [good["run_id"], run["run_id"]],
            golden_path=str(golden_file),
            evidence_dir=str(workdir / "compare"),
        )
        verdicts = {entry["run_id"]: entry for entry in (compared.get("verdicts") or [])}
        broken = verdicts.get(run["run_id"]) or {}
        geometry = broken.get("geometry") or {}
        counts = geometry.get("counts") or {}
        trapped = any(
            item.get("run_id") == run["run_id"] for item in compared.get("count_only_trap") or []
        )
        record(
            f"T12-2[{name}] 数量 16 但被判 geometry_failed 且列入 count_only_trap",
            compared.get("ok") is True
            and broken.get("verdict") == ec.VERDICT_GEOMETRY_FAILED
            and broken.get("count_matches") is True
            and geometry.get("error_count", 0) >= 1
            and trapped,
            f"verdict={broken.get('verdict')} count={broken.get('count')} "
            f"counts={counts} trap={trapped}",
            run_id=run["run_id"],
            reason=broken.get("reason"),
        )
        record(
            f"T12-2[{name}] 对照 run 仍判 pass（拒绝只针对错误结构）",
            (verdicts.get(good["run_id"]) or {}).get("verdict") == ec.VERDICT_PASS,
            f"good_verdict={(verdicts.get(good['run_id']) or {}).get('verdict')}",
        )


# ---------------------------------------------------------------------------
# T12-3
# ---------------------------------------------------------------------------


def check_t12_3(
    ctl: RuntimeController,
    ctx: runtime_tools.RuntimeToolContext,
    workdir: Path,
    golden: ec.Golden,
) -> None:
    payloads: list[list[dict[str, Any]]] = []
    for _ in range(2):
        run = ctl.run(
            RunRequest(
                script=DEFAULT_SCRIPT,
                constants={"DynOffset": 5},
                outputs=("CoinCount", "Area", "Row", "Column"),
                sample=SampleSpec(limit=32, mode="items"),
                capture_iconic=("SelectedRegions",),
            )
        )
        shapes = ctl.experiment(
            "shapes", {"object_name": "SelectedRegions"}, run_id=run["run_id"]
        )
        payloads.append(shapes.get("shapes") or [])
    diff = ec.diff_shapes(
        ec.shapes_from_payload(payloads[0]), ec.shapes_from_payload(payloads[1])
    )
    record(
        "T12-3a 相同输入/参数两次运行的几何逐位一致",
        payloads[0] == payloads[1]
        and len(payloads[0]) == EXPECTED_COUNT
        and diff.error_count == 0,
        f"count={len(payloads[0])} diff_error={diff.error_count}",
    )

    looping = workdir / "e2e_m12_looping.hdev"
    looping.write_text(
        render_program(
            statements=("Count := 0", "while (Count >= 0)", "  Count := Count + 1", "endwhile")
        ),
        encoding="utf-8",
        newline="\n",
    )
    timeout_run = ctl.run(RunRequest(script=looping, outputs=("Count",), timeout_seconds=2.0))
    record(
        "T12-3b 超时保留真实状态与 run.json（exit=124）",
        timeout_run["status"] == contract.STATUS_TIMEOUT
        and timeout_run["exit_status"] == 124
        and (Path(timeout_run["run_dir"]) / "run.json").is_file(),
        f"status={timeout_run['status']} exit={timeout_run['exit_status']}",
        run_id=timeout_run["run_id"],
    )
    timeout_sweep = runtime_tools.sweep_parameters(
        ctx,
        str(looping),
        {"Probe": {"values": [1]}},
        max_runs=1,
        timeout_seconds=2.0,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(workdir / "sweep-timeout"),
    )
    entry = (timeout_sweep.get("entries") or [{}])[0]
    record(
        "T12-3c 超时候选仍进表（status=timeout, verdict=not_evaluated）",
        entry.get("status") == "timeout" and entry.get("verdict") == "not_evaluated",
        f"status={entry.get('status')} verdict={entry.get('verdict')}",
    )

    broken = workdir / "e2e_m12_broken.hdev"
    broken.write_text(
        render_program(statements=("no_such_operator (A, B)",)), encoding="utf-8", newline="\n"
    )
    failed_sweep = runtime_tools.sweep_parameters(
        ctx,
        str(broken),
        {"DynOffset": {"values": [5]}},
        max_runs=1,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(workdir / "sweep-failed"),
    )
    failed = (failed_sweep.get("entries") or [{}])[0]
    record(
        "T12-3d 失败候选保留结构化 failure 且不丢历史",
        failed.get("status") == "failed"
        and bool(failed.get("failure"))
        and failed.get("verdict") == "not_evaluated"
        and (Path(str(failed.get("run_dir") or ".")) / "run.json").is_file(),
        f"status={failed.get('status')} failure={failed.get('failure')}",
    )

    event = threading.Event()
    cancel_ctl = _CancelAfter(ctl, event, 1)
    cancelled = sweep_mod.run_sweep(
        cancel_ctl,
        sweep_mod.SweepRequest(
            script=DEFAULT_SCRIPT,
            grid={"DynOffset": {"values": [5, 7, 3]}},
            max_runs=3,
            stop_on_pass=False,
            include_overlay=False,
            evidence_dir=workdir / "sweep-cancel",
        ),
        cancel_event=event,
    )
    record(
        "T12-3e 取消后已完成候选保留、未跑候选标 not_run",
        cancelled["candidates_run"] == 1
        and cancelled["stopped_early"] is True
        and "取消" in (cancelled["stop_reason"] or "")
        and {item["status"] for item in cancelled["candidates_not_run"]} == {"not_run"},
        f"run={cancelled['candidates_run']} "
        f"not_run={len(cancelled['candidates_not_run'])} "
        f"reason={cancelled['stop_reason']}",
    )
    after = ctl.run(
        RunRequest(
            script=DEFAULT_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("CoinCount",),
            sample=SampleSpec(limit=4, mode="items"),
        )
    )
    record(
        "T12-3f 超时/取消后新 Worker 自动恢复并能继续运行",
        after["status"] == contract.STATUS_OK
        and after["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT],
        f"status={after['status']} restarts={(after.get('worker') or {}).get('restarts')}",
    )


# ---------------------------------------------------------------------------
# T12-4
# ---------------------------------------------------------------------------


def check_t12_4(
    ctx: runtime_tools.RuntimeToolContext,
    workdir: Path,
    golden_file: Path,
    verified: ec.Golden,
    script_sha_before: str,
    image_sha_before: str,
) -> None:
    result = runtime_tools.sweep_parameters(
        ctx,
        str(DEFAULT_SCRIPT),
        {"DynOffset": {"values": [12, 5]}},
        golden_path=str(golden_file),
        input_paths=[str(DEFAULT_IMAGE)],
        max_runs=2,
        stop_on_pass=False,
        evidence_dir=str(workdir / "overlay"),
        name="t12-4",
    )
    overlays = [entry.get("overlay") or {} for entry in result.get("entries") or []]
    decoded_ok = True
    try:
        import halcon as ha

        for overlay in overlays:
            path = Path(str(overlay.get("path") or ""))
            if not path.is_file():
                decoded_ok = False
                break
            image = ha.read_image(str(path))
            if int(ha.count_channels(image)[0]) != 3:
                decoded_ok = False
                break
    except Exception:
        decoded_ok = False
    record(
        "T12-4a 叠加图为独立 3 通道 PNG 且可被 HALCON 读回",
        bool(overlays) and all(item.get("path") for item in overlays) and decoded_ok,
        f"count={len(overlays)} colors={(overlays[0] or {}).get('colors') if overlays else None}",
    )
    record(
        "T12-4b 整轮 sweep 记录的 source_integrity.unchanged",
        result["source_integrity"]["unchanged"] is True,
        f"before={result['source_integrity']['before']}",
    )
    record(
        "T12-4c 原脚本与原图哈希在整轮前后逐字节不变",
        _sha(DEFAULT_SCRIPT) == script_sha_before and _sha(DEFAULT_IMAGE) == image_sha_before,
        f"script={script_sha_before[:12]} image={image_sha_before[:12]}",
    )
    record(
        "T12-4d 每次运行都记录了同一输入图 SHA-256（未换图）",
        {entry["image_sha256"] for entry in result["entries"]} == {image_sha_before},
        f"sha_set={sorted({entry['image_sha256'] for entry in result['entries']})}",
    )
    # 「预览转换不当算法数据」要可验证：用落盘的 shapes.json（RLE 游程）离线复算
    # 判定，必须与 sweep 记录的 verdict 逐条相同。若判定曾经依赖渲染像素，
    # 这条复算就对不上。
    recomputed: list[tuple[int, str, str]] = []
    for entry in result["entries"]:
        if entry.get("status") != "ok":
            continue
        shapes_path = Path(str(entry.get("shapes_path") or ""))
        if not shapes_path.is_file():
            recomputed.append((entry["candidate_index"], entry.get("verdict"), "no_shapes"))
            continue
        saved = json.loads(shapes_path.read_text(encoding="utf-8"))
        metrics = ec.RunMetrics(
            status="ok",
            count=entry.get("count"),
            shapes=tuple(ec.shapes_from_payload(saved.get("shapes") or ())),
        )
        offline = ec.evaluate_against_golden(
            metrics,
            verified,
            iou_threshold=result["iou_threshold"],
            center_tolerance=result["center_tolerance"],
        )
        recomputed.append((entry["candidate_index"], entry.get("verdict"), offline.verdict))
    mismatch = [item for item in recomputed if item[1] != item[2]]
    record(
        "T12-4e 判定可仅凭 shapes.json 的游程几何离线复算（不依赖渲染像素）",
        bool(recomputed) and not mismatch,
        f"复算 {len(recomputed)} 条，判定不一致 {len(mismatch)} 条",
        details=mismatch,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def check_cli(workdir: Path, python: Path) -> None:
    """三个子命令在真实环境可运行（与 MCP 工具同一实现）。"""
    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(python), "-m", "halcon_mcp.cli.main", "runtime", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            timeout=300,
        )

    golden_path = workdir / "cli_golden.json"
    completed = run(["golden", str(DEFAULT_IMAGE), "--output", str(golden_path), "--json"])
    ok = completed.returncode == 0 and golden_path.is_file()
    record(
        "M12-CLIa runtime golden 生成候选 Golden",
        ok,
        f"exit={completed.returncode} stderr={(completed.stderr or '').strip()[-160:]}",
    )
    if not ok:
        return
    payload = json.loads(golden_path.read_text(encoding="utf-8"))
    record(
        "M12-CLIb CLI 生成的 Golden 默认 verified=false（不自我认证）",
        payload.get("verified") is False,
        f"verified={payload.get('verified')} count={payload.get('count')}",
    )
    completed = run(
        [
            "sweep",
            str(DEFAULT_SCRIPT),
            "--grid",
            'DynOffset={"values":[12,5]}',
            "--golden",
            str(golden_path),
            "--input",
            str(DEFAULT_IMAGE),
            "--max-runs",
            "2",
            "--no-stop-on-pass",
            "--no-overlay",
            "--evidence-dir",
            str(workdir / "cli-sweep"),
            "--json",
        ]
    )
    record(
        "M12-CLIc runtime sweep（未审核 Golden → exploration）",
        completed.returncode == 0
        and json.loads(completed.stdout or "{}").get("selection", {}).get("basis")
        == "exploration",
        f"exit={completed.returncode} "
        f"stdout={(completed.stdout or '').strip()[:160]}",
    )
    completed = run(["compare", "run_missing_a", "run_missing_b", "--json"])
    record(
        "M12-CLId runtime compare 对不存在的 run 明确拒绝而非假装比较",
        completed.returncode == 1
        and json.loads(completed.stdout or "{}").get("ok") is False,
        f"exit={completed.returncode}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 实验引擎真实 HALCON 端到端验证")
    parser.add_argument("--workdir", type=Path, default=PROJECT_ROOT / "tmp" / "m12-e2e")
    parser.add_argument("--json", type=Path, default=None, help="写 JSON 证据")
    args = parser.parse_args(argv)
    _force_utf8_stdio()
    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        python = find_worker_python(None)
    except Exception as exc:
        skip("T12-0 Runtime 解释器", str(exc))
        _write(args.json, workdir)
        return 0
    record("T12-0 Runtime 解释器", True, f"已找到装了绑定的解释器: {python}")

    script_sha_before = _sha(DEFAULT_SCRIPT)
    image_sha_before = _sha(DEFAULT_IMAGE)
    config = RuntimeWorkerConfig(
        python=python,
        home=workdir / "home",
        runs_dir=workdir / "runs",
        work_dir=workdir / "work",
    )
    ctl = RuntimeController(config)
    ctx = runtime_tools.RuntimeToolContext(controller=ctl, runs_dir=config.resolved_runs_dir())
    try:
        built = runtime_tools.build_golden(
            ctx, str(DEFAULT_IMAGE), output_path=str(workdir / "golden.json")
        )
        if not record(
            "T12-0b 独立管线生成候选 Golden（16 枚）",
            built.get("ok") is True and built.get("count") == EXPECTED_COUNT,
            f"count={built.get('count')} verified={built.get('verified')} "
            f"image_sha256={str(built.get('image_sha256'))[:12]} "
            f"golden_sha256={str(built.get('golden_sha256'))[:12]} "
            f"golden_file={built.get('golden_file')}",
            note=built.get("note"),
            image_sha256=built.get("image_sha256"),
            golden_sha256=built.get("golden_sha256"),
            golden_file=built.get("golden_file"),
        ):
            _write(args.json, workdir)
            return 1
        golden_file = workdir / "golden.json"
        golden = ec.load_golden(golden_file)
        unverified(
            "T12-G Golden 独立审核",
            "build_golden 的产物只是候选真值；是否等同人工认可的真值需独立验收方确认"
            "（见 M12-development.md §7.1）",
        )

        # 允许 sweep/compare 用 Golden 做空间判定：仅在本脚本内标记以验证判定机制本身。
        verified_golden = ec.Golden(
            shapes=golden.shapes,
            source_image_sha256=golden.source_image_sha256,
            method=golden.method,
            note=golden.note,
            verified=True,
            verified_by="scripts/e2e_m12_experiment.py（机制验证，非人工审核）",
            purpose=ec.GOLDEN_PURPOSE_MECHANISM,
        )
        verified_file = workdir / "golden_mechanism.json"
        ec.save_golden(verified_golden, verified_file)

        check_t12_1(ctl, ctx, workdir, verified_golden, verified_file)
        check_t12_2(ctl, ctx, workdir, verified_file)
        check_t12_3(ctl, ctx, workdir, verified_golden)
        check_t12_4(
            ctx, workdir, verified_file, verified_golden,
            script_sha_before, image_sha_before,
        )
    finally:
        ctl.close()

    try:
        check_cli(workdir, PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
    except Exception as exc:  # CLI 是另一条进程路径，异常不应掩盖前面的证据
        record("M12-CLI 子命令", False, f"{type(exc).__name__}: {exc}")

    _write(args.json, workdir)
    failed = [item for item in _results if item["status"] == "FAIL"]
    print()
    print(
        f"PASS {sum(1 for item in _results if item['status'] == 'PASS')} / "
        f"FAIL {len(failed)} / SKIP {sum(1 for item in _results if item['status'] == 'SKIP')} / "
        f"UNVERIFIED {sum(1 for item in _results if item['status'] == 'UNVERIFIED')}"
    )
    return 1 if failed else 0


def _write(path: Path | None, workdir: Path) -> None:
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "workdir": str(workdir),
        "results": _results,
        "summary": {
            status: sum(1 for item in _results if item["status"] == status)
            for status in ("PASS", "FAIL", "SKIP", "UNVERIFIED")
        },
        "note": (
            "Golden 的 verified 标记仅用于验证判定机制本身；人工/独立审核结论见 "
            "docs/runtime-acceptance/M12-development.md §7.1"
        ),
    }
    target = path or (workdir / "e2e-m12.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[info] 证据已写入 {target}")


if __name__ == "__main__":
    raise SystemExit(main())
