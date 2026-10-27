"""索引构建与只读查询：合成资源树的端到端覆盖（M2 门禁 G2）。

这里用**自造的合成 HALCON 目录**，不读取本机 F 盘官方资料，因此可在任何机器上
重复运行；真实资源的端到端核对见 scripts/e2e_real_halcon.py（需本机安装）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from halcon_mcp.discovery import discover
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.query import KnowledgeBase, build_match_query, expand_terms
from halcon_mcp.knowledge.schema import KnowledgeError, connect_readonly

OPERATOR_PAGE = """<!DOCTYPE html><html><head>
<title>{name} [HALCON Operator Reference / Version 24.11.1.0]</title></head>
<body><div class="body_main">
<h1 id="sec_name">{name} (Operator)</h1>
<h2>Name</h2><p><code>{name}</code> — {one_liner}</p>
<h2 id="sec_synopsis">Signature</h2>
<div data-if="hdevelop"><p><code><b>{name}</b>(Image : Region : MinGray, MaxGray : )</code></p></div>
<h2 id="sec_description">Description</h2><p>{description}</p>
<h2 id="sec_parameters">Parameters</h2>
<div class="par"><div class="parhead">
<span class="parname"><b><code>Image</code></b> (input_object) </span>
<span>singlechannelimage(-array) <code>→</code> object</span></div>
<p class="pardesc">Input image.</p></div>
<div class="par"><div class="parhead">
<span class="parname"><b><code>MinGray</code></b> (input_control) </span>
<span>number(-array) <code>→</code> real</span></div>
<p class="pardesc">Lower threshold.</p>
<p class="pardesc"><span class="parcat">Default:</span>128.0</p></div>
<h2 id="sec_see">See also</h2><p><code><a href="dyn_threshold.html">dyn_threshold</a></code></p>
<h2 id="sec_module">Module</h2><p>Foundation</p>
<div class="footer"><div class="copyright">© MVTec</div></div>
</div></body></html>"""

EXAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<examples lang="en_US">
  <example>
    <name>threshold_demo.hdev</name>
    <desc>Segment a part using a global threshold</desc>
    <path>hdevelop/Image/Segmentation/</path>
    <industry>industry.general</industry>
    <operator>threshold</operator>
    <operator>connection</operator>
    <newinversion>5.0.0</newinversion>
  </example>
</examples>"""

EXAMPLE_HDEV = """<?xml version="1.0" encoding="UTF-8"?>
<hdevelop file_version="1.2" halcon_version="24.11.1.0">
<procedure name="main"><body>
<c>* Demo for threshold</c>
<l>read_image (Image, 'part')</l>
<l>threshold (Image, Region, 128, 255)</l>
<l>connection (Region, Connected)</l>
</body></procedure>
</hdevelop>"""

PROCEDURE_LIB = """<?xml version="1.0" encoding="UTF-8"?>
<hdevelop file_version="1.2" halcon_version="24.11.1.0">
<procedure name="disp_message">
<interface>
<ic>
<par name="WindowHandle" base_type="ctrl" dimension="0"/>
<par name="Message" base_type="ctrl" dimension="0"/>
</ic>
<oc />
</interface>
<body>
<c>* Write text into a window</c>
<l>disp_message (WindowHandle, Message, '', 12, 12, Color, 'false')</l>
</body></procedure>
</hdevelop>"""

MANUALS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<topics lang="en_US">
  <topic id="Thresholding" name="thresholding">
    <entry>
      <manual>Solution Guide I (Basics)</manual>
      <path>doc/pdf/solution_guide/solution_guide_i.pdf</path>
      <format>PDF</format>
      <page>24</page>
      <desc>Thresholding basics</desc>
    </entry>
  </topic>
  <topic id="Calibration" name="camera calibration">
    <entry>
      <manual>chapter reference</manual>
      <path>toc_calibration.html</path>
      <format>HTML</format>
      <desc>Calibration chapter</desc>
    </entry>
  </topic>
  <topic id="Matching" name="matching">
    <entry>
      <manual>Solution Guide II</manual>
      <path>doc/pdf/solution_guide/solution_guide_ii.pdf</path>
      <format>PDF</format>
      <page>10</page>
      <desc>Matching basics</desc>
    </entry>
    <entry>
      <manual>Solution Guide II</manual>
      <path>doc/pdf/solution_guide/solution_guide_ii.pdf</path>
      <format>PDF</format>
      <page>18</page>
      <desc>Shape based matching</desc>
    </entry>
    <entry>
      <manual>Solution Guide II</manual>
      <path>doc/pdf/solution_guide/solution_guide_ii.pdf</path>
      <format>PDF</format>
      <page>26</page>
      <desc>Matching with descriptors</desc>
    </entry>
  </topic>
