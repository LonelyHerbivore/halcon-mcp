"""M12：真实 HALCON 24.11 的实验引擎测试（T12-1..T12-4）。

运行方式（借用独立 Runtime 环境的 site-packages，不改产品依赖）::

    PYTHONPATH=".venv-runtime/Lib/site-packages" \\
        .venv/Scripts/python.exe -m pytest tests/test_runtime_experiment_halcon.py -q

覆盖：

- **T12-1**：从 ``DynOffset=12``（5 枚）出发，在试验预算内自动找到
  ``DynOffset≈3–7``、16 枚、且与**独立 Golden** 一一对应；
- **T12-2**：构造粘连 / 拆分+漏检 / 位移 / 假阳性+漏检，使**数量仍是 16**，
  ``compare_runs`` 必须判 ``geometry_failed`` 并点名 ``count_only_trap``；
- **T12-3**：相同输入/参数重复运行结果可复现；超时/失败/取消不丢历史；
- **T12-4**：源脚本与输入图 SHA-256 前后不变，叠加图落在证据目录。

Golden 由**独立管线**（median 背景 + 动态阈值）生成，不复用被测脚本的
``mean_image`` 参数；本测试把它标为 ``verified`` 仅用于验证判定机制本身，
人工/独立 Agent 的正式审核结论见 ``docs/runtime-acceptance/M12-development.md``。
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime import experiment_contract as ec
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.contract import RunRequest, SampleSpec
from halcon_mcp.writers.hdevelop import (
    BodyItem,
    Parameter,
    ProcedureSpec,
    render_procedure,
    render_program,
)

pytest.importorskip("halcon")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COIN_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
COIN_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_COUNT = 16


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("m12-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


@pytest.fixture(scope="module")
def golden(runtime: controller.RuntimeController) -> ec.Golden:
    """独立管线的 Golden（16 枚），并核对它与被测脚本的中心差别。"""
    payload = runtime.experiment(
        "golden",
        {
            "image_path": str(COIN_IMAGE),
            "background_mask": 41,
            "offset": 4,
            "min_area": 1300,
            "max_area": 2100,
        },
        run_id="",
    )
    assert payload.get("ok"), payload
    assert payload["count"] == EXPECTED_COUNT, payload["count"]
    assert payload["image_sha256"] == _sha(COIN_IMAGE)
    shapes = ec.shapes_from_payload(payload["shapes"])
    return ec.Golden(
        shapes=tuple(shapes),
        source_image_sha256=payload["image_sha256"],
        method=payload["method"],
        note=payload["pipeline"],
        verified=True,
        verified_by="tests/test_runtime_experiment_halcon.py（机制验证）",
        purpose=ec.GOLDEN_PURPOSE_MECHANISM,
    )


def _ctx(runtime: controller.RuntimeController) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=runtime, runs_dir=runtime.config.resolved_runs_dir()
    )


# ---------------------------------------------------------------------------
# T12-1：从 5 枚自动迭代到「16 枚且与 Golden 一一对应」
# ---------------------------------------------------------------------------


def test_t12_1_dynoffset12_baseline_has_five(
    runtime: controller.RuntimeController,
) -> None:
    """基线：DynOffset=12 只检出 5 枚（T9-3 的失败参数基线必须仍然成立）。"""
    result = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": 12},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("SelectedRegions", "Image"),
        )
    )
    assert result["status"] == contract.STATUS_OK
    assert result["variables"]["CoinCount"]["items"] == [5]
    assert result["source_unchanged"] is True


def test_t12_1_sweep_finds_golden_matching_parameters(
    runtime: controller.RuntimeController, golden: ec.Golden, tmp_path: Path
) -> None:
    """T12-1：预算内自动从 5 枚找到 3–7、16 枚、与 Golden 一一对应的参数。"""
    ctx = _ctx(runtime)
    source_before = _sha(COIN_SCRIPT)
    image_before = _sha(COIN_IMAGE)
    # 受限网格只接受正步长，所以用显式降序 values 从 12 出发（顺序即枚举顺序）。
    result = runtime_tools.sweep_parameters(
        ctx,
        str(COIN_SCRIPT),
        {"DynOffset": {"values": [12, 11, 10, 9, 8, 7, 6, 5, 4, 3]}},
        golden=golden.as_dict(include_runs=True),
        input_paths=[str(COIN_IMAGE)],
        max_runs=10,
        max_seconds=120.0,
        timeout_seconds=60.0,
        stop_on_pass=True,
        evidence_dir=str(tmp_path / "sweep"),
        name="t12-1",
    )

    assert result["ok"] is True, result.get("error")
    # 起点 5 枚是失败的，说明判定不是「数量对就算」
    first = result["entries"][0]
    assert first["parameters"] == {"DynOffset": 12}
    assert first["count"] == 5
    assert first["verdict"] == "geometry_failed"

    best = result["selection"]["best"]
    assert best is not None
    assert best["verdict"] == "pass"
    assert 3 <= best["parameters"]["DynOffset"] <= 7, best["parameters"]
    assert best["count"] == EXPECTED_COUNT
    geometry = best["geometry"]
    assert geometry["counts"]["matched"] == EXPECTED_COUNT
    assert geometry["error_count"] == 0
    assert geometry["min_iou"] >= 0.5
    # 一一对应：16 个 Golden 全部被匹配到
    assert result["selection"]["basis"] == "golden"
    assert result["summary"]["passing_candidates"] >= 1

    # 每次运行都有真实 run 证据（run.json + shapes.json）
    for entry in result["entries"]:
        run_dir = Path(entry["run_dir"])
        assert (run_dir / "run.json").is_file()
        if entry["status"] == "ok":
            assert (run_dir / "shapes.json").is_file()

    # 证据表同时落盘 CSV/JSON，且 CSV 里含「数量 5、失败」这一行
    evidence = Path(result["evidence"]["dir"])
    assert (evidence / "sweep.csv").is_file()
    assert (evidence / "sweep.json").is_file()
    csv_text = (evidence / "sweep.csv").read_text(encoding="utf-8-sig")
    assert "geometry_failed" in csv_text
    assert "pass" in csv_text

    # T12-4：原脚本与输入图在整轮 sweep 前后字节不变
    assert result["source_integrity"]["unchanged"] is True
    assert _sha(COIN_SCRIPT) == source_before
    assert _sha(COIN_IMAGE) == image_before
    assert result["source_integrity"]["before"][str(COIN_IMAGE.resolve())] == image_before


def test_t12_1_sweep_without_golden_is_exploration(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """没有 Golden 时只给探索结果，措辞必须明确「不构成精度验收」。"""
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(COIN_SCRIPT),
        {"DynOffset": {"values": [12, 5]}},
        max_runs=2,
        stop_on_pass=False,
        evidence_dir=str(tmp_path / "explore"),
        include_overlay=False,
    )
    assert result["ok"] is True
    assert result["selection"]["basis"] == "exploration"
    assert "不构成精度验收" in result["selection"]["note"]
    assert all(entry["verdict"] == "not_evaluated" for entry in result["entries"])


# ---------------------------------------------------------------------------
# T12-2：数量不变但空间错误的四类扰动
# ---------------------------------------------------------------------------

_PIPELINE = (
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

# 每个扰动都让**数量仍是 16**，但空间结构错：误拆分 + 漏检 / 粘连 + 假阳性 /
# 位移 / 漏检 + 假阳性。构造方式全部用真实 HALCON 算子，不是伪造的数值。
#
# 关键细节：结果最终写回**同名变量** ``SelectedRegions``（HDevEngine 允许覆盖，
# 本机实测通过）。这样 ``compare_runs`` 用默认 ``object_name`` 就能取到几何，
# 无需为每个扰动单独指定对象名——也避免「换个名字就绕开比较」的漏洞。
_PERTURBATIONS: dict[str, tuple[str, ...]] = {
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


def _write_perturbed_script(workdir: Path, name: str) -> Path:
    statements = [line.format(image=COIN_IMAGE.as_posix()) for line in _PIPELINE]
    statements.extend(_PERTURBATIONS[name])
    statements.extend(
        [
            "count_obj (SelectedRegions, CoinCount)",
            "area_center (SelectedRegions, Area, Row, Column)",
        ]
    )
    script = workdir / f"perturbed_{name}.hdev"
    script.write_text(
        render_program(statements=tuple(statements)), encoding="utf-8", newline="\n"
    )
    return script


@pytest.mark.parametrize("name", sorted(_PERTURBATIONS))
def test_t12_2_same_count_but_geometry_failed(
    runtime: controller.RuntimeController,
    golden: ec.Golden,
    workdir: Path,
    name: str,
) -> None:
    """T12-2：四类扰动都保持 16 个对象，compare_runs 必须拒绝「数量正确即通过」。"""
    script = _write_perturbed_script(workdir, name)
    result = runtime.run(
        RunRequest(
            script=script,
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("SelectedRegions", "Image"),
        )
    )
    assert result["status"] == contract.STATUS_OK, result.get("failure")
    assert result["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]

    good = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("SelectedRegions", "Image"),
        )
    )
    assert good["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]

    # 两个 run 都在同一 Worker 会话里：几何可以实时抽取
    comparisons = runtime_tools.compare_runs(
        _ctx(runtime),
        [good["run_id"], result["run_id"]],
        golden=golden.as_dict(include_runs=True),
    )
    assert comparisons["ok"] is True, comparisons.get("error")
    verdicts = {entry["run_id"]: entry for entry in comparisons["verdicts"]}
    assert verdicts[good["run_id"]]["verdict"] == "pass"
    broken = verdicts[result["run_id"]]
    assert broken["verdict"] == "geometry_failed"
    assert broken["count_matches"] is True
    assert broken["count"] == EXPECTED_COUNT
    counts = broken["geometry"]["counts"]
    # 至少一类空间错误被识别出来（不同扰动对应不同类别）
    assert (
        counts["split"]
        + counts["merged"]
        + counts["shifted"]
        + counts["false_positive"]
        + counts["missed"]
    ) >= 1, counts
    # 数量陷阱被显式点名
    assert comparisons["count_only_trap"], comparisons
    assert comparisons["count_only_trap"][0]["run_id"] == result["run_id"]


def test_t12_2_perturbation_kinds_are_distinguished(
    runtime: controller.RuntimeController, golden: ec.Golden, workdir: Path
) -> None:
    """四类扰动应被归到不同差异类别，而不是笼统的一句「不一致」。"""
    seen: dict[str, dict[str, int]] = {}
    for name in _PERTURBATIONS:
        script = _write_perturbed_script(workdir, name)
        result = runtime.run(
            RunRequest(
                script=script,
                outputs=("CoinCount", "Area"),
                sample=SampleSpec(limit=32, mode="items"),
                capture_iconic=("SelectedRegions",),
            )
        )
        shapes = runtime.experiment(
            "shapes", {"object_name": "SelectedRegions"}, run_id=result["run_id"]
        )
        assert shapes.get("ok"), shapes
        metrics = ec.RunMetrics(
            status=result["status"],
            count=EXPECTED_COUNT,
            shapes=tuple(ec.shapes_from_payload(shapes["shapes"])),
        )
        verdict = ec.evaluate_against_golden(metrics, golden)
        assert verdict.verdict == ec.VERDICT_GEOMETRY_FAILED
        seen[name] = verdict.diff.counts if verdict.diff else {}

    assert seen["split_plus_missed"]["split"] >= 1
    assert seen["split_plus_missed"]["missed"] >= 1
    assert seen["merged_plus_false_positive"]["merged"] >= 1
    assert seen["merged_plus_false_positive"]["false_positive"] >= 1
    assert seen["shifted"]["shifted"] >= 1 or seen["shifted"]["missed"] >= 1
    assert seen["missed_plus_false_positive"]["missed"] >= 1
    assert seen["missed_plus_false_positive"]["false_positive"] >= 1


# ---------------------------------------------------------------------------
# T12-3：可复现 + 超时/失败/取消保留历史
# ---------------------------------------------------------------------------


def test_t12_3_repeated_run_is_reproducible(
    runtime: controller.RuntimeController, golden: ec.Golden
) -> None:
    """相同输入 + 相同参数必须得到逐位相同的几何。"""
    shapes: list[list[dict[str, Any]]] = []
    for _ in range(2):
        result = runtime.run(
            RunRequest(
                script=COIN_SCRIPT,
                constants={"DynOffset": 5},
                outputs=("CoinCount", "Area", "Row", "Column"),
                sample=SampleSpec(limit=32, mode="items"),
                capture_iconic=("SelectedRegions",),
            )
        )
        payload = runtime.experiment(
            "shapes", {"object_name": "SelectedRegions"}, run_id=result["run_id"]
        )
        assert payload.get("ok")
        shapes.append(payload["shapes"])
    assert shapes[0] == shapes[1]

    first = ec.shapes_from_payload(shapes[0])
    second = ec.shapes_from_payload(shapes[1])
    diff = ec.diff_shapes(first, second)
    assert diff.error_count == 0
    assert diff.counts["matched"] == EXPECTED_COUNT
    # 与 Golden 的判定也必须一致
    metrics = ec.RunMetrics(status="ok", count=EXPECTED_COUNT, shapes=tuple(first))
    assert ec.evaluate_against_golden(metrics, golden).verdict == ec.VERDICT_PASS


def test_t12_3_timeout_keeps_history(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """超时是真实状态（124），且运行记录与 sweep 表都保留这一行。"""
    looping = workdir / "looping.hdev"
    looping.write_text(
        render_program(
            statements=(
                "Count := 0",
                "while (Count >= 0)",
                "  Count := Count + 1",
                "endwhile",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    timeout_run = runtime.run(
        RunRequest(script=looping, outputs=("Count",), timeout_seconds=2.0)
    )
    assert timeout_run["status"] == contract.STATUS_TIMEOUT
    assert timeout_run["exit_status"] == 124
    record = json.loads((Path(timeout_run["run_dir"]) / "run.json").read_text("utf-8"))
    assert record["status"] == "timeout"

    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(looping),
        {"TimeoutProbe": {"values": [1]}},
        max_runs=1,
        timeout_seconds=2.0,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(workdir / "timeout-sweep"),
    )
    assert result["ok"] is True
    entry = result["entries"][0]
    assert entry["status"] == "timeout"
    assert entry["verdict"] == "not_evaluated"
    assert (Path(entry["run_dir"]) / "run.json").is_file()
    # Worker 被杀后下一次运行仍然成功
    after = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("CoinCount",),
            sample=SampleSpec(limit=4, mode="items"),
        )
    )
    assert after["status"] == contract.STATUS_OK
    assert after["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]


def test_t12_3_failed_candidate_keeps_history(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """语法错误的候选也要进表（status=failed + 结构化 failure），不能凭空消失。"""
    broken = workdir / "broken.hdev"
    broken.write_text(
        render_program(statements=("no_such_operator (A, B)",)),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(broken),
        {"DynOffset": {"values": [5]}},
        max_runs=1,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(workdir / "failed-sweep"),
    )
    assert result["ok"] is True
    entry = result["entries"][0]
    assert entry["status"] == "failed"
    assert entry["failure"], entry
    assert entry["verdict"] == "not_evaluated"
    assert (Path(entry["run_dir"]) / "run.json").is_file()
    csv_text = (Path(result["evidence"]["dir"]) / "sweep.csv").read_text("utf-8-sig")
    assert "failed" in csv_text


def test_t12_3_cancellation_keeps_completed_candidates(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """取消后已完成的候选保留、未跑的标 not_run，reason 明确写「调用方取消」。"""
    event = threading.Event()
    cancelled_after_first = _CancelAfterRuns(runtime, event, run_limit=1)
    # 直接在 run_sweep 层驱动，才能把 cancel_event 传进去（工具层不暴露取消入口）
    from halcon_mcp.runtime import sweep as sweep_mod

    request = sweep_mod.SweepRequest(
        script=COIN_SCRIPT,
        grid={"DynOffset": {"values": [5, 7, 3]}},
        max_runs=3,
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=workdir / "cancel-sweep",
    )
    result = sweep_mod.run_sweep(cancelled_after_first, request, cancel_event=event)
    assert result["ok"] is True
    assert result["candidates_run"] >= 1
    assert result["stopped_early"] is True
    assert "取消" in (result["stop_reason"] or "")
    assert result["candidates_not_run"]
    assert {item["status"] for item in result["candidates_not_run"]} == {"not_run"}
    for entry in result["entries"]:
        assert (Path(entry["run_dir"]) / "run.json").is_file()

    # 用一个不做取消的控制器对比：同样的网格不会提前结束
    normal = sweep_mod.run_sweep(
        runtime,
        sweep_mod.SweepRequest(
            script=COIN_SCRIPT,
            grid={"DynOffset": {"values": [5]}},
            max_runs=1,
            include_overlay=False,
            evidence_dir=workdir / "cancel-control",
        ),
    )
    assert normal["candidates_run"] == 1


class _CancelAfterRuns:
    """包一层控制器：跑满 N 次后置位 cancel_event（模拟调用方取消）。"""

    def __init__(self, inner: Any, event: threading.Event, *, run_limit: int) -> None:
        self.inner = inner
        self.event = event
        self.run_limit = run_limit
        self.calls = 0

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.calls += 1
        if self.calls > self.run_limit:
            self.event.set()
            raise AssertionError("取消后不应继续执行候选")
        result = self.inner.run(request, cancel_event=cancel_event)
        if self.calls >= self.run_limit:
            self.event.set()
        return result

    def experiment(self, action: str, payload: Any, **kwargs: Any) -> dict[str, Any]:
        return self.inner.experiment(action, payload, **kwargs)


# ---------------------------------------------------------------------------
# T12-4：原图不变 + 叠加证据
# ---------------------------------------------------------------------------


def test_t12_4_overlay_is_written_but_sources_unchanged(
    runtime: controller.RuntimeController, golden: ec.Golden, workdir: Path
) -> None:
    """T12-4：叠加图落在证据目录，原图/脚本哈希不变，原始对象未被改。"""
    image_before = _sha(COIN_IMAGE)
    script_before = _sha(COIN_SCRIPT)
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(COIN_SCRIPT),
        {"DynOffset": {"values": [12, 5]}},
        golden=golden.as_dict(include_runs=True),
        input_paths=[str(COIN_IMAGE)],
        max_runs=2,
        stop_on_pass=False,
        evidence_dir=str(workdir / "overlay"),
    )
    assert result["ok"] is True
    overlays = [entry.get("overlay") for entry in result["entries"]]
    assert all(entry and entry.get("path") for entry in overlays)
    for overlay in overlays:
        path = Path(overlay["path"])
        assert path.is_file()
        assert path.stat().st_size > 0
        assert overlay["channels"] == 3
        # 叠加图必须与源图不同（确实画了东西），且不是原图的副本
        assert _sha(path) != image_before

    assert result["source_integrity"]["unchanged"] is True
    assert _sha(COIN_IMAGE) == image_before
    assert _sha(COIN_SCRIPT) == script_before
    # 每次运行都记录了输入图 SHA-256（T12-4 的逐次证据）
    for entry in result["entries"]:
        assert entry["image_sha256"] == image_before


def test_t12_4_shapes_geometry_is_lossless_vs_halcon(
    runtime: controller.RuntimeController,
) -> None:
    """RLE 几何与 HALCON 的 area_center **逐位相同**（否则空间判定不可信）。"""
    result = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("SelectedRegions",),
        )
    )
    payload = runtime.experiment(
        "shapes", {"object_name": "SelectedRegions"}, run_id=result["run_id"]
    )
    assert payload.get("ok")
    shapes = ec.shapes_from_payload(payload["shapes"])
    halcon_areas = result["variables"]["Area"]["items"]
    halcon_rows = result["variables"]["Row"]["items"]
    halcon_columns = result["variables"]["Column"]["items"]
    assert len(shapes) == len(halcon_areas) == EXPECTED_COUNT
    for shape, area, row, column in zip(
        shapes, halcon_areas, halcon_rows, halcon_columns, strict=True
    ):
        assert shape.area == int(area)
        # 落盘的 row/column 保留 6 位小数（证据可读性），因此比对容差取 1e-6；
        # 面积是整数，必须逐位相同。
        assert abs(shape.row - float(row)) <= 1e-6
        assert abs(shape.column - float(column)) <= 1e-6
    # 用 RLE 重建的 Region 与 HALCON 输出的面积必须完全一致
    assert sum(shape.area for shape in shapes) == sum(int(value) for value in halcon_areas)


# ---------------------------------------------------------------------------
# AC5：真实 HALCON 验证「记录的身份确实对应运行输入」
# ---------------------------------------------------------------------------


def _coin_procedure(assets: Path, name: str = "coin_identity") -> Path:
    """生成一个真实 Procedure：图标输入 Image + 控制输入 Offset → 16 枚。

    与 M9 的 ``m9_coin_stats`` 同一套算子，但输出名用 ``compare_runs`` 认识的
    ``CoinCount`` / ``Area`` / ``Row`` / ``Column``，便于走公开评价链路。
    """
    spec = ProcedureSpec(
        name=name,
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("Offset", "ctrl", "in"),
            # Coins 必须是**图标输出**参数，否则 Region 只活在 Procedure 内部，
            # compare_runs 取不到几何（只能看到 Image）。
            Parameter("Coins", "iconic", "out"),
            Parameter("CoinCount", "ctrl", "out"),
            Parameter("Area", "ctrl", "out"),
            Parameter("Row", "ctrl", "out"),
            Parameter("Column", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "AC5：真实 HALCON 身份核验用的 Procedure"),
            BodyItem("statement", "mean_image (Image, MeanImage, 51, 51)"),
            BodyItem(
                "statement",
                "dyn_threshold (Image, MeanImage, RegionDyn, Offset, 'dark')",
            ),
            BodyItem("statement", "closing_circle (RegionDyn, RegionClosed, 2.0)"),
            BodyItem("statement", "fill_up (RegionClosed, RegionFilled)"),
            BodyItem("statement", "opening_circle (RegionFilled, RegionOpened, 1.0)"),
            BodyItem("statement", "connection (RegionOpened, ConnectedRegions)"),
            BodyItem(
                "statement",
                "select_shape (ConnectedRegions, Coins, 'area', 'and', 900, 1800)",
            ),
            BodyItem("statement", "count_obj (Coins, CoinCount)"),
            BodyItem("statement", "area_center (Coins, Area, Row, Column)"),
            BodyItem("statement", "return ()"),
        ),
    )
    library = assets / f"{name}.hdvp"
    library.write_text(render_procedure(spec), encoding="utf-8", newline="\n")
    return library


def _run_coin_procedure(
    runtime: controller.RuntimeController, library: Path, *, offset: float = 5
) -> dict[str, Any]:
    result = runtime.run(
        RunRequest(
            script=library,
            parameters={"Offset": offset},
            iconic_inputs={"Image": COIN_IMAGE},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=64, mode="items"),
            capture_iconic=("Coins", "Image"),
        )
    )
    assert result["status"] == contract.STATUS_OK, result.get("failure")
    return result


def test_ac5_recorded_identity_is_the_actual_run_input(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """AC5：真实 HALCON 运行时，记录为 ``iconic_input`` 的指纹确实是被读取的那张图。

    这条用例只信任三样**外部事实**：原图文件的磁盘 SHA-256、Worker 回执里的
    ``applied_iconic_inputs``、以及执行前后两次独立采样。只要 ``inputs[]`` 里的
    指纹与磁盘不符，就说明身份记录背离了运行输入。
    """
    disk_sha = _sha(COIN_IMAGE)
    library = _coin_procedure(tmp_path)
    result = _run_coin_procedure(runtime, library)

    inputs = result["inputs"]
    assert inputs, "真实运行必须记录输入清单"
    image_entry = next(
        item for item in inputs if Path(str(item["path"])).name == COIN_IMAGE.name
    )
    assert image_entry["source"] == contract.INPUT_SOURCE_ICONIC
    assert image_entry["sha256"] == disk_sha
    assert image_entry["sha256_before"] == disk_sha
    assert not image_entry.get("content_changed")
    # 请求的图标参数确实被 Worker 加载（不是「请求了但被忽略」）
    assert result["applied_iconic_inputs"] == {"Image": str(COIN_IMAGE.resolve())}
    assert result["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]


def test_ac5_compare_runs_matches_golden_from_the_same_real_image(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """AC5：用真实 HALCON 运行 + 独立 Golden，走公开 ``compare_runs`` 判 matched。

    反转验证：把 Golden 的来源原图指纹改掉，同一批 run 必须从 ``matched`` 变成
    ``conflict``；这说明 matched 来自真实指纹比较，不是恒真。
    """
    library = _coin_procedure(tmp_path, name="coin_identity_compare")
    _run_coin_procedure(runtime, library)
    _run_coin_procedure(runtime, library, offset=5)

    runs_dir = runtime.config.resolved_runs_dir()
    run_ids = sorted(
        path.name for path in runs_dir.iterdir() if (path / "run.json").is_file()
    )[-2:]
    assert len(run_ids) == 2

    golden_payload = runtime.experiment(
        "golden",
        {
            "image_path": str(COIN_IMAGE),
            "background_mask": 41,
            "offset": 4,
            "min_area": 1300,
            "max_area": 2100,
        },
        run_id="",
    )
    assert golden_payload["ok"], golden_payload
    golden = ec.Golden(
        shapes=tuple(ec.shapes_from_payload(golden_payload["shapes"])),
        source_image_sha256=golden_payload["image_sha256"],
        method=golden_payload["method"],
        note=golden_payload["pipeline"],
        verified=True,
        verified_by="tests/test_runtime_experiment_halcon.py（AC5 机制验证）",
        purpose=ec.GOLDEN_PURPOSE_MECHANISM,
    )
    ctx = _ctx(runtime)
    matched = runtime_tools.compare_runs(
        ctx,
        run_ids,
        golden=golden.as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
        # Procedure 的输出对象名是 Coins；默认的 SelectedRegions 在本次 run 里不存在。
        object_name="Coins",
    )
    assert matched["identity"]["status"] == ec.IDENTITY_MATCHED, matched.get("error")
    assert matched["ok"] is True
    for verdict in matched["verdicts"]:
        assert verdict["identity"]["status"] == ec.IDENTITY_MATCHED
        assert verdict["identity"]["actual_sha256"] == _sha(COIN_IMAGE)

    wrong_sha = "0" * 64
    rejected = runtime_tools.compare_runs(
        ctx,
        run_ids,
        golden=ec.Golden(
            shapes=golden.shapes,
            source_image_sha256=wrong_sha,
            method=golden.method,
            verified=True,
            verified_by="AC5 反转对照",
            purpose=ec.GOLDEN_PURPOSE_MECHANISM,
        ).as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
        object_name="Coins",
    )
    assert rejected["identity"]["status"] == ec.IDENTITY_CONFLICT
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == ec.ERROR_IMAGE_IDENTITY_CONFLICT
    # 拒绝但不丢历史：两个 run 的判定仍在回执里
    assert len(rejected["verdicts"]) == 2


# ---------------------------------------------------------------------------
# Ticket #5 / T02：自定义输出映射经真实 HALCON 生效（隔离改名副本）
# ---------------------------------------------------------------------------

# 与 detect_coins 完全相同的管线，只是把三个输出变量改成自定义命名。
# 原脚本 `halcon test/detect_coins.hdev` 一个字节都不改：本票只验证引擎能否
# 按调用方声明的名字读取结果。
_RENAMED_OUTPUTS = (
    "count_obj (SelectedRegions, BlobCount)",
    "area_center (SelectedRegions, BlobArea, BlobRow, BlobColumn)",
)

_CUSTOM_MAPPING = {
    "count": "BlobCount",
    "areas": "BlobArea",
    "rows": "BlobRow",
    "columns": "BlobColumn",
}


def _write_renamed_script(workdir: Path, name: str = "renamed_outputs") -> Path:
    """复制硬币管线并改名输出变量（隔离副本，原程序与图像只读）。

    这里从 ``_PIPELINE`` 重建语句而不是改写原 XML：管线本身不含显示段，因此
    改名只需替换最后两条输出语句。**真实用户脚本通常还会在后续语句里引用这些
    变量**（``for i := 1 to CoinCount``、``Row[i-1]`` 等），改名必须一并覆盖，
    否则程序会因未定义变量而 ``program_syntax`` 失败。那条完整链路（含显示段）
    由 ``tmp/local-loop/ticket-05/acceptance_stdio_mapping.py`` 经真实 stdio 验证。
    """
    statements = [line.format(image=COIN_IMAGE.as_posix()) for line in _PIPELINE]
    statements.extend(_RENAMED_OUTPUTS)
    script = workdir / f"{name}.hdev"
    script.write_text(
        render_program(statements=tuple(statements)), encoding="utf-8", newline="\n"
    )
    return script


def test_t02_custom_output_mapping_runs_on_real_halcon(
    runtime: controller.RuntimeController,
    golden: ec.Golden,
    workdir: Path,
) -> None:
    """T02：任意合法变量名经公开 sweep 进入真实执行、采集、评价与历史。

    同时核对 AC4：原程序与原图在实验前后 SHA-256 一致（隔离副本改写）。
    """
    script = _write_renamed_script(workdir)
    script_sha_before = _sha(script)
    image_sha_before = _sha(COIN_IMAGE)

    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        output_mapping=_CUSTOM_MAPPING,
        golden=golden.as_dict(include_runs=True),
        evidence_dir=str(workdir / "sweep"),
        include_overlay=False,
    )
    assert result["ok"] is True, result.get("error")
    # 1) 回执披露实际映射与真正采集的变量。
    assert result["output_mapping"] == _CUSTOM_MAPPING
    assert set(_CUSTOM_MAPPING.values()) <= set(result["outputs_collected"])
    entry = result["entries"][0]
    assert entry["output_mapping"] == _CUSTOM_MAPPING
    # 2) 采集到的是真实 HALCON 结果（16 枚，中心与 Golden 一一对应）。
    assert entry["count"] == EXPECTED_COUNT, entry.get("output_diagnostic")
    assert entry["area_mean"] is not None
    assert len(entry["centers"]) == EXPECTED_COUNT
    assert entry["verdict"] == "pass", entry.get("verdict_reason")
    assert entry["output_diagnostic"] is None
    # 3) 映射随 run.json 落盘，compare 用同一契约读取。
    run_dir = Path(entry["run_dir"])
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert record["request"]["output_mapping"] == _CUSTOM_MAPPING
    assert set(record["variables"]) >= set(_CUSTOM_MAPPING.values())
    comparison = runtime_tools.compare_runs(
        _ctx(runtime),
        [entry["run_id"], entry["run_id"]],
        golden=golden.as_dict(include_runs=True),
    )
    assert comparison["ok"] is True, comparison.get("error")
    assert comparison["runs"][0]["output_mapping"] == _CUSTOM_MAPPING
    assert comparison["runs"][0]["count"] == EXPECTED_COUNT
    assert comparison["verdicts"][0]["verdict"] == "pass"
    # 4) AC4：原程序与原图在实验前后指纹不变。
    assert _sha(script) == script_sha_before
    assert _sha(COIN_IMAGE) == image_sha_before


def test_t02_missing_custom_variable_is_diagnosed_on_real_halcon(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """AC3：映射指向程序里不存在的变量时，真实 HALCON 上给出准确诊断。

    运行本身成功（脚本语法与执行都没问题），失败的是评价输入——因此诊断落在
    条目上，运行状态与历史照常保留。
    """
    script = _write_renamed_script(workdir, name="renamed_for_missing")
    missing = dict(_CUSTOM_MAPPING, count="NoSuchVariable")
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        output_mapping=missing,
        evidence_dir=str(workdir / "sweep_missing"),
        include_overlay=False,
    )
    assert result["ok"] is True, result.get("error")
    entry = result["entries"][0]
    assert entry["status"] == contract.STATUS_OK
    diagnostic = entry["output_diagnostic"]
    assert diagnostic["kind"] == "output_variable_missing"
    assert diagnostic["field"] == "output_mapping.count"
    assert "NoSuchVariable" in diagnostic["message"]
    # 诊断里必须能看到实际采集到了哪些变量，调用方才能改正。
    # 注意：count 变量本身没读到时不会出现在「实际采集到的变量」里——真正
    # 有价值的是**确实读到的另外三个**，以及 Worker 的原始读取错误。
    assert "BlobArea" in diagnostic["message"]
    assert "no ctrl variable with name='NoSuchVariable'" in diagnostic["message"]
    # 没有 count 就不能声称比较过几何。
    assert entry["verdict"] == "not_evaluated"


def _write_no_count_script(workdir: Path, name: str = "no_count") -> Path:
    """真实 HALCON 隔离副本：只做 ``area_center``，**不**做 ``count_obj``。

    基线 ``sweep.py`` 的实时路径对这类脚本用数组长度推导 count
    （``if count is None and areas: count = len(areas)``）。这是 #5 之前就存在的
    行为，协调者要求用真实 HALCON 证明它没有被映射改造破坏。
    """
    statements = [line.format(image=COIN_IMAGE.as_posix()) for line in _PIPELINE]
    statements.append("area_center (SelectedRegions, Area, Row, Column)")
    script = workdir / f"{name}.hdev"
    script.write_text(
        render_program(statements=tuple(statements)), encoding="utf-8", newline="\n"
    )
    return script


def test_t02_legacy_no_count_script_still_derives_on_real_halcon(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """返修（协调者-1）：真实 HALCON 上，未声明映射的旧脚本仍能推导 count。

    脚本里没有 ``count_obj``，因此 ``CoinCount`` 读不到。基线用面积长度推导，
    这条链路必须在真实 HALCON 上继续成立，且推导来源如实披露。
    """
    script = _write_no_count_script(workdir)
    script_sha_before = _sha(script)
    image_sha_before = _sha(COIN_IMAGE)

    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "sweep_no_count"),
        include_overlay=False,
    )
    assert result["ok"] is True, result.get("error")
    entry = result["entries"][0]
    assert entry["status"] == contract.STATUS_OK
    # 1) 旧行为：count 由真实面积数组长度推导（本图 16 枚）。
    assert entry["count"] == EXPECTED_COUNT, entry.get("output_diagnostic")
    assert entry["count_derived"] is True
    assert entry["output_diagnostic"] is None
    assert entry["area_mean"] is not None
    assert len(entry["centers"]) == EXPECTED_COUNT
    # 2) 落盘证据同样带推导标记。
    record = json.loads((Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert "CoinCount" not in record["variables"]
    assert len(record["variables"]["Area"]["items"]) == EXPECTED_COUNT
    # 3) AC4：原程序与原图字节不变。
    assert _sha(script) == script_sha_before
    assert _sha(COIN_IMAGE) == image_sha_before
    assert result["source_integrity"]["unchanged"] is True


def test_t02_explicit_mapping_on_no_count_script_is_diagnosed_on_real_halcon(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """返修（协调者-1）：显式声明映射后，同一脚本的缺 count 必须报诊断。

    兼容不能靠「一律推导」：调用方声明的映射必须被真实执行验证。
    """
    script = _write_no_count_script(workdir, name="no_count_explicit")
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        output_mapping=_CUSTOM_MAPPING,
        evidence_dir=str(workdir / "sweep_no_count_explicit"),
        include_overlay=False,
    )
    assert result["ok"] is True, result.get("error")
    entry = result["entries"][0]
    assert entry["count"] is None
    assert entry["count_derived"] is False
    assert entry["output_diagnostic"]["kind"] == "output_variable_missing"
    assert entry["output_diagnostic"]["field"] == "output_mapping.count"


def _write_no_count_binding_script(workdir: Path) -> Path:
    """隔离副本：**用户原程序**去掉那条 ``count_obj (SelectedRegions, CoinCount)``。

    返修（交互跟进）：旧请求缺 ``count_obj`` 的证据必须来自「没有生成映射 count
    角色变量」的副本——保留其余检测与 ``Area/Row/Column`` 输出，只切掉
    ``CoinCount`` 的绑定，使隐式请求真的读不到 count、只能按基线规则由面积
    长度推导。循环与显示段回落到 ``|Area|``，脚本仍可执行。
    """
    text = COIN_SCRIPT.read_text(encoding="utf-8")
    count_line = "<l>count_obj (SelectedRegions, CoinCount)</l>"
    assert count_line in text, "原程序里找不到 count_obj 绑定行"
    text = text.replace(count_line, "")
    text = text.replace("for i := 1 to CoinCount by 1", "for i := 1 to |Area| by 1")
    text = text.replace(
        "Message := 'Coins: ' + CoinCount$'d'", "Message := 'Coins: ' + (|Area|)$'d'"
    )
    assert "CoinCount" not in text
    script = workdir / "detect_coins_without_count_obj.hdev"
    script.write_text(text, encoding="utf-8", newline="\n")
    return script


def test_t02_legacy_request_without_count_obj_derives_on_real_halcon(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """返修（协调者-R4-1 / AC1）：真实 HALCON 上，**未声明映射**的旧请求在无
    ``count_obj`` 的副本上仍按基线推导 count。

    基线 ``_entry_from_run`` 有 ``if count is None and areas: count = len(areas)``：
    ``CoinCount`` 读不到时，用真实面积数组长度当对象个数。映射改造后这条旧请求
    语义必须保留，并在 ``count_derived`` 上如实披露来源；原件只读、前后指纹一致。
    """
    script = _write_no_count_binding_script(workdir)
    script_sha_before = _sha(script)
    image_sha_before = _sha(COIN_IMAGE)

    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        evidence_dir=str(workdir / "sweep_no_count_obj"),
        include_overlay=False,
    )
    assert result["ok"] is True, result.get("error")
    entry = result["entries"][0]
    assert entry["status"] == "ok", entry.get("output_diagnostic")
    # 1) 旧行为：count 由真实面积数组长度推导（本图 16 枚），来源如实披露。
    assert entry["count"] == EXPECTED_COUNT, entry.get("output_diagnostic")
    assert entry["count_derived"] is True
    assert entry["output_diagnostic"] is None
    assert len(entry["centers"]) == EXPECTED_COUNT
    assert entry["area_mean"] is not None
    # 2) 落盘证据同样带推导标记，且确实没有 CoinCount。
    record = json.loads((Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert "CoinCount" not in record["variables"]
    assert len(record["variables"]["Area"]["items"]) == EXPECTED_COUNT
    # 3) AC4：隔离副本与原图在实验前后指纹不变。
    assert _sha(script) == script_sha_before
    assert _sha(COIN_IMAGE) == image_sha_before
    assert result["source_integrity"]["unchanged"] is True


def _write_count_role_unbound_script(workdir: Path) -> Path:
    """默认变量名副本：映射的 count 角色 ``CoinCount`` **没有**任何赋值。

    ``count_obj`` 的绑定换成不存在的 ``AbsentCount``，程序自己的循环/显示改用
    另一个真实计数 ``RealCount``；``CoinCount`` 在整个程序里不再出现。
    """
    text = COIN_SCRIPT.read_text(encoding="utf-8")
    binding = "<l>count_obj (SelectedRegions, CoinCount)</l>"
    assert binding in text
    text = text.replace(
        binding,
        "<l>count_obj (SelectedRegions, AbsentCount)</l>"
        "\n      <l>count_obj (SelectedRegions, RealCount)</l>",
    )
    text = text.replace("for i := 1 to CoinCount by 1", "for i := 1 to RealCount by 1")
    text = text.replace(
        "Message := 'Coins: ' + CoinCount$'d'", "Message := 'Coins: ' + RealCount$'d'"
    )
    assert "CoinCount" not in text
    script = workdir / "count_role_unbound.hdev"
    script.write_text(text, encoding="utf-8", newline="\n")
    return script


def test_t02_assigned_count_on_real_halcon_is_read_as_is(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """R4 纠偏后的对照：``CoinCount`` **确实被赋值**时，两种请求都读这个值。

    返修（交互跟进）：``CoinCount := 5`` 是已赋值对照，不需要再剥离。
    它固定住两条事实，防止后续把「读到的 5」误判成异常：

    * 未声明映射的旧请求：``count=5``，``count_derived=False``；
    * 显式四角色映射：同样读到真实的 ``CoinCount=5``。
    """
    script = _write_assigned_count_script(workdir)
    for label, kwargs in (
        ("legacy", {}),
        ("explicit", {"output_mapping": ec.default_output_mapping().as_dict()}),
    ):
        result = runtime_tools.sweep_parameters(
            _ctx(runtime),
            str(script),
            {"DynOffset": {"values": [5]}},
            evidence_dir=str(workdir / f"sweep_assigned_{label}"),
            include_overlay=False,
            **kwargs,
        )
        assert result["ok"] is True, result.get("error")
        entry = result["entries"][0]
        assert entry["count"] == 5, (label, entry.get("output_diagnostic"))
        assert entry["count_derived"] is False, label
        # 5 与 16 个检测对象不一致：维度合同必须如实诊断，不能静默放行。
        assert entry["output_diagnostic"]["kind"] == "output_variable_length_mismatch", label
        assert entry["ok"] is False, label
        record = json.loads(
            (Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8")
        )
        assert record["variables"]["Area"]["length"] == EXPECTED_COUNT


def _write_assigned_count_script(workdir: Path) -> Path:
    """默认变量名副本：``count_obj`` 的绑定改写成 ``RealCount``，另把映射的 count
    角色 ``CoinCount`` 赋成 5。

    这样 ``CoinCount`` 是一个**真实存在的标量**（5），而 ``Area`` 仍对应 16 个
    检测对象——用于固定「已赋值就读该值、未声明时才按面积推导」的边界。
    """
    text = COIN_SCRIPT.read_text(encoding="utf-8")
    anchor = "<l>DynOffset := 5</l>"
    assert anchor in text
    text = text.replace(anchor, anchor + "\n      <l>CoinCount := 5</l>")
    binding = "<l>count_obj (SelectedRegions, CoinCount)</l>"
    assert binding in text
    text = text.replace(binding, "<l>count_obj (SelectedRegions, RealCount)</l>")
    text = text.replace("for i := 1 to CoinCount by 1", "for i := 1 to RealCount by 1")
    text = text.replace(
        "Message := 'Coins: ' + CoinCount$'d'", "Message := 'Coins: ' + RealCount$'d'"
    )
    script = workdir / "assigned_count.hdev"
    script.write_text(text, encoding="utf-8", newline="\n")
    return script


def test_t02_explicit_mapping_without_count_role_but_areas_has_16_is_diagnosed(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """R4-1：显式声明映射时，count 角色未被赋值、面积却是 16 项 → 必须报诊断。

    返修（交互跟进）：显式四角色默认映射对缺 count_obj 的副本应准确报 count 缺失。
    这里构造一个**同时**满足「count 不可用」与「面积对应真实对象」的副本：默认
    变量名保留（否则旧请求的采集清单里根本没有 ``CoinCount``，请求会静默空转），
    只把 ``context_obj`` 的绑定换成不存在的变量、另起一个真实 count 供程序自身循环
    使用。映射的 count 角色因此没有值，而 ``Area`` 有 16 项——正是「拿面积长度
    顶替 count」最容易发生的位置。
    """
    script = _write_count_role_unbound_script(workdir)
    explicit = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(script),
        {"DynOffset": {"values": [5]}},
        output_mapping=ec.default_output_mapping().as_dict(),
        evidence_dir=str(workdir / "sweep_count_role_unbound_explicit"),
        include_overlay=False,
    )
    assert explicit["ok"] is True, explicit.get("error")
    entry = explicit["entries"][0]
    assert entry["status"] == "ok", entry.get("output_diagnostic")
    assert entry["count"] is None
    assert entry["count_derived"] is False
    assert entry["output_diagnostic"]["kind"] == "output_variable_missing"
    assert entry["output_diagnostic"]["field"] == "output_mapping.count"
    assert entry["ok"] is False
    # 面积确实从真实 HALCON 取到 16 项：证据是本次采集到的变量清单，不是回执的空值。
    record = json.loads((Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert "CoinCount" not in record["variables"]
    assert len(record["variables"]["Area"]["items"]) == EXPECTED_COUNT
    # 落盘历史保留声明身份：compare 按「显式」读取，同样不推导。
    record = json.loads((Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8"))
    assert record["request"]["mapping_declared"] is True
    comparison = runtime_tools.compare_runs(
        _ctx(runtime), [entry["run_id"], entry["run_id"]]
    )
    assert comparison["ok"] is True, comparison.get("error")
    assert comparison["runs"][0]["count"] is None
    assert comparison["runs"][0]["count_derived"] is False
    assert comparison["runs"][0]["output_diagnostic"]["kind"] == "output_variable_missing"


def test_t02_ac4_original_script_with_base_constants_stays_byte_identical(
    runtime: controller.RuntimeController,
    workdir: Path,
) -> None:
    """返修（协调者-2 / AC4）：**原程序** + 非空 ``base_constants`` + grid。

    协调者指出既有测试只覆盖隔离改名副本；AC4 要求的是「主程序常量实验保持隔离
    副本，原程序和原图执行前后 SHA-256 一致」。这里直接对用户原件
    ``halcon test/detect_coins.hdev`` 跑常量实验，核对：

    1. 原程序与原图字节在整轮前后完全一致；
    2. 回执 ``source_integrity.unchanged`` 为真，且 before/after 指纹相等；
    3. 常量**确实在隔离副本生效**——``constants_applied`` 记录新字面量，
       ``executed_script`` 指向副本而非原件；
    4. 隔离副本的字节确实与原件不同（证明改写真的发生了，而不是空转）。
    """
    source_before = _sha(COIN_SCRIPT)
    image_before = _sha(COIN_IMAGE)

    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(COIN_SCRIPT),
        # grid 与 base_constants 同时非空：两层常量都要在副本里生效。
        {"DynOffset": {"values": [5, 4]}},
        base_constants={"MeanMaskSize": 51},
        # 显式声明输入图，原图指纹才会进 ``source_integrity``（与 T12-4 同口径）。
        input_paths=[str(COIN_IMAGE)],
        evidence_dir=str(workdir / "sweep_ac4_original"),
        include_overlay=False,
        max_runs=2,
        stop_on_pass=False,
    )
    assert result["ok"] is True, result.get("error")

    # 1) 原件字节不变（整轮之后）。
    assert _sha(COIN_SCRIPT) == source_before
    assert _sha(COIN_IMAGE) == image_before

    # 2) 回执的 source_integrity 覆盖原件与原图，前后指纹相等。
    integrity = result["source_integrity"]
    assert integrity["unchanged"] is True
    assert integrity["before"] == integrity["after"]
    assert integrity["before"][str(COIN_SCRIPT.resolve())] == source_before
    assert integrity["before"][str(COIN_IMAGE.resolve())] == image_before

    # 3) 常量在隔离副本生效：每个候选都记录了 applied 与副本路径。
    for entry in result["entries"]:
        assert entry["status"] == contract.STATUS_OK, entry.get("failure_message")
        applied = entry["constants_applied"]
        assert "MeanMaskSize" in applied, applied
        assert "DynOffset" in applied, applied
        # 4) 每个候选的 run.json 里原件指纹不变，副本指纹确实不同。
        record = json.loads(
            (Path(entry["run_dir"]) / "run.json").read_text(encoding="utf-8")
        )
        assert record["source_unchanged"] is True
        assert record["script_sha256"] == source_before
        assert record["executed_script_sha256"] != source_before
        # 隔离副本落在 run 目录里、与原件不同路径且内容不同（改写真的发生）。
        executed = Path(record["executed_script"])
        assert executed.is_file(), record["executed_script"]
        assert executed.resolve() != COIN_SCRIPT.resolve()
        assert _sha(executed) != source_before
        assert record["isolated_copy"] is True

    # 5) 两轮之后原件仍是原样（防止「跑完才改回去」的假象）。
    assert _sha(COIN_SCRIPT) == source_before


# ---------------------------------------------------------------------------
# Ticket #7：显式目标在真实 HALCON 上的测量来源与确定性排序
# ---------------------------------------------------------------------------


def test_t7_objectives_rank_on_real_halcon_measurements(
    runtime: controller.RuntimeController, golden: ec.Golden, tmp_path: Path
) -> None:
    """真实测量经 objectives 排序：值与条目一致、并列按序号、阈值相等含等号。"""
    ctx = _ctx(runtime)
    source_before = _sha(COIN_SCRIPT)
    image_before = _sha(COIN_IMAGE)
    grid = {"DynOffset": {"values": [12, 11, 10, 9, 8, 7, 6, 5, 4, 3]}}
    common = dict(
        golden=golden.as_dict(include_runs=True),
        input_paths=[str(COIN_IMAGE)],
        max_runs=10,
        max_seconds=180.0,
        timeout_seconds=60.0,
        stop_on_pass=False,
        include_overlay=False,
    )
    legacy = runtime_tools.sweep_parameters(
        ctx, str(COIN_SCRIPT), grid, evidence_dir=str(tmp_path / "legacy"), name="t7-legacy", **common
    )
    assert legacy["ok"] is True, legacy.get("error")
    assert legacy["selection"]["objectives"]["mode"] == "legacy"

    declared = runtime_tools.sweep_parameters(
        ctx,
        str(COIN_SCRIPT),
        grid,
        objectives=[
            {"metric": "error_count", "direction": "minimize", "threshold": None},
            # 同一 metric 以不同阈值声明两次：前一个无阈值、后一个阈值 0，
            # 约束必须按目标位置取值，不能都落到第一条。
            {"metric": "error_count", "direction": "minimize", "threshold": None},
            {"metric": "error_count", "direction": "minimize", "threshold": 0},
            {"metric": "mean_iou", "direction": "maximize", "threshold": None},
        ],
        evidence_dir=str(tmp_path / "declared"),
        name="t7-declared",
        **common,
    )
    assert declared["ok"] is True, declared.get("error")
    # declared 这一批的条目：下面的目标测量都按同一批核对，不跨批次假设身份。
    declared_by_index = {
        entry["candidate_index"]: entry for entry in declared["entries"]
    }
    selection = declared["selection"]
    assert selection["objectives"]["mode"] == "declared"
    ranking = selection["ranking"]
    assert len(ranking) == len(declared["entries"])

    # 每个排名项的目标值必须等于**同一批**（declared）同序号条目的真实测量。
    for item in ranking:
        entry = declared_by_index[item["index"]]
        per_metric = {m["metric"]: m for m in item["per_metric"]}
        ok_entry = entry.get("geometry") is not None
        if item["valid"]:
            assert ok_entry
            assert per_metric["error_count"]["value"] == entry["geometry"]["error_count"]
            assert per_metric["mean_iou"]["value"] == round(entry["geometry"]["mean_iou"], 6)
        else:
            assert item["invalid_reason"]["kind"] in ("non_applicable", "run_failed", "missing")

    valid = [item for item in ranking if item["valid"]]
    assert valid, ranking
    # 字典序：error_count 升序是主键
    assert [i["per_metric"][0]["value"] for i in valid] == sorted(
        i["per_metric"][0]["value"] for i in valid
    )
    # 排名序号严格 1..n
    assert [item["rank"] for item in ranking] == list(range(1, len(ranking) + 1))

    # 重复 metric（error_count 声明三次：无阈值两次 + 阈值 0 一次）按目标位置汇总：
    # 只有第 3 项（阈值 0）产出约束，satisfied/violated 必须来自该位置的求值。
    constraints = declared["selection"]["constraints"]
    assert len(constraints) == 1, constraints
    zero_constraint = constraints[0]
    assert zero_constraint["threshold"] == 0
    zero_satisfied = [
        item["index"] for item in valid if item["per_metric"][2]["value"] == 0
    ]
    assert zero_constraint["satisfied_by"] == zero_satisfied
    assert set(zero_satisfied) | set(zero_constraint["violated_by"]) == {
        item["index"] for item in valid
    }
    # 按目标位置对：第 1、2 项无阈值 → met 为 null；第 3 项（阈值 0）→ met 即等号判断。
    for item in valid:
        assert item["per_metric"][0]["met"] is None
        assert item["per_metric"][1]["met"] is None
        assert item["per_metric"][2]["met"] == (item["per_metric"][2]["value"] == 0)
        # 同一 metric 的三项读取的是同一测量。
        assert item["per_metric"][0]["value"] == item["per_metric"][2]["value"]

    # 确定性：同一批真实运行的已落盘测量重复求值，排序逐字段一致
    run_ids = [entry["run_id"] for entry in declared["entries"] if entry.get("run_id")]
    assert len(run_ids) >= 2
    repeat = runtime_tools.compare_runs(
        ctx,
        run_ids,
        objectives=[
            {"metric": "error_count", "direction": "minimize", "threshold": None},
            {"metric": "mean_iou", "direction": "maximize", "threshold": None},
        ],
        golden=golden.as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
    )
    assert repeat["ok"] is True, repeat.get("error")
    again = runtime_tools.compare_runs(
        ctx,
        run_ids,
        objectives=[
            {"metric": "error_count", "direction": "minimize", "threshold": None},
            {"metric": "mean_iou", "direction": "maximize", "threshold": None},
        ],
        golden=golden.as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
    )
    # 确定性：两次独立 compare_runs 的 selection（排名、约束、最优、覆盖、精度块）
    # 逐字段一致，不只比排名首项。
    assert repeat["selection"] == again["selection"]
    assert repeat["selection"]["best_run_id"] == again["selection"]["best_run_id"]
    # 并列稳定序（非空）：清单恰好是 [R, R]（同一真实 run 两次，不去重），两次测量
    # 完全相同，排序目标键相等，组内按请求位置；不对第三个 run 的测量作任何假设。
    dup_ids = [run_ids[0], run_ids[0]]
    dup = runtime_tools.compare_runs(
        ctx,
        dup_ids,
        objectives=[
            {"metric": "error_count", "direction": "minimize", "threshold": None},
            {"metric": "mean_iou", "direction": "maximize", "threshold": None},
        ],
        golden=golden.as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
    )
    assert dup["ok"] is True, dup.get("error")
    dup_ranking = dup["selection"]["ranking"]
    assert [item["valid"] for item in dup_ranking] == [True, True], dup_ranking
    assert [item["index"] for item in dup_ranking] == [1, 2]
    assert [item["run_id"] for item in dup_ranking] == dup_ids
    # 目标键 = sort_key 去掉末尾的兜底序号（index）；两项必须真正并列。
    assert dup_ranking[0]["sort_key"][:-1] == dup_ranking[1]["sort_key"][:-1]
    assert dup_ranking[0]["sort_key"][-1] == 1
    assert dup_ranking[1]["sort_key"][-1] == 2
    assert [item["rank"] for item in dup_ranking] == [1, 2]
    # 并列时最优取请求中的第一次出现。
    assert dup["selection"]["best_index"] == 1
    assert dup["selection"]["best_run_id"] == run_ids[0]

    # 异常候选（非空）：对同一批真实 run 声明几何类目标但不给 Golden，
    # 几何不可得，公开 compare 必须给出确实的 invalid_reason 分类，而不是空列表。
    no_golden = runtime_tools.compare_runs(
        ctx,
        run_ids,
        objectives=[{"metric": "error_count", "direction": "minimize", "threshold": None}],
        image_path=str(COIN_IMAGE),
    )
    assert no_golden["ok"] is True, no_golden.get("error")
    no_golden_ranking = no_golden["selection"]["ranking"]
    assert no_golden_ranking, no_golden_ranking
    assert all(not item["valid"] for item in no_golden_ranking)
    assert no_golden["selection"]["best_index"] is None
    assert no_golden["selection"]["best_run_id"] is None
    assert no_golden["selection"]["best_note"]
    for item in no_golden_ranking:
        assert item["invalid_reason"]["kind"] == "non_applicable", item["invalid_reason"]

    # 阈值边界（最终最小裁决）：清单只含一个真实 run 的两次出现（[R, R]，公开契约
    # 要求至少两个 run_id），两项测量相同；阈值取其经公开测量得到的 mean_iou。
    # 同一次请求用重复 metric 给出第二阈值 value+1e-6：
    # - 阈值 == 测量值 → maximize 约束含等号，两项都 satisfied；
    # - 阈值 = 值 + 1e-6 → 两项都 violated。
    # 不假设其他 run 的测量，也顺带覆盖已修的「重复目标按位置汇总」。
    measured_run = next(
        item for item in repeat["selection"]["ranking"] if item["valid"]
    )
    # repeat 用的是两项目标（error_count、mean_iou），mean_iou 在第 2 项；
    # 与上面 declared 的四项目标是两次不同请求，索引不可混用。
    assert [m["metric"] for m in measured_run["per_metric"]] == ["error_count", "mean_iou"]
    measured_iou = measured_run["per_metric"][1]["value"]
    # 边界阈值取**公开回执里的同义测量**：repeat 的 ranking 项（compare 读取器）。
    # 阈值与边界必须指向同一个真实 run——用 measured_run 自己的 run_id 两次，
    # 不再假设它就是 run_ids[0]（ranking 是排序后的序列，首项未必是请求首项）。
    raw_iou = measured_iou
    assert raw_iou == measured_run["per_metric"][1]["value"]
    measured_run_id = measured_run["run_id"]
    assert measured_run_id in run_ids
    assert round(
        declared_by_index[measured_run["index"]]["geometry"]["mean_iou"], 6
    ) == raw_iou
    boundary = runtime_tools.compare_runs(
        ctx,
        [measured_run_id, measured_run_id],
        objectives=[
            {"metric": "mean_iou", "direction": "maximize", "threshold": raw_iou},
            {"metric": "mean_iou", "direction": "maximize", "threshold": raw_iou + 1e-6},
        ],
        golden=golden.as_dict(include_runs=True),
        image_path=str(COIN_IMAGE),
    )
    assert boundary["ok"] is True, boundary.get("error")
    equal_constraint, above_constraint = boundary["selection"]["constraints"]
    assert equal_constraint["threshold"] == raw_iou
    assert equal_constraint["satisfied_by"] == [1, 2]
    assert equal_constraint["violated_by"] == []
    assert above_constraint["threshold"] == raw_iou + 1e-6
    assert above_constraint["satisfied_by"] == []
    assert above_constraint["violated_by"] == [1, 2]

    # 原程序与图像字节不变
    assert _sha(COIN_SCRIPT) == source_before
    assert _sha(COIN_IMAGE) == image_before
