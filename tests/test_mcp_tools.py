"""七个 MCP 工具的行为契约测试（不启动 stdio 进程，直接调用工具层）。

覆盖 docs/mcp-interface.md 的输入上限、分页、结构化错误与降级语义。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.server import tools
from tests.test_knowledge_index import _build_tree


@pytest.fixture()
def ctx(workdir: Path) -> tools.ToolContext:
    halcon = _build_tree(workdir)
    from halcon_mcp.discovery import discover

    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    db = workdir / "data" / "knowledge.db"
    build_index(result.layout, db)
    config = AppConfig(
        home=workdir,
        halcon_root=halcon,
        examples_root=workdir / "AppData" / "examples",
        db_path=db,
    )
    kb = KnowledgeBase(db)
    yield tools.ToolContext(config=config, kb=kb)
    kb.close()


# ---- search_knowledge ----


def test_search_knowledge_returns_version_and_paging(ctx: tools.ToolContext) -> None:
    payload = tools.search_knowledge(ctx, "threshold", limit=1)
    assert payload["ok"] is True
    assert payload["halcon_version"] == "24.11.1.0"
    assert payload["origin"] == "local"
    assert len(payload["results"]) == 1
    assert payload["total"] >= 2
    assert payload["has_more"] is True
    assert payload["next_offset"] == 1


def test_search_knowledge_rejects_empty_query(ctx: tools.ToolContext) -> None:
    payload = tools.search_knowledge(ctx, "   ")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_argument"


def test_search_knowledge_rejects_unknown_kind(ctx: tools.ToolContext) -> None:
    payload = tools.search_knowledge(ctx, "threshold", kind="everything")
    assert payload["error"]["code"] == "invalid_argument"


def test_search_knowledge_clamps_limit(ctx: tools.ToolContext) -> None:
    payload = tools.search_knowledge(ctx, "threshold", limit=9999)
    assert len(payload["results"]) <= 30


def test_search_knowledge_paging_is_stable(ctx: tools.ToolContext) -> None:
    first = tools.search_knowledge(ctx, "threshold", limit=1, offset=0)
    second = tools.search_knowledge(ctx, "threshold", limit=1, offset=1)
    assert first["results"][0]["id"] != second["results"][0]["id"]


# ---- get_operator ----


def test_get_operator_ok(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "threshold")
    assert payload["status"] == "ok"
    assert payload["signature"] == "threshold(Image : Region : MinGray, MaxGray : )"
    assert payload["params"][1]["default_value"] == "128.0"
    assert payload["version"] == "24.11.1.0"


def test_get_operator_unknown_is_structured_unavailable(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "definitely_not_an_operator")
    assert payload["ok"] is True
    assert payload["status"] == "unavailable"
    assert "signature" not in payload
    assert "猜测" in payload["message"]


def test_get_operator_rejects_empty(ctx: tools.ToolContext) -> None:
    assert tools.get_operator(ctx, "")["error"]["code"] == "invalid_argument"


# ---- search_examples / read_example ----


def test_search_examples_requires_one_filter(ctx: tools.ToolContext) -> None:
    payload = tools.search_examples(ctx)
    assert payload["error"]["code"] == "invalid_argument"


def test_search_examples_by_operator(ctx: tools.ToolContext) -> None:
    payload = tools.search_examples(ctx, operator="threshold")
    assert payload["total"] == 1
    row = payload["results"][0]
    assert row["example_id"] == "threshold_demo"
    assert row["source"].endswith("threshold_demo.hdev")


def test_read_example_returns_lines_and_metadata(ctx: tools.ToolContext) -> None:
    payload = tools.read_example(ctx, "threshold_demo", start_line=2, max_lines=2)
    assert payload["ok"] is True
    assert payload["line_scheme"] == "procedure_body_flattened"
    assert payload["start_line"] == 2
    assert payload["end_line"] == 3
    assert [line["line"] for line in payload["lines"]] == [2, 3]
    assert payload["total_lines"] == 4
    assert payload["remaining_lines"] == 1
    assert payload["next_start_line"] == 4


def test_read_example_unknown_id(ctx: tools.ToolContext) -> None:
    payload = tools.read_example(ctx, "no_such_example")
    assert payload["error"]["code"] == "not_found"


def test_read_example_rejects_path_argument(ctx: tools.ToolContext) -> None:
    """example_id 只能是索引 ID；传路径必须落空，不得被当成文件路径读取。"""
    payload = tools.read_example(ctx, "../AppData/examples/hdevelop/Image/Segmentation/threshold_demo.hdev")
    assert payload["error"]["code"] == "not_found"


def test_read_example_start_line_out_of_range(ctx: tools.ToolContext) -> None:
    payload = tools.read_example(ctx, "threshold_demo", start_line=999)
    assert payload["error"]["code"] == "invalid_argument"


def test_read_example_clamps_max_lines(ctx: tools.ToolContext) -> None:
    payload = tools.read_example(ctx, "threshold_demo", start_line=1, max_lines=100000)
    assert payload["end_line"] - payload["start_line"] + 1 <= tools.MAX_EXAMPLE_LINES


# ---- guides ----


def test_get_guide_links_pdf_and_html(ctx: tools.ToolContext) -> None:
    payload = tools.get_guide_links(ctx, "Thresholding")
    assert payload["total"] == 1
    row = payload["results"][0]
    assert row["format"] == "PDF"
    assert row["page"] == 24
    assert row["readable"] is True


def test_get_guide_links_reports_real_total_and_has_more(ctx: tools.ToolContext) -> None:
    """静默截断是 P1：limit 小于真实条数时必须给出 total/has_more/next_offset。"""
    payload = tools.get_guide_links(ctx, "Matching", limit=1)
    assert payload["total"] == 3
    assert len(payload["results"]) == 1
    assert payload["has_more"] is True
    assert payload["next_offset"] == 1


def test_get_guide_links_pages_through_all_results(ctx: tools.ToolContext) -> None:
    seen: list[str] = []
    offset = 0
    for _ in range(10):
        payload = tools.get_guide_links(ctx, "Matching", limit=1, offset=offset)
        seen.extend(row["guide_id"] for row in payload["results"])
        if not payload["has_more"]:
            break
        offset = payload["next_offset"]
    assert len(seen) == 3
    assert len(set(seen)) == 3


def test_get_guide_links_last_page_has_no_more(ctx: tools.ToolContext) -> None:
    payload = tools.get_guide_links(ctx, "Matching", limit=3)
    assert payload["total"] == 3
    assert payload["has_more"] is False
    assert payload["next_offset"] is None


def test_get_guide_links_offset_past_end_keeps_total(ctx: tools.ToolContext) -> None:
    payload = tools.get_guide_links(ctx, "Matching", limit=1, offset=99)
    assert payload["results"] == []
    assert payload["total"] == 3
    assert payload["has_more"] is False


def test_read_guide_section_html(ctx: tools.ToolContext) -> None:
    payload = tools.read_guide_section(ctx, "Calibration#0", max_chars=500)
    assert payload["status"] == "ok"
    assert "calibration" in payload["text"].lower()
    assert payload["truncated"] in (True, False)


def test_read_guide_section_pdf_bad_file_reports_error(ctx: tools.ToolContext) -> None:
    """合成 PDF 是占位字节：必须结构化失败，不能抛异常也不能编造正文。"""
    payload = tools.read_guide_section(ctx, "Thresholding#0", section_or_page=1)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "read_failed"


def test_read_guide_section_unknown_id(ctx: tools.ToolContext) -> None:
    assert tools.read_guide_section(ctx, "Nope#0")["error"]["code"] == "not_found"


def test_read_guide_section_rejects_non_numeric_page(ctx: tools.ToolContext) -> None:
    payload = tools.read_guide_section(ctx, "Thresholding#0", section_or_page="chapter 3")
    assert payload["error"]["code"] == "invalid_argument"


def test_read_guide_section_clamps_max_chars(ctx: tools.ToolContext) -> None:
    payload = tools.read_guide_section(ctx, "Calibration#0", max_chars=10**9)
    assert payload["max_chars"] == tools.MAX_GUIDE_CHARS


# ---- usage guide ----


@pytest.mark.parametrize("topic", ["overview", "workflow", "version_policy", "examples"])
def test_usage_guide_topics(ctx: tools.ToolContext, topic: str) -> None:
    payload = tools.halcon_usage_guide(ctx, topic)
    assert payload["ok"] is True
    assert payload["topic"] == topic
    assert payload["content"]


def test_usage_guide_rejects_unknown_topic(ctx: tools.ToolContext) -> None:
    assert tools.halcon_usage_guide(ctx, "secret")["error"]["code"] == "invalid_argument"


# ---- 无索引时的降级 ----


def test_tools_degrade_cleanly_without_index(workdir: Path) -> None:
    config = AppConfig(home=workdir, halcon_root=None, db_path=workdir / "missing.db")
    degraded = tools.ToolContext(
        config=config, kb=None, unavailable_reason="知识库不存在: 请先 index update"
    )
    for payload in (
        tools.search_knowledge(degraded, "threshold"),
        tools.get_operator(degraded, "threshold"),
        tools.search_examples(degraded, operator="threshold"),
        tools.read_example(degraded, "x"),
        tools.get_guide_links(degraded, "calibration"),
        tools.read_guide_section(degraded, "x#0"),
    ):
        assert payload["ok"] is False
        assert payload["error"]["code"] == "unavailable"
    # 使用指南不依赖索引，必须始终可用。
    assert tools.halcon_usage_guide(degraded)["ok"] is True
