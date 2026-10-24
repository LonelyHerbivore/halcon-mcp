"""M10：Inspector 的纯逻辑测试（不启动 HALCON、不需要 Worker）。

覆盖三条**不依赖真实执行**的契约：

1. 生命周期：引用只在创建它的 Worker 会话内有效，释放/逐出/重启各有明确 reason；
2. 指标契约：不适用指标必须返回 ``allowed_metrics`` 而不是编造结果，
   Region×Image 统计缺 ``image_ref`` 时直接拒绝；
3. 预算与分页：字节上限会显式裁剪并标注，绝不静默截断。

真实 HALCON 的对象/像素/统计数值由 ``tests/test_runtime_halcon.py`` 覆盖。
"""

from __future__ import annotations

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
