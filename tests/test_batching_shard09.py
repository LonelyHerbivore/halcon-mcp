"""Issue #27：批处理知识分片 09/12 的聚焦验收。

只覆盖本片新增数据的四类外部行为（沿用 #18 的最高层接缝，不新增公开测试接口）：

1. 分片归属：本片每条记录都落在冻结清单 ``shards[8].operators`` 内，且不与他人重叠；
2. 导入后 ``get_operator`` compact/full 的具体返回：有官方案例、无官方案例、
   1/N 广播、参数元组数量关系四种形态；
3. 无策编记录（含参数带 ``-array`` 但官方语义是聚合成单一结果）时签名照常、不出现 batching；
4. batch 多名称查询仍按请求顺序带回各自 batching。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.discovery import discover
from halcon_mcp.knowledge.batching import (
    batching_source_dir,
    parse_record,
    read_manifest,
)
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.server import tools

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 本片抽查用的代表算子，各代表一种批处理形态。
WITH_EXAMPLE = "select_object_model_3d"  # 官方案例是模型数组调用
WITHOUT_EXAMPLE = "select_lines_longest"  # 四条线段坐标元组，无 HDevelop 案例
BROADCAST = "rigid_trans_object_model_3d"  # 官方 N:1 / 1:N / N:N 三种对应
TUPLE_CARDINALITY = "select_points_object_model_3d"  # Attrib 与 Min/Max 等长，多条件取交集
ICONIC_ARRAY = "rgb1_to_gray"  # 图像数组输入 + 官方逐张处理
NO_BATCHING = "runlength_distribution"  # 官方明说多区域会抛异常

SHARD_ID = "shard-09"


def _shard09_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None
    shard = next(item for item in manifest["shards"] if item["id"] == SHARD_ID)
    return set(shard["operators"])


def _shard09_records():
    """只读本片文件（``load_batching`` 会载入全部分片，范围对不上本票）。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    records = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        records.append(parse_record(json.loads(stripped), where=f"{SHARD_ID}:{lineno}"))
    return records


OPERATOR_PAGE = """<!DOCTYPE html><html><head>
<title>{name} [HALCON Operator Reference / Version 24.11.1.0]</title></head>
<body><div class="body_main">
<h1 id="sec_name">{name} (Operator)</h1>
<h2>Name</h2><p><code>{name}</code> — {one_liner}</p>
<h2 id="sec_synopsis">Signature</h2>
<div data-if="hdevelop"><p><code><b>{signature}</b></code></p></div>
<h2 id="sec_description">Description</h2><p>{description}</p>
<h2 id="sec_execution">Execution Information</h2><p>{execution}</p>
<h2 id="sec_module">Module</h2><p>Foundation</p>
</div></body></html>"""

_TREE = {
    # 官方明说多区域会抛异常：batching 必须缺席，签名照常。
    NO_BATCHING: (
        "runlength_distribution(Region : : : Foreground, Background)",
        "Calculate the distribution of runs of a region",
        "The operator runlength_distribution calculates the distribution of the runs of "
        "a region of the fore- and background. If more than one region is passed an "
        "exception is raised.",
        "Processed without parallelization.",
    ),
}


