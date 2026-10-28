"""Issue #22：分片 04/12 策编数据的分片专属回归测试。

只断言**本分片**的数据契约与查询投影，不改动 #18 的通用导入器测试：

1. `shard-04.jsonl` 的记录必须落在清单冻结的 199 个算子名内、按名升序、不重复，
   且每条都带官方页面 URL/章节、没有逐算子状态字段；
2. 有 `example` 就必须有官方 `example_source`，反之亦然；
3. 走完整 JSONL → SQLite → `get_operator` 路径抽查 compact/full 投影。

清单外的算子仍由 #18 的 `tests/test_batching_knowledge.py` 覆盖，本文件不重复。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.discovery import discover
from halcon_mcp.knowledge.batching import batching_source_dir, load_batching, read_manifest
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.server import tools

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHARD_ID = "shard-04"
SHARD_INDEX = 3

OPERATOR_PAGE = """<!DOCTYPE html><html><head>
<title>{name} [HALCON Operator Reference / Version 24.11.1.0]</title></head>
<body><div class="body_main">
<h1 id="sec_name">{name} (Operator)</h1>
<h2>Name</h2><p><code>{name}</code> — {one_liner}</p>
<h2 id="sec_synopsis">Signature</h2>
<div data-if="hdevelop"><p><code><b>{signature}</b></code></p></div>
<h2 id="sec_description">Description</h2><p>{description}</p>
<h2 id="sec_parameters">Parameters</h2>
<div class="par"><div class="parhead">
<span class="parname"><b><code>Region</code></b> (input_object) </span>
<span>region(-array) <code>→</code> object</span></div>
<p class="pardesc">Input region.</p></div>
<h2 id="sec_execution">Execution Information</h2><p>{execution}</p>
<h2 id="sec_module">Module</h2><p>Foundation</p>
</div></body></html>"""

# 覆盖「广播 + 有案例 / 控制元组 + 无案例 / 对象数组 + 有案例 / 本片外无 batching」。
_TREE_OPERATORS = {
    "distance_pp": (
        "distance_pp( : : Row1, Column1, Row2, Column2 : Distance)",
        "Distance between two points",
        "Parameter Broadcasting supported.",
        "Automatically parallelized on internal data level.",
    ),
    "disp_circle": (
        "disp_circle( : : WindowHandle, Row, Column, Radius : )",
        "Display circles",
        "Several circles can be displayed with one call.",
        "Processed without parallelization.",
    ),
    "elliptic_axis": (
        "elliptic_axis(Regions : : : Ra, Rb, Phi)",
        "Equivalent ellipse",
        "Several input regions can be passed as tuples.",
        "Automatically parallelized on tuple level.",
    ),
    "dev_set_system": (
        "dev_set_system( : : SystemParameter, Value : )",
        "Set HDevelop system parameter",
        "Sets a system parameter.",
        "Processed without parallelization.",
    ),
}
_BATCHED = tuple(name for name in _TREE_OPERATORS if name != "dev_set_system")


def _shard_rows() -> list[dict[str, object]]:
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def _manifest() -> dict[str, object]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None, "仓库缺少冻结的 12 分片清单"
    return manifest


def _build_tree(root: Path) -> tuple[Path, Path]:
    halcon = root / "halcon"
    ops = halcon / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True)
    (halcon / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    for name, (signature, one_liner, description, execution) in _TREE_OPERATORS.items():
        (ops / f"{name}.html").write_text(
            OPERATOR_PAGE.format(
                name=name,
                one_liner=one_liner,
                signature=signature,
                description=description,
                execution=execution,
            ),
            encoding="utf-8",
        )
    examples = root / "AppData" / "examples"
    (examples / "hdevelop").mkdir(parents=True)
    return halcon, examples


def _copy_source(root: Path) -> Path:
    """整目录复制策编源：清单要求 12 片文件齐全，否则清单校验失败。"""
    repo = batching_source_dir(PROJECT_ROOT)
    target = batching_source_dir(root)
    (target / "shards").mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "halcon-24.11.manifest.json", target / "halcon-24.11.manifest.json")
    for path in (repo / "shards").glob("*.jsonl"):
        shutil.copy2(path, target / "shards" / path.name)
    return target


# ---- 分片数据契约 ----


def test_shard04_records_stay_inside_its_manifest_scope() -> None:
    """范围、排序、唯一性、官方来源、无逐算子状态字段。"""
    allowed = set(_manifest()["shards"][SHARD_INDEX]["operators"])  # type: ignore[index]
    rows = _shard_rows()
    names = [str(row["operator"]) for row in rows]
    assert names == sorted(names), "分片记录必须按算子名升序"
    assert len(names) == len(set(names)), "分片内不得重复登记"
    assert set(names) <= allowed, f"越片登记: {sorted(set(names) - allowed)[:5]}"


def test_shard04_records_carry_official_sources_only() -> None:
    """每条记录都必须指回本算子官方页，且不带逐算子状态字段。"""
    forbidden = {"status", "review_status", "verified", "unsupported", "unknown"}
    for row in _shard_rows():
        name = str(row["operator"])
        assert row["halcon_version"] == "24.11"
        assert row["source_url"] == f"https://www.mvtec.com/doc/halcon/2411/en/{name}.html"
        assert row["source_section"]
        assert not (forbidden & set(row)), f"{name}: 出现逐算子状态字段"


def test_shard04_example_and_example_source_are_paired() -> None:
    """有案例就必须有官方来源，有来源就必须有案例；无案例不得留空占位。"""
    for row in _shard_rows():
        name = str(row["operator"])
        has_example = "example" in row
        has_source = "example_source" in row
        assert has_example == has_source, f"{name}: example 与 example_source 必须成对出现"
        if has_source:
            assert str(row["example_source"]).startswith("https://www.mvtec.com/"), name


def test_shard04_source_loads_through_the_shared_loader(workdir: Path) -> None:
    """分片数据必须能被 #18 的通用载入器整体接受（归属/受控词表/版本）。"""
    source = _copy_source(workdir)
    expected = {str(row["operator"]) for row in _shard_rows()}
    loaded = {record.operator for record in load_batching(source) if record.operator in expected}
    assert loaded == expected


