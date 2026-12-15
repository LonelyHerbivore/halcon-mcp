from __future__ import annotations

import json
import os
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime.observe import ObserveRequest, loop_overwrite_warning
from halcon_mcp.runtime.tools import RuntimeToolContext, run_hdevelop
from halcon_mcp.runtime.viewport_contract import linear_display_mapping
from halcon_mcp.server.runtime_mcp_server import _observe_content, create_server
from halcon_mcp.writers.hdevelop import render_program


class _Controller:
    def __init__(self, script: Path, preview_path: Path) -> None:
        self.script = script
        self.preview_path = preview_path
        self.view_calls: list[tuple[str, dict[str, Any]]] = []

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        return {
            "ok": True, "status": "ok", "exit_status": 0, "run_id": "run-1",
            "script": str(self.script), "duration_ms": 1,
            "object_refs": {"worker_epoch": "epoch-1"},
        }

    def view(
        self, action: str, payload: dict[str, Any], *, timeout_seconds: float,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        self.view_calls.append((action, payload))
        if action == "mosaic":
            return {
                "ok": True, "aggregation": "mosaic", "shown_items": 6,
                "display": {"path": str(self.preview_path), "width": 900, "height": 600,
                            "index_labels": list(range(1, 7))},
            }
        return {
            "ok": True, "view_id": "view-1", "display": {
                "path": str(self.preview_path), "width": 1, "height": 1,
            },
        }


def _script(path: Path, statements: tuple[str, ...]) -> Path:
    path.write_text(render_program(statements=statements), encoding="utf-8")
    return path


def test_mosaic_is_explicit_and_validates_limits() -> None:
    legacy = ObserveRequest(image="Image")
    assert legacy.aggregation is None
    assert legacy.preview is False

    mosaic = ObserveRequest(image="Images", aggregation="mosaic")
    assert mosaic.preview is True
    assert mosaic.max_items == 6
    assert mosaic.max_pixels == 1024 * 1024

    for values in (
        {"max_items": 10}, {"max_items": 0}, {"max_pixels": 1024 * 1025},
        {"max_dimension": 1025}, {"layout": "row"}, {"aggregation": "other"},
    ):
        options: dict[str, Any] = {"image": "Images", "aggregation": "mosaic", **values}
        with pytest.raises(ValueError):
            ObserveRequest(**options)


def test_mcp_run_receipt_emits_one_explicit_mosaic_and_preserves_legacy_path(
    tmp_path: Path,
) -> None:
    script = _script(tmp_path / "multi.hdev", ("Count := 1",))
    preview = tmp_path / "mosaic.png"
    controller = _Controller(script, preview)
    context = RuntimeToolContext(controller=controller, runs_dir=tmp_path / "runs")  # type: ignore[arg-type]

    mosaic = run_hdevelop(
        context, str(script), observe={"image": "Images", "aggregation": "mosaic"}, detail="full"
    )
    assert mosaic["observation"]["results"]["preview"]["display"]["path"] == str(preview)
    assert controller.view_calls[0][0] == "mosaic"
    assert controller.view_calls[0][1]["max_items"] == 6

    legacy = run_hdevelop(
        context, str(script), observe={"image": "Image", "preview": True}, detail="full"
    )
    assert controller.view_calls[1][0] == "open"
    assert legacy["observation"]["results"]["preview"]["display"]["path"] == str(preview)


def test_linear_mapping_note_distinguishes_png_support_from_display_mapping() -> None:
    mapping = linear_display_mapping(source_min=0, source_max=65535, dtype="uint2")
    assert mapping["lossless"] is False
    assert "uint2 源图本身可由 PNG 无损保存" in mapping["note"]
    assert "预览显示路径的有损 byte 映射" in mapping["note"]


def test_loop_overwrite_warning_and_concat_aggregation_paths(tmp_path: Path) -> None:
    loop = _script(
        tmp_path / "loop.hdev",
        ("for Index := 1 to 3 by 1", "    Image := gen_image_const('byte', 16, 16)", "endfor"),
    )
    operator_loop = _script(
        tmp_path / "operator-loop.hdev",
        (
            "for Index := 1 to 3 by 1",
            "    gen_image_const (Image, 'byte', 16, 16)", "endfor",
        ),
    )
    aggregated = _script(
        tmp_path / "aggregated.hdev",
        (
            "gen_empty_obj (Images)", "for Index := 1 to 3 by 1",
            "    gen_image_const (Image, 'byte', 16, 16)",
            "    concat_obj (Images, Image, Images)", "endfor",
        ),
    )
    rebuilt = _script(
        tmp_path / "rebuilt.hdev",
        (
            "gen_image_const (Base, 'byte', 16, 16)", "for Index := 1 to 3 by 1",
            "    gen_image_const (Part, 'byte', 16, 16)",
            "    concat_obj (Base, Part, Combined)", "endfor",
        ),
    )
    no_loop = _script(
        tmp_path / "no-loop.hdev", ("gen_image_const (Image, 'byte', 16, 16)",)
    )
    warning = loop_overwrite_warning(str(loop), ["Image"])
    assert warning["last_iteration_only"] is True
    assert "concat_obj" in warning["observation_warning"]
    operator_warning = loop_overwrite_warning(str(operator_loop), ["Image"])
    assert operator_warning["last_iteration_only"] is True
    assert loop_overwrite_warning(str(aggregated), ["Images"]) == {
        "last_iteration_only": False,
    }
    assert loop_overwrite_warning(str(rebuilt), ["Combined"])["last_iteration_only"] is True
    assert loop_overwrite_warning(str(no_loop), ["Image"]) == {"last_iteration_only": False}
    assert loop_overwrite_warning(str(loop), ["Missing"]) == {"last_iteration_only": False}
    assert loop_overwrite_warning(str(tmp_path / "missing.hdev"), ["Image"]) == {}


def test_real_halcon_mosaic_receipt_and_legacy_previews(tmp_path: Path) -> None:
    runtime_python = Path(os.environ.get(
        "HALCON_MCP_T4_RUNTIME_PYTHON",
        r"F:\HALCON-MCP\runtime\.venv\Scripts\python.exe",
    ))
    halcon_root = Path(os.environ.get(
        "HALCONROOT", r"F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady"
    ))
    halcon_bin = Path(os.environ.get("HALCON_MCP_HALCON_BIN", str(
        halcon_root / "bin" / "x64-win64"
    )))
    if not runtime_python.is_file() or not (halcon_bin / "halcon.dll").is_file():
        pytest.skip("未配置真实 HALCON Runtime Python 与 DLL")

    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

    root = tmp_path.resolve()
    script = _script(
        root / "mosaic.hdev",
        (
            "gen_empty_obj (Images)", "gen_empty_obj (Regions)", "gen_empty_obj (Contours)",
            "gen_empty_obj (RealImages)", "gen_empty_obj (Uint2Images)",
            "for Index := 1 to 12 by 1",
            "    gen_image_const (Image, 'byte', 1280, 960)",
            "    gen_rectangle1 (Region, 100, 120, 760, 1100)",
            "    gen_contour_polygon_xld (Contour, [300,300,600,600], [400,800,800,400])",
            "    concat_obj (Images, Image, Images)",
            "    concat_obj (Regions, Region, Regions)",
            "    concat_obj (Contours, Contour, Contours)",
            "endfor", "count_obj (Images, ImageCount)",
            "gen_image_const (RealImage, 'real', 1280, 960)",
            "concat_obj (RealImages, RealImage, RealImages)",
            "gen_image_const (Uint2Image, 'uint2', 1280, 960)",
            "concat_obj (Uint2Images, Uint2Image, Uint2Images)",
        ),
    )
    config = RuntimeWorkerConfig(
        python=runtime_python, home=root / "home", halcon_bin=halcon_bin,
        runs_dir=root / "runs", work_dir=root / "work", allowed_roots=(root,),
    )
    controller = RuntimeController(config)
    context = RuntimeToolContext(
        controller=controller, runs_dir=config.resolved_runs_dir(), home=config.home,
        allowed_roots=config.allowed_roots,
    )
    try:
        result = run_hdevelop(
            context, str(script), outputs=["ImageCount"],
            observe={
                "image": "Images", "regions": "Regions", "xld": "Contours",
                "metrics": ["count"], "aggregation": "mosaic", "max_items": 9,
                "max_pixels": 90_000, "max_dimension": 300, "layout": "grid",
            },
            detail="full", timeout_seconds=60,
        )
        assert result["ok"] is True
        assert result["variables"]["ImageCount"]["items"] == [12]
        observation = result["observation"]
        assert observation["last_iteration_only"] is False
        preview = observation["results"]["preview"]
        assert preview["aggregation"] == "mosaic"
        assert preview["shown_items"] == 9 and preview["truncated"] is True
        assert [layer["applied"] for layer in preview["layers"]] == [True, True]
        budget = preview["budget"]
        assert budget["canvas_pixels"] == 90_000
        assert budget["retained_tile_pixels"] <= budget["max_pixels"]
        image_path = Path(preview["display"]["path"])
        png = image_path.read_bytes()
        assert png[:8] == bytes((137, 80, 78, 71, 13, 10, 26, 10))
        assert struct.unpack(">II", png[16:24]) == (300, 300)
        assert list(image_path.parent.glob("*.png")) == [image_path]
        assert preview["display"]["index_labels"] == list(range(1, 10))
        assert preview["display"]["roundtrip"]["pixels_equal"] is True
        mcp_receipt = _observe_content(result)
        assert [item.type for item in mcp_receipt.content] == ["text", "image"]
        assert isinstance(mcp_receipt.structured_content["result"], str)

        env = os.environ.copy()
        env.update(HALCONROOT=str(halcon_root), HALCON_MCP_HALCON_BIN=str(halcon_bin))
        env["PATH"] = str(halcon_bin) + os.pathsep + env.get("PATH", "")
        probe = (
            "import halcon as ha,json; "
            f"im=ha.read_image({str(image_path)!r}); "
            "red=ha.access_channel(im,1); green=ha.access_channel(im,2); "
            "region=ha.get_grayval(green,[20],[45])[0]; "
            "xld_red=ha.get_grayval(red,[36],[45])[0]; "
            "xld_green=ha.get_grayval(green,[36],[45])[0]; "
            "labels=[max(ha.get_grayval(red,"
            "[r+dr for dr in range(12) for _ in range(18)],"
            "[c+dc for dr in range(12) for dc in range(1,19)]))>200 "
            "for r in (0,100,200) for c in (0,100,200)]; "
            "print(json.dumps({'region_green':region,'xld_red':xld_red,"
            "'xld_green':xld_green,'labels':labels}))"
        )
        sampled = subprocess.run(
            [str(runtime_python), "-c", probe], capture_output=True, check=True,
            text=True, encoding="utf-8", timeout=60, env=env,
        )
        pixels = json.loads(sampled.stdout.splitlines()[-1])
        assert pixels["region_green"] == 255
        assert pixels["xld_red"] > pixels["xld_green"]
        assert pixels["labels"] == [True] * 9

        operator_loop = _script(
            root / "operator-loop.hdev",
            (
                "for Index := 1 to 3 by 1",
                "    gen_image_const (Image, 'byte', 64, 64)", "endfor",
            ),
        )
        operator_result = run_hdevelop(
            context, str(operator_loop),
            observe={
                "image": "Image", "aggregation": "mosaic", "max_items": 1,
                "max_pixels": 4096, "max_dimension": 64,
            },
            detail="full", timeout_seconds=60,
        )
        assert operator_result["ok"] is True
        operator_observation = operator_result["observation"]
        assert operator_observation["last_iteration_only"] is True
        assert "observation_warning" in operator_observation
        assert operator_observation["results"]["preview"]["display"]["resampled"] is False

        rebuilt_loop = _script(
            root / "concat-rebuilt-loop.hdev",
            (
                "gen_image_const (Base, 'byte', 64, 64)", "for Index := 1 to 3 by 1",
                "    gen_image_const (Part, 'byte', 64, 64)",
                "    concat_obj (Base, Part, Combined)", "endfor",
            ),
        )
        rebuilt_result = run_hdevelop(
            context, str(rebuilt_loop),
            observe={
                "image": "Combined", "aggregation": "mosaic", "max_items": 3,
                "max_pixels": 8192, "max_dimension": 64,
            },
            detail="full", timeout_seconds=60,
        )
        assert rebuilt_result["ok"] is True
        rebuilt_observation = rebuilt_result["observation"]
        assert rebuilt_observation["last_iteration_only"] is True
        assert "observation_warning" in rebuilt_observation
        assert rebuilt_observation["results"]["preview"]["shown_items"] == 2

        aggregate_loop = _script(
            root / "aggregate-loop.hdev",
            (
                "gen_empty_obj (Images)", "for Index := 1 to 3 by 1",
                "    gen_image_const (Image, 'byte', 64, 64)",
                "    concat_obj (Images, Image, Images)", "endfor",
            ),
        )
        aggregate_result = run_hdevelop(
            context, str(aggregate_loop),
            observe={
                "image": "Images", "aggregation": "mosaic", "max_items": 3,
                "max_pixels": 4096, "max_dimension": 64,
            },
            detail="full", timeout_seconds=60,
        )
        assert aggregate_result["ok"] is True
        aggregate_observation = aggregate_result["observation"]
        assert aggregate_observation["last_iteration_only"] is False
        assert "observation_warning" not in aggregate_observation
        assert aggregate_observation["results"]["preview"]["display"]["resampled"] is True

        real_result = run_hdevelop(
            context, str(script),
            observe={
                "image": "RealImages", "aggregation": "mosaic", "max_items": 1,
                "max_pixels": 90_000, "max_dimension": 300,
            },
            detail="full", timeout_seconds=60,
        )
        assert real_result["ok"] is True
        real_preview = real_result["observation"]["results"]["preview"]
        real_item = real_preview["items"][0]
        mapping = real_item["display_mapping"]
        assert real_item["source_dtype"] == "real"
        assert mapping["kind"] == "linear_minmax_to_byte"
        assert mapping["source_dtype"] == "real" and mapping["lossless"] is False
        assert real_item["lossless_vs_source"] is False
        assert real_preview["display"]["png_lossless"] is True
        assert real_preview["display"]["roundtrip"]["pixels_equal"] is True

        uint2_result = run_hdevelop(
            context, str(script),
            observe={
                "image": "Uint2Images", "aggregation": "mosaic", "max_items": 1,
                "max_pixels": 90_000, "max_dimension": 300,
            },
            detail="full", timeout_seconds=60,
        )
        assert uint2_result["ok"] is True
        uint2_preview = uint2_result["observation"]["results"]["preview"]
        uint2_item = uint2_preview["items"][0]
        uint2_mapping = uint2_item["display_mapping"]["value_mapping"]
        assert uint2_item["source_dtype"] == "uint2"
        assert uint2_mapping["lossless"] is False
        assert "uint2 源图本身可由 PNG 无损保存" in uint2_mapping["note"]
        assert uint2_preview["display"]["roundtrip"]["pixels_equal"] is True

        for name in ("Images", "Image"):
            legacy = run_hdevelop(
                context, str(script), observe={"image": name, "preview": True},
                detail="full", timeout_seconds=60,
            )
            assert legacy["ok"] is True
            display = legacy["observation"]["results"]["preview"]["display"]
            assert "aggregation" not in legacy["observation"]["results"]["preview"]
            assert (display["width"], display["height"]) == (800, 600)
    finally:
        controller.close()


def test_loop_warning_is_reported_in_run_observation_receipt(tmp_path: Path) -> None:
    cases = (
        (
            "loop",
            ("for Index := 1 to 3 by 1", "    Image := Image", "endfor"),
            {"image": "Image", "preview": True},
            True,
        ),
        (
            "aggregated",
            (
                "Images := gen_empty_obj()", "for Index := 1 to 3 by 1",
                "    Image := Image", "    Images := concat_obj(Images, Image)", "endfor",
            ),
            {"image": "Images", "aggregation": "mosaic"},
            False,
        ),
    )
    for name, statements, observe, warning in cases:
        script = _script(tmp_path / f"{name}.hdev", statements)
        controller = _Controller(script, tmp_path / f"{name}.png")
        context = RuntimeToolContext(
            controller=controller, runs_dir=tmp_path / f"{name}-runs"
        )  # type: ignore[arg-type]
        result = run_hdevelop(context, str(script), observe=observe, detail="full")
        receipt = result["observation"]
        assert receipt["last_iteration_only"] is warning
        if warning:
            assert "concat_obj" in receipt["observation_warning"]
        else:
            assert "observation_warning" not in receipt


def test_runtime_schema_keeps_observe_optional_and_result_string(tmp_path: Path) -> None:
    import anyio

    server = create_server(RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs"))
    tools = anyio.run(server.list_tools)
    run_tool = next(tool for tool in tools if tool.name == "run_hdevelop")
    assert run_tool.input_schema["required"] == ["path"]
    observe_schema = run_tool.input_schema["properties"]["observe"]
    object_schema = next(schema for schema in observe_schema["anyOf"] if schema.get("type") == "object")
    assert object_schema["additionalProperties"] is True
    assert "observe 为可选对象" in run_tool.description
    assert "aggregation='mosaic'" in run_tool.description
    assert run_tool.output_schema["properties"]["result"]["type"] == "string"