def _write_shard09(root: Path) -> Path:
    """把仓库里的真实 shard-09 记录写进合成树（只保留抽查需要的算子）。"""
    wanted = {WITH_EXAMPLE, WITHOUT_EXAMPLE, BROADCAST, TUPLE_CARDINALITY, ICONIC_ARRAY}
    rows = []
    for rec in _shard09_records():
        if rec.operator not in wanted:
            continue
        row = {
            "operator": rec.operator,
            "halcon_version": rec.halcon_version,
            "mode": rec.mode,
            "benefit": rec.benefit,
            "source_url": rec.source_url,
            "source_section": rec.source_section,
        }
        for key in ("input_rule", "output_rule", "parallel", "limits", "example", "example_source"):
            value = getattr(rec, key)
            if value:
                row[key] = value
        rows.append(row)
    assert {row["operator"] for row in rows} == wanted

    source = batching_source_dir(root)
    (source / "shards").mkdir(parents=True, exist_ok=True)
    (source / "shards" / f"{SHARD_ID}.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return source


def _build(root: Path):
    halcon = root / "halcon"
    ops = halcon / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True)
    (halcon / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    table = dict(_TREE)
    table.update(
        {
            WITH_EXAMPLE: (
                "select_object_model_3d( : : ObjectModel3D, Feature, Operation, "
                "MinValue, MaxValue : ObjectModel3DSelected)",
                "Select 3D object models by global features",
                "select_object_model_3d selects 3D object models from an array of 3D "
                "object models for which the values of specified global features lie "
                "within a specified range.",
                "Automatically parallelized on internal data level.",
            ),
            WITHOUT_EXAMPLE: (
                "select_lines_longest( : : RowBeginIn, ColBeginIn, RowEndIn, ColEndIn, "
                "Num : RowBeginOut, ColBeginOut, RowEndOut, ColEndOut)",
                "Select the longest input lines",
                "select_lines_longest selects the Num longest input lines from the input "
                "lines described by the tuples RowBeginIn, ColBeginIn, RowEndIn and "
                "ColEndIn.",
                "Processed without parallelization.",
            ),
            BROADCAST: (
                "rigid_trans_object_model_3d( : : ObjectModel3D, Pose : "
                "ObjectModel3DRigidTrans)",
                "Apply a rigid 3D transformation to 3D object models",
                "rigid_trans_object_model_3d transforms one or more 3D object models with "
                "the same pose if only one transformation matrix is passed in Pose (N:1). "
                "If a single 3D object model is passed in ObjectModel3D, it is transformed "
                "with all passed poses (1:N). If the number of poses corresponds to the "
                "number of 3D object models, every 3D object model is transformed "
                "individually with the respective pose (N:N).",
                "Automatically parallelized on internal data level.",
            ),
            TUPLE_CARDINALITY: (
                "select_points_object_model_3d( : : ObjectModel3D, Attrib, MinValue, "
                "MaxValue : ObjectModel3DThresholded)",
                "Apply thresholds to 3D points of a 3D object model",
                "MinValue and MaxValue must contain exactly as many values as Attrib. "
                "If Attrib contains multiple values, only those points are stored in the "
                "output 3D object model that fulfill all the criteria.",
                "Automatically parallelized on internal data level.",
            ),
            ICONIC_ARRAY: (
                "rgb1_to_gray(RGBImage : GrayImage : : )",
                "Transform an RGB image to a gray value image",
                "If one of the input images in RGBImage is a single-channel image its "
                "reference will be simply copied to the output GrayImage.",
                "Automatically parallelized on tuple level.",
            ),
        }
    )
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

    source = _write_shard09(root)
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    db = root / "data" / "knowledge.db"
    stats = build_index(result.layout, db, batching_root=source)
    return db, stats, halcon, examples


@pytest.fixture()
def ctx(workdir: Path) -> tools.ToolContext:
    db, stats, halcon, examples = _build(workdir)
    assert stats.batching == 5
    assert stats.batching_unmatched == []
    config = AppConfig(
        home=workdir,
        halcon_root=halcon,
        examples_root=examples,
        db_path=db,
    )
    kb = KnowledgeBase(db)
    yield tools.ToolContext(config=config, kb=kb)
    kb.close()


# ---- 分片归属与数据形态 ----


def test_every_record_belongs_to_shard_09_and_stays_in_scope() -> None:
    """本片只登记清单里属于自己的算子；跨片登记会在构建阶段报错，这里再挡一层。"""
    owned = _shard09_operators()
    records = _shard09_records()
    assert records, "shard-09 策编数据为空"
    for rec in records:
        assert rec.operator in owned, f"{rec.operator} 不在 shard-09 的冻结范围内"
        assert rec.halcon_version == "24.11"
        assert rec.source_url.startswith("https://www.mvtec.com/doc/halcon/2411/en/")
    names = [rec.operator for rec in records]
    assert names == sorted(names), "分片文件必须按算子名排序"
    assert len(names) == len(set(names)), "同一算子不得重复登记"


def test_shard_09_has_no_placeholder_status_fields() -> None:
    """不设逐算子 status/review_status/unknown；缺字段只表示没有策编知识。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        raw = json.loads(stripped)
        assert not {"status", "review_status", "verified", "unsupported", "unknown"} & set(raw)
        parse_record(raw, where=SHARD_ID)  # 字段契约必须全部通过


def test_records_without_official_example_omit_the_field() -> None:
    """无官方案例就整条省略 example，不写 null/空串；有案例的必须带官方来源。"""
    by_name = {rec.operator: rec for rec in _shard09_records()}
    for rec in by_name.values():
        if rec.example:
            assert rec.example_source and rec.example_source.startswith("https://www.mvtec.com/")
            assert "\n" not in rec.example
        else:
            assert rec.example_source is None
    # 抽查两种形态各至少一条。
    assert by_name[WITH_EXAMPLE].example
    assert by_name[WITHOUT_EXAMPLE].example is None


# ---- 导入后 compact / full 抽查 ----


def test_compact_keeps_example_when_official_case_exists(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, WITH_EXAMPLE, detail="compact")
    assert payload["status"] == "ok"
    batching = payload["batching"]
    assert set(batching) == {"mode", "benefit", "example"}
    assert batching["mode"] == "iconic_object_array"
    assert batching["example"].startswith("select_object_model_3d (")
    # 原有签名/来源/版本不受影响。
    assert payload["signature"].startswith("select_object_model_3d(")
    assert payload["source"].endswith("select_object_model_3d.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_omits_example_when_only_description_evidence(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, WITHOUT_EXAMPLE, detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_carries_broadcast_rule_and_official_pointer(ctx: tools.ToolContext) -> None:
    """1/N 广播：full 必须给出 N:1 / 1:N / N:N 三种对应与官方章节指针。"""
    batching = tools.get_operator(ctx, BROADCAST)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert batching["input_rule"] and batching["output_rule"]
    assert "(N:1)" in batching["input_rule"] and "(1:N)" in batching["input_rule"]
    assert "(N:N)" in batching["input_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["source_url"].endswith("rigid_trans_object_model_3d.html")
    assert "Description" in batching["source_section"]
    # 官方页没有 HDevelop 案例时整条省略 example。
    assert "example" not in batching


def test_full_records_tuple_cardinality_relation(ctx: tools.ToolContext) -> None:
    """参数元组的数量关系必须落在 input_rule 里，而不是只写“支持批量”。"""
    batching = tools.get_operator(ctx, TUPLE_CARDINALITY)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert "as many values as Attrib" in batching["input_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["example"].startswith("select_points_object_model_3d (")


def test_full_distinguishes_object_array_input_from_tuple_parallel(
    ctx: tools.ToolContext,
) -> None:
    """图像数组输入：mode 与官方 Execution Information 的并行层级各记一处。"""
    batching = tools.get_operator(ctx, ICONIC_ARRAY)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert batching["parallel"] == "tuple_level"
    assert "single-channel image" in batching["input_rule"]


def test_operator_without_record_keeps_signature_and_has_no_batching(
    ctx: tools.ToolContext,
) -> None:
    """官方明说多区域会抛异常：签名照常，batching 缺席。"""
    payload = tools.get_operator(ctx, NO_BATCHING)
    assert payload["status"] == "ok"
    assert payload["signature"].startswith("runlength_distribution(")
    assert "batching" not in payload


def test_batch_query_returns_batching_in_request_order(ctx: tools.ToolContext) -> None:
    names = [WITH_EXAMPLE, NO_BATCHING, TUPLE_CARDINALITY]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["returned"] == 3
    first, second, third = payload["results"]
    assert first["batching"]["mode"] == "iconic_object_array"
    assert "batching" not in second
    assert third["batching"]["mode"] == "control_tuple_broadcast"
    assert all(row["status"] == "ok" for row in payload["results"])


def test_examples_come_from_the_official_hdevelop_section() -> None:
    """官方案例只能来自页面里 Example (HDevelop) 段；C/C++ 示例不得冒充。"""
    halcon_root = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    ops_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    if not ops_dir.is_dir():
        pytest.skip(f"本机没有 HALCON 24.11 官方帮助页（{halcon_root}）")
    records = _shard09_records()
    assert any(rec.example for rec in records), "本片应当有官方案例记录"
    for rec in records:
        if not rec.example:
            continue
        raw = (ops_dir / f"{rec.operator}.html").read_text(encoding="utf-8", errors="replace")
        start = raw.find("Example (HDevelop)")
        assert start >= 0, f"{rec.operator} 没有 HDevelop 示例段，不得收录 example"
        segment = raw[start : start + 4000]
        end = segment.find("Example (", 20)
        if end > 0:
            segment = segment[:end]
        code = re.findall(r'<div class="code">(.*?)</div>', segment, re.S)
        text = re.sub(r"<[^>]+>", "", code[0] if code else segment)
        for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"), ("&quot;", '"')):
            text = text.replace(entity, char)
        normalized = re.sub(r"\s+", " ", text.replace("\\", " "))
        assert re.sub(r"\s+", " ", rec.example) in normalized, (
            f"{rec.operator} 的 example 不是官方 HDevelop 示例原文"
        )
