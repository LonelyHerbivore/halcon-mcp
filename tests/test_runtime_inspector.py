"""M10：Inspector 的纯逻辑测试（不启动 HALCON、不需要 Worker）。

覆盖三条**不依赖真实执行**的契约：

1. 生命周期：引用只在创建它的 Worker 会话内有效，释放/逐出/重启各有明确 reason；
2. 指标契约：不适用指标必须返回 ``allowed_metrics`` 而不是编造结果，
   Region×Image 统计缺 ``image_ref`` 时直接拒绝；
3. 预算与分页：字节上限会显式裁剪并标注，绝不静默截断。

真实 HALCON 的对象/像素/统计数值由 ``tests/test_runtime_halcon.py`` 覆盖。
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from halcon_mcp.runtime import contract
from halcon_mcp.runtime.contract import (
    KIND_CHANNEL_REQUIRED,
    KIND_CROSS_RUN_REFERENCE,
    KIND_OBJECT_EXPIRED,
    KIND_OBJECT_NOT_FOUND,
    ContractError,
    InspectRequest,
    fit_budget,
    normalize_metrics,
    payload_bytes,
    resolve_object_ref,
    split_object_ref,
    stat_metric_sources,
)
from halcon_mcp.runtime.inspector import (
    MAX_STORED_RUNS,
    ObjectStore,
    StoredObject,
    StoredRun,
    StoredTuple,
    inspect_objects,
    release_objects,
)


class _NoHalcon:
    """任何 HALCON 调用都失败的替身：用来证明错误路径不需要真实绑定。"""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"错误路径不应调用 HALCON: {name}")


def _store_with(run_id: str = "run_a", *, region_count: int = 3) -> ObjectStore:
    store = ObjectStore(epoch="epoch_1")
    stored = StoredRun(run_id=run_id, epoch="epoch_1")
    stored.objects["Boxes"] = StoredObject(
        name="Boxes",
        object_type=contract.OBJECT_TYPE_REGION,
        value=object(),
        count=region_count,
        classes=("region",),
    )
    stored.tuples["Area"] = StoredTuple(
        name="Area", values=[1, 2, 3], original_length=3, element_types=("int",)
    )
    store.put(stored)
    return store


# ---------------------------------------------------------------------------
# 引用解析
# ---------------------------------------------------------------------------


def test_split_object_ref_accepts_prefixed_and_bare_names() -> None:
    assert split_object_ref("run_x:Boxes") == ("run_x", "Boxes")
    assert split_object_ref("Boxes") == (None, "Boxes")


def test_split_object_ref_rejects_empty_and_bad_names() -> None:
    for bad in ("", "  ", "run_x:", ":Boxes", "run_x:1bad"):
        with pytest.raises(ContractError):
            split_object_ref(bad)


def test_cross_run_reference_is_reported_as_its_own_kind() -> None:
    with pytest.raises(ContractError) as excinfo:
        resolve_object_ref("run_b", "run_a:Boxes")
    assert excinfo.value.kind == KIND_CROSS_RUN_REFERENCE


def test_resolve_object_ref_requires_a_run_id_somewhere() -> None:
    with pytest.raises(ContractError):
        resolve_object_ref(None, "Boxes")
    assert resolve_object_ref(None, "run_a:Boxes") == ("run_a", "Boxes")


# ---------------------------------------------------------------------------
# InspectRequest 校验
# ---------------------------------------------------------------------------


def test_inspect_request_requires_exactly_one_mode() -> None:
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a")
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a", object_ref="Boxes", region_ref="Boxes", image_ref="Image")


def test_region_stats_requires_image_ref() -> None:
    """Region 本身不含像素值：缺 image_ref 必须在启动 Worker 前就拒绝。"""
    with pytest.raises(ContractError) as excinfo:
        InspectRequest(run_id="run_a", region_ref="Boxes")
    assert excinfo.value.kind == contract.KIND_IMAGE_REQUIRED


def test_inspect_request_rejects_bad_channel_and_indices() -> None:
    for channel in (0, -1, True, "abc"):
        with pytest.raises(ContractError):
            InspectRequest(run_id="run_a", object_ref="Boxes", channel=channel)  # type: ignore[arg-type]
    for index in (0, -2):
        with pytest.raises(ContractError):
            InspectRequest(run_id="run_a", object_ref="Boxes", object_indices=(index,))


def test_inspect_request_rejects_bad_pixels_and_percentiles() -> None:
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a", object_ref="Img", pixels=((-1, 0),))
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a", object_ref="Img", percentiles=(101.0,))


def test_inspect_request_clamps_nothing_but_validates_limits() -> None:
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a", object_ref="Boxes", limit=0)
    with pytest.raises(ContractError):
        InspectRequest(run_id="run_a", object_ref="Boxes", limit=contract.MAX_INSPECT_LIMIT + 1)
    assert InspectRequest(run_id="run_a", object_ref="Boxes", limit=5).limit == 5


def test_normalize_metrics_dedupes_and_lowercases() -> None:
    assert normalize_metrics(["Mean", " mean ", "", "STDDEV"]) == ("mean", "stddev")


# ---------------------------------------------------------------------------
# 生命周期
# ---------------------------------------------------------------------------


def test_store_returns_expired_after_release() -> None:
    store = _store_with()
    assert release_objects(store, {"run_id": "run_a"})["released"] is True
    result = inspect_objects(_NoHalcon(), store, {"run_id": "run_a", "object_name": "Boxes"})
    assert result["ok"] is False
    assert result["status"] == "expired"
    assert result["reason"] == "released"
    assert result["error"]["kind"] == KIND_OBJECT_EXPIRED


def test_store_reports_evicted_for_lru_overflow() -> None:
    store = ObjectStore(max_runs=1, epoch="epoch_1")
    for index in range(2):
        run = StoredRun(run_id=f"run_{index}", epoch="epoch_1")
        run.objects["Box"] = StoredObject("Box", contract.OBJECT_TYPE_REGION, object(), 1, ("region",))
        store.put(run)
    assert store.run_ids() == ["run_1"]
    assert store.expired_reason("run_0") == "evicted"


def test_store_reports_worker_restarted_when_epoch_differs() -> None:
    store = ObjectStore(epoch="epoch_new")
    result = inspect_objects(
        _NoHalcon(),
        store,
        {"run_id": "run_a", "object_name": "Boxes", "expected_epoch": "epoch_old"},
    )
    assert result["error"]["kind"] == KIND_OBJECT_EXPIRED
    assert result["reason"] == "worker_restarted"


def test_store_unknown_run_is_expired_not_a_crash() -> None:
    store = ObjectStore(epoch="epoch_1")
    result = inspect_objects(_NoHalcon(), store, {"run_id": "run_missing", "object_name": "Box"})
    assert result["ok"] is False
    assert result["reason"] == "not_in_worker"


def test_release_all_reports_every_run() -> None:
    store = ObjectStore()
    for name in ("run_a", "run_b"):
        store.put(StoredRun(run_id=name, epoch=""))
    payload = release_objects(store, {})
    assert payload["released_count"] == 2
    assert payload["remaining_runs"] == []
    assert MAX_STORED_RUNS >= 1


def test_unknown_object_lists_available_names() -> None:
    store = _store_with()
    result = inspect_objects(_NoHalcon(), store, {"run_id": "run_a", "object_name": "Nope"})
    assert result["error"]["kind"] == KIND_OBJECT_NOT_FOUND
    assert result["available"] == ["Area", "Boxes"]


def test_type_mismatch_reports_actual_type_and_allowed_metrics() -> None:
    store = _store_with()
    result = inspect_objects(
        _NoHalcon(),
        store,
        {"run_id": "run_a", "object_name": "Boxes", "object_type": "image"},
    )
    assert result["error"]["kind"] == contract.KIND_TYPE_MISMATCH
    assert result["object_type"] == contract.OBJECT_TYPE_REGION
    assert "area" in result["allowed_metrics"]


def test_object_index_out_of_range_is_explicit() -> None:
    store = _store_with(region_count=3)
    result = inspect_objects(
        _NoHalcon(),
        store,
        {"run_id": "run_a", "object_name": "Boxes", "object_indices": [5], "metrics": ["area"]},
    )
    assert result["error"]["kind"] == contract.KIND_OBJECT_INDEX_OUT_OF_RANGE
    assert result["count"] == 3


# ---------------------------------------------------------------------------
# Tuple 检查（不调用 HALCON）
# ---------------------------------------------------------------------------


def test_tuple_summary_is_paged_and_marks_truncation() -> None:
    store = ObjectStore(epoch="epoch_1")
    run = StoredRun(run_id="run_a", epoch="epoch_1")
    run.tuples["Big"] = StoredTuple(
        name="Big", values=list(range(10000)), original_length=10000, element_types=("int",)
    )
    store.put(run)
    result = inspect_objects(
        _NoHalcon(), store, {"run_id": "run_a", "object_name": "Big", "detail": "summary", "limit": 5}
    )
    assert result["ok"] is True
    assert result["length"] == 10000
    assert result["items"]["returned"] == 5
    assert result["items"]["truncated"] is True
    assert result["items"]["next_offset"] == 5


def test_tuple_items_mode_pages_from_offset() -> None:
    store = ObjectStore(epoch="epoch_1")
    run = StoredRun(run_id="run_a", epoch="epoch_1")
    run.tuples["Big"] = StoredTuple(
        name="Big", values=list(range(100)), original_length=100, element_types=("int",)
    )
    store.put(run)
    result = inspect_objects(
        _NoHalcon(),
        store,
        {"run_id": "run_a", "object_name": "Big", "detail": "items", "limit": 3, "offset": 7},
    )
    assert result["items"]["items"] == [7, 8, 9]


def test_stored_tuple_beyond_limit_reports_store_truncation() -> None:
    store = ObjectStore(epoch="epoch_1")
    run = StoredRun(run_id="run_a", epoch="epoch_1")
    run.tuples["Big"] = StoredTuple(
        name="Big", values=[1, 2], original_length=500, element_types=("int",)
    )
    store.put(run)
    result = inspect_objects(_NoHalcon(), store, {"run_id": "run_a", "object_name": "Big"})
    assert result["store_truncated"] is True
    assert "只保留了前 2 个" in result["note"]


# ---------------------------------------------------------------------------
# Region×Image 统计的纯逻辑部分
# ---------------------------------------------------------------------------


def test_stat_metric_sources_name_the_operator() -> None:
    sources = stat_metric_sources(["mean", "stddev", "variance", "min", "max", "range", "valid_pixel_count"])
    assert sources["mean"] == "halcon:intensity"
    assert sources["variance"] == "halcon:intensity.deviation**2"
    assert sources["valid_pixel_count"].startswith("halcon:area_center")


def test_default_region_stat_metrics_are_the_p0_set() -> None:
    assert contract.DEFAULT_STAT_METRICS == (
        "mean",
        "stddev",
        "variance",
        "min",
        "max",
        "range",
        "valid_pixel_count",
    )
    assert contract.EXPENSIVE_STAT_METRICS == ("percentiles", "histogram", "entropy")


def test_variance_note_states_the_definition() -> None:
    assert "总体标准差" in contract.VARIANCE_NOTE
    assert "N=1" in contract.VARIANCE_NOTE


def test_channel_required_kind_is_documented() -> None:
    assert contract.KIND_CHANNEL_REQUIRED == KIND_CHANNEL_REQUIRED == "channel_required"


# ---------------------------------------------------------------------------
# 预算
# ---------------------------------------------------------------------------


def test_fit_budget_keeps_small_payload_untouched() -> None:
    payload = {"ok": True, "items": [1, 2, 3]}
    result = fit_budget(payload, 4096)
    assert result["budget"]["bytes_truncated"] is False
    assert result["items"] == [1, 2, 3]


def test_fit_budget_trims_pages_and_reports_what_it_dropped() -> None:
    payload = {"ok": True, "items": [{"row": index, "column": index} for index in range(5000)]}
    result = fit_budget(payload, 4096)
    assert result["budget"]["bytes_truncated"] is True
    assert "items" in result["budget"]["trimmed"]
    # 裁剪后必须仍保留可用的分页内容（不是一刀切成空）。
    assert 0 < len(result["items"]) < 5000
    assert payload_bytes(result) <= 4096


def test_fit_budget_shrinks_long_notes_before_dropping_lists() -> None:
    payload = {
        "ok": True,
        "items": [{"row": index, "column": index} for index in range(10)],
        "note": "n" * 4000,
    }
    result = fit_budget(payload, 4096)
    assert result["budget"]["shortened_strings"] == ["note"]
    assert len(result["note"]) < 4000
    assert len(result["items"]) == 10


def test_fit_budget_falls_back_to_scalars_when_still_oversized() -> None:
    # 列表和字符串都裁完仍超限（这里的大字典不可裁），必须退化到标量骨架。
    payload = {
        "ok": True,
        "items": [{"row": index} for index in range(50)],
        "precision": {f"k{index}": "v" * 200 for index in range(50)},
    }
    result = fit_budget(payload, 1024)
    assert result["budget"]["oversized"] is True
    assert "dropped_for_budget" in result
    assert "items" in result["dropped_for_budget"]
    assert "precision" in result["dropped_for_budget"]
    assert result["ok"] is True  # 标量骨架保留，结论不丢
    assert payload_bytes(result) < 1024


def test_fit_budget_merges_time_budget() -> None:
    result = fit_budget({"ok": True, "budget": {"budget_ms": 10.0, "time_exceeded": False}}, 4096)
    assert result["budget"]["budget_ms"] == 10.0
    assert result["budget"]["max_bytes"] == 4096


def _stats_page(total: int, *, offset: int = 0, limit: int = 1000, channels: tuple[int, ...] = (1,)):
    """构造与 inspector.region_statistics 同构的分页结果（对象外层、通道内层）。"""
    indices = list(range(offset + 1, min(total, offset + limit) + 1))
    items = [
        {
            "region_index": index,
            "region_area": 121,
            "sample_count": 121,
            "channel": channel,
            "dtype": "byte",
            "domain_policy": "intersection",
            "metrics": {"mean": 1.5, "stddev": 2.5},
            "sources": {"mean": "halcon:intensity"},
        }
        for index in indices
        for channel in channels
    ]
    ended = offset + len(indices)
    return {
        "ok": True,
        "mode": "region_stats",
        "object_type": "region",
        "count": total * len(channels),
        "region_count": total,
        "objects_total": total,
        "offset": offset,
        "limit": limit,
        "returned": len(items),
        "truncated": ended < total,
        "next_offset": ended if ended < total else None,
        "object_indices": indices,
        "channels": list(channels),
        "items": items,
        "note": "Region∩Domain 的中文说明" * 40,
        "budget": {"budget_ms": 5000.0},
    }


def test_payload_bytes_matches_wire_text_not_characters() -> None:
    """P1-1：预算按线上文本（ensure_ascii=False + indent=2）的 UTF-8 字节计。"""
    payload = {"ok": True, "note": "中文说明" * 100, "items": [{"index": index} for index in range(20)]}
    wire = contract.dumps(payload)
    assert payload_bytes(payload) == len(wire.encode("utf-8"))
    # 只数字符会明显低估（缩进 + 多字节），这正是 M10 验收 §5.1 的缺陷。
    assert payload_bytes(payload) > len(wire)
    assert payload_bytes(payload) > len(json.dumps(payload, ensure_ascii=False))


def test_fit_budget_never_exceeds_max_bytes_for_cjk_payload() -> None:
    plain = _stats_page(1000)
    for max_bytes in (1024, 4096, 8192, 32768, 131072):
        result = fit_budget(plain, max_bytes)
        assert payload_bytes(result) <= max_bytes, max_bytes


def test_fit_budget_rewrites_stats_pagination_after_trimming() -> None:
    """P1-2：裁剪 items 后必须回写 returned/truncated/next_offset/object_indices。"""
    result = fit_budget(_stats_page(1000), 32768)
    items = result["items"]
    assert 0 < len(items) < 1000
    assert result["returned"] == len(items)
    assert result["truncated"] is True
    assert result["next_offset"] == len(items)
    assert result["object_indices"] == [entry["region_index"] for entry in items]
    assert result["budget"]["trimmed_pages"]["items"] == {
        "returned": len(items),
        "available_in_page": 1000,
    }


def test_fit_budget_pagination_covers_every_object_across_pages() -> None:
    """P1-2：按 next_offset 连续翻页必须覆盖全部对象，不静默丢对象。"""
    for max_bytes in (4096, 32768, 131072):
        seen: list[int] = []
        offset = 0
        for _ in range(400):
            page = _stats_page(300, offset=offset, channels=(1,))
            result = fit_budget(page, max_bytes)
            assert payload_bytes(result) <= max_bytes
            seen.extend(entry["region_index"] for entry in result["items"])
            next_offset = result["next_offset"]
            if next_offset is None:
                break
            assert next_offset > offset
            offset = next_offset
        assert sorted(seen) == list(range(1, 301)), f"max_bytes={max_bytes}"


def test_fit_budget_multi_channel_pages_stay_grouped_by_object() -> None:
    """多通道按对象分组裁剪：续页覆盖到的每个对象都带全部通道。"""
    channels = (1, 2, 3)
    seen: dict[int, set[int]] = {}
    offset = 0
    for _ in range(200):
        result = fit_budget(_stats_page(120, offset=offset, channels=channels), 8192)
        for entry in result["items"]:
            seen.setdefault(entry["region_index"], set()).add(entry["channel"])
        assert set(result["object_indices"]) == set(seen) & set(result["object_indices"])
        next_offset = result["next_offset"]
        if next_offset is None:
            break
        offset = next_offset
    assert sorted(seen) == list(range(1, 121))
    assert all(used == set(channels) for used in seen.values())


def test_fit_budget_trims_nested_pixels_page_instead_of_dropping() -> None:
    """P2：嵌套分页容器被裁到分页内，且元数据与 items 一致。"""
    pixels = [{"row": index // 40, "column": index % 40} for index in range(800)]
    payload = {
        "ok": True,
        "object_type": "image",
        "pixels": {
            "requested": 800,
            "returned": 800,
            "offset": 0,
            "limit": 800,
            "truncated": False,
            "next_offset": None,
            "items": pixels,
            "note": "坐标约定：row 自上而下、column 自左向右",
        },
    }
    result = fit_budget(payload, 8192)
    page = result["pixels"]
    assert payload_bytes(result) <= 8192
    assert 0 < len(page["items"]) < 800
    assert page["returned"] == len(page["items"])
    assert page["truncated"] is True
    assert page["next_offset"] == len(page["items"])
    assert "pixels" not in (result.get("dropped_for_budget") or [])


def _points_page(total: int = 40000, *, count: int = 1, point_offset: int = 0, offset: int = 0,
                 limit: int = 2000, explicit: list[int] | None = None) -> dict[str, Any]:
    """构造与 inspector._region_points 同构的点集页（顶层是对象，嵌套是点）。"""
    items = [
        {"object_index": 1 + index % count, "row": index, "column": index % 7}
        for index in range(min(limit, total))
    ]
    return {
        "ok": True,
        "mode": "objects",
        "object_type": "region",
        "count": count,
        "offset": offset,
        "limit": limit,
        "returned": len(items),
        "truncated": point_offset + len(items) < total,
        "next_offset": None,
        "request": {"object_indices": list(explicit or [])},
        "points": {
            "offset": point_offset,
            "limit": limit,
            "returned": len(items),
            "truncated": point_offset + len(items) < total,
            "next_offset": None,
            "items": items,
            "note": "点按 HALCON 的 Region 像素顺序返回",
        },
    }


def test_fit_budget_point_set_resume_param_matches_request_mode() -> None:
    """点集续页参数必须与请求模式一致：显式 indices → offset；对象分页 → point_offset。"""
    object_mode = fit_budget(_points_page(count=100), 8192)
    points = object_mode["points"]
    assert points["truncated"] is True
    assert points["resume"] == contract.RESUME_POINT_OFFSET
    assert points["next_offset"] == points["returned"] > 0
    assert "point_offset" in points["resume_note"]

    explicit_mode = fit_budget(_points_page(count=1, explicit=[1]), 8192)
    points = explicit_mode["points"]
    assert points["resume"] == contract.RESUME_OFFSET
    assert points["next_offset"] == points["returned"] > 0


def test_fit_budget_point_set_without_kept_points_has_no_cursor() -> None:
    """一个点都放不进预算时不能给游标（否则调用方原地打转）。"""
    result = fit_budget(_points_page(count=100), 128)
    container = result.get("points")
    if isinstance(container, dict):
        assert container.get("next_offset") is None
        assert container.get("resume") == contract.RESUME_UNSUPPORTED


def test_fit_budget_marks_impossible_budget_explicitly() -> None:
    """预算小于固定协议外壳时，结果仍不超预算（「不超预算」是硬约束）。"""
    for max_bytes in (128, 200, 512):
        result = fit_budget(_stats_page(50), max_bytes)
        assert payload_bytes(result) <= max_bytes, max_bytes
        budget = result.get("budget")
        assert budget is None or budget.get("oversized") is True


def test_fit_budget_rejects_budget_below_floor() -> None:
    """低于下界的预算无解：必须显式拒绝，不能返回越界或静默成功的响应。"""
    for max_bytes in (1, 8, 16, 17, 64, 127):
        with pytest.raises(ContractError) as excinfo:
            fit_budget(_stats_page(50), max_bytes)
        assert excinfo.value.kind == contract.KIND_INVALID_REQUEST
        assert str(contract.MIN_INSPECT_BYTES) in str(excinfo.value)
