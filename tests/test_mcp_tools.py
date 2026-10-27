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


def test_get_operator_truncates_huge_description(workdir: Path) -> None:
    """官方描述可达 30 万字符；必须按上限截断并显式披露，不能整段塞给客户端。"""
    huge = "x" * (tools.MAX_OPERATOR_DESCRIPTION_CHARS + 500)

    class _StubKB:
        halcon_version = "24.11.1.0"
        built_at = "2026-10-23T00:00:00"

        def get_operator(self, name: str) -> dict[str, object]:
            return {
                "name": name,
                "signature": f"{name}( : : : )",
                "one_liner": "stub",
                "description": huge,
                "help_path": "stub.html",
                "params": [],
            }

    config = AppConfig(home=workdir, halcon_root=None, db_path=workdir / "x.db")
    payload = tools.get_operator(
        tools.ToolContext(config=config, kb=_StubKB()),  # type: ignore[arg-type]
        "huge_op",
    )
    assert payload["status"] == "ok"
    assert len(str(payload["description"])) == tools.MAX_OPERATOR_DESCRIPTION_CHARS
    assert payload["description_truncated"] is True
    assert payload["description_total_chars"] == len(huge)
    assert payload["truncated"] is True
    assert "help_path" in payload["note"]


def test_get_operator_short_description_not_marked_truncated(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "threshold")
    assert payload["description"]
    assert "description_truncated" not in payload
    assert "truncated" not in payload


# ---- M13：批量精简查询与 procedure/算子区分 ----


def test_get_operators_batch_returns_compact_records_in_request_order(
    ctx: tools.ToolContext,
) -> None:
    """T13-4：一次请求 8 个有效名称，比 8 次单查明显省 context。"""
    names = [
        "threshold",
        "dyn_threshold",
        "threshold",
        "THRESHOLD",
        "threshold",
        "dyn_threshold",
        "threshold",
        "dyn_threshold",
    ]
    payload = tools.get_operator(ctx, batch=names, detail="compact")
    assert payload["ok"] is True
    assert payload["status"] == "ok"
    assert payload["detail"] == "compact"
    assert [row["name"] for row in payload["results"]] == [
        "threshold",
        "dyn_threshold",
        "threshold",
        "threshold",
        "threshold",
        "dyn_threshold",
        "threshold",
        "dyn_threshold",
    ]
    first = payload["results"][0]
    assert first["status"] == "ok"
    assert first["signature"] == "threshold(Image : Region : MinGray, MaxGray : )"
    assert first["version"] == "24.11.1.0"
    assert first["source"].endswith("threshold.html")
    # compact 不带 description / params，这才是省 context 的来源。
    assert "description" not in first
    assert "params" not in first
    assert payload["requested"] == 8
    assert payload["returned"] == 8
    assert payload["not_found"] == []


def test_get_operators_batch_rejects_more_than_limit(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, batch=["threshold"] * (tools.MAX_BATCH_NAMES + 1))
    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_argument"
    assert str(tools.MAX_BATCH_NAMES) in payload["error"]["message"]


def test_get_operators_batch_reports_unknown_and_procedure_separately(
    ctx: tools.ToolContext,
) -> None:
    """T13-2：未收录名称不得给出算子签名，是 procedure 就说清楚。"""
    payload = tools.get_operator(
        ctx, batch=["threshold", "disp_message", "no_such_operator"], detail="compact"
    )
    rows = {row["name"]: row for row in payload["results"]}
    assert rows["threshold"]["status"] == "ok"

    procedure = rows["disp_message"]
    assert procedure["status"] == "unavailable"
    assert procedure["kind"] == "procedure"
    assert "signature" not in procedure
    assert procedure["procedure"]["rel_path"] == "general/disp_message.hdvp"
    assert procedure["call_form"].startswith("disp_message (")

    unknown = rows["no_such_operator"]
    assert unknown["status"] == "unavailable"
    assert unknown["kind"] == "unknown"
    assert "signature" not in unknown
    assert unknown["next_steps"]
    assert payload["not_found"] == ["disp_message", "no_such_operator"]


def test_get_operator_single_reports_procedure_without_signature(
    ctx: tools.ToolContext,
) -> None:
    payload = tools.get_operator(ctx, "disp_message")
    assert payload["ok"] is True
    assert payload["status"] == "unavailable"
    assert "signature" not in payload
    assert payload["procedure"]["library"] == "general"


