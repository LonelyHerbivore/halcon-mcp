from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.discovery import ResourceLayout, discover
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.publish import resolve_db_path
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.readers.html import parse_html, section_id_map, section_text
from halcon_mcp.readers.operators import parse_operator_html
from halcon_mcp.server.tools import ToolContext, get_operator, read_example, search_examples


@pytest.fixture
def repo_tmp_path() -> Path:
    path = Path(tempfile.mkdtemp(prefix="t2-real-", dir=Path.cwd()))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class FakeKnowledge:
    halcon_version = "24.11.1.0"
    built_at = "test"

    def __init__(
        self,
        operator: dict[str, object],
        rows: list[dict[str, object]],
        known_operators: set[str] | None = None,
        indexed_rows: list[dict[str, object]] | None = None,
    ) -> None:
        self.operator = operator
        self.rows = rows
        self.known_operators = known_operators
        self.indexed_rows = indexed_rows

    def get_operator(self, name: str) -> dict[str, object] | None:
        if self.known_operators is not None and name.casefold() not in self.known_operators:
            return None
        return self.operator

    def examples_matching_all(self, query: str, *, operator: str | None = None) -> list[dict[str, object]]:
        if operator is not None:
            return self.indexed_rows if self.indexed_rows is not None else []
        return self.rows if query else []

    def examples_matching(
        self, query: str, *, limit: int, offset: int
    ) -> tuple[list[dict[str, object]], int]:
        rows = self.examples_matching_all(query)
        return rows[offset : offset + limit], len(rows)

    def examples_all(self) -> list[dict[str, object]]:
        return self.rows

    def example(self, example_id: str) -> dict[str, object] | None:
        return next((row for row in self.rows if row["id"] == example_id), None)


def _context(tmp_path: Path, kb: FakeKnowledge) -> ToolContext:
    return ToolContext(
        AppConfig(tmp_path, halcon_root=tmp_path, examples_root=tmp_path, db_path=tmp_path / "db"),
        kb,
    )


def _example(path: Path, *, many_operators: bool = False) -> None:
    calls = "\n".join(
        f"<l>{name} ()</l>"
        for name in ([f"operator_{index}" for index in range(31)] if many_operators else [])
    )
    path.write_text(
        "<hdevelop halcon_version=\"24.11.1.0\"><procedure name=\"main\">"
        "<interface/><body><c>* example</c>"
        f"{calls}<l>union_cocircular_contours_xld ()</l>"
        "</body><docu><parameters/></docu></procedure></hdevelop>",
        encoding="utf-8",
    )


def test_nested_html_blocks_keep_legacy_and_normalized_paths() -> None:
    root = parse_html(
        '<h2 id="sec_description">Description</h2>'
        "<div><p>同一段</p><p>同一段</p></div>"
    )
    section = section_id_map(root)["sec_description"]
    assert section_text(root, section, normalize=False).count("同一段") == 4
    assert section_text(root, section, normalize=True).splitlines() == ["同一段"]


def test_real_operator_parse_index_and_old_revision_rebuild(repo_tmp_path: Path) -> None:
    tmp_path = repo_tmp_path
    discovered = discover()
    if discovered.layout is None or discovered.layout.operators_dir is None:
        pytest.skip("本机没有可用 HALCON Operator Reference")
    source = discovered.layout.operators_dir / "union_cocircular_contours_xld.html"
    if not source.is_file():
        pytest.skip("本机没有 union_cocircular_contours_xld.html")
    copied = tmp_path / "doc/html/reference/operators/union_cocircular_contours_xld.html"
    copied.parent.mkdir(parents=True)
    shutil.copyfile(source, copied)
    layout = ResourceLayout(
        root=tmp_path,
        version=discovered.layout.version,
        operators_dir=copied.parent,
    )
    db = tmp_path / "knowledge.db"
    parsed = parse_operator_html(source.read_text(encoding="utf-8"), source=source)
    assert len(parsed.description) == 5358
    assert len(parsed.normalized_description) == 2622
    assert "MaxRadiusDiff" in parsed.normalized_description
    first = build_index(layout, db)
    assert first.parsed == 1 and first.reused == 0
    kb = KnowledgeBase(db)
    indexed = kb.get_operator("union_cocircular_contours_xld")
    assert indexed is not None
    assert len(str(indexed["description"])) == 5358
    assert len(str(indexed["description_normalized"])) == 2622
    ctx = ToolContext(AppConfig(tmp_path, tmp_path, None, db), kb)
    default = get_operator(ctx, "union_cocircular_contours_xld")
    assert len(default["description"]) == 2622
    assert default["description_total_chars"] == 2622
    assert default["description_normalized"] is True
    legacy = get_operator(
        ctx, "union_cocircular_contours_xld", description_normalize=False
    )
    assert len(legacy["description"]) == 4000
    assert legacy["description_total_chars"] == 5358
    assert "description_normalized" not in legacy
    page = get_operator(ctx, "union_cocircular_contours_xld", description_limit=8000)
    assert page["description_total_chars"] == 2622
    assert "MaxRadiusDiff" in page["description"]
    kb.close()
    current = resolve_db_path(db)
    conn = sqlite3.connect(current)
    try:
        conn.execute(
            "UPDATE meta SET value = 'operator-description-old' "
            "WHERE key = 'operator_content_revision'"
        )
        conn.execute(
            "UPDATE operators SET description_normalized = description "
            "WHERE name = 'union_cocircular_contours_xld'"
        )
        conn.commit()
    finally:
        conn.close()
    rebuilt = build_index(layout, db)
    assert rebuilt.parsed == 1 and rebuilt.reused == 0
    kb = KnowledgeBase(db)
    refreshed = kb.get_operator("union_cocircular_contours_xld")
    assert refreshed is not None
    assert len(str(refreshed["description_normalized"])) == 2622
    kb.close()


