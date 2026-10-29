"""Issue #30：批处理知识分片 12/12 的聚焦验收。

只覆盖本片数据的外部行为（沿用 #18 的最高层接缝，不新增公开测试接口）：

1. 分片归属：本片每条记录都落在冻结清单 ``shards[11].operators`` 内；
2. #30 收录口径：不凭参数表 ``-array`` 标注推断批量，每条都必须有官方正文依据；
3. 官方案例：只能来自页面 ``Example (HDevelop)`` 段并与原文逐字匹配，无案例时省略字段；
4. 导入后 ``get_operator`` 的 compact/full 返回形态与 batch 查询顺序。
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
HALCON_ROOT = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
OPS_DIR = HALCON_ROOT / "doc" / "html" / "reference" / "operators"

# 本片抽查用的代表算子，各代表一种批处理形态。
BROADCAST = "tuple_max2"  # 官方明写“长度相同逐元素、否则一方为 1”
BROADCAST_STR = "tuple_str_distance"  # 官方独立 Parameter Broadcasting 段
NO_EXAMPLE = "tuple_mult"  # 逐元素相乘，无 HDevelop 案例
WITH_EXAMPLE = "tuple_repeat"  # 官方案例存在
AGGREGATE = "union1"  # 整组区域归约为单个结果
NO_BATCHING = "write_matrix"  # 单矩阵写盘，签名无可批量依据 → 不登记

SHARD_ID = "shard-12"


def _shard_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None
    shard = next(item for item in manifest["shards"] if item["id"] == SHARD_ID)
    return set(shard["operators"])


def _records() -> list:
    """本片已校验记录列表。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    records = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        records.append(parse_record(json.loads(stripped), where=f"{SHARD_ID}:{lineno}"))
    return records


def _strip_html(text: str) -> str:
    text = re.sub(r'<span data-if="(?!hdevelop)[a-z]+"[^>]*>.*?</span>', "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"),
                         ("&quot;", '"'), ("&#39;", "'"), ("&nbsp;", " ")):
        text = text.replace(entity, char)
    return re.sub(r"\s+", " ", text).strip()


def _description(op: str) -> str:
    raw = (OPS_DIR / f"{op}.html").read_text(encoding="utf-8", errors="replace")
    match = re.search(r'<h2 id="sec_description"[^>]*>(.*?)(?=<h2 id="sec_)', raw, re.S)
    return _strip_html(match.group(1)) if match else ""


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
    NO_BATCHING: (
        "write_matrix(MatrixID, FileFormat, FileName : : : )",
        "Write a matrix to a file",
        "The operator write_matrix writes a matrix to the file FileName. "
        "The format of the file can be selected via the parameter FileFormat.",
        "Processed without parallelization.",
    ),
}