def test_ambiguous_procedure_lists_all_candidates(workdir: Path) -> None:
    """同名多定义必须披露歧义与全部候选，不能只给一条 call_form 当唯一答案。"""

    class _StubKB:
        halcon_version = "24.11.1.0"
        built_at = "2026-10-23T00:00:00"

        def get_operator(self, name: str) -> None:
            return None

        def procedures(self, name: str) -> list[dict[str, object]]:
            return [
                {
                    "name": name,
                    "library": "dl",
                    "rel_path": "dl/dl_classification.hdpl",
                    "source": "dl/dl_classification.hdpl",
                    "signature": "compute_top_k_error (Labels, K : TopKError)",
                    "summary": "",
                    "halcon_version": "24.11.1.0",
                },
                {
                    "name": name,
                    "library": "dl",
                    "rel_path": "dl/dl_evaluation.hdpl",
                    "source": "dl/dl_evaluation.hdpl",
                    "signature": "compute_top_k_error (ImageLabelIDs, K : TopKError)",
                    "summary": "",
                    "halcon_version": "24.11.1.0",
                },
            ]

    config = AppConfig(home=workdir, halcon_root=None, db_path=workdir / "x.db")
    payload = tools.get_operator(
        tools.ToolContext(config=config, kb=_StubKB()),  # type: ignore[arg-type]
        "compute_top_k_error",
    )
    assert payload["kind"] == "procedure"
    assert payload["status"] == "unavailable"
    assert payload["ambiguous"] is True
    assert [row["rel_path"] for row in payload["candidates"]] == [
        "dl/dl_classification.hdpl",
        "dl/dl_evaluation.hdpl",
    ]
    assert payload["candidates"][0]["call_form"] != payload["candidates"][1]["call_form"]
    assert "signature" not in payload
    assert payload["call_form"] == payload["candidates"][0]["call_form"]


def test_batch_keeps_other_rows_when_one_name_fails(workdir: Path) -> None:
    """单个名称查询失败只能影响该条，不能吞掉整批已查到的算子。"""
    from halcon_mcp.knowledge.schema import KnowledgeError

    class _StubKB:
        halcon_version = "24.11.1.0"
        built_at = "2026-10-23T00:00:00"

        def get_operator(self, name: str) -> dict[str, object] | None:
            if name == "boom":
                raise KnowledgeError("模拟查询失败")
            if name != "threshold":
                return None
            return {
                "name": name,
                "signature": f"{name}( : : : )",
                "one_liner": "",
                "help_path": "x.html",
            }

        def procedures(self, name: str) -> list[dict[str, object]]:
            raise KnowledgeError("模拟 procedure 查询失败")

    config = AppConfig(home=workdir, halcon_root=None, db_path=workdir / "x.db")
    payload = tools.get_operator(
        tools.ToolContext(config=config, kb=_StubKB()),  # type: ignore[arg-type]
        batch=["threshold", "boom"],
        detail="compact",
    )
    rows = {row["name"]: row for row in payload["results"]}
    assert rows["threshold"]["status"] == "ok"
    assert rows["boom"]["status"] == "unavailable"
    assert "模拟查询失败" in rows["boom"]["message"]
    # procedure 诊断失败同样只降级为 unknown，不应抛穿。
    unknown = tools.get_operator(
        tools.ToolContext(config=config, kb=_StubKB()),  # type: ignore[arg-type]
        "no_such_operator",
    )
    assert unknown["kind"] == "unknown"


def test_get_operator_single_compact_keeps_old_fields_out(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "threshold", detail="compact")
    assert payload["status"] == "ok"
    assert payload["detail"] == "compact"
    assert payload["signature"].startswith("threshold(")
    assert "params" not in payload


def test_get_operator_rejects_unknown_detail(ctx: tools.ToolContext) -> None:
    payload = tools.get_operator(ctx, "threshold", detail="short")
    assert payload["error"]["code"] == "invalid_argument"


def test_get_operator_batch_rejects_empty_list(ctx: tools.ToolContext) -> None:
    assert tools.get_operator(ctx, batch=[])["error"]["code"] == "invalid_argument"


def test_usage_guide_teaches_batch_first_without_losing_source(
    ctx: tools.ToolContext,
) -> None:
    """T13-5：用法指南必须给出「批量核对 → 落地初稿」的顺序，且不得放弃来源。"""
    content = tools.halcon_usage_guide(ctx, "workflow")["content"]
    assert "batch" in content
    assert "detail=\"compact\"" in content
    # 2026-10-27 恢复：知识 MCP 仍是七工具，指南里不得出现第八个工具名。
    assert "get_operators" not in content
    assert "citation" in content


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


def test_search_examples_applies_query_and_operator_together(ctx: tools.ToolContext) -> None:
    """query 与 operator 同时给出时都必须生效（旧实现静默丢弃 query）。"""
    payload = tools.search_examples(ctx, query="segment", operator="threshold")
    assert payload["ok"] is True
    assert payload["filters"] == {"query": "segment", "operator": "threshold"}
    assert [row["example_id"] for row in payload["results"]] == ["threshold_demo"]

    # 关键词不匹配这个示例时必须返回空，而不是把算子命中的结果再给一遍。
    empty = tools.search_examples(ctx, query="calibration", operator="threshold")
    assert empty["ok"] is True
    assert empty["total"] == 0
    assert empty["results"] == []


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