def test_operator_paging_is_unicode_and_batch_rejects_pages(tmp_path: Path) -> None:
    operator = {
        "name": "union_cocircular_contours_xld",
        "status": "ok",
        "description": "旧😀旧😀\n第二段",
        "description_normalized": "😀甲乙\n第二段",
    }
    kb = FakeKnowledge(operator, [])
    ctx = _context(tmp_path, kb)
    first = get_operator(ctx, "union_cocircular_contours_xld", description_limit=2)
    second = get_operator(
        ctx,
        "union_cocircular_contours_xld",
        description_offset=first["description_next_offset"],
        description_limit=2,
    )
    third = get_operator(
        ctx,
        "union_cocircular_contours_xld",
        description_offset=second["description_next_offset"],
        description_limit=2,
    )
    fourth = get_operator(
        ctx,
        "union_cocircular_contours_xld",
        description_offset=third["description_next_offset"],
        description_limit=2,
    )
    assert first["description"] + second["description"] + third["description"] + fourth["description"] == operator["description_normalized"]
    assert first["description_returned_chars"] == 2
    assert get_operator(ctx, "union_cocircular_contours_xld", description_offset=99)["error"]["code"] == "invalid_argument"
    assert get_operator(ctx, batch=["union_cocircular_contours_xld"], description_limit=2)["error"]["code"] == "invalid_argument"
    legacy = get_operator(
        ctx, "union_cocircular_contours_xld", description_normalize=False
    )
    assert legacy["description"] == operator["description"][:4000]
    assert "description_normalized" not in legacy
    assert get_operator(ctx, "union_cocircular_contours_xld", description_limit=8001)["error"]["code"] == "invalid_argument"


def test_operator_search_source_fallback_sorting_and_operator_visibility(tmp_path: Path) -> None:
    exact = tmp_path / "union_cocircular_contours_xld.hdev"
    broad = tmp_path / "explore_halcon.hdev"
    _example(exact, many_operators=True)
    _example(broad)
    rows = [
        {"id": "explore_halcon", "title": "broad", "abs_path": str(broad), "line_count": 4},
        {"id": "union_cocircular_contours_xld", "title": "exact", "abs_path": str(exact), "line_count": 40},
    ]
    known = {"union_cocircular_contours_xld", *(f"operator_{index}" for index in range(31))}
    result = search_examples(
        _context(tmp_path, FakeKnowledge({}, rows, known, indexed_rows=[rows[1]])),
        operator="union_cocircular_contours_xld",
        limit=3,
    )
    assert result["results"][0]["example_id"] == "union_cocircular_contours_xld"
    assert all(row["matched_operator"] == "union_cocircular_contours_xld" for row in result["results"])
    assert all(row["operators"][0] == "union_cocircular_contours_xld" for row in result["results"])
    assert result["results"][0]["operators_truncated"] is True
    assert result["results"][0]["matched_procedures"][0]["body_line"] == 33
    empty = search_examples(_context(tmp_path, FakeKnowledge({}, rows)), operator="missing_operator")
    assert empty["results"] == []
    assert empty["strict_operator_match"] is True
    assert "没有确认调用算子" in empty["note"]

    string_only = tmp_path / "string_only.hdev"
    string_only.write_text(
        "<hdevelop><procedure name=\"main\"><interface/><body>"
        "<l>Message := 'union_cocircular_contours_xld ()'</l>"
        "</body><docu><parameters/></docu></procedure></hdevelop>",
        encoding="utf-8",
    )
    string_row = {"id": "string_only", "title": "string", "abs_path": str(string_only)}
    string_result = search_examples(
        _context(
            tmp_path,
            FakeKnowledge(
                {}, [string_row], {"union_cocircular_contours_xld"}, indexed_rows=[string_row]
            ),
        ),
        operator="union_cocircular_contours_xld",
    )
    assert string_result["results"] == []