# ---- JSONL → SQLite → get_operator ----


@pytest.fixture()
def ctx(workdir: Path) -> tools.ToolContext:
    halcon, examples = _build_tree(workdir)
    source = _copy_source(workdir)
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"
    stats = build_index(result.layout, db, batching_root=source)
    # 合成树只收录 4 个算子，其余策编记录按 unmatched 跳过（不是静默丢弃）。
    assert stats.batching == len(_BATCHED)
    assert "distance_cc" in stats.batching_unmatched
    config = AppConfig(home=workdir, halcon_root=halcon, examples_root=examples, db_path=db)
    kb = KnowledgeBase(db)
    yield tools.ToolContext(config=config, kb=kb)
    kb.close()


def test_compact_keeps_example_for_official_case(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "distance_pp", detail="compact")
    assert payload["status"] == "ok"
    assert set(payload["batching"]) == {"mode", "benefit", "example"}
    assert payload["batching"]["mode"] == "control_tuple_broadcast"
    assert payload["signature"].startswith("distance_pp(")


def test_compact_omits_example_when_no_official_case(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, "disp_circle", detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}


def test_full_carries_broadcast_rules_and_source(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, "distance_pp")["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert "长度 1" in batching["input_rule"]
    assert batching["output_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["source_url"].endswith("distance_pp.html")
    assert batching["source_section"]


def test_operator_without_curated_entry_keeps_plain_signature(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "dev_set_system", detail="compact")
    assert payload["status"] == "ok"
    assert "batching" not in payload
    assert payload["signature"].startswith("dev_set_system(")
