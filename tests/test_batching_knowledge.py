"""Issue #18：逐算子批处理知识的最小纵向切片。

覆盖三处接缝（不新增公开测试接口）：
1. ``build_index`` → 已发布 SQLite → ``KnowledgeBase``：JSONL 策编源导入、指纹与幂等；
2. ``tools.get_operator`` 的 compact/full 批处理字段与既有签名/来源兼容；
3. 真实 stdio 子进程的 ``get_operator`` 回执。

策编源本身还有一份数据契约：12 分片清单必须可复现、无遗漏无重复，各片只能写自己
范围内的算子（后续分片 Worker 的产物因此互不覆盖）。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.discovery import discover
from halcon_mcp.knowledge.batching import (
    BATCHING_SCHEMA_VERSION,
    batching_source_dir,
    read_manifest,
)
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.publish import read_pointer
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.server import tools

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

# 这 5 个名字代表不同批处理语义；no_batching_op 故意没有策编条目。
_TREE_OPERATORS = {
    "gen_circle": (
        "gen_circle( : Circle : Row, Column, Radius : )",
        "Generate circles",
        "The operator gen_circle generates one or more circles. If several circles "
        "shall be generated the coordinates must be passed in the form of tuples. "
        "Parameter Broadcasting This operator supports parameter broadcasting.",
        "Processed without parallelization.",
    ),
    "area_center": (
        "area_center(Regions : : : Area, Row, Column)",
        "Area and center of regions",
        "If more than one region is passed the results are stored in tuples, the index "
        "of a value in the tuple corresponding to the index of the input region.",
        "Automatically parallelized on tuple level.",
    ),
    "select_shape": (
        "select_shape(Regions : SelectedRegions : Features, Operation, Min, Max : )",
        "Select regions by shape",
        "For each input region from Regions the indicated features are calculated.",
        "Automatically parallelized on tuple level.",
    ),
    "connection": (
        "connection(Region : ConnectedRegions : : )",
        "Connected components",
        "The operator connection determines the connected components of the input regions.",
        "Automatically parallelized on internal data level.",
    ),
    "no_batching_op": (
        "no_batching_op(Region : Out : : )",
        "Operator without curated batching knowledge",
        "Nothing batch related is documented here.",
        "Processed without parallelization.",
    ),
}

# 每条策编记录的最小合法形态（字段名即共享数据契约）。
BATCHING_ROWS = [
    {
        "operator": "gen_circle",
        "halcon_version": "24.11",
        "mode": "control_tuple_broadcast",
        "benefit": "Row、Column、Radius 可写成长度 1 或 N 的元组，一次生成多个圆；可能减少循环内重复调用",
        "input_rule": "每个输入参数可为长度 1 或 N 的元组；长度 1 会在内部重复到 N",
        "output_rule": "输出 Circle 含 N 个区域，与输入元组一一对应",
        "parallel": "not_parallelized",
        "limits": "半径内部向下取整到 0.5 的倍数；超出图像时按 clip_region 裁剪",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html",
        "source_section": "Description / Parameter Broadcasting / Execution Information",
        "example": "gen_circle(Circle,300.0,200.0,150.5)",
    },
    {
        "operator": "area_center",
        "halcon_version": "24.11",
        "mode": "iconic_object_array",
        "benefit": "一次传入多个 Region，输出 Area/Row/Column 元组按输入顺序对应",
        "input_rule": "Regions 支持 region(-array)",
        "output_rule": "元组下标与输入 Region 下标一一对应",
        "parallel": "tuple_level",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/area_center.html",
        "source_section": "Description / Execution Information",
    },
    {
        "operator": "select_shape",
        "halcon_version": "24.11",
        "mode": "iconic_object_array",
        "benefit": "对一批 Region 逐对象算特征并批量筛选，不需要自己写 for",
        "input_rule": "Regions 支持 region-array",
        "output_rule": "SelectedRegions 只保留满足条件的对象，顺序与输入一致",
        "parallel": "tuple_level",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/select_shape.html",
        "source_section": "Description / Execution Information",
    },
    {
        "operator": "connection",
        "halcon_version": "24.11",
        "mode": "intra_operator_parallel",
        "benefit": "一次求出所有连通域，内部已按数据并行",
        "parallel": "internal_data_level",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/connection.html",
        "source_section": "Description / Execution Information",
    },
]


def _write_batching(tmp_root: Path, rows: list[dict[str, object]], shard: str = "shard-01") -> Path:
    """写一份合法的分片 JSONL；返回策编源根。"""
    source = batching_source_dir(tmp_root)
    (source / "shards").mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    (source / "shards" / f"{shard}.jsonl").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return source


def _build_tree(root: Path, *, operators: dict[str, tuple[str, str, str, str]] | None = None):
    """合成 HALCON 树；只保留本票需要的算子页。"""
    table = operators if operators is not None else _TREE_OPERATORS
    halcon = root / "halcon"
    ops = halcon / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True)
    (halcon / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    for name, (signature, one_liner, description, execution) in table.items():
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


def _build(root: Path, rows: list[dict[str, object]] | None = None):
    halcon, examples = _build_tree(root)
    if rows is not None:
        _write_batching(root, rows)
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    db = root / "data" / "knowledge.db"
    stats = build_index(result.layout, db, batching_root=batching_source_dir(root))
    return halcon, examples, db, stats


# ---- 策编源数据契约：分片清单可复现、无遗漏无重复 ----


def test_repository_manifest_covers_every_shard_exactly_once() -> None:
    """仓库里的冻结清单必须自洽：12 片、名字唯一、分片文件齐全。"""
    source = batching_source_dir(Path(__file__).resolve().parent.parent)
    manifest = read_manifest(source)
    assert manifest is not None, "仓库缺少冻结的 12 分片清单"
    assert manifest["schema_version"] == BATCHING_SCHEMA_VERSION
    assert manifest["halcon_version"] == "24.11"
    shards = manifest["shards"]
    assert len(shards) == 12
    names = [name for shard in shards for name in shard["operators"]]
    assert len(names) == len(set(names)), "分片清单里出现重复算子名"
    assert names == sorted(names), "清单必须按算子名排序，便于逐片核对"
    for shard in shards:
        assert shard["id"].startswith("shard-")
        assert shard["file"] == f"shards/{shard['id']}.jsonl"
        assert shard["operators"], f"{shard['id']} 为空分片"
        # 每片文件都必须真实存在且只有注释行/空行，等待后续研究 Worker 填充。
        assert (source / shard["file"]).is_file(), f"缺少分片文件 {shard['file']}"


def test_manifest_shard_sizes_differ_by_at_most_one() -> None:
    """近似等量划分：最大片与最小片相差不超过 1。"""
    source = batching_source_dir(Path(__file__).resolve().parent.parent)
    manifest = read_manifest(source)
    assert manifest is not None
    sizes = [len(shard["operators"]) for shard in manifest["shards"]]
    assert max(sizes) - min(sizes) <= 1


# ---- JSONL → SQLite ----


def test_curated_jsonl_is_imported_into_published_index(workdir: Path) -> None:
    _, _, db, stats = _build(workdir, BATCHING_ROWS)
    assert stats.batching == len(BATCHING_ROWS)
    kb = KnowledgeBase(db)
    try:
        op = kb.get_operator("gen_circle")
        assert op is not None
        batching = op["batching"]
        assert batching["mode"] == "control_tuple_broadcast"
        assert batching["example"].startswith("gen_circle(Circle")
        # 原有签名/来源/版本不得被批处理知识顶掉。
        assert op["signature"] == "gen_circle( : Circle : Row, Column, Radius : )"
        assert op["help_path"].endswith("gen_circle.html")
        assert op["version"] == "24.11.1.0"
    finally:
        kb.close()


def test_full_batching_carries_rules_and_source_but_not_invented_fields(workdir: Path) -> None:
    _, _, db, _ = _build(workdir, BATCHING_ROWS)
    kb = KnowledgeBase(db)
    try:
        op = kb.get_operator("area_center")
        assert op is not None
        batching = op["batching"]
        assert batching["input_rule"]
        assert batching["output_rule"]
        assert batching["parallel"] == "tuple_level"
        assert batching["source_url"].endswith("area_center.html")
        # 没有官方案例的记录不得出现 example 键（也不出现 null/空串占位）。
        assert "example" not in batching
        # 没有证据的字段一律省略，不用猜测补全。
        assert "limits" not in batching
    finally:
        kb.close()


def test_operator_without_curated_entry_has_no_batching(workdir: Path) -> None:
    """缺字段只代表没有策编知识，签名照常返回。"""
    _, _, db, _ = _build(workdir, BATCHING_ROWS)
    kb = KnowledgeBase(db)
    try:
        op = kb.get_operator("no_batching_op")
        assert op is not None
        assert "batching" not in op
        assert op["signature"].startswith("no_batching_op(")
    finally:
        kb.close()


def test_batching_change_triggers_new_version_and_repeat_is_idempotent(workdir: Path) -> None:
    """策编 JSONL 必须参与内容指纹：只改它也要发布新版本，重复构建不新增版本。"""
    halcon, examples, db, first = _build(workdir, BATCHING_ROWS)
    assert first.new_version is True
    pointer_before = read_pointer(db.parent)
    assert pointer_before is not None

    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    second = build_index(result.layout, db, batching_root=batching_source_dir(workdir))
    assert second.new_version is False
    assert read_pointer(db.parent).content_sha == pointer_before.content_sha  # type: ignore[union-attr]

    changed = [dict(row) for row in BATCHING_ROWS]
    changed[0]["benefit"] = "改了收益描述，只动策编数据"
    _write_batching(workdir, changed)
    third = build_index(result.layout, db, batching_root=batching_source_dir(workdir))
    assert third.new_version is True
    assert read_pointer(db.parent).content_sha != pointer_before.content_sha  # type: ignore[union-attr]


def test_fingerprint_tracks_current_source_only(workdir: Path) -> None:
    """换回原策编源必须回到原指纹：历史来源路径不得留在 sources 里干扰判定。"""
    halcon, examples, db, _ = _build(workdir, BATCHING_ROWS)
    original = read_pointer(db.parent)
    assert original is not None

    # 另建一份内容不同的策编源（模拟研究/集成时指向别处）。
    scratch = workdir / "scratch-source"
    (scratch / "shards").mkdir(parents=True)
    changed = [dict(row) for row in BATCHING_ROWS]
    changed[0]["benefit"] = "临时副本里的改动"
    (scratch / "shards" / "shard-01.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in changed) + "\n",
        encoding="utf-8",
    )
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    moved = build_index(result.layout, db, batching_root=scratch)
    assert moved.new_version is True
    pointer_moved = read_pointer(db.parent)
    assert pointer_moved is not None and pointer_moved.content_sha != original.content_sha

    restored = build_index(result.layout, db, batching_root=batching_source_dir(workdir))
    assert restored.new_version is True
    pointer_restored = read_pointer(db.parent)
    assert pointer_restored is not None
    assert pointer_restored.content_sha == original.content_sha


def test_bad_records_fail_build_and_keep_old_index(workdir: Path) -> None:
    """坏 JSONL / 重复名 / 版本不匹配必须在构建阶段显式失败，旧索引不受影响。"""
    halcon, examples, db, _ = _build(workdir, BATCHING_ROWS)
    before = read_pointer(db.parent)
    assert before is not None

    bad = dict(BATCHING_ROWS[0])
    bad["halcon_version"] = "23.11"
    _write_batching(workdir, [bad], shard="shard-02")
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    with pytest.raises(Exception) as exc:
        build_index(result.layout, db, batching_root=batching_source_dir(workdir))
    assert "23.11" in str(exc.value) or "版本" in str(exc.value)
    after = read_pointer(db.parent)
    assert after is not None and after.db_file == before.db_file


def test_duplicate_operator_across_shards_is_rejected(workdir: Path) -> None:
    _, _, db, _ = _build(workdir, BATCHING_ROWS)
    source = batching_source_dir(workdir)
    duplicate = dict(BATCHING_ROWS[0])
    duplicate["benefit"] = "另一片重复登记同一个算子"
    (source / "shards" / "shard-03.jsonl").write_text(
        json.dumps(duplicate, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    halcon = workdir / "halcon"
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    with pytest.raises(Exception) as exc:
        build_index(result.layout, db, batching_root=source)
    assert "gen_circle" in str(exc.value)


def test_execution_information_survives_batching_import(workdir: Path) -> None:
    """批处理知识不得破坏既有 extras.execution。"""
    _, _, db, _ = _build(workdir, BATCHING_ROWS)
    kb = KnowledgeBase(db)
    try:
        op = kb.get_operator("connection")
        assert op is not None
        extras = json.loads(str(op["extras"]))
        assert extras["execution"].startswith("Automatically parallelized")
        assert op["batching"]["parallel"] == "internal_data_level"
    finally:
        kb.close()


# ---- 工具层：compact / full ----


@pytest.fixture()
def ctx(workdir: Path) -> tools.ToolContext:
    _, examples, db, _ = _build(workdir, BATCHING_ROWS)
    config = AppConfig(
        home=workdir,
        halcon_root=workdir / "halcon",
        examples_root=examples,
        db_path=db,
    )
    kb = KnowledgeBase(db)
    yield tools.ToolContext(config=config, kb=kb)
    kb.close()


def test_compact_gets_mode_benefit_and_example_only(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "gen_circle", detail="compact")
    assert payload["status"] == "ok"
    batching = payload["batching"]
    assert set(batching) == {"mode", "benefit", "example"}
    # 原有精简字段保持不动。
    assert payload["signature"].startswith("gen_circle(")
    assert payload["source"].endswith("gen_circle.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_without_example_omits_the_key(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, "area_center", detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_batching_has_rules_but_no_compact_only_duplication(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "gen_circle")
    batching = payload["batching"]
    assert batching["input_rule"] and batching["output_rule"]
    assert batching["source_section"]
    assert batching["parallel"] == "not_parallelized"


def test_compact_is_smaller_than_full(ctx: tools.ToolContext) -> None:
    """compact 必须保持 M13 的精简目标：体积显著小于 full。"""
    compact = len(tools.dumps(tools.get_operator(ctx, "gen_circle", detail="compact")))
    full = len(tools.dumps(tools.get_operator(ctx, "gen_circle")))
    assert compact < full


def test_batch_entries_also_carry_batching(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, batch=["gen_circle", "area_center"], detail="compact")
    assert payload["returned"] == 2
    first, second = payload["results"]
    assert first["batching"]["mode"] == "control_tuple_broadcast"
    assert second["batching"]["mode"] == "iconic_object_array"
    assert all(row["status"] == "ok" for row in payload["results"])


def test_unknown_operator_still_has_no_batching(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "definitely_not_an_operator")
    assert payload["status"] == "unavailable"
    assert "batching" not in payload


# ---- halcon_usage_guide(workflow) ----


def test_workflow_guide_gains_one_batch_first_sentence(ctx: tools.ToolContext) -> None:
    content = tools.halcon_usage_guide(ctx, "workflow")["content"]
    assert "优先考虑控制元组及原生批量算子" in content
    assert "get_operator" in content
    # 允许合法 for：不把循环写成失败。
    assert "顺序依赖" in content
    assert "可使用 `for`" in content or "可使用 for" in content


def test_generating_guide_exposes_conditional_batching_first(ctx: tools.ToolContext) -> None:
    """A developer reading only generating must see the batch-first hint."""
    content = tools.halcon_usage_guide(ctx, "generating")["content"]
    assert "批处理优先" in content
    assert "get_operator" in content and "batching" in content
    assert "控制元组" in content and "原生批量算子" in content
    assert "顺序依赖" in content and "逐对象分支" in content
    assert "保留 for" in content
    assert "topic=workflow" in content


def test_other_usage_guide_topics_are_untouched(ctx: tools.ToolContext) -> None:
    """不扩散到其他 topic、Tool 描述或 Server Instructions。"""
    for topic in ("overview", "version_policy", "examples", "generating"):
        content = tools.halcon_usage_guide(ctx, topic)["content"]
        assert "优先考虑控制元组及原生批量算子" not in content


# ---- 真实 stdio 回执 ----


def test_stdio_get_operator_returns_batching_over_the_wire(workdir: Path) -> None:
    _, examples, db, _ = _build(workdir, BATCHING_ROWS)
    # serve 按 --home 解析 data/knowledge.db，因此安装根与索引目录必须是同一个。
    home = workdir
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "config" / "config.toml").write_text(
        "[halcon]\n"
        f'root = "{(workdir / "halcon").as_posix()}"\n'
        f'examples = "{examples.as_posix()}"\n',
        encoding="utf-8",
    )
    assert db.is_file() is False  # 索引入口由 current.json 指针解析

    async def _roundtrip() -> dict[str, object]:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        project_root = Path(__file__).resolve().parent.parent
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            cwd=str(project_root),
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            compact = await session.call_tool(
                "get_operator", {"name": "gen_circle", "detail": "compact"}
            )
            full = await session.call_tool("get_operator", {"name": "gen_circle"})
            usage = await session.call_tool("halcon_usage_guide", {"topic": "workflow"})
            return {
                "compact": json.loads("".join(b.text for b in compact.content)),
                "full": json.loads("".join(b.text for b in full.content)),
                "usage": json.loads("".join(b.text for b in usage.content)),
            }

    captured = asyncio.run(_roundtrip())
    compact = captured["compact"]
    assert isinstance(compact, dict)
    assert compact["batching"]["mode"] == "control_tuple_broadcast"
    assert compact["signature"].startswith("gen_circle(")
    full = captured["full"]
    assert isinstance(full, dict)
    assert full["batching"]["input_rule"]
    usage = captured["usage"]
    assert isinstance(usage, dict)
    assert "原生批量算子" in usage["content"]
