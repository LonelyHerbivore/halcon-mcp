"""Issue #26：批处理知识分片 08/12 的聚焦验收。

只覆盖本片新增数据的四类外部行为（沿用 #18 的最高层接缝，不新增公开测试接口）：

1. 分片归属：本片每条记录都落在冻结清单 ``shards[7].operators`` 内，且不与他人重叠；
2. 导入后 ``get_operator`` compact/full 的具体返回：有官方案例、无官方案例、
   官方数量/顺序关系、参数广播、控制元组批量五种形态；
3. 片内无策编记录（如输出带 ``point.y-array`` 但输入不是数组）时签名照常、不出现 batching；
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
WITH_EXAMPLE = "mean_image"  # 官方案例存在；图像数组 + tuple 级并行
ORDER_RULE = "min_image"  # 官方明确写出「第 i 张对第 i 张」的数量与顺序关系
BROADCAST = "projection_pl"  # 官方 Parameter Broadcasting 段（长度 1 或 N）
CONTROL_TUPLE = "pose_to_quat"  # 控制元组批量：多个 Pose 返回多个四元数
NO_EXAMPLE = "moments_region_2nd"  # 官方写出下标对应，但页面无 HDevelop 案例
NO_BATCHING = "measure_pos"  # 输出只有 point.y-array，输入不是数组：batching 必须缺席

SHARD_ID = "shard-08"


def _shard08_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None
    shard = next(item for item in manifest["shards"] if item["id"] == SHARD_ID)
    return set(shard["operators"])


def _shard08_records():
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
    # 输出带 point.y-array，但输入 Image 是单张图像、不是数组：batching 必须缺席。
    NO_BATCHING: (
        "measure_pos(Image : : MeasureHandle, Sigma, Threshold, Transition, Select : "
        "RowEdge, ColumnEdge, Amplitude, Distance)",
        "Extract straight edges perpendicular to a rectangle or an annular arc",
        "measure_pos extracts straight edges which lie perpendicular to the major axis "
        "of a rectangle or annular arc.",
        "Processed without parallelization.",
    ),
}


def _write_shard08(root: Path) -> Path:
    """把仓库里的真实 shard-08 记录写进合成树（只保留抽查需要的算子）。"""
    wanted = {WITH_EXAMPLE, ORDER_RULE, BROADCAST, CONTROL_TUPLE, NO_EXAMPLE}
    rows = []
    for rec in _shard08_records():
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
                "mean_image(Image : ImageMean : MaskWidth, MaskHeight : )",
                "Smooth by averaging",
                "The operator mean_image carries out a linear smoothing with the gray "
                "values of all input images (Image).",
                "Automatically parallelized on tuple level.",
            ),
            ORDER_RULE: (
                "min_image(Image1, Image2 : ImageMin : : )",
                "Calculate the minimum of two images pixel by pixel",
                "If several (pairs of) images are processed in one call, every i-th "
                "image from Image1 is compared to the i-th image from Image2. Thus the "
                "number of images in both input parameters must be the same. An output "
                "image is generated for every input pair.",
                "Automatically parallelized on tuple level.",
            ),
            BROADCAST: (
                "projection_pl( : : Row, Column, Row1, Column1, Row2, Column2 : "
                "RowProj, ColProj)",
                "Project a point onto a line",
                "This operator supports parameter broadcasting. This means that each "
                "parameter can be given as a tuple of length 1 or N.",
                "Automatically parallelized on internal data level.",
            ),
            CONTROL_TUPLE: (
                "pose_to_quat( : : Pose : Quaternion)",
                "Convert a 3D pose to a quaternion",
                "Multiple poses can be passed in Pose, in which case a quaternion is "
                "returned for each of them.",
                "Processed without parallelization.",
            ),
            NO_EXAMPLE: (
                "moments_region_2nd(Regions : : : M11, M20, M02, Ia, Ib)",
                "Geometric moments of regions",
                "If more than one region is passed, the results are returned in tuples. "
                "The index of a tuple element corresponds to the index of the respective "
                "input region.",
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

    source = _write_shard08(root)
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


def test_every_record_belongs_to_shard_08_and_stays_in_scope() -> None:
    """本片只登记清单里属于自己的算子；跨片登记会在构建阶段报错，这里再挡一层。"""
    owned = _shard08_operators()
    records = _shard08_records()
    assert records, "shard-08 策编数据为空"
    for rec in records:
        assert rec.operator in owned, f"{rec.operator} 不在 shard-08 的冻结范围内"
        assert rec.halcon_version == "24.11"
        assert rec.source_url.startswith("https://www.mvtec.com/doc/halcon/2411/en/")
    names = [rec.operator for rec in records]
    assert names == sorted(names), "分片文件必须按算子名排序"
    assert len(names) == len(set(names)), "同一算子不得重复登记"


def test_shard_08_has_no_placeholder_status_fields() -> None:
    """不设逐算子 status/review_status/unknown；缺字段只表示没有策编知识。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        raw = json.loads(stripped)
        assert not {"status", "review_status", "verified", "unsupported", "unknown"} & set(raw)
        parse_record(raw, where=SHARD_ID)  # 字段契约必须全部通过