def test_official_keyword_operator_and_user_procedure_are_distinct(tmp_path: Path) -> None:
    official = tmp_path / "official_stop.hdev"
    official.write_text(
        "<hdevelop><procedure name=\"main\"><interface/><body>"
        "<l>stop ()</l><l>stop ()</l><l>rad (0.5)</l>"
        "</body><docu><parameters/></docu></procedure></hdevelop>",
        encoding="utf-8",
    )
    row = {"id": "official_stop", "title": "stop", "abs_path": str(official)}
    ctx = _context(tmp_path, FakeKnowledge({}, [row], {"stop"}, indexed_rows=[row]))
    result = search_examples(ctx, operator="stop")
    assert result["total"] == 1
    assert result["results"][0]["operators"] == ["stop"]
    assert result["results"][0]["operators_total"] == 1
    assert result["results"][0]["matched_procedures"] == [
        {"procedure": "main", "body_line": 1},
        {"procedure": "main", "body_line": 2},
    ]

    shadowed = tmp_path / "shadowed_stop.hdev"
    shadowed.write_text(
        "<hdevelop>"
        "<procedure name=\"stop\"><interface/><body><l>return ()</l>"
        "</body><docu><parameters/></docu></procedure>"
        "<procedure name=\"main\"><interface/><body><l>stop ()</l>"
        "<l>union_cocircular_contours_xld ()</l>"
        "</body><docu><parameters/></docu></procedure>"
        "</hdevelop>",
        encoding="utf-8",
    )
    shadowed_row = {
        "id": "shadowed_stop",
        "title": "shadowed",
        "abs_path": str(shadowed),
    }
    shadowed_ctx = _context(
        tmp_path,
        FakeKnowledge(
            {},
            [shadowed_row],
            {"stop", "union_cocircular_contours_xld"},
            indexed_rows=[shadowed_row],
        ),
    )
    stop_result = search_examples(shadowed_ctx, operator="stop")
    assert stop_result["results"] == []
    union_result = search_examples(
        shadowed_ctx, operator="union_cocircular_contours_xld"
    )
    assert union_result["results"][0]["operators"] == ["union_cocircular_contours_xld"]


@pytest.mark.parametrize("operator", [None, "union_cocircular_contours_xld", "stop"])
def test_query_summaries_use_source_official_operators(
    tmp_path: Path, operator: str | None
) -> None:
    source = tmp_path / "pump.hdev"
    source.write_text(
        '<hdevelop><procedure name="main"><interface/><body>'
        "<l>stop ()</l><l>stop ()</l><l>rad (0.5)</l><l>sin (1)</l><l>cos (1)</l>"
        "<l>dev_update_off ()</l><l>disp_message ()</l><l>set_display_font ()</l>"
        "<l>disp_continue_message ()</l><l>local_helper ()</l>"
        "<l>Message := 'read_image ()'</l><c>read_image ()</c>"
        "<l>union_cocircular_contours_xld ()</l>"
        '</body></procedure><procedure name="local_helper"><interface/><body>'
        "<l>return ()</l></body></procedure></hdevelop>",
        encoding="utf-8",
    )
    # 索引故意保留旧辅助名称并漏掉 stop；FTS 候选顺序也不按 ID 排序。
    rows = [
        {"id": name, "abs_path": str(source), "operators": "read_image dev_update_off"}
        for name in ("pump_z", "union_cocircular_contours_xld", "pump_a")
    ]

    class CountingKnowledge(FakeKnowledge):
        def __init__(self) -> None:
            super().__init__(
                {}, rows, {"stop", "union_cocircular_contours_xld", "read_image", "local_helper"},
                indexed_rows=[rows[1]],
            )
            self.lookups: list[str] = []

        def get_operator(self, name: str) -> dict[str, object] | None:
            self.lookups.append(name)
            return super().get_operator(name)

    kb = CountingKnowledge()
    ctx = _context(tmp_path, kb)
    result = search_examples(ctx, query="pump", operator=operator, limit=2)
    expected_ids = (
        ["union_cocircular_contours_xld", "pump_z"]
        if operator == "union_cocircular_contours_xld"
        else ["pump_z", "union_cocircular_contours_xld"]
    )
    assert [item["example_id"] for item in result["results"]] == expected_ids
    assert result["total"] == 3 and result["has_more"] is True
    assert result["next_offset"] == 2
    assert len(kb.lookups) == len(set(kb.lookups))
    assert "stop" in kb.lookups and "local_helper" not in kb.lookups
    for item in result["results"]:
        assert set(item["operators"]) == {"stop", "union_cocircular_contours_xld"}
        assert item["operators_total"] == 2
        assert item["operators_truncated"] is False
        assert item["matched_operator"] == operator
        if operator is None:
            assert item["matched_procedures"] == []
            assert "strict_operator_match" not in result
        else:
            assert item["operators"][0] == operator
            assert item["matched_procedures"] == (
                [{"procedure": "main", "body_line": 1}, {"procedure": "main", "body_line": 2}]
                if operator == "stop"
                else [{"procedure": "main", "body_line": 13}]
            )
    second = search_examples(ctx, query="pump", operator=operator, limit=2, offset=2)
    assert [item["example_id"] for item in second["results"]] == ["pump_a"]
    assert second["total"] == 3 and second["has_more"] is False


