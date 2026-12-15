from __future__ import annotations

import json
import re
import sqlite3
import tomllib
from pathlib import Path

import anyio

from halcon_mcp import __version__
from halcon_mcp.config import AppConfig
from halcon_mcp.discovery import ResourceLayout
from halcon_mcp.install import verify_index
from halcon_mcp.knowledge.build import build_index
from halcon_mcp.knowledge.publish import resolve_db_path
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.runtime.tools import RuntimeToolContext
from halcon_mcp.server import tools
from halcon_mcp.server.mcp_server import create_server
from halcon_mcp.server.runtime_mcp_server import create_server as create_runtime_server
from halcon_mcp.versioning import parse_version

ROOT = Path(__file__).parents[1]
OPERATOR_FIXTURE = ROOT / "tests/fixtures/knowledge/sample_operator.html"


def _build_fixture(tmp_path: Path, *, long_description: bool = False) -> tuple[Path, ResourceLayout]:
    operator_dir = tmp_path / "doc/html/reference/operators"
    operator_dir.mkdir(parents=True)
    html = OPERATOR_FIXTURE.read_text(encoding="utf-8")
    if long_description:
        html = html.replace("Unique fixture description.", "U" * 4201)
    source = operator_dir / "sample_operator.html"
    source.write_text(html, encoding="utf-8")
    examples_dir = tmp_path / "examples"
    example_dir = examples_dir / "fixture"
    example_dir.mkdir(parents=True)
    (example_dir / "fixture.hdev").write_text(
        '<hdevelop><procedure name="main"><interface/><body>'
        "<l>Count := 1</l></body><docu><parameters/></docu></procedure></hdevelop>",
        encoding="utf-8",
    )
    help_dir = tmp_path / "help"
    help_dir.mkdir()
    (help_dir / "index_examples_en_US.xml").write_text(
        "<examples><example><name>fixture.hdev</name><path>fixture</path>"
        "<desc>fixture example</desc></example></examples>",
        encoding="utf-8",
    )
    layout = ResourceLayout(
        root=tmp_path,
        version=parse_version("24.11.1.0"),
        operators_dir=operator_dir,
        examples_dir=examples_dir,
    )
    return tmp_path / "knowledge.db", layout


def test_default_operator_view_and_legacy_compatibility(tmp_path: Path) -> None:
    db, layout = _build_fixture(tmp_path, long_description=True)
    build_index(layout, db)
    kb = KnowledgeBase(db)
    try:
        indexed = kb.get_operator("sample_operator")
        assert indexed is not None
        assert indexed["description"] != indexed["description_normalized"]
        ctx = tools.ToolContext(AppConfig(tmp_path, tmp_path, None, db), kb)

        default = tools.get_operator(ctx, "sample_operator")
        assert default["description"] == indexed["description_normalized"][:4000]
        assert default["description_total_chars"] == 4201
        assert default["description_truncated"] is True
        assert default["description_next_offset"] == 4000
        assert default["description_normalized"] is True

        old = tools.get_operator(ctx, "sample_operator", description_normalize=False)
        assert old["description"] == indexed["description"][:4000]
        assert old["description_total_chars"] == len(str(indexed["description"]))
        assert "description_normalized" not in old

        page = tools.get_operator(ctx, "sample_operator", description_limit=32)
        assert page["description"] == indexed["description_normalized"][:32]
        assert page["description_next_offset"] == 32
    finally:
        kb.close()


def test_read_example_defaults_to_text_and_json_keeps_legacy_shape(tmp_path: Path) -> None:
    source = tmp_path / "example.hdev"
    source.write_text(
        '<hdevelop><procedure name="main"><interface/><body>'
        "<c>* Example</c><l>Count := 1</l>"
        "</body><docu><parameters/></docu></procedure></hdevelop>",
        encoding="utf-8",
    )

    class ExampleKnowledge:
        halcon_version = "24.11.1.0"
        built_at = "test"

        @staticmethod
        def example(example_id: str) -> dict[str, str] | None:
            return {"id": example_id, "title": "fixture", "abs_path": str(source)}

    ctx = tools.ToolContext(
        AppConfig(tmp_path, tmp_path, None, tmp_path / "unused.db"),
        ExampleKnowledge(),  # type: ignore[arg-type]
    )
    compact = tools.read_example(ctx, "example")
    legacy = tools.read_example(ctx, "example", format="json")
    assert compact["format"] == "text"
    assert compact["line_format"] == "<body_line>:<l|c>|<text>"
    assert compact["code"].splitlines() == ["1:c|* Example", "2:l|Count := 1"]
    assert compact["next_start_line"] is None
    assert "lines" not in compact
    assert legacy["format"] == "json"
    assert legacy["lines"][0] == {
        "line": 1,
        "physical_line": 1,
        "kind": "comment",
        "text": "* Example",
        "procedure": "main",
    }