def test_records_never_claim_speedup() -> None:
    """批量输入不得写成加速承诺：benefit/limits 里不出现加速断言。"""
    banned = ("加速", "提速", "更快", "性能提升", "speedup")
    for rec in _shard08_records():
        text = f"{rec.benefit} {rec.limits or ''}"
        for word in banned:
            assert word not in text, f"{rec.operator} 的表述含加速断言: {word}"


def test_records_without_official_example_omit_the_field() -> None:
    """无官方案例就整条省略 example，不写 null/空串；有案例的必须带官方来源。"""
    by_name = {rec.operator: rec for rec in _shard08_records()}
    for rec in by_name.values():
        if rec.example:
            assert rec.example_source and rec.example_source.startswith("https://www.mvtec.com/")
            assert "\n" not in rec.example
        else:
            assert rec.example_source is None
    # 抽查两种形态各至少一条。
    assert by_name[WITH_EXAMPLE].example
    assert by_name[NO_EXAMPLE].example is None


# ---- 导入后 compact / full 抽查 ----


def test_compact_keeps_example_when_official_case_exists(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, WITH_EXAMPLE, detail="compact")
    assert payload["status"] == "ok"
    batching = payload["batching"]
    assert set(batching) == {"mode", "benefit", "example"}
    assert batching["mode"] == "iconic_object_array"
    assert batching["example"].startswith("mean_image(")
    # 原有签名/来源/版本不受影响。
    assert payload["signature"].startswith("mean_image(")
    assert payload["source"].endswith("mean_image.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_omits_example_when_page_has_no_hdevelop_case(
    ctx: tools.ToolContext,
) -> None:
    batching = tools.get_operator(ctx, NO_EXAMPLE, detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_records_official_pairwise_quantity_and_order(ctx: tools.ToolContext) -> None:
    """官方写出「第 i 张对第 i 张、数量必须相同」时，full 的 output_rule 必须如实带出。"""
    batching = tools.get_operator(ctx, ORDER_RULE)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert "every i-th image from Image1 is compared to the i-th image from Image2" in (
        batching["output_rule"]
    )
    assert batching["parallel"] == "tuple_level"
    assert batching["source_url"].endswith("min_image.html")


def test_full_carries_broadcast_rule_and_official_pointer(ctx: tools.ToolContext) -> None:
    """1/N 广播：full 必须给出广播规则与官方章节指针。"""
    batching = tools.get_operator(ctx, BROADCAST)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert "parameter broadcasting" in batching["input_rule"]
    assert batching["output_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["source_url"].endswith("projection_pl.html")
    assert batching["example"].startswith("projection_pl ")


def test_full_control_tuple_batch_keeps_official_order_sentence(
    ctx: tools.ToolContext,
) -> None:
    """控制元组批量：官方原句说明多个 Pose 会逐项返回，output_rule 必须照抄。"""
    batching = tools.get_operator(ctx, CONTROL_TUPLE)["batching"]
    assert batching["mode"] == "control_tuple"
    assert batching["parallel"] == "not_parallelized"
    assert "a quaternion is returned for each of them" in batching["output_rule"]
    assert "example" not in batching


def test_operator_without_record_keeps_signature_and_has_no_batching(
    ctx: tools.ToolContext,
) -> None:
    """输出带 point.y-array 但输入不是数组：签名照常，batching 缺席。"""
    payload = tools.get_operator(ctx, NO_BATCHING)
    assert payload["status"] == "ok"
    assert payload["signature"].startswith("measure_pos(")
    assert "batching" not in payload


def test_batch_query_returns_batching_in_request_order(ctx: tools.ToolContext) -> None:
    names = [WITH_EXAMPLE, NO_BATCHING, CONTROL_TUPLE]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["returned"] == 3
    first, second, third = payload["results"]
    assert first["batching"]["mode"] == "iconic_object_array"
    assert "batching" not in second
    assert third["batching"]["mode"] == "control_tuple"
    assert all(row["status"] == "ok" for row in payload["results"])


def test_examples_come_from_the_official_hdevelop_section() -> None:
    """官方案例只能来自页面里 Example (HDevelop) 段；C/C++ 示例不得冒充。"""
    halcon_root = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    ops_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    if not ops_dir.is_dir():
        pytest.skip(f"本机没有 HALCON 24.11 官方帮助页（{halcon_root}）")
    records = _shard08_records()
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
        code = re.findall(r'<pre class="example">(.*?)</pre>', segment, re.S)
        text = re.sub(r"<[^>]+>", "", code[0] if code else segment)
        for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"), ("&quot;", '"')):
            text = text.replace(entity, char)
        normalized = re.sub(r"\s+", " ", text.replace("\\", " "))
        assert re.sub(r"\s+", " ", rec.example) in normalized, (
            f"{rec.operator} 的 example 不是官方 HDevelop 示例原文"
        )