def test_query_summary_does_not_reuse_index_when_source_is_unavailable(tmp_path: Path) -> None:
    row = {"id": "missing", "abs_path": str(tmp_path / "missing.hdev"), "operators": "stop rad"}
    result = search_examples(
        _context(tmp_path, FakeKnowledge({}, [row], {"stop"})), query="missing"
    )
    item = result["results"][0]
    assert result["total"] == 1
    assert item["operators"] == [] and item["operators_total"] is None
    assert item["operators_verification"] == "UNVERIFIED"


def test_real_example_statistics_across_query_paths(repo_tmp_path: Path) -> None:
    layout = discover().layout
    if layout is None or layout.operators_dir is None or layout.examples_dir is None:
        pytest.skip("本机没有可用 HALCON 官方算子与示例资源")
    if str(layout.version) != "24.11.1.0":
        pytest.skip("真实算子数量基线对应 HALCON 24.11.1.0")
    source = layout.examples_dir / "solution_guide/2d_measuring/measure_pump.hdev"
    if not source.is_file():
        pytest.skip("本机缺少 measure_pump 官方示例")
    db = repo_tmp_path / "knowledge.db"
    build_index(layout, db)
    kb = KnowledgeBase(db)
    try:
        ctx = ToolContext(
            AppConfig(repo_tmp_path, layout.root, layout.examples_dir, db), kb
        )
        expected = {
            "connection", "count_obj", "dev_clear_window", "dev_close_window", "dev_display",
            "dev_open_window", "dev_set_color", "dev_set_colored", "dev_set_draw",
            "dev_set_line_width", "dev_set_part", "dev_update_var", "dev_update_window",
            "dilation_circle", "dist_ellipse_contour_xld", "fast_threshold",
            "fit_circle_contour_xld", "gen_circle_contour_xld", "get_image_size", "read_image",
            "reduce_domain", "segment_contours_xld", "select_obj", "select_shape",
            "select_shape_xld", "shape_trans", "sort_contours_xld", "stop", "threshold_sub_pix",
            "union1", "union_cocircular_contours_xld",
        }
        for query, operator in (
            ("pump", None),
            ("pump", "union_cocircular_contours_xld"),
            (None, "union_cocircular_contours_xld"),
            ("pump", "stop"),
        ):
            result = search_examples(ctx, query=query, operator=operator)
            item = next(row for row in result["results"] if row["example_id"] == "measure_pump")
            assert item["operators_total"] == len(expected) == 31
            assert item["operators_truncated"] is True
            assert len(item["operators"]) == 30
            assert set(item["operators"]) <= expected
            assert "stop" in item["operators"]
            assert all(kb.get_operator(name) is not None for name in item["operators"])
            if operator is None:
                assert item["matched_operator"] is None and item["matched_procedures"] == []
            else:
                assert item["operators"][0] == operator
                assert item["matched_procedures"] == (
                    [{"procedure": "main", "body_line": line} for line in (20, 35, 50)]
                    if operator == "stop"
                    else [{"procedure": "main", "body_line": 43}]
                )
        union = search_examples(ctx, operator="union_cocircular_contours_xld")["results"][0]
        assert union["example_id"] == "union_cocircular_contours_xld"
        assert union["operators_total"] == 11
        assert union["matched_procedures"] == [{"procedure": "main", "body_line": 19}]
    finally:
        kb.close()


def test_read_example_text_and_json_formats(tmp_path: Path) -> None:
    source = tmp_path / "example.hdev"
    _example(source)
    row = {"id": "example", "title": "example", "abs_path": str(source)}
    ctx = _context(tmp_path, FakeKnowledge({}, [row]))
    compact = read_example(ctx, "example", max_lines=1, format="text")
    legacy = read_example(ctx, "example", max_lines=1, format="json")
    assert "lines" not in compact and compact["line_format"] == "<body_line>:<l|c>|<text>"
    assert "code" in compact and "lines" in legacy
    assert compact["next_start_line"] == 2
    assert len(compact["code"]) < len(str(legacy["lines"]))
