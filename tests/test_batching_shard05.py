"""Issue #23：固定算子分片 05/12 的策编数据契约。

本文件只校验**仓库里的分片数据本身**，不依赖本机 HALCON 安装，因此可长期保留
在测试套件里：

1. 分片文件只登记 `shards[4].operators` 范围内的算子，名字唯一；
2. 每条记录走与 `index update` 完全相同的字段校验器；
3. 不出现逐算子状态字段（status / review_status / verified…）；
4. `parallel` 取值在受控词表内，且与官方 Execution Information 的三档语义不冲突；
5. 有 `example` 就必须有 `example_source`，没有就整条省略（不写 null/空串占位）。

官方文档原文比对（每条 example 必须真实出现在 24.11 页面上、每条 parallel 必须
与页面一致）需要本机安装，放在 `scripts/verify_issue23_shard05.py` 里做，不在
无 HALCON 的 CI 上跑。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from halcon_mcp.knowledge.batching import (
    MODES,
    PARALLEL_VALUES,
    batching_source_dir,
    parse_record,
    read_manifest,
)

SHARD_INDEX = 4  # shard-05
STATUS_FIELDS = {"review_status", "verified", "status", "supported"}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _shard_rows() -> list[dict[str, object]]:
    source = batching_source_dir(_repo_root())
    path = source / "shards" / "shard-05.jsonl"
    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        rows.append(json.loads(stripped))
    return rows


def _shard_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(_repo_root()))
    assert manifest is not None, "仓库缺少冻结的 12 分片清单"
    return set(manifest["shards"][SHARD_INDEX]["operators"])


def test_shard05_records_pass_the_shared_field_contract() -> None:
    """每条记录都必须能被 #18 的共享校验器接受，且算子名不重复。"""
    rows = _shard_rows()
    assert rows, "shard-05 不应为空"
    names = []
    for index, row in enumerate(rows, start=1):
        parse_record(row, where=f"shard-05:{index}")
        names.append(row["operator"])
    assert len(names) == len(set(names)), "shard-05 里出现重复算子名"


def test_shard05_registers_only_its_own_operators() -> None:
    """越片登记会让多个研究 Worker 互相覆盖，必须直接失败。"""
    owned = _shard_operators()
    outside = sorted({str(row["operator"]) for row in _shard_rows()} - owned)
    assert not outside, f"shard-05 越片登记: {outside}"


def test_shard05_has_no_per_operator_status_fields() -> None:
    """规格明确禁止逐算子审核状态；缺记录只表示没有策编知识。"""
    offenders = sorted(
        str(row["operator"]) for row in _shard_rows() if set(row) & STATUS_FIELDS
    )
    assert not offenders, f"出现逐算子状态字段: {offenders}"


def test_shard05_modes_and_parallel_are_in_controlled_vocabularies() -> None:
    for row in _shard_rows():
        assert row["mode"] in MODES, row["operator"]
        if "parallel" in row:
            assert row["parallel"] in PARALLEL_VALUES, row["operator"]


def test_shard05_example_and_example_source_are_all_or_nothing() -> None:
    """有案例必须能指出出处；没有案例就整条省略，不写占位。"""
    for row in _shard_rows():
        name = row["operator"]
        has_example = "example" in row
        has_source = "example_source" in row
        assert has_example == has_source, f"{name}: example 与 example_source 必须成对出现"
        for key, value in row.items():
            assert value not in (None, ""), f"{name}: 字段 {key} 出现 null/空串占位"


def test_shard05_benefit_never_claims_a_speedup() -> None:
    """没有实测或官方性能事实时，不得写死加速承诺。"""
    banned = ("加速", "更快", "提升性能", "性能提升", "speedup")
    offenders = [
        str(row["operator"])
        for row in _shard_rows()
        for text in [str(row["benefit"])]
        if any(word in text for word in banned)
    ]
    assert not offenders, f"benefit 里出现未经验证的加速表述: {offenders}"


def test_shard05_does_not_duplicate_operators_from_other_shards() -> None:
    """同一算子在别的分片再登记一次会被 load_batching 判为重复。"""
    source = batching_source_dir(_repo_root())
    mine = {str(row["operator"]) for row in _shard_rows()}
    others: set[str] = set()
    for path in sorted((source / "shards").glob("*.jsonl")):
        if path.name == "shard-05.jsonl":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                others.add(str(json.loads(stripped)["operator"]))
    assert not (mine & others), f"跨分片重复登记: {sorted(mine & others)}"


@pytest.mark.parametrize(
    ("operator", "mode"),
    [
        ("gen_circle", "control_tuple_broadcast"),
        ("gen_rectangle2", "control_tuple_broadcast"),
        ("find_shape_models", "control_tuple"),
        ("fill_up", "iconic_object_array"),
        ("fit_line_contour_xld", "iconic_object_array"),
        ("find_shape_model", "intra_operator_parallel"),
    ],
)
def test_shard05_representative_entries_use_the_expected_mode(
    operator: str, mode: str
) -> None:
    """抽查不同批处理语义的代表条目，防止整片被误写成同一类。"""
    rows = {str(row["operator"]): row for row in _shard_rows()}
    assert operator in rows, f"{operator} 未登记"
    assert rows[operator]["mode"] == mode
