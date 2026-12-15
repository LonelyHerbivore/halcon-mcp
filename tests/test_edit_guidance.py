"""#108 读取客户端可见的说明，另用 Runtime 回放其中的 JSON 请求。"""

import json
import os
import re
from pathlib import Path

import anyio
import pytest

from halcon_mcp.config import AppConfig
from halcon_mcp.guidance import GUIDANCE_TEXT
from halcon_mcp.runtime.tools import RuntimeToolContext, edit_hdevelop_code, read_hdevelop_code
from halcon_mcp.server.runtime_mcp_server import create_server
from halcon_mcp.server.tools import ToolContext, halcon_usage_guide

STANDARD = "halcon-mcp/HALCON_CODING_STANDARDS.md"


@pytest.fixture(scope="module")
def instructions(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    root = tmp_path_factory.mktemp("instructions")
    server = create_server(RuntimeToolContext(None, root / "runs"))
    description = next(t.description for t in anyio.run(server.list_tools)
                       if t.name == "edit_hdevelop_code")
    context = ToolContext(AppConfig(root, root, None, root / "db"), None)
    guide = halcon_usage_guide(context, topic="generating")
    assert guide["ok"] and description and server.instructions
    return {"shared": GUIDANCE_TEXT, "runtime": server.instructions,
            "edit": description, "generating": guide["content"]}


@pytest.mark.parametrize("heading", ["Existing HDevelop source", "New HDevelop programs"])
def test_project_rules_apply_without_invoking_skills(heading: str) -> None:
    section = GUIDANCE_TEXT.split(f"### {heading}\n")[1].split("\n### ")[0]
    assert STANDARD in section and "First read" in section and "confirmed" in section
    assert "Project rules take precedence" in section
    assert "do not start a style scan, profile extraction or independent review" in section


@pytest.mark.parametrize("surface", ["shared", "runtime", "edit", "generating"])
def test_edit_instructions(surface: str, instructions: dict[str, str]) -> None:
    text = instructions[surface]
    for term in (
        STANDARD, "halcon-style-develop", "halcon-style-author", 'kind="auto"',
        "statement/comment", "file_changed", "expected_text_mismatch", "error.actual_text",
        "error.context", "error.closest_match", "invalid_edit", "error.lines", "body_line/kind/text",
        'detail="compact"', 'detail="full"', "diff_summary", "edits_applied", "predicted_sha256",
    ):
        assert term in text
    if surface == "shared":
        assert "same original snapshot" in text and "Omitting `kind` defaults to auto for insert" in text
        assert "rejects mixed selections" in text and "removes the selected comments and blank lines" in text
    else:
        assert "项目规则优先" in text and "日常不启动风格扫描、提炼或独立审查" in text
        assert "同一原始快照" in text and "insert 默认 auto" in text and "拒绝混选" in text
        assert "删除未写回的注释和空行" in text and "停止交付" in text
    for step in ("dry_run=true", "dry_run=false", "new_file_sha256", "expected_sha256",
                 "read_hdevelop_code", "validate_hdevelop",
                 'validation_level="body"', "run_hdevelop"):
        assert step in text
        text = text.split(step, 1)[1]


def test_replay_documented_mixed_edits(instructions: dict[str, str], tmp_path: Path) -> None:
    blocks = [re.findall(r"```(?:hdevelop|json)\n(.*?)\n```", text, re.S)[:3]
              for text in instructions.values()]
    assert all(block == blocks[0] for block in blocks)
    expected, original, example = blocks[0]
    assert "\n\n* " in expected and "\n    tuple_mean (Values, Mean)" in expected
    ctx = RuntimeToolContext(None, tmp_path / "runs", home=tmp_path, allowed_roots=(tmp_path,))
    path = str(tmp_path / "mean.hdev")
    create = dict(mode="create", code=original, halcon_version="24.11.1.0")
    preview = edit_hdevelop_code(ctx, path, dry_run=True, **create)
    created = edit_hdevelop_code(ctx, path, dry_run=False, **create)
    assert created["file_sha256"] == preview["predicted_sha256"]
    before = read_hdevelop_code(ctx, path, "main", expected_sha256=created["file_sha256"])
    request = json.loads(example)
    request.update(path=path, expected_sha256=before["file_sha256"])
    assert [(e["operation"], e["kind"]) for e in request["edits"]] == [
        ("insert", "auto"), ("replace", "auto"),
    ]
    preview = edit_hdevelop_code(ctx, **request)
    assert request["dry_run"] and preview["ok"] and "-* TODO" in preview["diff"]
    request["dry_run"] = False
    commit = edit_hdevelop_code(ctx, **request)
    assert commit["ok"] and commit["new_file_sha256"] == preview["new_file_sha256"]
    read = read_hdevelop_code(ctx, path, "main", format="json", expected_sha256=commit["new_file_sha256"])
    assert [line["text"] for line in read["lines"]] == expected.splitlines()
    assert [line["body_line"] for line in read["lines"] if line["kind"] == "comment"] == [1, 4, 5]


def test_replay_redacted_agy_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """重放客户端已有证据，不在测试中启动客户端或使用用户风格库。"""
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import acceptance_108 as example

    recorded = json.loads((Path(__file__).parent / "fixtures/style/agy-108.json").read_bytes())
    snapshot = example.prepare(tmp_path)
    for key in ("prompt", "source", "standard", "r02", "profile"):
        assert snapshot[key] == recorded["snapshot"][key]
    project = tmp_path / "project"
    path = project / example.SOURCE
    ctx = RuntimeToolContext(None, tmp_path / "runs", home=tmp_path, allowed_roots=(project,))
    request = recorded["preview_request"].copy()
    assert request.pop("tool") == "edit_hdevelop_code" and request["dry_run"]
    request["path"] = str(path)
    preview = edit_hdevelop_code(ctx, **request)
    assert preview["ok"] and preview["diff"].splitlines() == recorded["preview_diff"]
    request["dry_run"] = False
    committed = edit_hdevelop_code(ctx, **request)
    sha = recorded["commit"]["new_file_sha256"]
    assert committed["ok"] and committed["diff_summary"] == recorded["commit"]["diff_summary"]
    assert committed["new_file_sha256"] == preview["new_file_sha256"] == sha
    assert sha == recorded["read_request"]["expected_sha256"]
    read = read_hdevelop_code(ctx, str(path), "main", expected_sha256=sha)
    assert read["ok"] and read["code"].splitlines() == recorded["readback"]
    assert recorded["validation"]["result"]["body_verified"]
    assert recorded["validation"]["request"]["expected_sha256"] == sha
    assert recorded["execution"]["result"]["executed_script_sha256"] == sha
    assert recorded["execution"]["result"]["variables"] == example.EXPECTED


@pytest.mark.skipif(not os.getenv("HALCON_MCP_RUNTIME_PYTHON"), reason="UNVERIFIED: 未指定真实 Runtime")
def test_real_rectangles_and_documented_mean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import acceptance_108 as example

    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
    from halcon_mcp.runtime.tools import run_hdevelop, validate_hdevelop

    snapshot = example.prepare(tmp_path)
    cfg = RuntimeWorkerConfig(python=Path(os.environ["HALCON_MCP_RUNTIME_PYTHON"]),
                              home=tmp_path, allowed_roots=(tmp_path,))
    controller = RuntimeController(cfg)
    ctx = RuntimeToolContext(controller, cfg.resolved_runs_dir(), home=tmp_path,
                             allowed_roots=cfg.allowed_roots)
    try:
        evidence = example.control(tmp_path, ctx, snapshot["source"])
        assert evidence["body_parse"] == "PASS" and evidence["variables"] == example.EXPECTED
        path = str(tmp_path / "mean.hdev")
        code = GUIDANCE_TEXT.split("```hdevelop\n", 1)[1].split("\n```", 1)[0]
        create = dict(mode="create", code=code)
        preview = edit_hdevelop_code(ctx, path, dry_run=True, **create)
        assert preview["ok"] and preview["preview"]["code"] == code
        saved = edit_hdevelop_code(ctx, path, dry_run=False, **create)
        sha = saved["file_sha256"]
        assert sha == preview["predicted_sha256"]
        assert [line["text"] for line in example.read(ctx, Path(path), sha)] == code.splitlines()
        body = validate_hdevelop(ctx, path, "main", validation_level="body", expected_sha256=sha)
        assert body["ok"] and body["body_verified"] and body["script_sha256"] == sha
        run = run_hdevelop(ctx, path, outputs=["Mean"], capture_policy="none")
        assert run["ok"] and run["executed_script_sha256"] == sha
        assert run["variables"]["Mean"]["items"] == [3.0]
    finally:
        controller.close()
