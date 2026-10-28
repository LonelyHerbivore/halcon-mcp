"""Issue #24：批处理知识分片 06/12 的聚焦验收。

只覆盖本片新增数据的四类外部行为（沿用 #18 的最高层接缝，不新增公开测试接口）：

1. 分片归属：本片每条记录都落在冻结清单 ``shards[5].operators`` 内，且不与他人重叠；
2. 导入后 ``get_operator`` compact/full 的具体返回：有官方案例、无官方案例、
   1/N 广播与多值输出三种形态；
3. 无策编记录（含签名带 ``-array`` 但官方明写只能传一个）时签名照常、不出现 batching；
4. batch 多名称查询仍按请求顺序带回各自 batching。
"""

from __future__ import annotations

import json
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
WITH_EXAMPLE = "get_dict_tuple"  # 官方案例存在（多键一次取回）
WITHOUT_EXAMPLE = "get_deformable_model_params"  # 官方明写单次调用查多参数，无 HDevelop 案例
MULTI_MODEL_MULTI_ATTR = "get_object_model_3d_params"  # 多 3D 模型 × 多属性，输出长度不一
ICONIC_ARRAY = "get_domain"  # 图像数组输入，tuple_level 并行
NO_BATCHING = "get_image_pointer3"  # 签名带 (-array)，但官方明写只能传一张图像

SHARD_ID = "shard-06"


def _shard06_operators() -> set[str]:
    manifest = read_manifest(batching_source_dir(PROJECT_ROOT))
    assert manifest is not None
    shard = next(item for item in manifest["shards"] if item["id"] == SHARD_ID)
    return set(shard["operators"])


def _shard06_records():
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
    # 签名带 multichannel-image(-array)，但官方明写只能传一张：batching 必须缺席。
    NO_BATCHING: (
        "get_image_pointer3(ImageRGB : : : PointerRed, PointerGreen, PointerBlue, Type, "
        "Width, Height)",
        "Access the pointers of a colored image",
        "The operator get_image_pointer3 returns a C pointer to the three channels of a "
        "colored image. Only one image can be passed.",
        "Processed without parallelization.",
    ),
}


def _write_shard06(root: Path) -> Path:
    """把仓库里的真实 shard-06 记录写进合成树（只保留抽查需要的算子）。"""
    wanted = {WITH_EXAMPLE, WITHOUT_EXAMPLE, MULTI_MODEL_MULTI_ATTR, ICONIC_ARRAY}
    rows = []
    for rec in _shard06_records():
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
                "get_dict_tuple( : : DictHandle, Key : Tuple)",
                "Retrieve a tuple associated with the key from the dictionary",
                "get_dict_tuple retrieves a tuple associated with the Key from the "
                "dictionary. Obtaining the values for multiple keys at once is only "
                "possible if for each of those keys, the dictionary contains a tuple "
                "with a single element.",
                "Processed without parallelization.",
            ),
            WITHOUT_EXAMPLE: (
                "get_deformable_model_params( : : ModelID, GenParamName : GenParamValue)",
                "Return the parameters of a deformable model",
                "It is possible to query the values of several parameters with a single "
                "operator call by passing a tuple containing the names of all desired "
                "parameters to GenParamName.",
                "Processed without parallelization.",
            ),
            MULTI_MODEL_MULTI_ATTR: (
                "get_object_model_3d_params( : : ObjectModel3D, GenParamName : GenParamValue)",
                "Get the parameters of a 3D object model",
                "get_object_model_3d_params supports to access several 3D object models "
                "and several attributes at once.",
                "Automatically parallelized on internal data level.",
            ),
            ICONIC_ARRAY: (
                "get_domain(Image : Domain : : )",
                "Get the domain of an image",
                "The operator get_domain returns the definition domains of all input "
                "images as a region.",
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

    source = _write_shard06(root)
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    db = root / "data" / "knowledge.db"
    stats = build_index(result.layout, db, batching_root=source)
    return db, stats, halcon, examples


@pytest.fixture()
def ctx(workdir: Path) -> tools.ToolContext:
    db, stats, halcon, examples = _build(workdir)
    assert stats.batching == 4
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


def test_every_record_belongs_to_shard_06_and_stays_in_scope() -> None:
    """本片只登记清单里属于自己的算子；跨片登记会在构建阶段报错，这里再挡一层。"""
    owned = _shard06_operators()
    records = _shard06_records()
    assert records, "shard-06 策编数据为空"
    for rec in records:
        assert rec.operator in owned, f"{rec.operator} 不在 shard-06 的冻结范围内"
        assert rec.halcon_version == "24.11"
        assert rec.source_url.startswith("https://www.mvtec.com/doc/halcon/2411/en/")
    names = [rec.operator for rec in records]
    assert names == sorted(names), "分片文件必须按算子名排序"
    assert len(names) == len(set(names)), "同一算子不得重复登记"


def test_shard_06_has_no_placeholder_status_fields() -> None:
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
    by_name = {rec.operator: rec for rec in _shard06_records()}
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
    assert batching["mode"] == "control_tuple"
    assert batching["example"].startswith("get_dict_tuple (")
    # 原有签名/来源/版本不受影响。
    assert payload["signature"].startswith("get_dict_tuple(")
    assert payload["source"].endswith("get_dict_tuple.html")
    assert payload["version"] == "24.11.1.0"


def test_compact_omits_example_when_only_description_evidence(ctx: tools.ToolContext) -> None:
    batching = tools.get_operator(ctx, WITHOUT_EXAMPLE, detail="compact")["batching"]
    assert set(batching) == {"mode", "benefit"}
    assert "example" not in batching


def test_full_carries_multi_model_rules_and_official_pointer(ctx: tools.ToolContext) -> None:
    """多模型 × 多属性：full 必须给出输入规则、输出长度关系与官方章节指针。"""
    batching = tools.get_operator(ctx, MULTI_MODEL_MULTI_ATTR)["batching"]
    assert batching["mode"] == "control_tuple"
    assert batching["input_rule"] and batching["output_rule"]
    assert batching["parallel"] == "internal_data_level"
    assert batching["source_url"].endswith("get_object_model_3d_params.html")
    assert batching["source_section"]
    # 没有官方案例就没有 example 键，也没有占位。
    assert "example" not in batching


def test_full_distinguishes_object_array_input_from_tuple_parallel(
    ctx: tools.ToolContext,
) -> None:
    """图像数组输入：mode 与官方 Execution Information 的并行层级各记一处。"""
    batching = tools.get_operator(ctx, ICONIC_ARRAY)["batching"]
    assert batching["mode"] == "iconic_object_array"
    assert batching["parallel"] == "tuple_level"


def test_operator_without_record_keeps_signature_and_has_no_batching(
    ctx: tools.ToolContext,
) -> None:
    """签名带 (-array) 但官方明写只能传一张图像：签名照常，batching 缺席。"""
    payload = tools.get_operator(ctx, NO_BATCHING)
    assert payload["status"] == "ok"
    assert payload["signature"].startswith("get_image_pointer3(")
    assert "batching" not in payload


def test_batch_query_returns_batching_in_request_order(ctx: tools.ToolContext) -> None:
    names = [WITH_EXAMPLE, NO_BATCHING, MULTI_MODEL_MULTI_ATTR]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["returned"] == 3
    first, second, third = payload["results"]
    assert first["batching"]["mode"] == "control_tuple"
    assert "batching" not in second
    assert third["batching"]["mode"] == "control_tuple"
    assert all(row["status"] == "ok" for row in payload["results"])