</topics>"""


def _build_tree(root: Path) -> Path:
    halcon = root / "halcon"
    ops = halcon / "doc" / "html" / "reference" / "operators"
    ops.mkdir(parents=True)
    (halcon / "version.txt").write_text("24.11.1.0\n", encoding="utf-8")
    for name, one_liner in (("threshold", "Segment an image"), ("dyn_threshold", "Dynamic threshold")):
        (ops / f"{name}.html").write_text(
            OPERATOR_PAGE.format(name=name, one_liner=one_liner, description=f"{name} description"),
            encoding="utf-8",
        )
    # 非算子页：没有签名，必须被跳过而不是当成算子。
    (ops / "index_by_name.html").write_text(
        "<html><body><h1>Operators</h1></body></html>", encoding="utf-8"
    )
    (ops / "toc_calibration.html").write_text(
        "<html><head><title>Calibration</title></head><body>"
        '<div class="body_main">'
        '<div class="tabbar"><ul><li>HDevelop</li></ul></div>'
        "<h2>Calibration</h2><p>Camera calibration basics.</p>"
        "<h3>Calibration Object</h3><p>The calibration plate defines the world plane.</p>"
        "<h3>Camera Parameters</h3><p>Interior and exterior camera parameters.</p>"
        "</div></body></html>",
        encoding="utf-8",
    )
    help_dir = halcon / "help"
    help_dir.mkdir()
    (help_dir / "index_examples_en_US.xml").write_text(EXAMPLE_XML, encoding="utf-8")
    (help_dir / "index_manuals_en_US.xml").write_text(MANUALS_XML, encoding="utf-8")
    pdf_dir = halcon / "doc" / "pdf" / "solution_guide"
    pdf_dir.mkdir(parents=True)
    (pdf_dir / "solution_guide_i.pdf").write_bytes(b"%PDF-1.4 not a real pdf")
    (pdf_dir / "solution_guide_ii.pdf").write_bytes(b"%PDF-1.4 not a real pdf")

    # 官方 Procedure 库（M13）：与运算符参考是两回事，必须能被单独诊断。
    proc_dir = halcon / "procedures" / "general"
    proc_dir.mkdir(parents=True)
    (proc_dir / "disp_message.hdvp").write_text(PROCEDURE_LIB, encoding="utf-8")

    examples = root / "AppData" / "examples"
    ex_dir = examples / "hdevelop" / "Image" / "Segmentation"
    ex_dir.mkdir(parents=True)
    (ex_dir / "threshold_demo.hdev").write_text(EXAMPLE_HDEV, encoding="utf-8")
    return halcon


@pytest.fixture()
def index(workdir: Path) -> tuple[KnowledgeBase, Path]:
    halcon = _build_tree(workdir)
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.ok and result.layout is not None
    db = workdir / "data" / "knowledge.db"
    stats = build_index(result.layout, db)
    assert stats.operators == 2, stats.summary()
    # 跳过的两个：index_by_name（导航页）与 toc_calibration（章节页），都没有签名。
    assert stats.skipped == 2
    kb = KnowledgeBase(db)
    yield kb, db
    kb.close()


def test_build_stats_and_counts(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    counts = kb.counts()
    assert counts == {"operators": 2, "examples": 1, "guides": 5, "procedures": 1}
    assert kb.halcon_version == "24.11.1.0"


# ---- M13：Procedure 与算子必须可区分 ----


def test_get_operator_counts_do_not_include_procedures(index: tuple[KnowledgeBase, Path]) -> None:
    """Procedure 索引不改变「算子」语义：disp_message 仍是可诊断的 procedure。"""
    kb, _ = index
    assert kb.get_operator("disp_message") is None
    assert kb.procedure("disp_message") is not None
    assert kb.counts()["operators"] == 2


def test_procedure_record_carries_source_and_signature(
    index: tuple[KnowledgeBase, Path],
) -> None:
    kb, _ = index
    proc = kb.procedure("disp_message")
    assert proc is not None
    assert proc["name"] == "disp_message"
    assert proc["kind"] == "procedure"
    assert proc["source"].endswith("disp_message.hdvp")
    assert proc["rel_path"] == "general/disp_message.hdvp"
    assert proc["library"] == "general"
    assert proc["halcon_version"] == "24.11.1.0"
    assert "WindowHandle" in str(proc["signature"])


def test_get_operator_returns_signature_and_params(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    op = kb.get_operator("threshold")
    assert op is not None
    assert op["signature"] == "threshold(Image : Region : MinGray, MaxGray : )"
    params = op["params"]
    assert [p["name"] for p in params] == ["Image", "MinGray"]
    assert params[1]["default_value"] == "128.0"
    assert op["see_also"] == ["dyn_threshold"]


def test_get_operator_is_exact_not_fuzzy(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    assert kb.get_operator("thresh") is None
    assert kb.get_operator("THRESHOLD") is not None  # 名称规范化


@pytest.mark.parametrize("bad", ["../etc/passwd", "threshold; DROP TABLE operators", ""])
def test_get_operator_rejects_unsafe_names(index: tuple[KnowledgeBase, Path], bad: str) -> None:
    kb, _ = index
    assert kb.get_operator(bad) is None


def test_search_operators_and_examples(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    hits, total = kb.search("threshold", kind="operator")
    assert total == 2
    assert {hit.id for hit in hits} == {"threshold", "dyn_threshold"}

    hits, total = kb.search("threshold", kind="example")
    assert total == 1
    assert hits[0].id == "threshold_demo"


def test_chinese_query_maps_to_official_terms(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    hits, total = kb.search("阈值", kind="operator")
    assert total >= 1
    assert "threshold" in {hit.id for hit in hits}


def test_match_query_is_quoted_and_safe() -> None:
    assert build_match_query('threshold" OR *') == '"threshold" OR "or"'
    assert build_match_query("   ") == ""
    assert build_match_query("阈值") != ""


@pytest.mark.parametrize(
    ("chinese", "expected"),
    [
        ("阈值", "threshold"),
        ("二值化", "threshold"),
        ("模板匹配", "matching"),
        ("相机标定", "camera_calibration"),
        ("形态学", "morphology"),
        ("二维码", "data_code_2d"),
    ],
)
def test_chinese_terms_map_to_english_official_terms(chinese: str, expected: str) -> None:
    """人工维护的中→英映射表：每个词都必须扩成官方英文术语，不能原样送进 FTS。

    FTS5 的 unicode61 不切分中文，未映射的中文词会让查询变成空 MATCH（静默无结果）。
    """
    match = build_match_query(chinese)
    assert expected in match, f"{chinese} 未映射到 {expected}: {match}"
    # 中文原词不得进入 MATCH 表达式（否则只会制造噪音或空结果）。
    assert chinese not in match
    ascii_terms, mapped = expand_terms(chinese)
    assert ascii_terms == []
    assert expected in mapped


def test_unmapped_chinese_is_dropped_not_split() -> None:
    """未登记的中文词不逐字拆分，也不能把整条查询变成残缺匹配。"""
    assert build_match_query("完全未登记的中文短语") == ""
    # 中英混写时保留 ASCII 词元、丢弃未映射中文。
    assert build_match_query("完全未登记 threshold") == '"threshold"'


def test_chinese_and_english_terms_combine() -> None:
    match = build_match_query("阈值 threshold")
    assert '"threshold"' in match
    # 去重后 threshold 只出现一次（映射结果与 ASCII 词元合并）。
    assert match.upper().count('"THRESHOLD"') == 1


def test_examples_for_operator(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    rows, total = kb.examples_for_operator("threshold")
    assert total == 1
    assert rows[0]["id"] == "threshold_demo"
    assert "connection" in rows[0]["operators"].split()


def test_guide_lookup(index: tuple[KnowledgeBase, Path]) -> None:
    kb, _ = index
    rows, total = kb.guides_for_topic("Calibration")
    assert total == 1
    assert rows and rows[0]["format"] == "HTML"
    pdf_rows, pdf_total = kb.guides_for_topic("Thresholding")
    assert pdf_total == 1
    assert pdf_rows and pdf_rows[0]["page"] == 24


def test_guides_for_topic_pages_with_real_total(index: tuple[KnowledgeBase, Path]) -> None:
    """total 必须是库内真实条数，不能等于本页长度。"""
    kb, _ = index
    page, total = kb.guides_for_topic("Matching", limit=1, offset=0)
    assert total == 3 and len(page) == 1
    tail, still_total = kb.guides_for_topic("Matching", limit=1, offset=2)
    assert len(tail) == 1 and still_total == 3
    # 越过尾部：本页为空，但总数仍是真实值，调用方才能判断「翻完了」。
    empty, empty_total = kb.guides_for_topic("Matching", limit=1, offset=9)
    assert empty == [] and empty_total == 3


def test_rebuild_is_idempotent(workdir: Path) -> None:
    halcon = _build_tree(workdir)
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"
    first = build_index(result.layout, db)
    second = build_index(result.layout, db)
    assert (first.operators, first.examples, first.guides) == (
        second.operators,
        second.examples,
        second.guides,
    )
    # 第二次应全部复用（未修改的源文件不重新解析）。
    assert second.reused == first.operators + first.examples


def test_readonly_connection_creates_no_sidecar(index: tuple[KnowledgeBase, Path]) -> None:
    _, db = index
    before = sorted(path.name for path in db.parent.iterdir())
    conn = connect_readonly(db)
    try:
        assert conn.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")
    finally:
        conn.close()
    after = sorted(path.name for path in db.parent.iterdir())
    assert before == after


def test_missing_db_raises(workdir: Path) -> None:
    with pytest.raises(KnowledgeError):
        connect_readonly(workdir / "nope.db")


def test_corrupt_db_raises_knowledge_error(workdir: Path) -> None:
    """非 SQLite 文件必须转成 KnowledgeError，调用方才能走降级而不是崩栈。"""
    db = workdir / "broken.db"
    db.write_bytes(b"definitely not sqlite" * 100)
    with pytest.raises(KnowledgeError):
        connect_readonly(db)


def test_publish_failure_keeps_old_index_and_cleans_temp(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """发布写入失败时：旧索引仍可用，临时库不残留，错误是结构化 BuildError。"""
    from halcon_mcp.knowledge import build as build_module
    from halcon_mcp.knowledge import publish as publish_module
    from halcon_mcp.knowledge.publish import resolve_db_path

    halcon = _build_tree(workdir)
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"
    build_index(result.layout, db)
    # 改一个源文件，让内容指纹变化，否则会被幂等路径直接跳过（不写新版本）。
    page = halcon / "doc" / "html" / "reference" / "operators" / "dyn_threshold.html"
    page.write_text(
        OPERATOR_PAGE.format(
            name="dyn_threshold", one_liner="Dynamic threshold v2", description="changed"
        ),
        encoding="utf-8",
    )
    before = resolve_db_path(db).read_bytes()
    pointer_before = (workdir / "data" / "current.json").read_bytes()

    def _busy(src: object, dst: object) -> None:
        raise PermissionError(5, "拒绝访问", str(dst))

    monkeypatch.setattr(publish_module.os, "replace", _busy)
    with pytest.raises(build_module.BuildError) as exc:
        build_index(result.layout, db)
    assert "旧索引保持不变" in str(exc.value)
    # 旧版本文件与指针都没被改动，读者可继续使用。
    assert resolve_db_path(db).read_bytes() == before
    assert (workdir / "data" / "current.json").read_bytes() == pointer_before
    assert not list(db.parent.glob(".build-*"))


def test_build_failure_cleans_temp_db(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """建库中途异常也要清掉临时库，不能留下几十 MB 的 .build-* 文件。"""
    from halcon_mcp.knowledge import build as build_module

    halcon = _build_tree(workdir)
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("模拟解析崩溃")

    monkeypatch.setattr(build_module, "_index_examples", _boom)
    with pytest.raises(RuntimeError):
        build_index(result.layout, db)
    assert not db.exists()
    assert not (workdir / "data" / "current.json").exists()
    assert not list(db.parent.glob(".build-*"))


def test_zero_operator_build_is_error(workdir: Path) -> None:
    """缺 operators 目录时建库必须显式失败，而不是写出空索引当成功。"""
    from halcon_mcp.knowledge.build import BuildError

    halcon = _build_tree(workdir)
    ops = halcon / "doc" / "html" / "reference" / "operators"
    for item in ops.iterdir():
        item.unlink()
    ops.rmdir()
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"
    with pytest.raises(BuildError) as exc:
        build_index(result.layout, db)
    assert "没有任何算子" in str(exc.value)
    assert not db.exists()
