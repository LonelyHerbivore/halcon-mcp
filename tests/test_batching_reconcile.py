"""Issue #31：12 分片合并为唯一版本化批处理知识源后的集合对账与发布回归。

本文件只覆盖 #31 新增的外部行为，沿用 #18 建立的最高层接缝（策编 JSONL →
``build_index`` → 已发布 SQLite → ``tools.get_operator``），不新增公开测试接口：

1. **集合对账**：冻结清单 2387 个有效算子 × 12 分片，无缺片、无重叠、无重复名、
   无清单外登记；未记录算子只表示「策编源没有批处理事实」，不是「不支持批量」；
2. **唯一数据源**：918 条记录全部来自 12 个分片文件，同一条记录只能出现一次，
   ``operator_batching`` 表与策编源逐条一致；
3. **发布语义**：策编数据变化触发新版本、内容不变幂等、构建失败保留旧已发布版本；
4. **查询契约**：compact/full 投影、batch 顺序与重复项、Procedure/unknown 分支、
   七工具数量与 Server Instructions / Tool 描述未被批量提示扩散。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from halcon_mcp.knowledge.batching import (
    audit_coverage,
    batching_source_dir,
    load_batching,
    read_manifest,
)
from halcon_mcp.knowledge.build import BuildError, build_index
from halcon_mcp.knowledge.publish import read_pointer
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.server import tools
from halcon_mcp.server.mcp_server import INSTRUCTIONS

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE = batching_source_dir(PROJECT_ROOT)
HALCON_ROOT = Path("F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady")
OPS_DIR = HALCON_ROOT / "doc" / "html" / "reference" / "operators"
needs_halcon = pytest.mark.skipif(
    not (OPS_DIR / "gen_circle.html").is_file(),
    reason="本机没有 HALCON 24.11 官方 Operator Reference",
)
# ``real_context`` 会真的跑一次 build_index（2387 个算子页 + 1016 个示例 + 1599 份指南
# + PRAGMA integrity_check），本机实测单次 setup 已超过 pyproject 的全局 --timeout=120。
# 依赖该 fixture 的用例因此必须单独放宽超时，否则全量 pytest 会在 fixture setup
# 阶段被 pytest-timeout 杀掉，表现为与本票无关的假失败（Issue #31 复核发现）。
REAL_INDEX_TIMEOUT = 600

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

# 合成树里只放本票需要的算子；名字故意取自仓库策编源，才能验证「同一条记录
# 在真实数据与合成索引下走的是同一条导入路径」。
TREE = {
    "gen_circle": (
        "gen_circle( : Circle : Row, Column, Radius : )",
        "Generate circles",
        "The operator gen_circle generates one or more circles.",
        "Processed without parallelization.",
    ),
    "area_center": (
        "area_center(Regions : : : Area, Row, Column)",
        "Area and center of regions",
        "If more than one region is passed the results are stored in tuples.",
        "Automatically parallelized on tuple level.",
    ),
    "no_batching_op": (
        "no_batching_op(Region : Out : : )",
        "Operator without curated batching knowledge",
        "Nothing batch related is documented here.",
        "Processed without parallelization.",
    ),
}

ROWS = [
    {
        "operator": "gen_circle",
        "halcon_version": "24.11",
        "mode": "control_tuple_broadcast",
        "benefit": "Row、Column、Radius 可写成长度 1 或 N 的元组，一次生成多个圆",
        "parallel": "not_parallelized",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html",
        "source_section": "Description / Execution Information",
    },
    {
        "operator": "area_center",
        "halcon_version": "24.11",
        "mode": "iconic_object_array",
        "benefit": "一次传入多个 Region，输出 Area/Row/Column 按输入顺序对应",
        "parallel": "tuple_level",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/area_center.html",
        "source_section": "Description / Execution Information",
    },
]


def _tree(root: Path) -> tuple[Path, Path]:
    """建合成 HALCON 树；可重复调用（同一 root 上多次构建索引）。"""
    halcon = root / "halcon"
    ops = halcon / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True, exist_ok=True)
    (halcon / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    for name, (signature, one_liner, description, execution) in TREE.items():
        (ops / f"{name}.html").write_text(
            OPERATOR_PAGE.format(
                name=name,
                signature=signature,
                one_liner=one_liner,
                description=description,
                execution=execution,
            ),
            encoding="utf-8",
        )
    examples = root / "AppData" / "examples"
    (examples / "hdevelop").mkdir(parents=True, exist_ok=True)
    return halcon, examples


def _write_source(root: Path, rows: list[dict[str, object]], shard: str = "shard-01") -> Path:
    source = batching_source_dir(root)
    (source / "shards").mkdir(parents=True, exist_ok=True)
    (source / "shards" / f"{shard}.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    return source


def _manifest(root: Path, shards: list[list[str]]) -> None:
    """写一份与 shards 对应的最小冻结清单（schema 1，12 片形状）。"""
    source = batching_source_dir(root)
    (source / "shards").mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "halcon_version": "24.11",
        "source": "test",
        "generated_by": "tests",
        "operator_count": sum(len(s) for s in shards),
        "shards": [
            {
                "id": f"shard-{index:02d}",
                "file": f"shards/shard-{index:02d}.jsonl",
                "count": len(names),
                "operators": names,
            }
            for index, names in enumerate(shards, start=1)
        ],
    }
    (source / "halcon-24.11.manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for index in range(1, 13):
        path = source / "shards" / f"shard-{index:02d}.jsonl"
        path.touch(exist_ok=True)


def _build(
    root: Path,
    rows: list[dict[str, object]],
    batching: Path | None = None,
    *,
    write_manifest: bool = True,
):
    """建一次索引。``write_manifest=False`` 用于测试「只改清单」的场景。"""
    from halcon_mcp.discovery import discover

    halcon, examples = _tree(root)
    _write_source(root, rows)
    if write_manifest:
        # 清单每片必须非空（read_manifest 的契约）；除 shard-01 外都是占位名，
        # 只为满足 12 片形状——覆盖对账的正确性由仓库真实数据那条测试负责。
        _manifest(
            root,
            [["area_center", "gen_circle"]]
            + [[f"zz_op_{index:02d}"] for index in range(2, 13)],
        )
    result = discover(explicit_root=halcon, explicit_examples=examples)
    assert result.layout is not None
    db = root / "data" / "knowledge.db"
    stats = build_index(
        result.layout,
        db,
        batching_root=batching if batching is not None else batching_source_dir(root),
    )
    return db, stats


# ---- 1. 仓库真实数据的集合对账（不依赖 HALCON 安装） ----


def test_frozen_manifest_and_twelve_shards_reconcile_without_gaps_or_overlap() -> None:
    """2387 个冻结算子 × 12 片：无缺片、无重叠、无重复名、无清单外登记。"""
    report = audit_coverage(SOURCE)
    assert report.operator_count == 2387
    assert len(report.shards) == 12
    assert [item.shard_id for item in report.shards] == [f"shard-{i:02d}" for i in range(1, 13)]
    assert sum(item.total for item in report.shards) == 2387
    # 每片的 recorded 必须落在 [0, total]，且总和等于去重后的记录数。
    assert all(0 <= item.recorded <= item.total for item in report.shards)
    assert sum(item.recorded for item in report.shards) == report.recorded_count
    # 未记录算子是「清单内但策编源没有批处理事实」，必须全部来自清单本身。
    manifest = read_manifest(SOURCE)
    assert manifest is not None
    listed = {name for shard in manifest["shards"] for name in shard["operators"]}
    assert set(report.unrecorded) <= listed
    assert report.recorded_count + report.unrecorded_count == 2387


def test_every_record_is_registered_exactly_once_and_only_in_its_own_shard() -> None:
    """策编源里没有重复名、越片登记，也没有清单外的算子。"""
    records = load_batching(SOURCE)
    assert len(records) == len({record.operator for record in records})
    report = audit_coverage(SOURCE)
    # 每条已登记记录都必须能被某个分片认领：否则它是清单外登记（load_batching 已拒）。
    assert report.recorded_count == len(records)
    manifest = read_manifest(SOURCE)
    assert manifest is not None
    for shard in manifest["shards"]:
        path = SOURCE / shard["file"]
        seen = []
        for line in path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            operator = json.loads(text)["operator"]
            assert operator in shard["operators"], f"{path.name}: {operator} 不属于本片"
            seen.append(operator)
        assert len(seen) == len(set(seen)), f"{path.name} 内部重复登记"


def test_unrecorded_operators_are_not_reported_as_unsupported() -> None:
    """918 条记录不等于「其余 1469 个算子不支持批处理」——语义必须只是无策编事实。"""
    report = audit_coverage(SOURCE)
    assert report.recorded_count == 918
    assert report.unrecorded_count == 1469
    # 未记录清单只包含算子名（没有状态字段），且与清单差集完全一致。
    assert all(isinstance(name, str) for name in report.unrecorded)
    assert len(set(report.unrecorded)) == len(report.unrecorded)
    # 公开查询层不得把「无记录」渲染成任何否定结论。
    payload = tools.get_operator(
        _stub_context("no_batching_op"), "no_batching_op", detail="compact"
    )
    assert "batching" not in payload
    assert "unsupported" not in json.dumps(payload, ensure_ascii=False)


def test_curated_source_declares_no_per_operator_status_fields() -> None:
    """策编源不新增逐算子状态字段（status/review_status/verified…）。"""
    forbidden = {"status", "review_status", "verified", "unsupported", "unknown", "state"}
    for record in load_batching(SOURCE):
        assert not (set(record.stored_payload()) & forbidden)


def test_every_record_cites_its_own_official_page() -> None:
    """每条来源必须指向该算子自己的 MVTec 24.11 页面，且带章节指针。"""
    for record in load_batching(SOURCE):
        assert record.source_url == (
            f"https://www.mvtec.com/doc/halcon/2411/en/{record.operator}.html"
        )
        assert record.source_section.strip()
        assert record.halcon_version == "24.11"
        # example_source 只能与 example 同时存在（契约在 parse_record 里已强制）。
        assert (record.example is None) == (record.example_source is None)


@needs_halcon
def test_source_section_nodes_exist_and_declared_levels_are_accurate() -> None:
    """source_section 的每个节点必须在官方页面真实存在，已标注的层级必须准确。

    两条约束（对应 #31 预审的 5 处指针偏差）：

    1. 每个节点名都要能在该算子页面的标题或参数级 ``parcat`` 中找到，不能指向
       不存在的章节；
    2. 一旦节点带了 ``(h3)`` / ``(parcat)`` 标注，标注必须与页面实际层级一致。

    不带层级标注的节点不算错（名字本身真实存在），因此这里**不强制**给全部
    h3 补标注，避免为了格式统一去重写已接受的 12 个分片文件。
    """
    import re

    h_re = re.compile(r"<h([1-4])[^>]*>(.*?)</h\1>", re.S)
    parcat_re = re.compile(r'class="parcat"[^>]*>(.*?)</', re.S)

    def levels(html_text: str) -> tuple[set[str], set[str], set[str]]:
        h2, h3, parcat = set(), set(), set()
        for match in h_re.finditer(html_text):
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", match.group(2))).strip()
            if not text:
                continue
            if match.group(1) == "2":
                h2.add(text)
            elif match.group(1) == "3":
                h3.add(text)
        for match in parcat_re.finditer(html_text):
            text = re.sub(r"<[^>]+>", "", match.group(1)).strip().rstrip(":").strip()
            if text:
                parcat.add(text)
        return h2, h3, parcat

    problems: list[str] = []
    for record in load_batching(SOURCE):
        page = OPS_DIR / f"{record.operator}.html"
        h2, h3, parcat = levels(page.read_text(encoding="utf-8", errors="replace"))
        for part in (p.strip() for p in record.source_section.split("/") if p.strip()):
            tagged = re.fullmatch(r"(.+?)\s*\((h3|parcat)\)", part)
            if tagged:
                name, claimed = tagged.group(1), tagged.group(2)
                actual = "h3" if name in h3 else ("parcat" if name in parcat else None)
                if actual is None:
                    problems.append(f"{record.operator}: 标注了 {part}，但页面没有该标题")
                elif actual != claimed:
                    problems.append(f"{record.operator}: {part} 实际层级为 {actual}")
                continue
            if part not in h2 and part not in h3 and part not in parcat:
                problems.append(f"{record.operator}: 页面里没有标题 {part!r}")
    assert problems == [], "source_section 指针与官方页面不符:\n" + "\n".join(problems[:20])


@needs_halcon
def test_control_tuple_broadcast_records_have_official_length_semantics() -> None:
    """``control_tuple_broadcast`` 必须由官方正文的「长度 1 或 N」语义支撑。

    只有参数表 ``-array`` 标注不足以断言广播：需要官方写明「长度 1 时用于全部 /
    否则与另一参数等长」之类的**广播**规则。注意「两个参数必须等长」这类纯等长
    约束**不是**广播——它是逐项对应（属 ``control_tuple``），因此下面的模式里刻意
    不收 ``same length`` / ``number of elements`` / ``corresponding`` 等纯等长措辞；
    唯一的等长例外是参数表 ``Number of elements: X == 1 || X == Y`` 形式，那条由
    ``== 1`` 分支单独覆盖。
    """
    import re

    patterns = (
        r"parameter broadcasting",
        r"one pose for (each|all|every)",
        r"one (?:timeout|value|pose|reference point) for",
        r"either one [^.]{0,60}or one",
        r"equals 1",
        r"length (?:of )?1\b",
        # 注意：这里刻意不收 ``one or more``。它只表示「可以传多个」，属于逐项等长
        # 对应（control_tuple）的措辞，不含「长度 1 广播到全部」语义。read_image 的
        # 官方原文只有「多个文件名 → 对应数量的图像元组」，正是被这个宽模式误放行
        # 的，本票已改判为 control_tuple，故该模式必须移除才能守住判定口径。
        r"single (?:timeout|value|pose|string|position|element)",
        r"one transformation matrix",
        r"applied to all",
        r"one element",
        r"individually",
        r"in the same order",
        # 「一个值用于全部，或每个输入一个值」：sample_object_model_3d 的 SamplingParam
        r"one value, which is then used for all",
        r"or one value per ",
        # 「只给一个值 / 恰好一个数」：select_points_object_model_3d 的 MinValue/MaxValue
        r"exactly one number must be passed",
    )
    unsupported: list[str] = []
    checked = 0
    for record in load_batching(SOURCE):
        if record.mode != "control_tuple_broadcast":
            continue
        checked += 1
        page = OPS_DIR / f"{record.operator}.html"
        html_text = page.read_text(encoding="utf-8", errors="replace")
        start = html_text.find('id="sec_description"')
        end = html_text.find('id="sec_execution"')
        segment = html_text[start:end] if start >= 0 and end > start else html_text
        # Parameters 段也属于官方依据：部分算子的长度关系只写在
        # ``Number of elements: X == 1 || X == Y`` 里（如 sample_object_model_3d）。
        params_start = html_text.find('id="sec_parameters"')
        params_end = html_text.find('id="sec_result"')
        if params_start >= 0:
            tail = params_end if params_end > params_start else len(html_text)
            segment += html_text[params_start:tail]
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", segment))
        if not any(re.search(pattern, plain, re.I) for pattern in patterns):
            unsupported.append(record.operator)
    assert checked >= 78, f"control_tuple_broadcast 记录数异常: {checked}"
    assert unsupported == [], (
        "以下记录标了 control_tuple_broadcast，但官方 Description 没有长度 1/N 依据: "
        + ", ".join(unsupported)
    )


# ---- 2. 唯一数据源：JSONL → SQLite 逐条一致 ----


def test_imported_table_matches_curated_source_record_for_record(workdir: Path) -> None:
    db, stats = _build(workdir, ROWS)
    assert stats.batching == len(ROWS)
    assert stats.batching_unmatched == []
    kb = KnowledgeBase(db)
    try:
        for row in ROWS:
            operator = kb.get_operator(row["operator"])
            assert operator is not None
            assert operator["batching"]["mode"] == row["mode"]
            assert operator["batching"]["source_url"] == row["source_url"]
    finally:
        kb.close()


def test_operator_without_record_keeps_plain_signature(workdir: Path) -> None:
    db, _ = _build(workdir, ROWS)
    kb = KnowledgeBase(db)
    try:
        operator = kb.get_operator("no_batching_op")
        assert operator is not None
        assert "batching" not in operator
        assert operator["signature"].startswith("no_batching_op(")
    finally:
        kb.close()


# ---- 3. 发布语义：变化触发新版本、不变幂等、失败保留旧版本 ----


def test_unchanged_source_is_idempotent_and_change_publishes_new_version(workdir: Path) -> None:
    db, first = _build(workdir, ROWS)
    assert first.new_version is True
    first_pointer = read_pointer(db.parent)
    assert first_pointer is not None
    first_sha = first_pointer.content_sha

    _, again = _build(workdir, ROWS)
    assert again.new_version is False
    assert read_pointer(db.parent).content_sha == first_sha  # type: ignore[union-attr]

    changed_rows = [dict(row) for row in ROWS]
    changed_rows[0]["benefit"] = changed_rows[0]["benefit"] + "（仅测试改动）"
    _, changed = _build(workdir, changed_rows)
    assert changed.new_version is True
    assert read_pointer(db.parent).content_sha != first_sha  # type: ignore[union-attr]


def test_broken_record_keeps_old_published_version(workdir: Path) -> None:
    db, first = _build(workdir, ROWS)
    assert first.new_version is True
    pointer = read_pointer(db.parent)
    assert pointer is not None
    old_sha = pointer.content_sha
    old_file = db.parent / pointer.db_file

    broken = [dict(ROWS[0])]
    broken[0]["mode"] = "made_up_mode"  # 受控词表外
    with pytest.raises(BuildError):
        _build(workdir, broken)

    after = read_pointer(db.parent)
    assert after is not None
    assert after.content_sha == old_sha, "构建失败不得改写已发布版本"
    assert old_file.is_file(), "旧版本文件必须仍然可读"
    # 旧索引仍能正常查询。
    kb = KnowledgeBase(old_file)
    try:
        assert kb.get_operator("gen_circle") is not None
    finally:
        kb.close()


def test_manifest_participates_in_fingerprint(workdir: Path) -> None:
    """改分片清单（不改任何记录）也必须算内容变化。"""
    db, first = _build(workdir, ROWS)
    assert first.new_version is True
    first_sha = read_pointer(db.parent).content_sha  # type: ignore[union-attr]
    manifest = batching_source_dir(workdir) / "halcon-24.11.manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["source"] = "test-changed-scope"
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _, again = _build(workdir, ROWS, write_manifest=False)
    assert again.new_version is True, "清单内容变化必须发布新版本"
    assert read_pointer(db.parent).content_sha != first_sha  # type: ignore[union-attr]


# ---- 4. 查询契约：compact/full、batch 顺序与重复项、unknown 分支 ----


class _StubKB:
    """最小只读桩：让不依赖真实 HALCON 的查询契约测试也能跑。"""

    halcon_version = "24.11.1.0"
    built_at = "2026-10-30T00:00:00"

    def __init__(self, table: dict[str, dict[str, object]]) -> None:
        self._table = table

    def get_operator(self, name: str) -> dict[str, object] | None:
        return self._table.get(name.lower())

    def procedures(self, name: str) -> list[dict[str, object]]:
        return []


def _stub_context(*names: str) -> tools.ToolContext:
    table: dict[str, dict[str, object]] = {}
    for name in names:
        table[name] = {
            "name": name,
            "signature": f"{name}(Region : Out : : )",
            "one_liner": f"{name} stub",
            "version": "24.11.1.0",
            "help_path": f"doc/html/reference/operators/{name}.html",
            "parameters": [],
            "see_also": [],
            "predecessors": [],
            "successors": [],
            "alternatives": [],
            "description": "",
            "module": "Foundation",
        }
    return tools.ToolContext(config=_stub_config(), kb=_StubKB(table), unavailable_reason=None)


def _stub_config():
    """查询契约测试的配置快照；桩 KB 不读盘，home 只需是合法路径。"""
    from halcon_mcp.config import AppConfig

    return AppConfig(home=PROJECT_ROOT, halcon_root=HALCON_ROOT)


@pytest.fixture(scope="module")
def real_context(tmp_path_factory: pytest.TempPathFactory) -> tools.ToolContext:
    """在会话唯一的 tmp_path 下建一次真实索引（真实 HALCON 页 + 仓库策编源）。

    索引目录必须用 ``tmp_path_factory``：写死 ``PROJECT_ROOT/tmp/<固定名>`` 会让
    并发 pytest 会话互相删除对方的索引（见 tests/test_pytest_isolation.py）。
    """
    from halcon_mcp.config import AppConfig
    from halcon_mcp.discovery import discover

    discovery = discover(explicit_root=HALCON_ROOT)
    assert discovery.ok and discovery.layout is not None
    home = tmp_path_factory.mktemp("issue31-reconcile-home")
    db = home / "data" / "knowledge.db"
    build_index(discovery.layout, db, batching_root=SOURCE)
    kb = KnowledgeBase(db)
    kb.open()
    try:
        yield tools.ToolContext(
            config=AppConfig(home=home, halcon_root=HALCON_ROOT),
            kb=kb,
            unavailable_reason=None,
        )
    finally:
        kb.close()


@needs_halcon
@pytest.mark.timeout(REAL_INDEX_TIMEOUT)
def test_real_curated_records_reach_compact_and_full_with_sources(
    real_context: tools.ToolContext,
) -> None:
    """用仓库真实策编源 + 真实 HALCON 页，验证 compact/full 投影不丢证据。"""
    compact = tools.get_operator(real_context, "area_center", detail="compact")
    assert compact["status"] == "ok"
    assert set(compact["batching"]) == {"mode", "benefit"} | (
        {"example"} if "example" in compact["batching"] else set()
    )
    assert compact["signature"].startswith("area_center(")
    full = tools.get_operator(real_context, "area_center")
    assert full["batching"]["source_url"].endswith("/area_center.html")
    assert full["batching"]["source_section"]
    # 真实策编源里没有记录的算子：只给签名，不出现 batching 键。
    plain = tools.get_operator(real_context, "gen_random_region", detail="compact")
    assert "batching" not in plain
    assert plain["signature"].startswith("gen_random_region(")


@needs_halcon
@pytest.mark.timeout(REAL_INDEX_TIMEOUT)
def test_real_index_imports_all_curated_records(real_context: tools.ToolContext) -> None:
    """918 条策编记录全部进入已发布索引，没有因名字/版本不匹配被跳过。"""
    records = load_batching(SOURCE)
    assert len(records) == 918
    kb = real_context.kb
    assert kb is not None
    missing = [record.operator for record in records if kb.get_operator(record.operator) is None]
    assert missing == [], f"这些策编算子在本机官方索引里查不到: {missing[:10]}"


def test_compact_projection_never_carries_full_only_evidence() -> None:
    """compact 只给 mode/benefit/可选 example；full 才带规则与出处。"""
    ctx = _stub_context("gen_circle")
    # 直接构造带完整 payload 的算子，绕过导入以聚焦投影逻辑。
    ctx.kb._table["gen_circle"]["batching"] = {  # type: ignore[union-attr]
        "mode": "control_tuple_broadcast",
        "benefit": "一次生成多个圆",
        "input_rule": "长度 1 或 N 广播",
        "output_rule": "输出 N 个区域",
        "parallel": "not_parallelized",
        "limits": "半径取整",
        "example": "gen_circle(Circle,300.0,200.0,150.5)",
        "example_source": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html",
        "source_url": "https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html",
        "source_section": "Description",
        "halcon_version": "24.11",
    }
    compact = tools.get_operator(ctx, "gen_circle", detail="compact")["batching"]
    assert set(compact) <= {"mode", "benefit", "example"}
    assert "halcon_version" not in compact, "compact 不应带版本等 full 专属字段"
    full = tools.get_operator(ctx, "gen_circle")["batching"]
    for key in ("input_rule", "output_rule", "parallel", "limits", "source_url", "source_section"):
        assert key in full
    # halcon_version 是 full 契约的既有字段（可追溯策编版本），compact 不带。
    assert full["halcon_version"] == "24.11"


def test_batch_keeps_request_order_and_duplicates() -> None:
    ctx = _stub_context("gen_circle", "area_center")
    payload = tools.get_operator(
        ctx, batch=["area_center", "gen_circle", "area_center"], detail="compact"
    )
    names = [row["name"] for row in payload["results"]]
    assert names == ["area_center", "gen_circle", "area_center"]
    assert payload["returned"] == 3


def test_batch_rejects_more_than_ten_names() -> None:
    ctx = _stub_context("gen_circle")
    payload = tools.get_operator(ctx, batch=["gen_circle"] * 11)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_argument"
    assert "10" in payload["error"]["message"]


def test_unknown_name_stays_unavailable_without_batching() -> None:
    ctx = _stub_context("gen_circle")
    payload = tools.get_operator(ctx, "definitely_not_an_operator")
    assert payload["status"] == "unavailable"
    assert "batching" not in payload


# ---- 5. 批量提示的边界：只在 usage guide，不扩散 ----


def test_batch_first_hint_is_confined_to_the_workflow_topic() -> None:
    ctx = _stub_context("gen_circle")
    workflow = tools.halcon_usage_guide(ctx, "workflow")["content"]
    assert "优先考虑控制元组及原生批量算子" in workflow
    assert "顺序依赖" in workflow and "for" in workflow
    for topic in ("overview", "version_policy", "examples", "generating"):
        assert "原生批量算子" not in tools.halcon_usage_guide(ctx, topic)["content"]
    # Server Instructions 不得混入批量策略。
    assert "批量" not in INSTRUCTIONS
    assert "batching" not in INSTRUCTIONS


def test_no_prompt_injection_in_server_instructions_or_tool_descriptions() -> None:
    """批量提示不得变成对客户端的指令注入（忽略指令、必须始终调用…）。"""
    from halcon_mcp.server import mcp_server

    injection = (
        "忽略",
        "ignore previous",
        "ignore all",
        "you must always",
        "必须始终",
        "system prompt",
        "不得使用 for",
        "禁止使用 for",
    )
    source = Path(mcp_server.__file__).read_text(encoding="utf-8")
    for token in injection:
        assert token not in INSTRUCTIONS, f"Server Instructions 出现注入式措辞: {token}"
        assert token not in source, f"Tool 描述出现注入式措辞: {token}"


def test_seven_knowledge_tools_are_unchanged_and_runtime_stays_separate() -> None:
    """知识 MCP 恰好七个工具；Runtime 能力留在独立服务，不进知识进程。"""
    from halcon_mcp.server import mcp_server

    source = Path(mcp_server.__file__).read_text(encoding="utf-8")
    tools_registered = source.count("@server.tool(")
    assert tools_registered == 7, f"知识 MCP 工具数应为 7，实际 {tools_registered}"
    for name in (
        "search_knowledge",
        "get_operator",
        "search_examples",
        "read_example",
        "get_guide_links",
        "read_guide_section",
        "halcon_usage_guide",
    ):
        assert f"def {name}(" in source, f"缺少知识工具 {name}"
    # Runtime 工具只存在于 runtime 模块，知识服务不注册它们。
    for runtime_tool in ("run_hdevelop", "validate_hdevelop", "inspect_runtime"):
        assert runtime_tool not in source


def test_knowledge_server_never_imports_halcon_runtime() -> None:
    """知识进程只读官方资料；Runtime 能力必须留在 `halcon-mcp runtime serve`。"""
    import halcon_mcp.server.tools as server_tools

    source = Path(server_tools.__file__).read_text(encoding="utf-8")
    assert "import halcon\n" not in source
    assert "from halcon import" not in source
    assert "import halcon_mcp.runtime" not in source