def test_read_example_distinguishes_flattened_code_from_raw_xml(
    ctx: tools.ToolContext,
) -> None:
    """T7-3：read_example 的代码行是解析结果，不是可直接保存的 .hdev 文件。"""
    payload = tools.read_example(ctx, "threshold_demo", max_lines=2)
    assert payload["source_format"] == "hdevelop_xml"
    assert payload["code_view"] == "flattened_procedure_body"
    assert "原始文件是 XML" in payload["raw_xml_note"]
    # 代码行本身不含 XML 标签，正是它不能被当作 .hdev 直接保存的原因。
    assert all("<l>" not in line["text"] for line in payload["lines"])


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
    # 不指定章节时返回全文，并给出可选的章节数与 section=None。
    assert payload["section"] is None
    assert payload["section_count"] >= 2


def test_read_guide_section_html_selects_by_title(ctx: tools.ToolContext) -> None:
    """HTML 指南的 section_or_page 必须真正生效（旧实现接受后静默忽略）。"""
    payload = tools.read_guide_section(ctx, "Calibration#0", section_or_page="Camera Parameters")
    assert payload["status"] == "ok"
    assert payload["section"] == "Camera Parameters"
    assert "Interior and exterior" in payload["text"]
    # 只取该章节，不应把前面章节的正文一并带回。
    assert "Camera calibration basics" not in payload["text"]


def test_read_guide_section_html_selects_by_index(ctx: tools.ToolContext) -> None:
    payload = tools.read_guide_section(ctx, "Calibration#0", section_or_page=2)
    assert payload["status"] == "ok"
    assert payload["section"] == "Calibration Object"
    assert "calibration plate" in payload["text"]


def test_read_guide_section_html_unknown_section_lists_choices(
    ctx: tools.ToolContext,
) -> None:
    payload = tools.read_guide_section(ctx, "Calibration#0", section_or_page="Nonexistent")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "read_failed"
    assert "Calibration Object" in payload["error"]["message"]


def test_read_guide_section_html_lists_section_titles(ctx: tools.ToolContext) -> None:
    """返回可选章节名，Agent 才知道下一次该传什么。"""
    payload = tools.read_guide_section(ctx, "Calibration#0")
    assert "Calibration Object" in payload["section_titles"]
    assert payload["section_count"] == len(payload["section_titles"])


def test_read_guide_section_pdf_bad_file_reports_error(ctx: tools.ToolContext) -> None:
    """合成 PDF 是占位字节：必须结构化失败，不能抛异常也不能编造正文。"""
    payload = tools.read_guide_section(ctx, "Thresholding#0", section_or_page=1)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "read_failed"


def test_read_guide_section_unknown_id(ctx: tools.ToolContext) -> None:
    assert tools.read_guide_section(ctx, "Nope#0")["error"]["code"] == "not_found"


def test_read_guide_section_rejects_non_numeric_page(ctx: tools.ToolContext) -> None:
    """PDF 指南只接受页码；非数字必须结构化拒绝，不能猜页码。"""
    payload = tools.read_guide_section(ctx, "Thresholding#0", section_or_page="chapter 3")
    assert payload["error"]["code"] == "invalid_argument"


def test_read_guide_section_clamps_max_chars(ctx: tools.ToolContext) -> None:
    payload = tools.read_guide_section(ctx, "Calibration#0", max_chars=10**9)
    assert payload["max_chars"] == tools.MAX_GUIDE_CHARS


# ---- usage guide ----


@pytest.mark.parametrize(
    "topic", ["overview", "workflow", "version_policy", "examples", "generating"]
)
def test_usage_guide_topics(ctx: tools.ToolContext, topic: str) -> None:
    payload = tools.halcon_usage_guide(ctx, topic)
    assert payload["ok"] is True
    assert payload["topic"] == topic
    assert payload["content"]


def test_usage_guide_generating_has_template_and_verification_command(
    ctx: tools.ToolContext,
) -> None:
    """T7-3：生成指南必须给出可执行模板、真实验证命令，并禁止未运行称 PASS。"""
    payload = tools.halcon_usage_guide(ctx, "generating")
    content = payload["content"]
    assert "<hdevelop" in content and "<procedure name=\"main\">" in content
    assert "<c>*" in content and "<l>" in content
    assert "hrun.exe -b -P" in content
    assert "--dump=" in content
    assert "未真实运行不得称 PASS" in content
    # 纯文本改名成 .hdev 必须在指南里被明确否定。
    assert "纯文本" in content
    assert "halcon-mcp hdev new" in content
    # D2：.hdvp 不能被直接运行，指南必须给出 driver 验证方式而不是错误命令。
    assert "不能直接当脚本执行" in content
    assert "--verify-driver" in content
    assert 'hrun.exe -b -P "lib_verify.hdev"' in content
    # D1：注释规则的措辞只约束非空注释。
    assert "非空注释的文本必须以 * 开头" in content
    assert "空/纯空白 <c> 实测可加载" in content


def test_usage_guide_examples_warns_flattened_code_is_not_raw_xml(
    ctx: tools.ToolContext,
) -> None:
    content = tools.halcon_usage_guide(ctx, "examples")["content"]
    assert "展开的代码行 ≠ 磁盘上的原始 XML 文件" in content
    assert "not a valid XML file" in content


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
