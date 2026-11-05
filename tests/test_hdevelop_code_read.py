"""#40：通过 Runtime 工具与 CLI 验证纯源码读取公共契约。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from halcon_mcp.runtime import tools

SOURCE = '''<?xml version="1.0" encoding="UTF-8"?>
<hdevelop file_version="1.2" halcon_version="24.11.1.0">
<procedure name="main"><interface/><body>
<c>* 中文 &amp; 转义</c><c/>
<l>for I := 1 to 2 by 1</l>
<l>    Text := '&lt;值&gt;'</l><l>endfor</l>
</body></procedure>
<procedure name="helper"><interface>
<io><par name="Image" base_type="iconic" dimension="0"/></io>
<oo><par name="Region" base_type="iconic" dimension="0"/></oo>
<ic><par name="Threshold" base_type="ctrl" dimension="0"/></ic>
<oc><par name="Count" base_type="ctrl" dimension="0"/></oc>
</interface><body><l>Count := 1</l></body></procedure>
</hdevelop>'''


def test_read_pure_code_and_procedure_interfaces_without_execution(tmp_path: Path) -> None:
    path = tmp_path / "sample.hdev"
    path.write_text(SOURCE, encoding="utf-8")
    before = path.read_bytes()
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,))
    result = tools.read_hdevelop_code(ctx, str(path))
    assert result["ok"] is True
    assert result["file_sha256"] == hashlib.sha256(before).hexdigest()
    assert result["procedure"] == "main"
    assert [(line["body_line"], line["text"]) for line in result["lines"]] == [
        (1, "* 中文 & 转义"), (2, ""), (3, "for I := 1 to 2 by 1"),
        (4, "    Text := '<值>'"), (5, "endfor"),
    ]
    assert result["procedures"][1]["interface"] == {
        "iconic_inputs": ["Image"], "iconic_outputs": ["Region"],
        "control_inputs": ["Threshold"], "control_outputs": ["Count"],
    }
    assert result["incomplete_semantic_view"] is False
    assert all("physical_line" not in line for line in result["lines"])
    assert path.read_bytes() == before
    assert not ctx.runs_dir.exists()


def test_version_bound_paging_search_and_conflict(tmp_path: Path) -> None:
    path = tmp_path / "sample.hdvp"
    path.write_text(SOURCE, encoding="utf-8")
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,))
    first = tools.read_hdevelop_code(ctx, str(path), limit=2)
    assert (first["total_lines"], first["returned"], first["next_line"]) == (5, 2, 3)
    sha = first["file_sha256"]
    assert first["truncated"] is True
    page = tools.read_hdevelop_code(ctx, str(path), start_line=3, limit=2, expected_sha256=sha)
    assert [line["body_line"] for line in page["lines"]] == [3, 4]
    found = tools.read_hdevelop_code(ctx, str(path), search="<值>")
    assert [line["body_line"] for line in found["lines"]] == [4]
    helper = tools.read_hdevelop_code(ctx, str(path), procedure="helper")
    assert helper["lines"] == [{"procedure": "helper", "body_line": 1,
                                "kind": "statement", "text": "Count := 1"}]
    unbound = tools.read_hdevelop_code(ctx, str(path), start_line=3)
    assert unbound["error"]["code"] == "version_required"
    path.write_text(SOURCE + "\n", encoding="utf-8")
    conflict = tools.read_hdevelop_code(ctx, str(path), start_line=3, expected_sha256=sha)
    assert conflict["error"]["code"] == "file_changed"
    path.write_text("partially saved source", encoding="utf-8")
    conflict = tools.read_hdevelop_code(ctx, str(path), expected_sha256=sha)
    assert conflict["error"]["code"] == "file_changed"


def test_authorized_paths_and_request_budgets(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    path = tmp_path / "outside.hdev"
    path.write_text(SOURCE, encoding="utf-8")
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(root,))
    assert tools.read_hdevelop_code(ctx, str(path))["error"]["code"] == "path_not_allowed"
    assert tools.read_hdevelop_code(ctx, str(root))["error"]["code"] == "path_not_allowed"
    inside = root / "sample.hdev"
    inside.write_text(SOURCE, encoding="utf-8")
    for kwargs in ({"limit": 0}, {"limit": 501}, {"start_line": True},
                   {"search": "x" * 1025}, {"expected_sha256": "invalid"}):
        result = tools.read_hdevelop_code(ctx, str(inside), **kwargs)
        assert result["error"]["code"] == "invalid_argument"
    denied = tools.RuntimeToolContext(None, tmp_path / "runs")
    assert tools.read_hdevelop_code(denied, str(inside))["error"]["code"] == "path_not_allowed"
    inside.write_bytes(b"x" * (4 * 1024 * 1024 + 1))
    assert tools.read_hdevelop_code(ctx, str(inside))["error"]["code"] == "source_too_large"


def test_unknown_behavior_is_explicitly_incomplete_and_errors_are_plain(tmp_path: Path) -> None:
    path = tmp_path / "sample.hdev"
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,))
    for fragment in ('<l disabled="true">Count := 1</l>',
                     '<unknown>Count := 1</unknown>', '<l>Count := <nested/>1</l>'):
        path.write_text(SOURCE.replace('<l>Count := 1</l>', fragment), encoding="utf-8")
        result = tools.read_hdevelop_code(ctx, str(path), procedure="helper")
        assert result["incomplete_semantic_view"] is True
        assert result["semantic_warnings"]
        assert all("<" not in message for message in result["semantic_warnings"])
    for broken in ('<hdevelop><procedure>', '<other/>',
                   '<!DOCTYPE hdevelop [<!ENTITY x "secret">]><hdevelop/>'):
        path.write_text(broken, encoding="utf-8")
        result = tools.read_hdevelop_code(ctx, str(path))
        assert result["ok"] is False
        assert "<" not in result["error"]["message"]


def test_cli_show_reuses_read_view(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from halcon_mcp.cli.main import main

    path = tmp_path / "sample.hdev"
    path.write_text(SOURCE, encoding="utf-8")
    assert main(["hdev", "show", str(path), "--procedure", "helper", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["lines"][0]["body_line"] == 1
    assert result["lines"][0]["text"] == "Count := 1"
    assert main(["hdev", "show", str(path), "--procedure", "helper"]) == 0
    output = capsys.readouterr().out
    assert "Count := 1" in output
    assert "<procedure" not in output


def test_shared_locations_keep_legacy_flattened_and_runtime_local_indices(tmp_path: Path) -> None:
    from halcon_mcp.readers.hdevelop import read_hdevelop
    from halcon_mcp.runtime.contract import map_error_location
    from halcon_mcp.writers.validate import validate_text

    text = SOURCE.replace('<c/>', '<!-- <l>fake</l> --><c/>').replace(
        '<l>Count := 1</l>', '<c/><c>bad comment</c>')
    path = tmp_path / "sample.hdev"
    path.write_text(text, encoding="utf-8")
    legacy = read_hdevelop(path)
    assert legacy.lines[-1].number == 7
    assert legacy.lines[-1].physical_line == 13
    checked = validate_text(text)
    diagnostic = next(item for item in checked.errors if item.code == "comment_without_star")
    assert (diagnostic.body_line, diagnostic.physical_line) == (7, 13)
    mapped = map_error_location(text, "helper", 2)
    assert mapped["body_line"] == 2
    assert mapped["physical_line"] == 13
    assert mapped["statement"] == "bad comment"


def test_mcp_reads_saved_source_when_execution_is_disabled(tmp_path: Path) -> None:
    import asyncio

    from halcon_mcp.runtime.controller import RuntimeWorkerConfig
    from halcon_mcp.server.runtime_mcp_server import build_context, create_server

    path = tmp_path / "sample.hdev"
    path.write_text(SOURCE, encoding="utf-8")
    context = build_context(RuntimeWorkerConfig(
        enabled=False, allowed_roots=(tmp_path,), runs_dir=tmp_path / "runs"))
    server = create_server(context)
    result = asyncio.run(server.call_tool("read_hdevelop_code", {"path": str(path)}))
    assert not result.is_error
    payload = json.loads("".join(block.text for block in result.content))
    assert payload["ok"] is True
    assert payload["lines"][3]["text"] == "    Text := '<值>'"
    assert context.controller is None
    assert not list(context.runs_dir.iterdir())


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_encoded_crlf_source_keeps_code_and_raw_hash(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "encoded.hdev"
    raw = SOURCE.replace('encoding="UTF-8"', f'encoding="{encoding.replace("-sig", "")}"')
    content = raw.replace("\n", "\r\n").encode(encoding)
    path.write_bytes(content)
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,))
    result = tools.read_hdevelop_code(ctx, str(path))
    assert result["ok"] is True
    assert result["lines"][0]["text"] == "* 中文 & 转义"
    assert result["lines"][3]["text"] == "    Text := '<值>'"
    assert result["file_sha256"] == hashlib.sha256(content).hexdigest()


def test_decoded_source_keeps_legacy_validation_and_runtime_locations() -> None:
    from halcon_mcp.runtime.contract import map_error_location
    from halcon_mcp.writers.validate import validate_text

    text = SOURCE.replace('encoding="UTF-8"', 'encoding="UTF-16"')
    assert validate_text(text).ok is True
    mapped = map_error_location(text, "helper", 1)
    assert mapped["body_line"] == 1
    assert mapped["statement"] == "Count := 1"


def test_response_budget_and_parent_traversal(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "outside.hdev"
    outside.write_text(SOURCE, encoding="utf-8")
    ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(root,))
    denied = tools.read_hdevelop_code(ctx, str(root / ".." / outside.name))
    assert denied["error"]["code"] == "path_not_allowed"
    path = root / "large.hdev"
    path.write_text(SOURCE.replace("Count := 1", "x" * (256 * 1024)), encoding="utf-8")
    result = tools.read_hdevelop_code(ctx, str(path), procedure="helper")
    assert result["error"]["code"] == "response_too_large"
    assert len(json.dumps(result)) < 1024


def test_read_rejects_directory_junction(tmp_path: Path) -> None:
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows 重解析点语义")
    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.hdev").write_text(SOURCE, encoding="utf-8")
    junction = root / "jump"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode:
        pytest.skip(f"当前环境创建 junction 失败: {result.stderr.strip()}")
    try:
        ctx = tools.RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(root,))
        denied = tools.read_hdevelop_code(ctx, str(junction / "source.hdev"))
        assert denied["error"]["code"] == "path_not_allowed"
    finally:
        junction.rmdir()


def test_cli_show_in_real_subprocess(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    path = tmp_path / "saved.hdev"
    path.write_text(SOURCE, encoding="utf-8")
    before = path.read_bytes()
    process = subprocess.run(
        [sys.executable, "-m", "halcon_mcp.cli.main", "hdev", "show", str(path),
         "--procedure", "helper", "--json"],
        capture_output=True, encoding="utf-8", timeout=30,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert process.returncode == 0, process.stderr
    payload = json.loads(process.stdout)
    assert payload["lines"][0]["text"] == "Count := 1"
    assert path.read_bytes() == before
