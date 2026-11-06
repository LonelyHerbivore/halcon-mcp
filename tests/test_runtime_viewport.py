"""M11：Agent Viewport 的纯逻辑测试（不启动 HALCON、不需要 Worker 绑定）。

覆盖三条**不依赖真实渲染**的契约：

1. 几何：视口/缩放/中心 → 整数 ROI、display 网格、保真度标签（T11-V1/V2/V3 的
   数学部分）；连续与整数两种双向坐标映射互逆，且整数映射与 HALCON
   ``zoom_image_size`` 的 nearest 规则一致；
2. 状态：zoom/pan/focus 的更新是纯算术（无栅格化），参数冲突与非法值在**启动
   Worker 之前**被拒绝；
3. 生命周期与预算：view LRU/失效原因、图层校验、捕获像素上限。

真实 HALCON 的逐像素、PNG 位深与图层渲染由 ``tests/test_runtime_halcon.py``
（T11-V1..V7）覆盖；MCP 端到端工具轨迹见 ``scripts/e2e_m11_viewport.py``。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime import viewport_contract as vc
from halcon_mcp.runtime.contract import ContractError

pytest.importorskip("mcp")

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 几何：1:1 / 整数放大 / 非整数放大 / 缩小
# ---------------------------------------------------------------------------


def _geometry(
    zoom: float,
    *,
    width: int = 4000,
    height: int = 3000,
    center_row: float | None = None,
    center_column: float | None = None,
    viewport: tuple[int, int] = (800, 600),
) -> vc.ViewGeometry:
    return vc.compute_geometry(
        width=width,
        height=height,
        center_row=(height - 1) / 2.0 if center_row is None else center_row,
        center_column=(width - 1) / 2.0 if center_column is None else center_column,
        zoom=zoom,
        viewport_width=viewport[0],
        viewport_height=viewport[1],
    )


def test_1to1_display_is_exactly_the_viewport() -> None:
    """T11-V1 的几何前提：zoom=1 时显示网格恰好等于视口，无需重采样。"""
    geometry = _geometry(1.0)
    assert (geometry.roi_width, geometry.roi_height) == (800, 600)
    assert (geometry.display_width, geometry.display_height) == (800, 600)
    assert geometry.fidelity == vc.FIDELITY_EXACT_1TO1
    assert geometry.resampled is False


@pytest.mark.parametrize("zoom", [2.0, 4.0, 8.0])
def test_integer_zoom_halves_the_roi_and_keeps_the_display(zoom: float) -> None:
    """T11-V2：连续 zoom ×2/×4/×8 后显示尺寸恒定，ROI 按倍率收缩且中心不动。"""
    geometry = _geometry(zoom)
    assert geometry.display_width == 800
    assert geometry.display_height == 600
    assert geometry.roi_width == int(800 / zoom)
    assert geometry.roi_height == int(600 / zoom)
    assert geometry.scale_row == pytest.approx(zoom)
    assert geometry.scale_column == pytest.approx(zoom)
    assert geometry.fidelity == vc.FIDELITY_NEAREST_INTEGER_UPSCALE
    # 中心不动：ROI 的中点仍是请求的中心（误差 <= 0.5 px，整数网格固有）
    center_row = (geometry.roi_row1 + geometry.roi_row2) / 2.0
    center_column = (geometry.roi_column1 + geometry.roi_column2) / 2.0
    assert abs(center_row - 1499.5) <= 0.5
    assert abs(center_column - 1999.5) <= 0.5


def test_fractional_zoom_is_labelled_resampled_not_lossless() -> None:
    """T11-V3：非整数放大必须明确标注重采样，不能称为原始无损。"""
    geometry = _geometry(1.5)
    assert geometry.fidelity == vc.FIDELITY_NEAREST_FRACTIONAL_UPSCALE
    assert geometry.resampled is True
    assert geometry.scale_column != pytest.approx(round(geometry.scale_column))


def test_downscale_is_labelled_resampled() -> None:
    geometry = _geometry(0.5)
    assert geometry.fidelity == vc.FIDELITY_NEAREST_DOWNSCALE
    assert geometry.resampled is True
    assert geometry.roi_width == 1600


def test_zoom_is_clamped_to_supported_range() -> None:
    assert _geometry(vc.MAX_ZOOM * 10).zoom == vc.MAX_ZOOM
    assert _geometry(vc.MIN_ZOOM / 10).zoom == vc.MIN_ZOOM


def test_center_near_border_clips_roi_and_reports_it() -> None:
    """边界视野：ROI 被裁到图像内，且 ``clipped_to_image`` 如实标注。"""
    geometry = _geometry(1.0, center_row=0.0, center_column=0.0)
    assert (geometry.roi_row1, geometry.roi_column1) == (0, 0)
    assert geometry.clipped is True
    assert geometry.roi_row2 <= 2999
    assert geometry.as_dict()["native_roi"]["clipped_to_image"] is True


def test_tiny_image_is_not_padded() -> None:
    geometry = _geometry(1.0, width=100, height=80)
    assert (geometry.roi_width, geometry.roi_height) == (100, 80)
    assert (geometry.display_width, geometry.display_height) == (100, 80)
    assert geometry.fidelity == vc.FIDELITY_EXACT_1TO1


def test_roi_override_rejects_out_of_range() -> None:
    with pytest.raises(ContractError) as excinfo:
        vc.compute_geometry(
            width=100,
            height=100,
            center_row=50,
            center_column=50,
            zoom=1.0,
            viewport_width=800,
            viewport_height=600,
            roi_override=[0, 0, 100, 99],
        )
    assert excinfo.value.kind == vc.KIND_ROI_OUT_OF_RANGE


# ---------------------------------------------------------------------------
# 双向坐标映射
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("zoom", [1.0, 2.0, 3.0, 0.5])
def test_integer_mapping_is_self_consistent(zoom: float) -> None:
    """``display_to_source`` 与 ``source_to_display`` 必须互为逆（T11-V2）。"""
    geometry = _geometry(zoom, center_row=1234.5, center_column=2345.5)
    for row in range(0, geometry.display_height, 53):
        for column in range(0, geometry.display_width, 47):
            source_row, source_column = vc.display_to_source(geometry, row, column)
            back = vc.source_to_display(geometry, source_row, source_column)
            if not back["visible"]:
                # 缩小显示时源像素可能被跳过，但「它显示在哪些 display 像素」必须为空。
                assert zoom < 1.0
                continue
            assert back["first"][0] <= row <= back["last"][0]
            assert back["first"][1] <= column <= back["last"][1]


def test_integer_mapping_uses_floor_rule() -> None:
    """与 HALCON ``zoom_image_size`` 实测的 nearest 规则一致：floor(d*in/out)。"""
    geometry = _geometry(2.0)
    for display_row, display_column in ((0, 0), (1, 1), (599, 799), (300, 401)):
        expected_row = geometry.roi_row1 + (
            display_row * geometry.roi_height // geometry.display_height
        )
        expected_column = geometry.roi_column1 + (
            display_column * geometry.roi_width // geometry.display_width
        )
        assert vc.display_to_source(geometry, display_row, display_column) == (
            expected_row,
            expected_column,
        )


def test_continuous_mapping_round_trips() -> None:
    geometry = _geometry(3.0)
    for row, column in ((0.0, 0.0), (123.25, 456.75), (599.99, 799.99)):
        source_row, source_column = vc.display_to_source_continuous(geometry, row, column)
        back_row, back_column = vc.source_to_display_continuous(geometry, source_row, source_column)
        assert back_row == pytest.approx(row, abs=1e-9)
        assert back_column == pytest.approx(column, abs=1e-9)


def test_mapping_documentation_is_present() -> None:
    payload = _geometry(2.0).mapping()
    assert payload["roi_inclusive"] is True
    assert payload["roi_order"] == ["row1", "column1", "row2", "column2"]
    assert "floor" in payload["display_to_source"]
    assert "continuous" in payload


# ---------------------------------------------------------------------------
# 状态更新：zoom / pan / focus
# ---------------------------------------------------------------------------


def test_zoom_update_is_multiplicative_without_drift() -> None:
    """>> 连续 ×2 三次必须精确等于 ×8（不允许先栅格化再反算）。"""
    zoom = 1.0
    for _ in range(3):
        _, _, zoom = vc.apply_zoom(100.0, 100.0, zoom, 2.0)
    assert zoom == pytest.approx(8.0)


def test_zoom_rejects_non_positive_factor() -> None:
    for bad in (0.0, -1.0, float("inf"), float("nan")):
        with pytest.raises(ContractError):
            vc.apply_zoom(0.0, 0.0, 1.0, bad)


def test_pan_is_in_display_pixels() -> None:
    """pan 单位是显示像素：zoom ×2 时同样的 pan 只移动一半的原图距离。"""
    row, _ = vc.apply_pan(100.0, 0.0, 1.0, 10.0, 0.0)
    assert row == pytest.approx(110.0)
    row2, _ = vc.apply_pan(100.0, 0.0, 2.0, 10.0, 0.0)
    assert row2 == pytest.approx(105.0)


def test_clamp_center_keeps_center_inside_image() -> None:
    assert vc.clamp_center(-5.0, 999.0, width=100, height=50) == (0.0, 99.0)


def test_focus_fits_bbox_with_padding() -> None:
    center_row, center_column, zoom = vc.fit_zoom_and_center(
        box_row1=100.0,
        box_column1=200.0,
        box_row2=139.0,
        box_column2=259.0,
        viewport_width=800,
        viewport_height=600,
        padding=0.0,
        inclusive=True,
    )
    assert (center_row, center_column) == (119.5, 229.5)
    # 40 行 x 60 列的 bbox（含端点）在 800x600 视口里由**宽度**受限：
    # min(600/40, 800/60) = 13.33
    assert zoom == pytest.approx(800 / 60.0)


def test_focus_honours_padding() -> None:
    _, _, tight = vc.fit_zoom_and_center(
        box_row1=0.0, box_column1=0.0, box_row2=99.0, box_column2=99.0,
        viewport_width=800, viewport_height=600, padding=0.0, inclusive=True,
    )
    _, _, padded = vc.fit_zoom_and_center(
        box_row1=0.0, box_column1=0.0, box_row2=99.0, box_column2=99.0,
        viewport_width=800, viewport_height=600, padding=1.0, inclusive=True,
    )
    assert padded == pytest.approx(tight / 3.0)


def test_focus_rejects_negative_padding() -> None:
    with pytest.raises(ContractError):
        vc.fit_zoom_and_center(
            box_row1=0.0, box_column1=0.0, box_row2=1.0, box_column2=1.0,
            viewport_width=100, viewport_height=100, padding=-0.1,
        )


# ---------------------------------------------------------------------------
# 请求校验：非法参数必须在启动 Worker 前被拒绝
# ---------------------------------------------------------------------------


def test_open_view_requires_exactly_one_source() -> None:
    with pytest.raises(ContractError):
        vc.OpenViewRequest()
    with pytest.raises(ContractError):
        vc.OpenViewRequest(image_path="a.png", image_ref="run_a:Image")


def test_open_view_validates_viewport_and_zoom() -> None:
    for width, height in ((1, 100), (100, 10_000)):
        with pytest.raises(ContractError):
            vc.OpenViewRequest(image_path="a.png", viewport_width=width, viewport_height=height)
    for zoom in (0.0, -1.0, vc.MAX_ZOOM * 2):
        with pytest.raises(ContractError):
            vc.OpenViewRequest(image_path="a.png", zoom=zoom)


def test_update_view_rejects_conflicting_intents() -> None:
    for kwargs in (
        {"center_row": 1.0},
        {"pan_row": 1.0},
        {"zoom": 2.0, "zoom_factor": 2.0},
        {"focus_object_ref": "run_a:R", "center_row": 1.0, "center_column": 2.0},
        {"focus_object_ref": "run_a:R", "zoom": 2.0},
        {"focus_index": 3},
    ):
        with pytest.raises(ContractError):
            vc.UpdateViewRequest(view_id="view_abc123", **kwargs)


def test_update_view_requires_valid_view_id() -> None:
    for bad in ("", "view_", "abc123", "view_ab-c"):
        with pytest.raises(ContractError):
            vc.UpdateViewRequest(view_id=bad)


def test_capture_view_validates_mode_and_roi() -> None:
    with pytest.raises(ContractError):
        vc.CaptureViewRequest(view_id="view_abc123", mode="raw")
    with pytest.raises(ContractError):
        vc.CaptureViewRequest(view_id="view_abc123", roi=[1, 2, 3])
    with pytest.raises(ContractError):
        vc.CaptureViewRequest(view_id="view_abc123", max_pixels=0)


def test_capture_mode_flags() -> None:
    assert vc.CaptureViewRequest(view_id="view_abc123").wants_display is True
    assert vc.CaptureViewRequest(view_id="view_abc123").wants_native_roi is False
    both = vc.CaptureViewRequest(view_id="view_abc123", mode=vc.MODE_BOTH)
    assert both.wants_display and both.wants_native_roi
    roi_only = vc.CaptureViewRequest(view_id="view_abc123", mode=vc.MODE_NATIVE_ROI)
    assert roi_only.wants_native_roi and not roi_only.wants_display


# ---------------------------------------------------------------------------
# 图层
# ---------------------------------------------------------------------------


def test_default_layers_only_show_the_source_image() -> None:
    layers = vc.default_layers()
    assert layers[vc.LAYER_IMAGE]["enabled"] is True
    for name in (vc.LAYER_REGIONS, vc.LAYER_XLD, vc.LAYER_INDICES):
        assert layers[name]["enabled"] is False


def test_merge_layers_is_a_partial_update() -> None:
    base = vc.merge_layers(base=None, update={"regions": {"enabled": True, "region_ref": "r:Boxes"}})
    merged = vc.merge_layers(base=base, update={"regions": {"mode": "fill"}})
    assert merged[vc.LAYER_REGIONS]["enabled"] is True
    assert merged[vc.LAYER_REGIONS]["region_ref"] == "r:Boxes"
    assert merged[vc.LAYER_REGIONS]["mode"] == "fill"
    # 未涉及的图层保持默认
    assert merged[vc.LAYER_XLD]["enabled"] is False


def test_merge_layers_rejects_unknown_layer_and_bad_values() -> None:
    for update in (
        {"Region": {"enabled": True}},
        {"regions": {"color": [300, 0, 0]}},
        {"regions": {"mode": "hatch"}},
        {"regions": {"alpha": 2.0}},
        {"indices": {"format": "no-placeholder"}},
        {"regions": True},
    ):
        with pytest.raises(ContractError):
            vc.merge_layers(base=None, update=update)


def test_enabled_layers_reports_every_key() -> None:
    enabled = vc.enabled_layers(vc.default_layers())
    assert set(enabled) == set(vc.LAYER_KEYS)
    assert enabled[vc.LAYER_IMAGE] is True


def test_iter_layer_refs_collects_references() -> None:
    layers = vc.merge_layers(
        base=None,
        update={
            "regions": {"enabled": True, "region_ref": "run_a:Boxes"},
            "xld": {"enabled": True, "xld_ref": "run_a:Contours"},
            "indices": {"enabled": True, "region_ref": "run_a:Boxes"},
        },
    )
    refs = sorted(vc.iter_layer_refs(layers))
    assert ("xld", "run_a:Contours") in refs
    assert ("regions", "run_a:Boxes") in refs
    assert ("indices", "run_a:Boxes") in refs


# ---------------------------------------------------------------------------
# 显示映射
# ---------------------------------------------------------------------------


def test_linear_mapping_declares_its_lossiness() -> None:
    mapping = vc.linear_display_mapping(source_min=10.0, source_max=20.0, dtype="real")
    assert mapping["lossless"] is False
    assert mapping["scale"] == pytest.approx(25.5)
    assert mapping["offset"] == pytest.approx(-255.0)
    assert mapping["target"] == "byte[0,255]"
    assert "9100" not in mapping["note"]
    assert "原始数值" in mapping["note"]


def test_linear_mapping_handles_constant_image() -> None:
    mapping = vc.linear_display_mapping(source_min=5.0, source_max=5.0, dtype="real")
    assert mapping["scale"] == pytest.approx(1.0)
    assert mapping["formula"].startswith("display = clip")


def test_png_native_channels_exclude_two_and_four() -> None:
    """§5.1 回归：PNG 原生通道判据必须是 1/3，不能是 ``<= 4``。

    HALCON ``write_image(...,'png')`` 对 2/4 通道报 ``#9005``；判据放宽会让整条
    capture 失败，而不是「降通道 + 声明」。
    """
    assert vc.PNG_NATIVE_CHANNELS == (1, 3)
    assert vc.PNG_NATIVE_DTYPES == ("byte", "uint2")


def test_channel_display_mapping_declares_the_reduction() -> None:
    two = vc.channel_display_mapping(source_channels=2, used_channels=[1])
    assert two["kind"] == "channel_reduced_to_png"
    assert two["preview_channels"] == 1
    assert two["used_channels"] == [1]
    assert two["channel_truncated"] is True
    assert two["lossless"] is False

    four = vc.channel_display_mapping(source_channels=4, used_channels=[1, 2, 3])
    assert four["preview_channels"] == 3
    assert four["used_channels"] == [1, 2, 3]
    assert four["channel_truncated"] is True


# ---------------------------------------------------------------------------
# 工具层：参数校验与透传（不启动 Worker）
# ---------------------------------------------------------------------------


class _FakeController:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def view(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        image_path: Path | None = None,
        timeout_seconds: float = 60.0,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "action": action,
                "payload": payload,
                "image_path": image_path,
                "timeout_seconds": timeout_seconds,
            }
        )
        return {"ok": True, "status": "ok", "view_id": payload.get("view_id") or "view_abc123"}


@pytest.fixture()
def view_ctx(workdir: Path) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=_FakeController(), runs_dir=workdir / "runs"
    )


def test_open_view_passes_request_through(view_ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.open_view(
        view_ctx, image_path=str(PROJECT_ROOT / "x.png"), viewport_width=320, viewport_height=240
    )
    assert payload["ok"] is True
    call = view_ctx.controller.calls[-1]  # type: ignore[union-attr]
    assert call["action"] == "open"
    assert call["payload"]["viewport_width"] == 320
    assert call["image_path"] == PROJECT_ROOT / "x.png"


def test_open_view_rejects_two_sources_before_worker(
    view_ctx: runtime_tools.RuntimeToolContext,
) -> None:
    payload = runtime_tools.open_view(view_ctx, image_path="a.png", image_ref="run_a:Image")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_request"
    assert view_ctx.controller.calls == []  # type: ignore[union-attr]


def test_update_view_rejects_zoom_conflict(view_ctx: runtime_tools.RuntimeToolContext) -> None:
    payload = runtime_tools.update_view(view_ctx, "view_abc123", zoom=2.0, zoom_factor=3.0)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_request"
    assert view_ctx.controller.calls == []  # type: ignore[union-attr]


def test_capture_view_passes_pagination_and_layers(
    view_ctx: runtime_tools.RuntimeToolContext,
) -> None:
    payload = runtime_tools.capture_view(
        view_ctx,
        "view_abc123",
        mode="both",
        roi=[1, 2, 3, 4],
        include_layers=False,
        max_pixels=1_000,
    )
    assert payload["ok"] is True
    sent = view_ctx.controller.calls[-1]["payload"]  # type: ignore[union-attr]
    assert sent["mode"] == "both"
    assert sent["roi"] == [1, 2, 3, 4]
    assert sent["include_layers"] is False
    assert sent["max_pixels"] == 1_000


def test_view_tools_reject_without_runtime(workdir: Path) -> None:
    disabled = runtime_tools.RuntimeToolContext(controller=None, runs_dir=workdir / "runs")
    for payload in (
        runtime_tools.open_view(disabled, image_path="a.png"),
        runtime_tools.update_view(disabled, "view_abc123", zoom=2.0),
        runtime_tools.capture_view(disabled, "view_abc123"),
        runtime_tools.close_views(disabled),
    ):
        assert payload["ok"] is False
        assert payload["error"]["code"] == "runtime_disabled"


# ---------------------------------------------------------------------------
# MCP schema
# ---------------------------------------------------------------------------


def _server(view_ctx: runtime_tools.RuntimeToolContext) -> Any:
    from halcon_mcp.server.runtime_mcp_server import create_server

    return create_server(view_ctx)


def test_runtime_server_exposes_eight_tools(view_ctx: runtime_tools.RuntimeToolContext) -> None:
    """M11 的 8 个工具全部保留；M12 追加三个实验工具；Ticket #8 追加归属查询。

    M12 只**新增**工具，原八工具的 schema 与行为未改（见 M12 开发报告 §3）；
    Ticket #8 的 ``get_experiment_status`` 让调用方在取消/断连后读到归属与中断原因；
    #40/#41 再追加纯源码读取与显式编辑，合计 14 个；知识 MCP 仍严格 7 个工具。
    """
    listed = asyncio.run(_server(view_ctx).list_tools())
    names = sorted(tool.name for tool in listed)
    assert names == sorted([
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
    ])


def test_view_tool_schemas_expose_expected_fields(
    view_ctx: runtime_tools.RuntimeToolContext,
) -> None:
    schemas = {tool.name: tool.input_schema for tool in asyncio.run(_server(view_ctx).list_tools())}
    assert {
        "image_path",
        "image_ref",
        "run_id",
        "viewport_width",
        "viewport_height",
        "zoom",
        "center_row",
        "center_column",
        "layers",
    } <= set(schemas["open_view"]["properties"])
    assert {
        "view_id",
        "center_row",
        "center_column",
        "pan_row",
        "pan_column",
        "zoom",
        "zoom_factor",
        "focus_object_ref",
        "focus_index",
        "focus_padding",
        "layers",
    } <= set(schemas["update_view"]["properties"])
    assert {
        "view_id",
        "mode",
        "roi",
        "include_layers",
        "layers",
        "max_pixels",
    } <= set(schemas["capture_view"]["properties"])
    assert schemas["capture_view"]["required"] == ["view_id"]


def test_capture_tool_returns_text_only_when_no_image(
    view_ctx: runtime_tools.RuntimeToolContext,
) -> None:
    """没有图像产物时只能返回 JSON 文本（不能凭空造图片内容块）。"""
    result = asyncio.run(_server(view_ctx).call_tool("capture_view", {"view_id": "view_abc123"}))
    text = "".join(block.text for block in result.content if block.type == "text")  # type: ignore[union-attr]
    payload = json.loads(text)
    assert payload["ok"] is True
    assert all(block.type == "text" for block in result.content)


def test_knowledge_server_still_has_seven_tools(workdir: Path) -> None:
    """T11 回归：知识 MCP 不因为新增 Viewport 而多出工具。"""
    from halcon_mcp.server.mcp_server import create_server
    from halcon_mcp.server.tools import ToolContext

    server = create_server(ToolContext(config=None, kb=None, unavailable_reason="测试"))  # type: ignore[arg-type]
    names = sorted(tool.name for tool in asyncio.run(server.list_tools()))
    assert names == [
        "get_guide_links",
        "get_operator",
        "halcon_usage_guide",
        "read_example",
        "read_guide_section",
        "search_examples",
        "search_knowledge",
    ]
