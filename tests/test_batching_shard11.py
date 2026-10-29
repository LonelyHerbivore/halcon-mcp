"""Issue #29：批处理知识分片 11/12 的聚焦验收。

只覆盖本片新增数据的四类外部行为（沿用 #18 的最高层接缝，不新增公开测试接口）：

1. 分片归属：本片每条记录都落在冻结清单 ``shards[10].operators`` 内，且不与他人重叠；
2. 导入后 ``get_operator`` compact/full 的具体返回：有官方案例、无官方案例、
   1/N 广播、参数元组数量关系四种形态；
3. 无策编记录时签名照常、不出现 batching；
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
WITH_EXAMPLE = "smallest_circle"  # 官方案例存在；多个区域一次求最小外接圆
WITHOUT_EXAMPLE = "tuple_add"  # 长度 1 广播，无 HDevelop 案例
BROADCAST = "test_region_points"  # 官方独立 Parameter Broadcasting 段
TUPLE_CARDINALITY = "skeleton"  # Number of elements: Skeleton == Region
ICONIC_ARRAY = "sub_image"  # 官方"Several images can be processed in one call"
NO_BATCHING = "solve_matrix"  # 句柄类，参数表无 -array 输入，输出为单个结果

SHARD_ID = "shard-11"


def _shard11_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None
    shard = next(item for item in manifest["shards"] if item["id"] == SHARD_ID)
    return set(shard["operators"])


def _shard11_records():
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
    # 句柄类：参数表没有任何输入 -array，输出是单个矩阵句柄：batching 必须缺席。
    NO_BATCHING: (
        "solve_matrix( : : MatrixLHSID, MatrixLHSType, Epsilon, MatrixRHSID : MatrixResultID)",
        "Solve a linear equation system",
        "The operator solve_matrix solves a linear equation system with the system matrix "
        "MatrixLHSID and the right hand side MatrixRHSID. The result is returned in "
        "MatrixResultID.",
        "Processed without parallelization.",
    ),
}


def _write_shard11(root: Path) -> Path:
    """把仓库里的真实 shard-11 记录写进合成树（只保留抽查需要的算子）。"""
    wanted = {WITH_EXAMPLE, WITHOUT_EXAMPLE, BROADCAST, TUPLE_CARDINALITY, ICONIC_ARRAY}
    rows = []
    for rec in _shard11_records():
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
                "smallest_circle(Regions : : : Row, Column, Radius)",
                "Smallest enclosing circle of a region",
                "The operator smallest_circle determines the smallest surrounding circle of a "
                "region. If several regions are passed in Regions corresponding tuples are "
                "returned as output parameter.",
                "Automatically parallelized on tuple level.",
            ),
            WITHOUT_EXAMPLE: (
                "tuple_add( : : S1, S2 : Sum)",
                "Add two tuples",
                "tuple_add computes the sum of the input tuples S1 and S2. If both tuples have "
                "the same length the corresponding elements of both tuples are added. "
                "Otherwise, either S1 or S2 must have length 1.",
                "Processed without parallelization.",
            ),
            BROADCAST: (
                "test_region_points(Regions : : Row, Column : IsInside)",
                "Test whether points are contained in regions",
                "This operator supports parameter broadcasting. This means that each parameter "
                "can be given as a tuple or object array of length 1 or N. Parameters with "
                "length 1 will be repeated internally such that the number of computed tests "
                "is always N.",
                "Automatically parallelized on internal data level.",
            ),
            TUPLE_CARDINALITY: (
                "skeleton(Region : Skeleton : : )",
                "Compute the skeleton of a region",
                "skeleton computes the skeleton, i.e., the medial axis of the input regions. "
                "Number of elements: Skeleton == Region",
                "Automatically parallelized on tuple level.",
            ),
            ICONIC_ARRAY: (
                "sub_image(ImageMinuend, ImageSubtrahend : ImageSub : Mult, Add : )",
                "Subtract two images",
                "Several images can be processed in one call. In this case both input "
                "parameters contain the same number of images which are then processed in pairs.",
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

    source = _write_shard11(root)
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


def test_every_record_belongs_to_shard_11_and_stays_in_scope() -> None:
    """本片只登记清单里属于自己的算子；跨片登记会在构建阶段报错，这里再挡一层。"""
    owned = _shard11_operators()
    records = _shard11_records()
    assert records, "shard-11 策编数据为空"
    for rec in records:
        assert rec.operator in owned, f"{rec.operator} 不在 shard-11 的冻结范围内"
        assert rec.halcon_version == "24.11"
        assert rec.source_url.startswith("https://www.mvtec.com/doc/halcon/2411/en/")
    names = [rec.operator for rec in records]
    assert names == sorted(names), "分片文件必须按算子名排序"
    assert len(names) == len(set(names)), "同一算子不得重复登记"


def test_shard_11_has_no_placeholder_status_fields() -> None:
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
    by_name = {rec.operator: rec for rec in _shard11_records()}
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
    assert batching["example"].startswith("smallest_circle(")
    # 原有签名/来源/版本不受影响。
    assert payload["signature"].startswith("smallest_circle(")
    assert payload["source"].endswith("smallest_circle.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_omits_example_when_only_description_evidence(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, WITHOUT_EXAMPLE, detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_carries_broadcast_rule_and_official_pointer(ctx: tools.ToolContext) -> None:
    """1/N 广播：full 必须给出广播规则、输出对应与官方章节指针。"""
    batching = tools.get_operator(ctx, BROADCAST)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert batching["input_rule"] and batching["output_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["source_url"].endswith("test_region_points.html")
    assert "broadcasting" in batching["input_rule"].lower()
    assert "example" not in batching


def test_full_records_tuple_cardinality_relation(ctx: tools.ToolContext) -> None:
    """参数元组的数量关系必须落在 output_rule 里，而不是只写“支持批量”。"""
    batching = tools.get_operator(ctx, TUPLE_CARDINALITY)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert "Skeleton == Region" in batching["output_rule"]
    assert batching["parallel"] == "tuple_level"
    assert "example" not in batching


def test_full_distinguishes_object_array_input_from_tuple_parallel(
    ctx: tools.ToolContext,
) -> None:
    """图像数组输入：mode 与官方 Execution Information 的并行层级各记一处。"""
    batching = tools.get_operator(ctx, ICONIC_ARRAY)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert batching["parallel"] == "tuple_level"
    assert "one call" in batching["input_rule"]


def test_operator_without_record_keeps_signature_and_has_no_batching(
    ctx: tools.ToolContext,
) -> None:
    """句柄类算子（输出是单个矩阵）：签名照常，batching 缺席。"""
    payload = tools.get_operator(ctx, NO_BATCHING)
    assert payload["status"] == "ok"
    assert payload["signature"].startswith("solve_matrix(")
    assert "batching" not in payload


def test_batch_query_returns_batching_in_request_order(ctx: tools.ToolContext) -> None:
    names = [WITH_EXAMPLE, NO_BATCHING, TUPLE_CARDINALITY]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["returned"] == 3
    first, second, third = payload["results"]
    assert first["batching"]["mode"] == "iconic_object_array"
    assert "batching" not in second
    assert third["batching"]["mode"] == "iconic_object_array"
    assert all(row["status"] == "ok" for row in payload["results"])


def test_examples_come_from_the_official_hdevelop_section() -> None:
    """官方案例只能来自页面里 Example (HDevelop) 段；C/C++ 示例不得冒充。"""
    halcon_root = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
    ops_dir = halcon_root / "doc" / "html" / "reference" / "operators"
    if not ops_dir.is_dir():
        pytest.skip(f"本机没有 HALCON 24.11 官方帮助页（{halcon_root}）")
    records = _shard11_records()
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


def test_benefit_does_not_promise_loop_replacement_for_scalar_outputs() -> None:
    """输出是单个标量的聚合算子，不得在 benefit 里承诺「不必 for 逐个判断」。

    compact 只输出 ``mode`` + ``benefit``，若 benefit 把整体聚合说成可替代逐元素
    循环，Agent 会误以为能拿到逐元素结果。这类算子必须改写为「结果为单个值」
    并指向对应的 ``_elem`` 算子（#29 复核修正项）。
    """
    scalar_aggregates = {
        "tuple_equal",
        "tuple_find_first",
        "tuple_find_last",
        "tuple_greater",
        "tuple_greater_equal",
        "tuple_less",
        "tuple_is_handle",
        "tuple_is_int",
        "tuple_is_mixed",
        "tuple_is_real",
        "tuple_is_serializable",
        "tuple_is_string",
    }
    by_name = {rec.operator: rec for rec in _shard11_records()}
    for name in scalar_aggregates:
        benefit = by_name[name].benefit
        assert not re.search(r"不必\s*for|不必逐", benefit), (
            f"{name} 的输出是单个标量，benefit 不得承诺省去逐元素循环：{benefit}"
        )
        assert "单个" in benefit or "单值" in benefit, (
            f"{name} 的 benefit 应说明结果为单个值：{benefit}"
        )


def _assert_image_prefix(op: str, field: str, name: str, claimed: str, real: str | None) -> None:
    """比较记录声称的图像类型与官方参数表；``foo-array`` ≡ ``foo(-array)``。"""

    def normalize(value: str) -> str:
        return value.replace("(-array)", "-array").replace("(multichannel-)", "multichannel-")

    # 官方只写 `image`（无 -array）时，记录额外带 -array 同样算不符。
    assert real is None or normalize(claimed) == normalize(real), (
        f"{op}.{name} [{field}]: 记录写 {claimed}，官方为 {real}"
    )


def test_multichannel_prefix_matches_official_for_image_params() -> None:
    """图像参数若官方标注 (multichannel-)image(-array)，记录必须保留该前缀。

    复核中发现两类漂移：简写成 ``image(-array)`` 丢掉「可为多通道」限定，
    以及反向给官方 ``image(-array)`` 的参数误加前缀。这里用官方页参数表逐条比对。
    """
    text_path = Path(__file__).resolve().parent.parent / "knowledge/batching/shards/shard-11.jsonl"
    ops_dir = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators")
    if not ops_dir.is_dir():
        pytest.skip("本机没有 HALCON 24.11 官方帮助页")
    for line in text_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        raw = json.loads(stripped)
        op = raw["operator"]
        html = (ops_dir / f"{op}.html").read_text(encoding="utf-8", errors="replace")
        official: dict[str, str] = {}
        for block in html.split('<div class="parhead">')[1:]:
            name = re.search(r'<span id="([^"]+)" class="parname">', block)
            typed = re.search(r"\(((?:input|output)_[a-z]+)\)\s*</span>\s*<span>\s*(.+?)\s*<code>", block, re.S)
            if name and typed:
                official[name.group(1)] = re.sub(r"<[^>]+>", "", typed.group(2)).strip()
        for field in ("benefit", "input_rule", "output_rule", "limits"):
            text = raw.get(field) or ""
            # 支持「A 标注为 T」「A 与 B 均为 T」「A、B、C 均标注为 T」三种写法。
            for match in re.finditer(
                r"([A-Za-z][A-Za-z0-9_]*(?:\s*[、与和]\s*[A-Za-z][A-Za-z0-9_]*)*)\s*"
                r"(?:均)?(?:标注为|均为|为)\s*"
                r"(\(multichannel-\)image\(-array\)|image\(-array\)|image)",
                text,
            ):
                for name in re.split(r"\s*[、与和]\s*", match.group(1)):
                    if name not in official:
                        continue
                    _assert_image_prefix(op, field, name, match.group(2), official[name])


def test_multi_tier_parallelism_is_disclosed() -> None:
    """官方同时声明多层并行时，记录必须在 limits 里如实披露其余层级。

    ``parallel`` 受控词表只有三档，channel/domain level 无法入字段；
    官方声明了多层却只写一层、且不作说明，会让 Agent 误以为只有一层并行。
    """
    ops_dir = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady/doc/html/reference/operators")
    if not ops_dir.is_dir():
        pytest.skip("本机没有 HALCON 24.11 官方帮助页")
    tiers = ("tuple level", "internal data level", "channel level", "domain level", "object level")
    missing = []
    for rec in _shard11_records():
        html = (ops_dir / f"{rec.operator}.html").read_text(encoding="utf-8", errors="replace")
        start = html.find("Execution Information")
        end = html.find("<h2", start + 10)
        segment = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[start:end]))
        declared = [t for t in tiers if f"Automatically parallelized on {t}" in segment]
        limits = rec.limits or ""
        if len(declared) > 1:
            # 层数必须与官方一致，且每个官方层名都要出现在披露里。
            if f"共 {len(declared)} 层并行" not in limits:
                missing.append((rec.operator, "层数缺失", declared, limits))
            elif not all(tier in limits for tier in declared):
                missing.append((rec.operator, "层名缺失", declared, limits))
        elif "层并行" in limits:
            missing.append((rec.operator, "官方只声明一层却写了多层披露", declared, limits))
    assert not missing, f"多层级并行披露与官方不符：{missing}"


def test_generator_records_declare_scalar_inputs() -> None:
    """生成器类算子的官方参数表没有输入 -array，记录必须如实说明批量在输出侧。

    ``tuple_constant`` 不在此列：官方只提供「取一个语言常量」的单值形式，
    输出 ``Value`` 无 ``-array``，不满足 #29 的收录条件，已删除其记录。
    """
    generators = ("tuple_gen_const", "tuple_gen_sequence")
    by_name = {rec.operator: rec for rec in _shard11_records()}
    assert "tuple_constant" not in by_name, (
        "tuple_constant 只有单值查询语义、输出无 -array，不得登记 batching 记录"
    )
    for name in generators:
        rec = by_name[name]
        assert "无输入 -array" in (rec.input_rule or ""), (
            f"{name} 的参数表没有输入 -array，input_rule 必须如实说明：{rec.input_rule}"
        )