def _write_shard(root: Path) -> Path:
    """把仓库里的真实 shard-12 记录写进合成树（只保留抽查需要的算子）。"""
    wanted = {BROADCAST, BROADCAST_STR, NO_EXAMPLE, WITH_EXAMPLE, AGGREGATE}
    rows = []
    for rec in _records():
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
            BROADCAST: (
                "tuple_max2(T1, T2 : : : Max2)",
                "Elementwise maximum of two tuples",
                "tuple_max2 returns the elementwise maximum of the input tuples T1 and T2. "
                "If both tuples have the same length the corresponding elements of both tuples "
                "are compared.",
                "Processed without parallelization.",
            ),
            BROADCAST_STR: (
                "tuple_str_distance(String1, String2, Mode : : : Distance)",
                "Compute the edit distance of two strings",
                "tuple_str_distance computes the edit distance between String1 and String2. "
                "Parameter Broadcasting: each of the input tuples can be given as a tuple of "
                "length 1 or 'N'.",
                "Processed without parallelization.",
            ),
            NO_EXAMPLE: (
                "tuple_mult(P1, P2 : : : Prod)",
                "Multiply two tuples",
                "tuple_mult computes the product of the input tuples P1 and P2. "
                "If both tuples have the same length the corresponding elements of both tuples "
                "are multiplied.",
                "Processed without parallelization.",
            ),
            WITH_EXAMPLE: (
                "tuple_repeat(Tuple, Num : : : Result)",
                "Repeat a tuple",
                "tuple_repeat repeats Tuple Num times and returns them with Result.",
                "Processed without parallelization.",
            ),
            AGGREGATE: (
                "union1(Region : RegionUnion : : )",
                "Union of all input regions",
                "union1 computes the union of all input regions and returns the result in RegionUnion.",
                "Processed without parallelization.",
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

    source = _write_shard(root)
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


def test_every_record_belongs_to_shard_12_and_stays_in_scope() -> None:
    """本片只登记清单里属于自己的算子；跨片登记会在构建阶段报错，这里再挡一层。"""
    owned = _shard_operators()
    records = _records()
    assert records, "shard-12 策编数据为空"
    for rec in records:
        assert rec.operator in owned, f"{rec.operator} 不在 shard-12 的冻结范围内"
        assert rec.halcon_version == "24.11"
        assert rec.source_url.startswith("https://www.mvtec.com/doc/halcon/2411/en/")
        assert rec.source_url.endswith(f"/{rec.operator}.html")
    names = [rec.operator for rec in records]
    assert names == sorted(names), "分片文件必须按算子名排序"
    assert len(names) == len(set(names)), "同一算子不得重复登记"


def test_shard_12_has_no_placeholder_status_fields() -> None:
    """不设逐算子 status/review_status/unknown；缺字段只表示没有策编知识。"""
    path = batching_source_dir(PROJECT_ROOT) / "shards" / f"{SHARD_ID}.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        raw = json.loads(stripped)
        assert not {"status", "review_status", "verified", "unsupported", "unknown"} & set(raw)
        parse_record(raw, where=SHARD_ID)


def test_records_never_claim_performance_gain() -> None:
    """官方无性能事实可证，记录里不得出现具体加速承诺。"""
    banned = ("加速", "更快", "提升性能", "speedup", "faster")
    for rec in _records():
        benefit = rec.benefit
        for word in banned:
            assert word not in benefit, f"{rec.operator}.benefit 出现性能承诺措辞 {word!r}"


def test_every_record_cites_official_section_and_version() -> None:
    """每条都必须带官方章节指针与版本，否则视为不可追溯。"""
    for rec in _records():
        assert rec.halcon_version == "24.11"
        assert rec.source_section.strip(), f"{rec.operator} 缺 source_section"
        assert rec.source_url.startswith("https://www.mvtec.com/")


def test_records_without_official_example_omit_the_field() -> None:
    """无官方案例就整条省略 example，不写 null/空串；有案例的必须带官方来源。"""
    by_name = {rec.operator: rec for rec in _records()}
    for rec in by_name.values():
        if rec.example:
            assert rec.example_source and rec.example_source.startswith("https://www.mvtec.com/")
            assert "\n" not in rec.example
        else:
            assert rec.example_source is None
    assert by_name[WITH_EXAMPLE].example
    assert by_name[NO_EXAMPLE].example is None


# ---- #30 收录口径：不凭 -array 标注猜测 ----


def test_batch_evidence_comes_from_prose_not_array_annotation() -> None:
    """Issue #30 明确不凭 (-array) 标注猜批量：每条正文都必须有批量或逐元素措辞。

    该正则只用于**已收录记录**的逐条把关（正文里必须真的出现批量措辞）。它不作为
    收录与否的判别器：同样的措辞也会出现在少数未收录算子的正文里（例如
    ``vector_to_*`` 族写了 "for each"，但输出是整组点共同估计的单个矩阵，属聚合口径
    因而不收录），所以本测试不能、也不应断言「命中该正则的算子都该被收录」。
    """
    if not OPS_DIR.is_dir():
        pytest.skip(f"本机没有 HALCON 24.11 官方帮助页（{HALCON_ROOT}）")
    pattern = re.compile(
        r"elementwise|element-wise|element by element|for each|for every|one call|"
        r"same index|same order|corresponding element|tuple of length|broadcasting|"
        r"arbitrary number|up to \d+|single file|Number of elements|containing|"
        r"input tuples?|the input tuple|one string|each string|n-th|must be specified in|"
        r"all input|all (regions|contours|models|objects)|merges? all|unifies all|"
        r"combines the data of all|one or more|single values or tuples|"
        r"one per|for all (strings|input|regions)|the first character of each|"
        r"at most two contours|neighboring XLD contours",
        re.I,
    )
    offenders = [rec.operator for rec in _records() if not pattern.search(_description(rec.operator))]
    assert offenders == [], f"以下记录的正文没有批量依据，只靠类型标注：{offenders}"


def test_examples_come_from_the_official_hdevelop_section() -> None:
    """官方案例只能来自页面 Example (HDevelop) 段；C/C++ 示例不得冒充。"""
    if not OPS_DIR.is_dir():
        pytest.skip(f"本机没有 HALCON 24.11 官方帮助页（{HALCON_ROOT}）")
    records = _records()
    assert any(rec.example for rec in records), "本片应当有官方案例记录"
    for rec in records:
        if not rec.example:
            continue
        raw = (OPS_DIR / f"{rec.operator}.html").read_text(encoding="utf-8", errors="replace")
        match = re.search(
            r'<h2 id="sec_example_(?:all|hdevelop)"[^>]*>(.*?)</h2>\s*<pre class="example">(.*?)</pre>',
            raw,
            re.S,
        )
        assert match, f"{rec.operator} 没有 Example (HDevelop) 段，不得收录 example"
        head = re.sub(r"<[^>]+>", "", match.group(1)).strip()
        assert head == "Example (HDevelop)", f"{rec.operator} 的示例段标题是 {head!r}"
        text = _strip_html(match.group(2)).replace("\\", " ")
        assert re.sub(r"\s+", " ", rec.example) in re.sub(r"\s+", " ", text), (
            f"{rec.operator} 的 example 不是官方 HDevelop 示例原文"
        )


# ---- 导入后 compact / full 抽查 ----


def test_compact_keeps_only_mode_benefit_and_example(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, WITH_EXAMPLE, detail="compact")
    assert payload["status"] == "ok"
    batching = payload["batching"]
    assert set(batching) == {"mode", "benefit", "example"}
    assert batching["example"].startswith("tuple_repeat")
    assert payload["signature"].startswith("tuple_repeat(")
    assert payload["source"].endswith("tuple_repeat.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_omits_example_when_no_official_case(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, NO_EXAMPLE, detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_carries_broadcast_rule_and_official_pointer(ctx: tools.ToolContext) -> None:
    """1/N 广播：full 必须给出广播规则、输出对应与官方章节指针。"""
    batching = tools.get_operator(ctx, BROADCAST)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert batching["input_rule"] and batching["output_rule"]
    assert batching["parallel"] == "not_parallelized"
    assert batching["source_url"].endswith("tuple_max2.html")
    assert "Description" in batching["source_section"]
    assert "example" not in batching


def test_full_records_parameter_broadcasting_section(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, BROADCAST_STR)["batching"]
    assert batching["mode"] == "control_tuple_broadcast"
    assert "Parameter Broadcasting" in batching["input_rule"]
    assert batching["parallel"] == "not_parallelized"


def test_full_distinguishes_aggregate_output_from_per_item_mapping(
    ctx: tools.ToolContext,
) -> None:
    """整组归约为单一结果的算子，output_rule 必须写明不按输入逐项对应。"""
    batching = tools.get_operator(ctx, AGGREGATE)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert "不按输入区域逐项对应" in batching["output_rule"]
    assert batching["example"].startswith("union1(")


def test_operator_without_record_keeps_signature_and_has_no_batching(
    ctx: tools.ToolContext,
) -> None:
    """无批量依据的算子：签名照常，batching 缺席。"""
    payload = tools.get_operator(ctx, NO_BATCHING)
    assert payload["status"] == "ok"
    assert payload["signature"].startswith("write_matrix(")
    assert "batching" not in payload


def test_batch_query_returns_batching_in_request_order(ctx: tools.ToolContext) -> None:
    names = [WITH_EXAMPLE, NO_BATCHING, AGGREGATE]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["returned"] == 3
    first, second, third = payload["results"]
    assert first["batching"]["mode"] == "control_tuple"
    assert "batching" not in second
    assert third["batching"]["mode"] == "iconic_object_array"
    assert all(row["status"] == "ok" for row in payload["results"])