def test_compact_json_and_mcp_tool_contracts(tmp_path: Path) -> None:
    payload = {"ok": True, "text": "中文", "nested": [1, 2]}
    knowledge_result = tools.dumps(payload)
    from halcon_mcp.runtime.contract import dumps as runtime_dumps

    runtime_result = runtime_dumps(payload)
    assert json.loads(knowledge_result) == payload
    assert json.loads(runtime_result) == payload
    assert "\n" not in knowledge_result and "\n" not in runtime_result

    db, layout = _build_fixture(tmp_path)
    build_index(layout, db)
    kb = KnowledgeBase(db)
    try:
        context = tools.ToolContext(AppConfig(tmp_path, tmp_path, None, db), kb)
        knowledge_tools = anyio.run(create_server(context).list_tools)
        knowledge_names = {item.name for item in knowledge_tools}
        assert len(knowledge_tools) == 7
        assert {t.name: t.input_schema.get("required", []) for t in knowledge_tools} == {
            "search_knowledge": ["query"], "get_operator": [], "search_examples": [],
            "read_example": ["example_id"], "get_guide_links": ["topic"],
            "read_guide_section": ["guide_id"], "halcon_usage_guide": [],
        }
        assert knowledge_names == {
            "search_knowledge", "get_operator", "search_examples", "read_example",
            "get_guide_links", "read_guide_section", "halcon_usage_guide",
        }
        get_operator_tool = next(item for item in knowledge_tools if item.name == "get_operator")
        read_example_tool = next(item for item in knowledge_tools if item.name == "read_example")
        assert get_operator_tool.input_schema["properties"]["description_normalize"]["type"] == "boolean"
        assert "description_normalize" not in get_operator_tool.input_schema.get("required", [])
        assert read_example_tool.input_schema["properties"]["format"]["default"] == "text"
        assert all(
            item.output_schema["properties"]["result"]["type"] == "string"
            for item in knowledge_tools
        )
    finally:
        kb.close()

    runtime_tools = anyio.run(
        create_runtime_server(
            RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
        ).list_tools
    )
    assert len(runtime_tools) == 15
    assert {t.name: t.input_schema.get("required", []) for t in runtime_tools} == {
        "read_hdevelop_code": ["path"], "edit_hdevelop_code": ["path"],
        "convert_hdevelop_source": ["path", "action", "expected_sha256", "work_dir", "protection_scope"],
        "validate_hdevelop": ["path"], "run_hdevelop": ["path"], "get_run_variables": ["run_id"],
        "inspect_runtime": ["run_id"], "release_runtime_objects": [], "open_view": [],
        "update_view": ["view_id"], "capture_view": ["view_id"], "sweep_parameters": ["script", "grid"],
        "compare_runs": ["run_ids"], "build_golden": ["image_path"], "get_experiment_status": [],
    }
    edit_tool = next(item for item in runtime_tools if item.name == "edit_hdevelop_code")
    assert edit_tool.input_schema["required"] == ["path"]
    assert edit_tool.output_schema["properties"]["result"]["type"] == "string"
    schema_tools = [item for item in runtime_tools if item.output_schema is not None]
    assert len(schema_tools) == 14
    assert all(
        item.output_schema["properties"]["result"]["type"] == "string"
        for item in schema_tools
    )
    assert next(item for item in runtime_tools if item.name == "capture_view").output_schema is None


def test_old_operator_index_is_marked_and_fully_refreshed(tmp_path: Path) -> None:
    db, layout = _build_fixture(tmp_path)
    first = build_index(layout, db)
    assert first.operators == 1 and first.examples == 1
    current = resolve_db_path(db)
    conn = sqlite3.connect(current)
    try:
        conn.execute(
            "UPDATE meta SET value = 'operator-description-2' "
            "WHERE key = 'operator_content_revision'"
        )
        conn.execute("UPDATE operators SET description_normalized = description")
        conn.commit()
    finally:
        conn.close()

    verification = verify_index(db)
    assert verification["operator_migration"]["state"] == "refresh_required"
    old_kb = KnowledgeBase(db)
    try:
        assert old_kb.operator_migration["state"] == "refresh_required"
        stale = tools.get_operator(
            tools.ToolContext(AppConfig(tmp_path, tmp_path, None, db), old_kb), "sample_operator"
        )
        assert stale["knowledge_migration"] == "REFRESH_REQUIRED"
    finally:
        old_kb.close()

    refreshed = build_index(layout, db)
    assert refreshed.operators == 1 and refreshed.reused == 1
    new_kb = KnowledgeBase(db)
    try:
        operator = new_kb.get_operator("sample_operator")
        assert operator is not None
        assert operator["description_normalized"] == "Unique fixture description."
        assert new_kb.example("fixture") is not None
        assert new_kb.operator_migration["state"] == "current"
    finally:
        new_kb.close()
    assert verify_index(db)["operator_migration"]["state"] == "current"


def test_release_version_is_consistent() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    installer = (ROOT / "packaging/halcon-mcp.iss").read_text(encoding="utf-8")
    match = re.search(r'#define MyAppVersion "([^"]+)"', installer)
    assert match is not None
    assert pyproject["project"]["version"] == __version__ == match.group(1) == "0.7.0"
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    assert [p["version"] for p in packages if p["name"] == "halcon-mcp"] == [__version__]
    for name in ("README.md", "README.zh-CN.md"):
        assert f"HALCON-MCP-{__version__}-Setup.exe" in (ROOT / name).read_text(encoding="utf-8")
    assert f"## [{__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
