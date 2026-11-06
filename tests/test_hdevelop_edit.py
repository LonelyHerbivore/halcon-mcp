"""#41：HDevelop 编辑公共 Runtime seam 测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from halcon_mcp.runtime import tools as runtime_tools


SOURCE = b'''<?xml version="1.0" encoding="utf-8"?>\n<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n  <procedure name="main">\n    <interface />\n    <body>\n      <c>* keep &amp; comment</c>\n      <l>Value := 1</l>\n      <l>Value := 2</l>\n    </body>\n    <docu id="main"><parameters /></docu>\n  </procedure>\n</hdevelop>\n'''


def _ctx(root: Path) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=None, runs_dir=root / "runs", allowed_roots=(root,)
    )


def _write(root: Path) -> Path:
    path = root / "program.hdev"
    path.write_bytes(SOURCE)
    return path


def test_edit_dry_run_reports_diff_without_writing(workdir: Path) -> None:
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir),
        str(path),
        hashlib.sha256(before).hexdigest(),
        edits=[{
            "procedure": "main",
            "operation": "replace",
            "start_line": 2,
            "end_line": 2,
            "expected_text": "Value := 1",
            "new_text": "Value := 9",
        }],
        dry_run=True,
    )
    assert result["ok"] is True
    assert result["dry_run"] is True
    assert result["changed"] is True
    assert path.read_bytes() == before
    assert "Value := 9" in result["diff"]


def test_edit_batch_preserves_unselected_bytes_and_returns_new_hash(workdir: Path) -> None:
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir),
        str(path),
        hashlib.sha256(before).hexdigest(),
        edits=[
            {
                "procedure": "main", "operation": "replace", "start_line": 2,
                "expected_text": "Value := 1", "new_text": "Value := 9",
            },
            {
                "procedure": "main", "operation": "delete", "start_line": 3,
                "expected_text": "Value := 2",
            },
        ],
    )
    assert result["ok"] is True
    assert result["dry_run"] is False
    assert path.read_bytes().startswith(before[:before.index(b"Value := 1")])
    assert b"Value := 9" in path.read_bytes()
    assert b"Value := 2" not in path.read_bytes()
    assert result["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert b"keep &amp; comment" in path.read_bytes()


def test_edit_rejects_stale_hash_without_mutation(workdir: Path) -> None:
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), "0" * 64,
        edits=[{"procedure": "main", "operation": "delete", "start_line": 2}],
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "file_changed"
    assert path.read_bytes() == before


def test_edit_rejects_path_outside_authorized_root(workdir: Path) -> None:
    path = workdir / "outside.hdev"
    path.write_bytes(SOURCE)
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir / "allowed"), str(path), hashlib.sha256(SOURCE).hexdigest(), edits=[]
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "path_not_allowed"
