from __future__ import annotations

from pathlib import Path

from halcon_mcp.config import AppConfig
from halcon_mcp.readers.html import parse_html, section_id_map, section_text
from halcon_mcp.server.tools import ToolContext, get_operator, read_example, search_examples


class FakeKnowledge:
    halcon_version = "24.11.1.0"
    built_at = "test"

    def __init__(self, operator: dict[str, object], rows: list[dict[str, object]]) -> None:
        self.operator = operator
        self.rows = rows

    def get_operator(self, name: str) -> dict[str, object]:
        return self.operator

    def examples_matching_all(self, query: str, *, operator: str | None = None) -> list[dict[str, object]]:
        return []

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
    legacy = get_operator(ctx, "union_cocircular_contours_xld")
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
    result = search_examples(_context(tmp_path, FakeKnowledge({}, rows)), operator="union_cocircular_contours_xld", limit=3)
    assert result["results"][0]["example_id"] == "union_cocircular_contours_xld"
    assert all(row["matched_operator"] == "union_cocircular_contours_xld" for row in result["results"])
    assert all(row["operators"][0] == "union_cocircular_contours_xld" for row in result["results"])
    assert result["results"][0]["operators_truncated"] is True
    assert result["results"][0]["matched_procedures"][0]["body_line"] == 33
    empty = search_examples(_context(tmp_path, FakeKnowledge({}, rows)), operator="missing_operator")
    assert empty["results"] == []
    assert empty["strict_operator_match"] is True
    assert "没有确认调用算子" in empty["note"]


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
