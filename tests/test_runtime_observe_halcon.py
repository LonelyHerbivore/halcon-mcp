"""M13（#34）：``run_hdevelop(observe=...)`` 的真实 HALCON 24.11 端到端测试。

运行方式（与 M9/M10/M11 相同，借用独立 Runtime 环境的 site-packages）::

    PYTHONPATH="D:/Halcon MCP/.venv-runtime/Lib/site-packages;src" \\
        .venv/Scripts/python.exe -m pytest tests/test_runtime_observe_halcon.py -q

覆盖 #34 验收：一次执行、16 枚 Region 统计与叠加图、源文件指纹不变、失败与
部分成功、旧版兼容。硬币数量是**工作流断言**，不替代独立 Golden 精度验收。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.contract import STATUS_OK, RunRequest
from halcon_mcp.writers.hdevelop import render_program

pytest.importorskip("halcon")

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _coin_image() -> Path:
    """硬币素材是被 gitignore 的本机测试资源，可能只在主工作树。

    并行 worktree 里 ``PROJECT_ROOT/halcon test`` 不存在，但主项目根下有；
    两处都找一遍，找不到就让 pytest 明确 skip（不制造假绿）。
    """
    candidates = (PROJECT_ROOT / "halcon test" / "test img.png", Path(r"D:\Halcon MCP\halcon test\test img.png"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.skip(f"缺少硬币测试图（已查 {[str(p) for p in candidates]}）")
    raise AssertionError("unreachable")


COIN_IMAGE = _coin_image()
EXPECTED_COUNT = 16
EXPECTED_AREA_RANGE = (1592, 1740)

COIN_STATEMENTS = (
    f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
    "mean_image (Image, MeanImage, 51, 51)",
    "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
    "closing_circle (RegionDyn, RegionClosed, 2.0)",
    "fill_up (RegionClosed, RegionFilled)",
    "opening_circle (RegionFilled, RegionOpened, 1.0)",
    "connection (RegionOpened, ConnectedRegions)",
    "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], 'and', [900, 0.70], [1800, 1.0])",
    "gen_contour_region_xld (SelectedRegions, CoinsXld, 'border')",
    "count_obj (SelectedRegions, CoinCount)",
    "area_center (SelectedRegions, Area, Row, Column)",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("m13-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


@pytest.fixture(scope="module")
def coin_script(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("m13-scripts") / "detect_coins.hdev"
    path.write_text(render_program(statements=COIN_STATEMENTS), encoding="utf-8")
    return path


@pytest.fixture()
def ctx(runtime: controller.RuntimeController) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=runtime, runs_dir=runtime.config.resolved_runs_dir()
    )


# ---------------------------------------------------------------------------
# 正常路径：一次调用拿到 16 枚统计 + 叠加图
# ---------------------------------------------------------------------------


def test_observe_returns_16_regions_and_overlay_in_one_call(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    script_sha = _sha(coin_script)
    image_sha = _sha(COIN_IMAGE)
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        outputs=["CoinCount", "Area"],
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "metrics": ["count", "area", "center"],
            "preview": True,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    assert payload["ok"] is True, payload.get("failure")
    assert payload["status"] == STATUS_OK
    assert payload["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]

    observation = payload["observation"]
    assert observation["status"] == "ok", observation.get("errors")
    assert observation["succeeded"] == ["regions", "preview"]
    assert observation["acceptance"] == "not_evaluated"

    regions = observation["results"]["regions"]
    assert regions["count"] == EXPECTED_COUNT
    areas = [entry["area"] for entry in regions["objects"]]
    assert len(areas) == EXPECTED_COUNT
    assert min(areas) == EXPECTED_AREA_RANGE[0]
    assert max(areas) == EXPECTED_AREA_RANGE[1]
    # 与同一次 run 里 HALCON 自己算出的 Area 逐项一致（同一次计算，不是重跑）。
    assert areas == payload["variables"]["Area"]["items"]

    preview = observation["results"]["preview"]
    assert preview["ok"] is True
    assert preview["diagnostic"] is True
    assert preview["view_id"].startswith("view_")
    display = preview["display"]
    assert Path(display["path"]).is_file()
    assert display["fidelity"] == "exact_native_1to1"
    assert display["width"] == 300 and display["height"] == 300

    # 源文件与输入只读：指纹不变。
    assert _sha(coin_script) == script_sha
    assert _sha(COIN_IMAGE) == image_sha


def test_observe_preview_draws_every_region(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    """16 枚 Region 必须都画出来：只画一个是最容易漏掉的回归（#34 实测过）。"""
    import halcon as ha

    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "preview": True,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    preview = payload["observation"]["results"]["preview"]
    assert preview["ok"] is True, preview.get("error")
    applied = {entry["layer"]: entry for entry in preview["display"]["layers"]}
    assert applied["regions"]["objects"] == EXPECTED_COUNT

    plain_view = ctx.controller.view(  # type: ignore[union-attr]
        "open",
        {
            "image_ref": f"{payload['run_id']}:Image",
            "run_id": payload["run_id"],
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    plain = ctx.controller.view(  # type: ignore[union-attr]
        "capture", {"view_id": plain_view["view_id"], "mode": "display", "include_layers": False}
    )
    base = ha.read_image(str(plain["display"]["path"]))
    drawn = ha.read_image(str(preview["display"]["path"]))
    diff = ha.threshold(ha.abs_diff_image(base, drawn, 1.0), 1, 255)
    # 16 圈轮廓的像素面积远大于「只画一圈」；逐对象边界实测约 176–184 px。
    changed = int(ha.area_center(diff)[0][0])
    assert changed > EXPECTED_COUNT * 100, f"叠加只改变了 {changed} 像素，疑似只画了部分对象"
    assert int(ha.count_obj(ha.connection(diff))) == EXPECTED_COUNT


def test_observe_runs_hdevelop_exactly_once(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    """观察不触发第二次执行：run 目录只新增一次算法 run。"""
    runs_dir = ctx.runs_dir
    before = len(list(runs_dir.iterdir()))
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "xld": "CoinsXld",
            "metrics": ["count"],
            "region_stats": ["mean"],
            "preview": True,
        },
    )
    assert payload["observation"]["single_execution"]["hdevelop_runs"] == 1
    after = len(list(runs_dir.iterdir()))
    assert after == before + 1, f"一次 observe 请求产生了 {after - before} 个 run 目录"
    run_dir = runs_dir / payload["run_id"]
    run_json = (run_dir / "run.json").read_text(encoding="utf-8")
    assert payload["run_id"] in run_json


def test_observe_region_stats_follow_domain_and_channel(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={
            "image": "Image",
            "regions": "SelectedRegions",
            "region_stats": ["mean", "stddev", "valid_pixel_count"],
        },
    )
    observation = payload["observation"]
    assert observation["status"] == "ok", observation.get("errors")
    stats = observation["results"]["region_stats"]
    assert stats["region_count"] == EXPECTED_COUNT
    assert stats["domain_policy"] == "intersection"
    assert len(stats["items"]) == EXPECTED_COUNT
    first = stats["items"][0]
    assert first["sample_count"] == first["region_area"]
    assert isinstance(first["metrics"]["mean"], float)


def test_observe_xld_is_inspected_by_same_contract(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={"xld": "CoinsXld", "metrics": ["count", "length", "bbox"]},
    )
    xld = payload["observation"]["results"]["xld"]
    assert xld["count"] == EXPECTED_COUNT
    assert xld["object_type"] == "xld"
    assert all(entry["point_count"] > 0 for entry in xld["objects"])


# ---------------------------------------------------------------------------
# 兼容：省略 observe 时不额外捕获、不渲染
# ---------------------------------------------------------------------------


def test_without_observe_keeps_legacy_behaviour(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        outputs=["CoinCount"],
        capture_iconic=["Image"],
    )
    assert payload["ok"] is True
    assert payload["variables"]["CoinCount"]["items"] == [EXPECTED_COUNT]
    assert "observation" not in payload
    assert "capture_plan" not in payload
    # 只捕获显式声明的 Image：观察用的 SelectedRegions 不应被顺带留下。
    assert payload["object_refs"]["iconic"] == ["Image"]


# ---------------------------------------------------------------------------
# 失败路径
# ---------------------------------------------------------------------------


def test_missing_variable_is_observation_error_not_execution_error(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={"regions": "NotARegion", "metrics": ["count"]},
    )
    assert payload["ok"] is True
    assert payload["status"] == STATUS_OK
    observation = payload["observation"]
    assert observation["status"] == "failed"
    assert observation["failed"] == ["regions"]
    assert observation["errors"][0]["kind"] in ("object_not_found", "observation_failed")


def test_execution_failure_skips_observation(
    ctx: runtime_tools.RuntimeToolContext, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.hdev"
    broken.write_text(
        render_program(statements=("B := )(",)), encoding="utf-8"
    )
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(broken),
        observe={"image": "Image", "regions": "SelectedRegions", "preview": True},
    )
    assert payload["ok"] is False
    assert payload["status"] != STATUS_OK
    # 行号随生成器的 XML 结构变化，这里只要求「能指到出错那一行」。
    assert payload["failure"]["physical_line"] >= 1
    assert payload["failure"]["statement"].strip() == "B := )("
    observation = payload["observation"]
    assert observation["status"] == "skipped"
    assert observation["reason"] == "execution_failed"


def test_partial_success_keeps_succeeded_items(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    """一项成功一项失败：真实执行结果与成功项都要保留，状态是 partial。"""
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        observe={
            "regions": "SelectedRegions",
            "xld": "NotAnXld",
            "metrics": ["count", "area"],
        },
    )
    assert payload["ok"] is True
    observation = payload["observation"]
    assert observation["status"] == "partial"
    assert observation["succeeded"] == ["regions"]
    assert observation["failed"] == ["xld"]
    assert observation["results"]["regions"]["count"] == EXPECTED_COUNT
    assert observation["errors"][0]["item"] == "xld"


def test_invalid_observe_never_executes(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    runs_dir = ctx.runs_dir
    before = len(list(runs_dir.iterdir()))
    payload = runtime_tools.run_hdevelop(
        ctx, str(coin_script), observe={"regions": "SelectedRegions", "metrics": ["nope"]}
    )
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unsupported_metric"
    assert len(list(runs_dir.iterdir())) == before


def test_observe_capture_plan_dedupes_with_explicit_capture(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    payload = runtime_tools.run_hdevelop(
        ctx,
        str(coin_script),
        capture_iconic=["Image", "SelectedRegions"],
        observe={"image": "Image", "regions": "SelectedRegions", "metrics": ["count"]},
    )
    assert payload["ok"] is True
    plan = payload["capture_plan"]
    assert plan["iconic"] == ["Image", "SelectedRegions"]
    assert plan["deduped"] is True
    assert payload["observation"]["results"]["regions"]["count"] == EXPECTED_COUNT


def test_observation_is_independent_of_execution_status(
    ctx: runtime_tools.RuntimeToolContext, coin_script: Path
) -> None:
    """执行 ok 不因观察失败被改写；观察也不会自动生成算法 PASS。"""
    payload = runtime_tools.run_hdevelop(
        ctx, str(coin_script), observe={"regions": "Nope", "metrics": ["count"]}
    )
    assert payload["ok"] is True
    assert payload["exit_status"] == 0
    observation: dict[str, Any] = payload["observation"]
    assert observation["status"] == "failed"
    assert observation["acceptance"] == "not_evaluated"
    assert "PASS" not in str(observation["status"]).upper()


def test_run_request_capture_is_unchanged_for_legacy_callers() -> None:
    """契约层兜底：RunRequest 的 capture 语义未被 observe 改动。"""
    request = RunRequest(script=Path("a.hdev"), capture_iconic=("Image",))
    assert request.capture_iconic == ("Image",)
    assert request.capture_control == ()
    assert contract.STATUS_OK == "ok"
