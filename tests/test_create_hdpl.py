from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.readers.code import read_code
from halcon_mcp.readers.edit import edit_hdevelop_code as edit_source
from halcon_mcp.readers.source import parse_source
from halcon_mcp.runtime.tools import (
    RuntimeToolContext,
    validate_hdevelop,
)
from halcon_mcp.runtime.tools import (
    edit_hdevelop_code as edit_tool,
)
from halcon_mcp.writers.create import create_hdevelop_source


@pytest.fixture(autouse=True)
def _fake_halcon_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "halcon"
    root.mkdir()
    (root / "version.txt").write_text("25.05.2.0\n", encoding="utf-8")
    monkeypatch.setenv("HALCONROOT", str(root))


def _definition(name: str, code: str = "Result := 1", **fields: Any) -> dict[str, Any]:
    return {"name": name, "code": code, **fields}


def test_create_single_procedure_hdpl_has_native_library_marker(tmp_path: Path) -> None:
    path = tmp_path / "arbitrary-name.hdpl"
    result = create_hdevelop_source(
        str(path), None, procedures=[_definition("Calculate", "Result := 42")],
        dry_run=False,
    )

    assert result["ok"] is True
    assert result["created"] is True
    assert result["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    document = parse_source(path.read_bytes())
    assert [child.tag for child in document.root] == ["library", "procedure"]
    library = document.root.find("library")
    assert library is not None
    assert not library.attrib and len(library) == 0 and not (library.text or "").strip()
    assert document.procedures[0].name == "Calculate"


def test_create_multiple_procedures_roundtrips_interface_visibility_docs_unicode(
    tmp_path: Path,
) -> None:
    path = tmp_path / "unicode-library.hdpl"
    documentation = {
        "fields": [{"field": "short", "language": "zh", "text": "计算结果"}],
        "parameters": [{"name": "A", "fields": [{"field": "description", "text": "输入值"}]}],
    }
    result = create_hdevelop_source(
        str(path), None,
        procedures=[
            _definition(
                "SumValues", "* 累加输入\nSum := A + B",
                parameters=[
                    {"name": "A", "base_type": "ctrl", "direction": "in", "dimension": 0},
                    {"name": "B", "base_type": "ctrl", "direction": "in", "dimension": 0},
                    {"name": "Sum", "base_type": "ctrl", "direction": "out", "dimension": 0},
                ],
                documentation=documentation,
            ),
            _definition(
                "PrivateHelper", "* 私有帮助过程\nValue := '中文'",
                visibility="private", documentation="内部辅助逻辑",
            ),
        ],
        dry_run=False,
    )

    assert result["ok"] is True
    assert result["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert len(result["procedures"]) == 2
    read = read_code(str(path), detail="full", format="json")
    assert read["ok"] is True
    assert [item["name"] for item in read["procedures"]] == ["SumValues", "PrivateHelper"]
    first, second = read["procedures"]
    assert first["parameters"][0]["name"] == "A"
    assert first["documentation"]["fields"][0]["text"] == "计算结果"
    assert first["documentation"]["parameters"][0]["name"] == "A"
    assert second["visibility"] == "private"
    assert second["documentation"]["fields"][0]["text"] == "内部辅助逻辑"
    assert "中文" in path.read_text(encoding="utf-8")
    assert any("累加输入" in item["text"] for item in read["lines"])


def test_create_hdpl_dry_run_preview_and_compact_commit(tmp_path: Path) -> None:
    context = RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    path = tmp_path / "preview.hdpl"
    procedures = [_definition("First", "Value := 1"), _definition("Second", "Value := 2")]

    preview = edit_tool(
        context, str(path), mode="create", procedures=procedures, dry_run=True,
    )
    assert preview["ok"] is True
    assert not path.exists()
    assert [item["name"] for item in preview["preview"]["procedures"]] == ["First", "Second"]
    assert preview["preview"]["procedures"][0]["code"] == "Value := 1"
    assert preview["preview"]["procedures"][0]["body_lines"] == 1

    committed = edit_tool(
        context, str(path), mode="create", procedures=procedures, dry_run=False,
    )
    assert committed["ok"] is True
    assert committed["created"] is True
    assert committed["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert "preview" not in committed


@pytest.mark.parametrize(
    ("suffix", "code", "procedure", "parameters", "procedures", "expected"),
    [
        (".hdpl", None, None, None, [], "invalid_argument"),
        (".hdpl", None, None, None, [_definition("Empty", "  \n")], "invalid_source"),
        (
            ".hdpl", None, None, None,
            [_definition("Duplicate"), _definition("Duplicate")], "invalid_source",
        ),
        (".hdpl", None, None, None, [_definition("main")], "invalid_source"),
        (".hdpl", None, None, None, [_definition("bad-name")], "invalid_source"),
        (
            ".hdpl", None, None, None,
            [{"name": "A", "code": "Value := 1", "unexpected": True}], "invalid_argument",
        ),
        (".hdpl", "Value := 1", None, None, [_definition("A")], "invalid_argument"),
        (".hdev", None, None, None, [_definition("A")], "invalid_argument"),
        (".hdpl", "Value := 1", None, None, None, "invalid_argument"),
        (".hdpl", None, "Proc", None, [_definition("A")], "invalid_argument"),
        (".hdpl", None, None, [{"name": "A"}], [_definition("A")], "invalid_argument"),
        (".hdvp", None, None, None, [_definition("A")], "invalid_argument"),
        (".hdvp", "Value := 1", "main", None, None, "invalid_source"),
        (".hdpl", None, None, None, None, "invalid_argument"),
        (".hdev", None, None, None, None, "invalid_argument"),
        (".hdev", 123, None, None, None, "invalid_argument"),
        (".hdev", "", None, None, None, "invalid_source"),
        (".hdpl", None, None, None, [_definition("Malformed", "Value := (1")], "invalid_source"),
        (".hdpl", None, None, None, [_definition("Incomplete", "Value := 1 +")], "invalid_source"),
        (
            ".hdpl", None, None, None,
            [_definition("BadInterface", parameters=[{"name": "A", "unknown": True}])],
            "invalid_argument",
        ),
        (".hdpl", None, None, None, [_definition("A", "x" * (4 * 1024 * 1024 + 1))], "source_too_large"),
        (".txt", None, None, None, [_definition("A")], "invalid_argument"),
    ],
)
def test_create_rejects_invalid_hdpl_inputs(
    tmp_path: Path,
    suffix: str,
    code: Any,
    procedure: str | None,
    parameters: list[dict[str, Any]] | None,
    procedures: list[dict[str, Any]] | None,
    expected: str,
) -> None:
    result = create_hdevelop_source(
        str(tmp_path / f"invalid{suffix}"), code,
        procedure=procedure, parameters=parameters, procedures=procedures, dry_run=True,
    )

    assert result["ok"] is False
    assert result["error"]["code"] == expected


def test_hdpl_validator_success_and_failure_scope(tmp_path: Path) -> None:
    path = tmp_path / "checked.hdpl"
    procedures = [_definition("Visible", "Value := 1")]
    success = create_hdevelop_source(
        str(path), None, procedures=procedures,
        validator=lambda _candidate: {"ok": True, "status": "PASS"},
    )
    assert success["ok"] is True
    assert success["validation"]["scope"] == "library_import_only"
    assert success["validation"]["body_verified"] is False

    failed_path = tmp_path / "rejected.hdpl"
    failure = create_hdevelop_source(
        str(failed_path), None, procedures=procedures,
        validator=lambda _candidate: {"ok": False, "status": "FAIL"},
    )
    assert failure["ok"] is False
    assert failure["error"]["code"] == "validation_failed"
    assert failure["validation"]["scope"] == "library_import_only"
    assert failure["validation"]["body_verified"] is False
    assert not failed_path.exists()


def test_old_hdev_and_hdvp_creation_remains_available(tmp_path: Path) -> None:
    hdev = create_hdevelop_source(str(tmp_path / "entry.hdev"), "Count := 1", dry_run=False)
    hdvp = create_hdevelop_source(
        str(tmp_path / "ExternalProc.hdvp"), "Result := Input",
        procedure="ExternalProc",
        parameters=[
            {"name": "Input", "base_type": "ctrl", "direction": "in", "dimension": 0},
            {"name": "Result", "base_type": "ctrl", "direction": "out", "dimension": 0},
        ],
        dry_run=False,
    )

    assert hdev["ok"] and hdev["created"]
    assert hdvp["ok"] and hdvp["created"]
    assert parse_source((tmp_path / "entry.hdev").read_bytes()).procedures[0].name == "main"
    assert parse_source((tmp_path / "ExternalProc.hdvp").read_bytes()).procedures[0].name == "ExternalProc"


def test_create_edit_validate_body_workflow(tmp_path: Path) -> None:
    path = tmp_path / "workflow.hdpl"
    created = create_hdevelop_source(
        str(path), None, procedures=[_definition("Existing", "Value := 1")],
    )
    assert created["ok"] is True

    read = read_code(str(path), detail="full", format="json")
    assert read["ok"] is True
    edited = edit_source(
        str(path), read["file_sha256"],
        [
            {"operation": "update_procedure", "procedure": "Existing", "code": "Value := 2"},
            {"operation": "create_procedure", "procedure": "Added", "code": "Value := 3"},
        ],
    )
    assert edited["ok"] is True
    assert edited["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    after = read_code(str(path), detail="full", format="json")
    assert [item["name"] for item in after["procedures"]] == ["Existing", "Added"]
    assert [item["text"] for item in after["lines"] if item["procedure"] == "Existing"] == ["Value := 2"]

    class _Controller:
        request = None

        def validate(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            self.request = request
            return {"ok": True, "status": "PASS", "validation_level": request.validation_level}

    controller = _Controller()
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    context = RuntimeToolContext(controller=controller, runs_dir=runs_dir)
    validation = validate_hdevelop(
        context, str(path), procedure="Existing", validation_level="body",
        expected_sha256=edited["file_sha256"], detail="full",
    )
    assert validation["ok"] is True
    assert controller.request.validation_level == "body"
    assert controller.request.expected_sha256 == edited["file_sha256"]
