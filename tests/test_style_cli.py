import csv
import hashlib
import io
import json
import os
import re
import shutil
import xml.etree.ElementTree as ET
from itertools import permutations
from pathlib import Path

import pytest

from halcon_mcp.cli.main import main
from halcon_mcp.style import scan

DEFAULT = Path(__file__).parents[1] / "src/halcon_mcp/assets/style/default"


@pytest.fixture(autouse=True)
def isolate_project_root(tmp_path: Path) -> None:
    # 临时项目独立于宿主用户目录可能存在的 Git 根。
    (tmp_path / ".git").mkdir(exist_ok=True)


def source(*names: str, library: bool = False, locked: bool = False) -> bytes:
    root = ET.Element("hdevelop", {"file_version": "1.2", "halcon_version": "25.05.2.0"})
    if library:
        ET.SubElement(root, "library")
    for name in names:
        procedure = ET.SubElement(root, "procedure", {"name": name})
        interface = ET.SubElement(procedure, "interface")
        for tag, variable, base_type in (
            ("io", "Image", "iconic"), ("oo", "Result", "iconic"),
            ("ic", "Threshold", "ctrl"), ("oc", "Count", "ctrl"),
        ):
            group = ET.SubElement(interface, tag)
            ET.SubElement(group, "par", {
                "name": variable, "base_type": base_type, "dimension": "0",
            })
        body = ET.SubElement(procedure, "body")
        ET.SubElement(body, "c").text = "* style sample"
        if locked:
            ET.SubElement(body, "xb").text = "protected-payload"
        else:
            ET.SubElement(body, "l").text = "for Index := 1 to 3 by 1"
            ET.SubElement(body, "l").text = "tuple_length (Tuple, Count)"
            ET.SubElement(body, "l").text = "dev_display (Image)"
            ET.SubElement(body, "l").text = "endfor"
            ET.SubElement(body, "l").text = "write_string (Handle, 'SECRET_BODY_MARKER')"
        documentation = ET.SubElement(procedure, "docu", {"id": name})
        ET.SubElement(documentation, "parameters")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def source_lines(*lines: str) -> bytes:
    root = ET.fromstring(source("main"))
    body = root.find("procedure/body")
    assert body is not None
    body.clear()
    for text in lines:
        ET.SubElement(body, "c" if not text.strip() or text.lstrip().startswith("*") else "l").text = text
    return ET.tostring(root, encoding="utf-8")


def call(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = main(args)
    result = capsys.readouterr()
    return code, result.out, result.err


def test_style_scan_file_and_stable_json_without_source(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "样例 文件.hdev"
    file.write_bytes(source("Main"))
    code, output, _ = call(["style", "scan", str(file)], capsys)
    report = json.loads(output)
    assert code == 0
    assert set(report) == {
        "schema_version", "root", "totals", "heuristic", "enforced_files", "skipped_exempt",
        "skipped", "checks", "scan_verdict", "policy_source", "forbidden_operators", "compact", "r02",
    }
    assert report["schema_version"] == 3
    assert report["r02"]["rules"]["indent_width"]["reason"] == "no_profile"
    assert report["heuristic"] is True
    entry = report["enforced_files"][0]
    assert set(entry) == {
        "relative_path", "sha256", "role_hint", "status", "reason", "procedures",
        "proc_prefixes_top", "var_prefixes_top", "checks",
    }
    procedure = entry["procedures"][0]
    assert procedure["interface_counts"] == {
        "iconic_in": 1, "iconic_out": 1, "ctrl_in": 1, "ctrl_out": 1,
    }
    assert (procedure["for_count"], procedure["max_for_depth"], procedure["comments"]) == (1, 1, 1)
    assert procedure["dev_ops"] == ["dev_display"]
    assert procedure["tuple_ops"] == ["tuple_length"]
    assert report["enforced_files"] == json.loads(output)["enforced_files"]
    assert "SECRET_BODY_MARKER" not in output
    assert "write_string" not in output
    assert entry["sha256"] == hashlib.sha256(file.read_bytes()).hexdigest()


def test_style_scan_directory_hdpl_skips_and_max_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".git").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir()
    (tmp_path / ".git" / "hidden.hdev").write_bytes(source("Hidden"))
    (tmp_path / "tmp" / "temporary.hdvp").write_bytes(source("Temporary"))
    (tmp_path / "a.hdev").write_bytes(source("Main"))
    (tmp_path / "b.hdpl").write_bytes(source("First", "Second", library=True))
    code, output, _ = call(["style", "scan", str(tmp_path), "--format", "json"], capsys)
    report = json.loads(output)
    assert code == 0
    assert [item["relative_path"] for item in report["enforced_files"]] == ["a.hdev", "b.hdpl"]
    assert report["enforced_files"][1]["role_hint"] == "library"
    assert [item["name"] for item in report["enforced_files"][1]["procedures"]] == ["First", "Second"]
    code, table, _ = call(["style", "scan", str(tmp_path / "b.hdpl"), "--format", "table"], capsys)
    assert code == 0
    lines = table.splitlines()
    procedure_column = lines[0].split("\t").index("procedure")
    table_names = {
        line.split("\t")[procedure_column] for line in lines[1:]
        if len(line.split("\t")) == len(lines[0].split("\t"))
    }
    assert table_names == {"First", "Second"}

    code, output, _ = call([
        "style", "scan", str(tmp_path), "--include-skipped-dirs", "--max-files", "2",
    ], capsys)
    report = json.loads(output)
    assert code == 2
    assert len(report["enforced_files"]) == 3
    assert report["totals"]["skipped"] == 1
    assert report["skipped_exempt"] == [
        {"relative_path": "tmp/temporary.hdvp", "reason": "exempt_directory"},
    ]
    assert all(item["reason"] == "max_files" for item in report["enforced_files"] if item["status"] == "skipped")


def test_style_scan_parse_and_protection_skips(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "bad.hdev").write_text("<hdevelop>", encoding="utf-8")
    (tmp_path / "locked.hdev").write_bytes(source("Locked", locked=True))
    unsupported_root = ET.fromstring(source("Locked", library=True, locked=True))
    plain_root = ET.fromstring(source("Plain"))
    plain_procedure = plain_root.find("procedure")
    assert plain_procedure is not None
    unsupported_root.append(plain_procedure)
    (tmp_path / "mixed.hdpl").write_bytes(ET.tostring(unsupported_root, encoding="utf-8"))
    (tmp_path / "good.hdev").write_bytes(source("Main"))
    code, output, _ = call(["style", "scan", str(tmp_path)], capsys)
    report = json.loads(output)
    assert code == 2
    statuses = {item["relative_path"]: item for item in report["enforced_files"]}
    assert statuses["bad.hdev"]["status"] == "error"
    assert statuses["bad.hdev"]["reason"] == "parse_error"
    assert statuses["locked.hdev"]["reason"] == "password_required"
    assert statuses["mixed.hdpl"]["reason"] == "unsupported_protection_layout"
    assert {item["reason"] for item in report["skipped"]} == {
        "parse_error", "password_required", "unsupported_protection_layout",
    }
    assert report["totals"]["skipped"] == len(report["skipped"])
    assert report["totals"]["error"] == 1


def test_style_scan_arguments_and_table(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source("Main"))
    assert call(["style", "scan", str(file), "--max-files", "0"], capsys)[0] == 3
    assert call(["style", "scan", str(file), "--format", "invalid"], capsys)[0] == 3
    code, output, _ = call(["style", "scan", str(file), "--format", "table", "--no-compact"], capsys)
    assert code == 0
    assert "interface_counts" in output
    assert "SECRET_BODY_MARKER" not in output
    code, output, _ = call(["style", "scan", str(file), "--no-compact"], capsys)
    report = json.loads(output)
    assert code == 0 and report["compact"] is False
    assert "Image" in report["enforced_files"][0]["procedures"][0]["variables"]


def make_profile(root: Path, name: str = "default", *, windows_path: bool = False) -> Path:
    profile = root / name
    (profile / "standards").mkdir(parents=True)
    files = {
        "HALCON_CODING_STANDARDS.md": "# 编码规范\n",
        "standards/algorithm.md": "算法规范\n",
        "examples.md": "示例\n",
    }
    hashes = {}
    for relative, content in files.items():
        target = profile / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        target.write_bytes(raw)
        key = relative.replace("/", "\\") if windows_path and relative.startswith("standards/") else relative
        hashes[key] = hashlib.sha256(raw).hexdigest()
    (profile / "metadata.json").write_text(json.dumps({
        "schema_version": 1, "name": name, "version": "1", "updated_at": "2026-11-30T01:00:00+08:00",
        "source_summary": "builtin 默认", "files": hashes,
    }, ensure_ascii=False), encoding="utf-8")
    return profile


def test_style_list_empty_profiles_sorting_and_env(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    style_home = tmp_path / "style library with spaces"
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(style_home))
    code, output, error = call(["style", "list", "--format", "json"], capsys)
    assert code == 0 and [item["name"] for item in json.loads(output)] == ["engineering"]
    assert json.loads(output)[0]["builtin"] is True
    assert not error
    style_home.mkdir()
    make_profile(style_home, "zeta")
    make_profile(style_home, "alpha")
    code, output, _ = call(["style", "list", "--format", "json"], capsys)
    profiles = json.loads(output)
    assert code == 0
    assert [profile["name"] for profile in profiles] == ["alpha", "engineering", "zeta"]
    assert set(profiles[0]) == {
        "name", "version", "updated_at", "source_summary", "path", "builtin", "inherits",
    }
    assert profiles[0]["inherits"] == ["engineering"]
    assert call(["style", "list"], capsys)[1].splitlines()[0].startswith("name\tversion")


def test_style_use_copy_backup_and_slug_validation(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    style_home = tmp_path / "global style"
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(style_home))
    make_profile(style_home, windows_path=True)
    destination_root = tmp_path / "destination with spaces"
    code, output, error = call(["style", "use", "default", "--dest", str(destination_root)], capsys)
    assert code == 0 and str(destination_root / "halcon-mcp") in output
    assert not error
    installed = destination_root / "halcon-mcp"
    assert (installed / "standards" / "algorithm.md").is_file()
    assert call(["style", "use", "default", "--dest", str(destination_root)], capsys)[0] == 3
    (installed / "keep.txt").write_text("backup", encoding="utf-8")
    assert call(["style", "use", "default", "--dest", str(destination_root), "--force"], capsys)[0] == 0
    assert (destination_root / "halcon-mcp.bak" / "keep.txt").read_text(encoding="utf-8") == "backup"
    assert call(["style", "use", "../default", "--dest", str(tmp_path)], capsys)[0] == 3
    assert call(["style", "use", "C:\\absolute", "--dest", str(tmp_path)], capsys)[0] == 3


def test_style_use_bad_hash_leaves_destination_unchanged(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    style_home = tmp_path / "styles"
    profile = make_profile(style_home)
    metadata_path = profile / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["files"]["examples.md"] = "0" * 64
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(style_home))
    destination = tmp_path / "destination" / "halcon-mcp"
    destination.mkdir(parents=True)
    marker = destination / "keep.txt"
    marker.write_text("unchanged", encoding="utf-8")
    code, _, error = call(["style", "use", "default", "--dest", str(destination.parent), "--force"], capsys)
    assert code == 3 and "SHA-256" in error
    assert marker.read_text(encoding="utf-8") == "unchanged"
    assert not destination.with_name("halcon-mcp.bak").exists()


@pytest.mark.parametrize("unsafe", ("../outside.md", "C:\\outside.md", "standards//empty.md"))
def test_style_use_rejects_unsafe_metadata_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, unsafe: str,
) -> None:
    style_home = tmp_path / "styles"
    profile = make_profile(style_home)
    metadata_path = profile / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["files"][unsafe] = "0" * 64
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(style_home))
    destination = tmp_path / "destination"
    code, _, error = call(["style", "use", "default", "--dest", str(destination)], capsys)
    assert code == 3 and "路径" in error
    assert not (destination / "halcon-mcp").exists()


def test_style_use_requires_files_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    profile = make_profile(tmp_path / "styles")
    (profile / "metadata.json").write_text('{"schema_version": 1}', encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(profile.parent))
    code, _, error = call(["style", "use", "default", "--dest", str(tmp_path)], capsys)
    assert code == 3 and "files" in error


@pytest.mark.parametrize(("body", "expected"), [
    (("try", "Status := 1", "catch (Exception)", "Status := 0", "endtry"), True),
    (("try", "catch (Error)", "Message := 'Error'", "endtry"), True),
    (("try", "catch (Error)", "Diagnostic := Error", "endtry"), False),
    (("try", "catch (Error)", "throw (Error)", "endtry"), False),
    (("try", "catch (Error)", "write_string (Log, 'failed')", "endtry"), True),
    (("try", "catch (Error)", "throw ('failed')", "endtry"), True),
    (("try", "catch (Error)", "Error := []", "Diagnostic := Error", "endtry"), True),
    (("try", "catch (Error)", "Diagnostic := Error", "Error := []", "endtry"), False),
    (("try", "catch (Error)", "write_string (Log, Error)", "endtry"), False),
    (("* catch (Error)", "Status := 0"), False),
    (("try", "catch (Error)", "try", "Status := 0", "catch (Inner)",
      "throw (Inner)", "endtry", "Diagnostic := Error", "endtry"), False),
])
def test_scan_ignored_catch(tmp_path: Path, body: tuple[str, ...], expected: bool) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines(*body))
    checks = scan(file)["checks"]
    assert bool([check for check in checks if check["rule_id"] == "R07.2"]) is expected
    if expected:
        check = next(check for check in checks if check["rule_id"] == "R07.2")
        assert check["location"].startswith("main.hdev:main:")
        assert check["source"] == "HALCON_CODING_STANDARDS.md"
        assert check["severity"] == "hard" and check["confidence"] == "high"


@pytest.mark.parametrize(("body", "expected"), [
    (("count_obj (Regions, NgCount)", "Check := NgCount >= 0"), True),
    (("tuple_length (Results, Count)", "assert (0 <= Count)"), True),
    (("Check := 1 = 1",), True),
    (("count_obj (Ng, NgCount)", "count_obj (Ok, OkCount)",
      "TotalCount := NgCount + OkCount", "Check := TotalCount = NgCount + OkCount"), True),
    (("count_obj (Regions, NgCount)", "Check := NgCount = 2"), False),
    (("count_obj (Regions, NgCount)", "Check := NgCount >= 1"), False),
    (("Check := 1 = 2",), False),
    (("* Check := 1 = 1", "Message := 'assert (1 = 1)'"), False),
    (("count_obj (Regions, NgCount)", "NgCount := -1", "Check := NgCount >= 0"), False),
    (("TotalCount := NgCount + OkCount", "Check := TotalCount = GoldenCount"), False),
    (("Total := Width + Height", "Check := Total = Width + Height"), False),
    (("count_obj (Regions, NgCount)", "adjust (NgCount)", "Check := NgCount >= 0"), False),
])
def test_scan_assertion_discrimination(tmp_path: Path, body: tuple[str, ...], expected: bool) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("* @halcon:acceptance Check", *body))
    checks = [check for check in scan(file)["checks"] if check["rule_id"] == "E02"]
    assert bool(checks) is expected
    assert all(check["severity"] == "hard" for check in checks)


@pytest.mark.parametrize(("create", "release"), [
    ("read_ocr_class_mlp ('model', Handle)", "clear_ocr_class_mlp (Handle)"),
    ("read_ocr_class_cnn ('model', Handle)", "clear_ocr_class_cnn (Handle)"),
    ("create_shape_model (Image, 1, 0, 1, 0.1, 'auto', 'use_polarity', 30, 10, Handle)",
     "clear_shape_model (Handle)"),
    ("open_file ('log', 'output', Handle)", "close_file (Handle)"),
    ("open_window (0, 0, 100, 100, 0, 'visible', '', Handle)", "close_window (Handle)"),
    ("gen_measure_rectangle2 (10, 10, 0, 5, 2, 100, 100, 'nearest_neighbor', Handle)",
     "close_measure (Handle)"),
])
def test_scan_resource_pairing(tmp_path: Path, create: str, release: str) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines(create))
    report = scan(file)
    assert report["scan_verdict"] == "PASS"
    assert [(check["rule_id"], check["severity"]) for check in report["checks"]] == [("E01", "advisory")]
    file.write_bytes(source_lines(create, release))
    assert not scan(file)["checks"]
    file.write_bytes(source_lines(release, create))
    assert scan(file)["checks"][0]["rule_id"] == "E01"


@pytest.mark.parametrize(("compose", "paint", "expected"), [
    ("compose3 (X, X, X, Y)", "paint_region (Region, Y, Y, [255,0,0], 'fill')", True),
    ("compose3 (X, X, X, Y)", "paint_region (Region, Y, Y, 255, 'fill')", True),
    ("compose3 (Red, Green, Blue, Y)", "paint_region (Region, Y, Y, 255, 'fill')", False),
    ("compose3 (X, X, X, Y)", "paint_region (Region, Y, Z, 255, 'fill')", False),
])
def test_scan_same_source_image_advisory(
    tmp_path: Path, compose: str, paint: str, expected: bool,
) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines(compose, paint))
    report = scan(file)
    assert report["scan_verdict"] == "PASS"
    checks = [check for check in report["checks"] if check["rule_id"] == "A-IMAGE"]
    assert bool(checks) is expected
    assert all(check["severity"] == "advisory" for check in checks)


def test_scan_forbidden_operators_and_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("dev_display (Image)"))
    args = ["style", "scan", str(file), "--forbid-operator", "dev_display"]
    code, output, _ = call(args, capsys)
    report = json.loads(output)
    assert code == 1 and report["scan_verdict"] == "FAIL"
    assert report["checks"][0]["rule_id"] == "R-OP"
    file.write_bytes(source_lines("* dev_display (Image)", "Text := 'dev_display (Image)'"))
    assert call(args, capsys)[0] == 0
    assert call([*args, "--forbid-operator", "../unsafe"], capsys)[0] == 3
    file.write_bytes(source_lines("try", "catch (Error)", "Status := 0", "endtry"))
    (tmp_path / "bad.hdev").write_text("<hdevelop>", encoding="utf-8")
    code, output, _ = call(["style", "scan", str(tmp_path)], capsys)
    assert code == 1 and json.loads(output)["skipped"]


@pytest.mark.parametrize("relative", [
    "probe/a.hdev", "tmp/a.hdev", "experiments/a.hdev", "logs/a.hdev",
    "probe_a.hdev", "diag_a.hdev", "test_a.hdev", "marked.hdev",
])
def test_scan_exempt_scope(tmp_path: Path, relative: str) -> None:
    file = tmp_path / relative
    file.parent.mkdir(parents=True, exist_ok=True)
    body = ["* @halcon:probe"] if relative == "marked.hdev" else []
    file.write_bytes(source_lines(*body, "try", "catch (Error)", "Status := 0", "endtry"))
    (tmp_path / "main.hdev").write_bytes(source_lines("Count := 1"))
    report = scan(tmp_path)
    assert report["scan_verdict"] == "PASS" and not report["checks"]
    assert [item["relative_path"] for item in report["enforced_files"]] == ["main.hdev"]
    assert report["skipped_exempt"][0]["relative_path"] == relative
    assert not report["skipped"]
    if relative.startswith("probe/"):
        assert scan(file)["skipped_exempt"][0]["reason"] == "exempt_directory"


def set_metadata(profile: Path, **changes: object) -> None:
    path = profile / "metadata.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata.update(changes)
    path.write_text(json.dumps(metadata), encoding="utf-8")


def test_profile_inheritance_composition_hashes_and_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = tmp_path / "library"
    parent = make_profile(library, "parent")
    child = make_profile(library, "child")
    set_metadata(parent, schema_version=2, inherits=["engineering"], forbidden_operators=["dev_display"])
    set_metadata(child, schema_version=2, inherits=["parent", "engineering"])
    # 用户同名目录不会替换包内基线。
    make_profile(library, "engineering")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(library))
    project = tmp_path / "project"
    assert call(["style", "use", "child", "--dest", str(project)], capsys)[0] == 0
    installed = project / "halcon-mcp"
    metadata = json.loads((installed / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["schema_version"] == 2
    assert metadata["inherits"] == ["engineering", "parent"]
    assert [item["name"] for item in metadata["composition"]] == ["engineering", "parent", "child"]
    assert "E03 证据可复算" in (installed / "inherited/engineering/HALCON_CODING_STANDARDS.md").read_text(encoding="utf-8")
    assert metadata["forbidden_operators"] == ["dev_display"]
    for relative, digest in metadata["files"].items():
        assert hashlib.sha256((installed / relative).read_bytes()).hexdigest() == digest
    assert metadata["composition"][-1]["main_sha256"] == hashlib.sha256(
        (child / "HALCON_CODING_STANDARDS.md").read_bytes()
    ).hexdigest()
    assert "inherited/engineering/HALCON_CODING_STANDARDS.md" in (
        installed / "HALCON_CODING_STANDARDS.md"
    ).read_text(encoding="utf-8")
    file = project / "main.hdev"
    file.write_bytes(source_lines("dev_display (Image)"))
    code, output, _ = call(["style", "scan", str(project)], capsys)
    assert code == 1
    assert json.loads(output)["policy_source"]["path"] == str(installed / "metadata.json")
    (installed / "inherited/parent/examples.md").write_text("tampered", encoding="utf-8")
    assert call(["style", "scan", str(project)], capsys)[0] == 3


@pytest.mark.parametrize("inherits", [["missing"], ["../bad"], "engineering", ["child"]])
def test_profile_inheritance_errors_preserve_destination(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
    inherits: object,
) -> None:
    library = tmp_path / "library"
    child = make_profile(library, "child")
    set_metadata(child, schema_version=2, inherits=inherits)
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(library))
    destination = tmp_path / "project/halcon-mcp"
    destination.mkdir(parents=True)
    marker = destination / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    assert call(["style", "use", "child", "--dest", str(destination.parent), "--force"], capsys)[0] == 3
    assert marker.read_text(encoding="utf-8") == "keep"
    assert not destination.with_name("halcon-mcp.bak").exists()


@pytest.mark.parametrize(("body", "severity"), [
    (("ValidationEnabled := 1 = 1",), "advisory"),
    (("Check := 1 = 1",), "advisory"),
    (("* @halcon:acceptance Check", "Check := 1 = 1"), "hard"),
    (("assert (1 = 1)",), "hard"),
    (("try", "catch (Error)", "if (1 = 1)", "throw (Error)", "endif", "endtry"), None),
    (("* @halcon:acceptance Other", "Check := 1 = 1"), "advisory"),
])
def test_scan_requires_declared_acceptance_for_hard_failure(
    tmp_path: Path, body: tuple[str, ...], severity: str | None,
) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines(*body))
    report = scan(file)
    checks = [check for check in report["checks"] if check["rule_id"] == "E02"]
    assert [check["severity"] for check in checks] == ([severity] if severity else [])
    assert report["scan_verdict"] == ("FAIL" if severity == "hard" else "PASS")


@pytest.mark.parametrize(("setup", "condition"), [
    (("NgCount := 0",), "NgCount >= 0"),
    (("NgCount := 3",), "0 <= NgCount"),
    (("count_obj (Regions, NgCount)",), "NgCount >= 0"),
    (("tuple_length (Results, NgCount)",), "NgCount >= 0"),
    ((), "1 = 1"),
    (("count_obj (Ng, NgCount)", "count_obj (Ok, OkCount)",
      "TotalCount := NgCount + OkCount"), "TotalCount = NgCount + OkCount"),
])
@pytest.mark.parametrize("declaration", ["none", "comment", "assert"])
def test_scan_tautological_branch_acceptance(
    tmp_path: Path, setup: tuple[str, ...], condition: str, declaration: str,
) -> None:
    file = tmp_path / "main.hdev"
    prefix = ["* @halcon:acceptance AssertPassed"] if declaration == "comment" else []
    suffix = ["assert (AssertPassed)"] if declaration == "assert" else []
    body = [*prefix, *setup, f"if ({condition})", "    AssertPassed := 1", "endif", *suffix]
    file.write_bytes(source_lines(*body))
    report = scan(file)
    checks = [check for check in report["checks"] if check["rule_id"] == "E02"]
    severity = "advisory" if declaration == "none" else "hard"
    assert [(check["severity"], check["body_line"]) for check in checks] == [
        (severity, len(prefix) + len(setup) + 1),
    ]
    assert report["scan_verdict"] == ("FAIL" if severity == "hard" else "PASS")


@pytest.mark.parametrize(("body", "expected"), [
    (("NgCount := 0", "if (NgCount = -1)", "NgCount := -1",
      "elseif (NgCount >= 0)", "AssertPassed := 1", "endif"), True),
    (("count_obj (Regions, Count)", "if (Count > 0)", "Result := 1", "endif"), False),
    (("count_obj (Regions, Count)", "if (Count > 0)", "AssertPassed := 1", "endif"), False),
    (("NgCount := 0", "if (NgCount >= 0)", "Result := 1", "endif"), False),
    (("NgCount := -1", "if (NgCount >= 0)", "AssertPassed := 1", "endif"), False),
    (("count_obj (Regions, Count)", "Count := -1", "if (Count >= 0)",
      "AssertPassed := 1", "endif"), False),
    (("count_obj (Regions, Count)", "adjust (Count)", "if (Count >= 0)",
      "AssertPassed := 1", "endif"), False),
    (("if (1 = 1)", "if (Count > 0)", "AssertPassed := 1", "endif", "endif"), False),
    (("if (1 = 1)", "Result := 1", "else", "AssertPassed := 1", "endif"), False),
    (("NgCount := 0", "if (Count > 0)", "NgCount := 1", "endif",
      "if (NgCount >= 0)", "AssertPassed := 1", "endif"), False),
    (("* if (1 = 1)", "Message := 'AssertPassed := 1'"), False),
])
def test_scan_branch_conditions_keep_real_guards_and_other_outputs(
    tmp_path: Path, body: tuple[str, ...], expected: bool,
) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines(*body))
    checks = [check for check in scan(file)["checks"] if check["rule_id"] == "E02"]
    assert bool(checks) is expected
    assert all(check["severity"] == "advisory" for check in checks)


@pytest.mark.parametrize("project_marker", ["profile", "git"])
@pytest.mark.parametrize("directory", ["probe", "tmp", "experiments", "logs"])
def test_scan_deep_exemption_is_independent_of_entry(
    tmp_path: Path, project_marker: str, directory: str,
) -> None:
    if project_marker == "profile":
        make_profile(tmp_path, "halcon-mcp")
        set_metadata(tmp_path / "halcon-mcp", forbidden_operators=["dev_display"])
    else:
        (tmp_path / ".git").mkdir(exist_ok=True)
    file = tmp_path / directory / "nested/deeper/main.hdev"
    file.parent.mkdir(parents=True)
    file.write_bytes(source_lines("dev_display (Image)"))
    for entry in (tmp_path, file.parent, file):
        report = scan(entry, forbidden_operators=["dev_display"])
        assert not report["enforced_files"] and not report["checks"]
        assert len(report["skipped_exempt"]) == 1
        assert report["skipped_exempt"][0]["reason"] == "exempt_directory"


def test_profile_requires_all_copied_files_to_be_hashed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = tmp_path / "library"
    profile = make_profile(library)
    (profile / "untracked.md").write_text("额外规则", encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(library))
    code, _, error = call(["style", "use", "default", "--dest", str(tmp_path / "project")], capsys)
    assert code == 3 and "未覆盖完整" in error
    assert not (tmp_path / "project/halcon-mcp").exists()


def test_builtin_use_without_global_library(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(tmp_path / "absent"))
    assert call(["style", "use", "engineering", "--dest", str(tmp_path / "project")], capsys)[0] == 0
    metadata = json.loads((tmp_path / "project/halcon-mcp/metadata.json").read_text(encoding="utf-8"))
    assert metadata["inherits"] == [] and metadata["composition"][0]["name"] == "engineering"


def test_old_hdev_cli_remains_available(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "existing.hdev"
    file.write_bytes(source("main"))
    assert call(["hdev", "check", str(file), "--require-main", "--json"], capsys)[0] == 0


@pytest.fixture
def style_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    library = tmp_path / "library"
    shutil.copytree(DEFAULT, library / "default")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(library))
    return library


def confirm(profile: Path, **values: object) -> None:
    raw = json.dumps({"schema_version": 1, "confirmed": values}).encode()
    (profile / "r02.json").write_bytes(raw)
    files = json.loads((profile / "metadata.json").read_bytes())["files"]
    files["r02.json"] = hashlib.sha256(raw).hexdigest()
    set_metadata(profile, files=files, schema_version=2)


@pytest.fixture
def v6_file(style_library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    project = tmp_path / "project"
    assert call(["style", "use", "default", "--dest", str(project)], capsys)[0] == 0
    return project / "main.hdev"


@pytest.mark.parametrize(("name", "samples", "expected"), [
    ("default", False, 1), ("personal", False, 0), ("legacy", False, 0), ("default", True, 0),
])
def test_same_two_space_sample(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
    name: str, samples: bool, expected: int,
) -> None:
    if name != "default":
        profile = make_profile(style_library, name)
        if name == "personal":
            template = "templates_and_checklist.md"
            raw = (DEFAULT / template).read_bytes()
            (profile / template).write_bytes(raw)
            files = json.loads((profile / "metadata.json").read_bytes())["files"]
            files[template] = hashlib.sha256(raw).hexdigest()
            set_metadata(profile, files=files, template_source="default@6", inherits=["default"])
            confirm(profile, indent_width=2)
    project = tmp_path / "project"
    assert call(["style", "use", name, "--dest", str(project)], capsys)[0] == 0
    file = project / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    code, output, _ = call(["style", "scan", str(file), *(["--samples"] if samples else [])], capsys)
    assert before == {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    report = json.loads(output)
    assert code == expected and report["scan_verdict"] == ("FAIL" if expected else "PASS")
    assert report["r02"]["mode"] == ("samples" if samples else "project")
    rules = report["r02"]["rules"]
    rule = rules["indent_width"]
    assert (rule["profile"], rule["version"]) == (name, "6" if name == "default" else "1")
    assert rule["scope"] and rule["hard"] is bool(not samples and name != "legacy")
    assert rule["value"] == {"default": 4, "personal": 2, "legacy": None}[name]
    if name == "personal":
        assert rules["call_space"]["source"] == "halcon-mcp/inherited/default/r02.json"
        assert rules["call_space"]["version"] == "6"
    if name == "legacy":
        assert rule["reason"] == "undeclared"
    else:
        assert rule["source"] == "halcon-mcp/r02.json"
    typography = report["enforced_files"][0]["procedures"][0]["typography"]
    assert typography["indent"]["distribution"] == {"0": 2, "2": 1}
    assert typography["indent"]["total"] == 3
    assert typography["indent"]["passed"] == (
        None if samples or name == "legacy" else 3 if name == "personal" else 2
    )
    issues = [item for item in report["checks"] if item["rule_id"] == "R02-INDENT"]
    if expected or name == "legacy":
        assert len(issues) == 1
        issue = issues[0]
        assert issue["location"] == "main.hdev:main:2"
        assert issue["version"] == rule["version"] and issue["source"] == rule["source"]
        assert issue["severity"] == ("hard" if expected else "advisory")
        assert issue["verdict"] == ("FAIL" if expected else "REVIEW")
    else:
        assert not issues


@pytest.mark.parametrize(("lines", "expected"), [
    (("if (Ok)", "Value := 1", "endif"), {"INDENT": [2]}),
    (("for I := 0 to 2 by 1", "    A := 1", "    endfor"), {"INDENT": [3]}),
    (("if (Ready)", "    elseif (Ok)", "    else", "endif"), {"INDENT": [2, 3]}),
    (("while (Ok)", "\tA := 1", "\t* test", "endwhile"), {"INDENT": [2, 3]}),
    (("if (Ok)", "    while (Ready)", "    A := 1", "    endwhile", "endif"), {"INDENT": [3]}),
    (("if (Ready)", "    if (Ok)", "        * 中文", "    endif", "else", "endif"), {}),
    (("switch (Mode)", "    case 1:", "        Value := 1", "    default:", "        Value := 0",
      "endswitch", "repeat", "    Value := Value + 1", "until (Value > 1)"), {}),
    (("switch(Mode)", "    case 1:", "    Value := 1", "endswitch"), {"CALL-SPACE": [1], "INDENT": [3]}),
    (("if (Ok)", "    * 写入结果", "    A := 1", "endif", "  * 说明"), {"INDENT": [5]}),
    (("threshold(Image,Region,0,100)",), {"CALL-SPACE": [1], "COMMA-SPACE": [1]}),
    (("if(Ready)", "elseif  (Other)", "endif"), {"CALL-SPACE": [1, 2]}),
    (("A := [1 , 2]", "A := [1,  2]", "A := [1,\t2]"), {"COMMA-SPACE": [1, 2, 3]}),
    (("A:=1", "B :=  2", "C  := 3"), {"ASSIGN-SPACE": [1, 2, 3]}),
    (("*text", "*  text", "*\ttext"), {"COMMENT-FORMAT": [1, 2, 3]}),
    (("* A:=B,c", "Text := 'A:=B,c'", 'Text := "x,y:=0"', r"Text := 'It\'s,a:=b'",
      "A := rad(90)", "threshold (Image, Region, 0, 100)", "A := [1, 2,]"), {}),
])
def test_r02_locations(
    v6_file: Path, capsys: pytest.CaptureFixture[str],
    lines: tuple[str, ...], expected: dict[str, list[int]],
) -> None:
    v6_file.write_bytes(source_lines(*lines))
    code, output, _ = call(["style", "scan", str(v6_file)], capsys)
    report = json.loads(output)
    assert code == int(bool(expected)) and report["scan_verdict"] == ("FAIL" if expected else "PASS")
    actual: dict[str, list[int]] = {}
    for check in report["checks"]:
        assert check["hard"] and check["severity"] == "hard" and check["verdict"] == "FAIL"
        assert check["source"] == "halcon-mcp/r02.json" and check["message"]
        assert check["location"] == f"main.hdev:main:{check['body_line']}"
        actual.setdefault(check["rule_id"].removeprefix("R02-"), []).append(check["body_line"])
    assert actual == expected


def test_r02_comment_nodes_and_missing_star(v6_file: Path) -> None:
    root = ET.fromstring(source_lines("", "   ", "*", "*   ", "*text", "* 正常注释"))
    v6_file.write_bytes(ET.tostring(root, encoding="utf-8"))
    report = scan(v6_file)
    proc = report["enforced_files"][0]["procedures"][0]
    for counts in (proc, proc["typography"]):
        assert [counts[k] for k in ("comment_lines", "blank_lines", "comments", "statement_lines")] == [6, 4, 2, 0]
    assert [(c["rule_id"], c["body_line"]) for c in report["checks"]] == [("R02-COMMENT-FORMAT", 5)]
    root.findall("procedure/body/c")[4].text = "正文"
    v6_file.write_bytes(ET.tostring(root, encoding="utf-8"))
    assert scan(v6_file)["checks"][0]["rule_id"] == "R02-COMMENT-FORMAT"


@pytest.mark.parametrize(("count", "separator", "expected"), [
    (9, None, []), (10, None, ["R02-LAYOUT", "R02-COMMENT"]),
    (11, None, ["R02-LAYOUT", "R02-COMMENT"]), (10, "", ["R02-COMMENT"]),
    (10, "*", ["R02-COMMENT"]), (10, "* 处理第二组", []),
    (20, "* 处理第二组", ["R02-LAYOUT", "R02-LAYOUT"]),
])
def test_review_only(
    v6_file: Path, capsys: pytest.CaptureFixture[str],
    count: int, separator: str | None, expected: list[str],
) -> None:
    lines = ["Value := 1"] * count
    if separator is not None:
        lines.insert(count // 2, separator)
    v6_file.write_bytes(source_lines(*lines))
    code, output, _ = call(["style", "scan", str(v6_file)], capsys)
    report = json.loads(output)
    assert code == 0 and report["scan_verdict"] == "PASS"
    assert [check["rule_id"] for check in report["checks"]] == expected
    for check in report["checks"]:
        assert not check["hard"] and check["severity"] == "advisory" and check["verdict"] == "REVIEW"
        assert check["body_line"] <= check["end_body_line"]
    if count == 20:
        assert [(c["body_line"], c["end_body_line"]) for c in report["checks"]] == [(1, 10), (12, 21)]


def test_sample_statistics_bounded_and_private(v6_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lines = ["call" + " " * n + "('SECRET_BODY_MARKER', A)" for n in range(12)]
    v6_file.write_bytes(source_lines(*lines, "Value:=1", "Value := [1,2, 3]"))
    args = ["style", "scan", str(v6_file)]
    for option in ("--compact", "--no-compact"):
        code, output, _ = call([*args, option, "--samples"], capsys)
        assert code == 0 and "SECRET_BODY_MARKER" not in output
        report = json.loads(output)
        proc = report["enforced_files"][0]["procedures"][0]
        assert ("variables" in proc) is (option == "--no-compact")
        metric = proc["typography"]["call"]
        assert metric["total"] == 12 and metric["passed"] is None
        assert len(metric["distribution"]) == 10 and metric["other"] == 2
        assert sum(metric["distribution"].values()) + metric["other"] == metric["total"]
        assert proc["typography"]["assign"]["distribution"] == {"0,0": 1, "1,1": 1}
        assert proc["typography"]["comma"]["distribution"] == {"0,1": 13, "0,0": 1}
    code, output, _ = call([*args, "--format", "table"], capsys)
    assert code == 1 and "R02-CALL-SPACE" in output and "SECRET_BODY_MARKER" not in output
    assert {"comments", "blank_lines", "comment_lines", "statement_lines", "typography"} <= set(
        output.splitlines()[0].split("\t"))
    code, output, _ = call([*args, "--format", "csv", "--no-compact"], capsys)
    assert code == 1 and "SECRET_BODY_MARKER" not in output
    row, = csv.DictReader(io.StringIO(output))
    assert row["schema_version"] == "3" and row["scan_verdict"] == "FAIL" and row["procedure"] == "main"
    assert json.loads(row["r02"])["version"] == "6"
    assert json.loads(row["checks"])[0]["location"] == "main.hdev:main:1"
    typography = json.loads(row["typography"])
    for key in ("call", "comma", "assign"):
        assert typography[key]["passed"] == {"call": 1, "comma": 13, "assign": 1}[key]


def test_samples_keep_other_checks_and_coverage(v6_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    v6_file.write_bytes(source_lines("A:=1"))
    (v6_file.parent / "bad.hdev").write_bytes(b"bad")
    (v6_file.parent / "probe_tmp.hdev").write_bytes(source("ignored"))
    args = ["style", "scan", str(v6_file.parent), "--samples"]
    code, output, _ = call(args, capsys)
    assert code == 2 and json.loads(output)["scan_verdict"] == "UNVERIFIED"
    v6_file.write_bytes(source_lines(
        "for I := 0 to 1 by 1", "dev_display(Image)", "endfor",
        "try", "catch (Error)", "Status := 0", "endtry",
        "tuple_find (Values, Target, Indices)", "MatchCount := |Indices|",
        "assert (1 = 1)", "open_file ('result', 'output', Handle)",
    ))
    code, output, _ = call([*args, "--forbid-operator", "dev_display"], capsys)
    report = json.loads(output)
    assert code == 1 and report["scan_verdict"] == "FAIL"
    assert report["totals"] == {"files": 3, "ok": 1, "skipped": 1, "exempt": 1, "error": 1, "procedures": 1}
    assert {c["rule_id"]: c["severity"] for c in report["checks"]} == {
        "R-OP": "hard", "E01": "advisory", "E02": "hard", "R07.2": "hard", "R09-TUPLE-FIND": "hard",
    }
    # R06 retains loop evidence for manual review, including a top-level loop.
    proc = report["enforced_files"][1]["procedures"][0]
    assert proc["for_count"] == proc["max_for_depth"] == 1
    assert proc["typography"]["call"]["distribution"]["0"] == 1


def test_ambiguous_depth_and_independent_checks(v6_file: Path) -> None:
    v6_file.write_bytes(source_lines("if (Ready)", "Value := 1", "endfor", "After := 2"))
    report = scan(v6_file)
    assert report["scan_verdict"] == "PASS" and report["checks"]
    assert all(c["rule_id"] == "R02-INDENT" and not c["hard"] and c["body_line"] <= 3
               for c in report["checks"])
    v6_file.write_bytes(source_lines("if (Ready)", "  Value:=1"))
    report = scan(v6_file)
    assert {c["rule_id"] for c in report["checks"] if c["hard"]} == {"R02-INDENT", "R02-ASSIGN-SPACE"}
    v6_file.write_bytes(source_lines(
        "if (Ready)", "    while (More)", "    endfor", "    Value := 1", "endif",
        "if (Next)", "Value := 1", "endif",
    ))
    assert [(c["body_line"], c["verdict"]) for c in scan(v6_file)["checks"]] == [
        (1, "REVIEW"), (7, "FAIL"),
    ]


def test_old_default_applies_only_its_original_format_section(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    profile = make_profile(style_library, "old")
    old_format = """## 2. 代码格式

- 使用 4 个空格缩进。
- 算子名称与左括号之间保留一个空格。
- 算子参数之间使用逗号和空格分隔。
- 不同算法阶段之间使用空行分隔。
- 使用 `*` 编写简洁的注释，说明算法目的和关键处理逻辑，注释使用语言由当前系统语言决定。

**R02** — `scope: project-specific` / `severity: hard`

- 适用对象：最终文件新增或修改的正文。
- 满足条件：缩进为每级 4 空格，算子与左括号间一个空格，逗号后一个空格，算法阶段间空行；注释表达目的。
- 反例：同一嵌套层级混用 Tab 与空格；`threshold(Image,Region,0,100)`。
- 所需证据：正文行及格式审查记录。
- PASS·FAIL·UNVERIFIED：全部符合为 PASS；任一格式违例为 FAIL；正文不可读取为 UNVERIFIED。

## 3. 算法实现
"""
    document = profile / "HALCON_CODING_STANDARDS.md"
    document.write_bytes(old_format.encode())
    hashes = json.loads((profile / "metadata.json").read_bytes())["files"]
    hashes[document.name] = hashlib.sha256(document.read_bytes()).hexdigest()
    set_metadata(profile, files=hashes, name="default", version="5")
    assert call(["style", "use", "old", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if(Ready)", "  A:=[1,2]", "endif", "*text", "threshold(Image,R,0,1)"))
    report = scan(file)
    assert report["r02"]["version"] == "5"
    assert {(c["rule_id"], c["body_line"]) for c in report["checks"] if c["hard"]} == {
        ("R02-INDENT", 2), ("R02-CALL-SPACE", 5), ("R02-COMMA-SPACE", 5),
    }
    assert report["r02"]["rules"]["assign_before"]["reason"] == "undeclared"
    assert not (tmp_path / "halcon-mcp/r02.json").exists()


def test_missing_policy_and_damaged_metadata_are_distinct(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  A := 1", "endif"))
    report = scan(file)
    assert report["r02"]["rules"]["indent_width"]["status"] == "REVIEW"
    assert [(c["body_line"], c["verdict"]) for c in report["checks"]] == [(2, "REVIEW")]
    shutil.copytree(DEFAULT, tmp_path / "halcon-mcp")
    (tmp_path / "halcon-mcp/metadata.json").unlink()
    code, _, error = call(["style", "scan", str(file)], capsys)
    assert code == 3 and "missing_file" in error


@pytest.mark.parametrize("following", [
    ["    Result := 1"],
    ["    Result := 1", "    * 保留说明", "    Next := 2", "    Extra := 3"],
    ["    if (More)", "        Result := 1", "    endif", "    Result := 2"],
])
def test_mismatched_end_keeps_outer_depth_uncertain(
    v6_file: Path, capsys: pytest.CaptureFixture[str], following: list[str],
) -> None:
    args = ["style", "scan", str(v6_file)]
    v6_file.write_bytes(source_lines("if (Ready)", *following, "endif"))
    code, output, _ = call(args, capsys)
    assert code == 0 and json.loads(output)["checks"] == []
    v6_file.write_bytes(source_lines("if (Ready)", "    endfor", *following, "endif"))
    code, output, _ = call(args, capsys)
    report = json.loads(output)
    assert code == 0 and report["scan_verdict"] == "PASS"
    assert [(c["rule_id"], c["verdict"]) for c in report["checks"]] == [("R02-INDENT", "REVIEW")]
    assert report["enforced_files"][0]["procedures"][0]["typography"]["indent"]["evaluated"] == 0


_BLOCKS = {
    "if (Ready)": "endif", "while (More)": "endwhile", "for I := 0 to 2 by 1": "endfor",
    "repeat": "until (Done)", "try": "endtry", "switch (Mode)": "endswitch",
}


def test_paired_for_before_stray_endif_in_project_and_samples(
    v6_file: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    v6_file.write_bytes(source_lines(
        "if (Ready)", "    while (More)", "        for I := 1 to 2 by 1", "Flat := 1",
        "        endfor", "        endif", "    endwhile", "endif",
    ))
    args = ["style", "scan", str(v6_file)]
    code, output, _ = call(args, capsys)
    report = json.loads(output)
    assert code == 1 and report["scan_verdict"] == "FAIL"
    review, failure = report["checks"]
    assert review["verdict"] == "REVIEW" and review["body_line"] == 1
    assert failure["location"] == "main.hdev:main:4" and failure["severity"] == "hard"
    assert failure["rule_id"] == "R02-INDENT" and "至少缩进 4 空格" in failure["message"]
    metric = report["enforced_files"][0]["procedures"][0]["typography"]["indent"]
    assert (metric["total"], metric["evaluated"], metric["passed"]) == (8, 1, 0)
    code, output, _ = call([*args, "--samples"], capsys)
    samples = json.loads(output)
    assert code == 0 and not samples["checks"]
    observed = samples["enforced_files"][0]["procedures"][0]["typography"]["indent"]
    assert observed == {**metric, "evaluated": 0, "passed": None}


@pytest.mark.parametrize(("outer", "middle", "inner"), permutations(_BLOCKS, 3))
def test_paired_body_survives_outer_mismatch_or_eof(
    v6_file: Path, capsys: pytest.CaptureFixture[str], outer: str, middle: str, inner: str,
) -> None:
    opening = [outer, "    " + middle]
    closing = ["    " + _BLOCKS[middle], _BLOCKS[outer]]
    misplaced = "        " + _BLOCKS[outer]
    for before, after, exact in (
        (opening, closing, True),
        ([*opening, misplaced], closing, False),
        (opening, [misplaced, *closing], False),
        (opening, [], False),
    ):
        for indent in (12, 0):
            lines = [*before, "        " + inner, " " * indent + "Flat := 1", "        " + _BLOCKS[inner], *after]
            v6_file.write_bytes(source_lines(*lines))
            code, output, _ = call(["style", "scan", str(v6_file)], capsys)
            report = json.loads(output)
            assert code == int(indent == 0) and report["scan_verdict"] == ("FAIL" if indent == 0 else "PASS")
            expected = [] if exact else [(1, "REVIEW")]
            if indent == 0:
                expected.append((len(before) + 2, "FAIL"))
            assert [(c["body_line"], c["verdict"]) for c in report["checks"]] == expected
            for check in report["checks"]:
                assert check["rule_id"] == "R02-INDENT" and check["hard"] == (check["verdict"] == "FAIL")
            metric = report["enforced_files"][0]["procedures"][0]["typography"]["indent"]
            assert metric["evaluated"] == (len(lines) if exact else int(indent == 0))


@pytest.mark.parametrize("ending", [[], ["    endif", "endwhile"]])
def test_paired_siblings_and_nested_minimum_depth(v6_file: Path, ending: list[str]) -> None:
    # Only the outer while is uncertain. Keep both sibling pairs and count
    # the switch case and nested for inside the second pair independently.
    v6_file.write_bytes(source_lines(
        "while (More)", "    if (Ready)", "Flat := 1", "    endif",
        "    switch (Mode)", "        case 1:", "            for I := 1 to 2 by 1",
        "        TooShallow := 1", "            Enough := 2", "            endfor",
        "        default:", "    * 说明", "    endswitch", *ending,
    ))
    report = scan(v6_file)
    checks = [c for c in report["checks"] if c["rule_id"] == "R02-INDENT"]
    assert [(c["body_line"], c["verdict"]) for c in checks] == [
        (1, "REVIEW"), (3, "FAIL"), (8, "FAIL"), (12, "FAIL"),
    ]
    assert all(f"至少缩进 {width} 空格" in c["message"] for width, c in zip((4, 12, 8), checks[1:], strict=True))


@pytest.mark.parametrize(("outer", "inner"), [
    (outer, inner) for outer in _BLOCKS for inner in _BLOCKS if outer != inner
])
def test_mismatched_outer_end_does_not_consume_inner_block(
    v6_file: Path, capsys: pytest.CaptureFixture[str], outer: str, inner: str,
) -> None:
    openings = [outer, "    " + inner]
    endings = ["    " + _BLOCKS[inner], _BLOCKS[outer]]
    args = ["style", "scan", str(v6_file)]
    for body in (["        Value := 1"], ["        Value := 1", "        * 说明", "        Next := 2"]):
        v6_file.write_bytes(source_lines(*openings, *body, *endings))
        code, output, _ = call(args, capsys)
        assert code == 0 and not json.loads(output)["checks"]
        broken = [*openings, "        " + _BLOCKS[outer], *body, *endings]
        v6_file.write_bytes(source_lines(*broken))
        code, output, _ = call(args, capsys)
        report = json.loads(output)
        assert code == 0 and report["scan_verdict"] == "PASS"
        assert [(c["rule_id"], c["verdict"]) for c in report["checks"]] == [("R02-INDENT", "REVIEW")]
    # After both real closing lines the absolute depth is again known.
    v6_file.write_bytes(source_lines(*broken, "    After := 1"))
    assert [(c["body_line"], c["verdict"]) for c in scan(v6_file)["checks"]] == [
        (1, "REVIEW"), (len(broken) + 1, "FAIL"),
    ]


@pytest.mark.parametrize(("outer", "branch"), [
    ("if (Ready)", "else"), ("if (Ready)", "elseif (Next)"), ("try", "catch (Error)"),
    ("switch (Mode)", "case 1:"), ("switch (Mode)", "default:"),
])
def test_mismatched_branch_keeps_three_open_blocks(v6_file: Path, outer: str, branch: str) -> None:
    v6_file.write_bytes(source_lines(
        outer, "    while (More)", "        repeat", "            " + branch,
        "            Value := Error", "            Next := 2", "        until (Done)",
        "        After := 3", "    endwhile", _BLOCKS[outer],
        "if (Flag)", "Flat := 1", "endif",
    ))
    checks = [c for c in scan(v6_file)["checks"] if c["rule_id"] == "R02-INDENT"]
    assert [(c["body_line"], c["verdict"]) for c in checks] == [(1, "REVIEW"), (12, "FAIL")]


def test_multiple_mismatches_preserve_pending_depth_and_local_evidence(v6_file: Path) -> None:
    v6_file.write_bytes(source_lines(
        "if (Ready)", "    while (More)", "        repeat", "            endwhile",
        "            endif", "            Value := 1", "            Next := 2",
        "            if (Flag)", "Flat := 1", "            endif", "        until (Done)",
        "        Again := 3", "    endwhile", "    Result := 4", "endif", "    After := 5",
    ))
    checks = [c for c in scan(v6_file)["checks"] if c["rule_id"] == "R02-INDENT"]
    # The paired inner if establishes a minimum depth even before recovery.
    assert [(c["body_line"], c["verdict"]) for c in checks] == [(1, "REVIEW"), (9, "FAIL"), (16, "FAIL")]
    assert "至少" in checks[1]["message"] and "第 0 层" in checks[2]["message"]


@pytest.mark.parametrize("options", [[], ["--samples"]])
def test_inherited_profile_requires_root_metadata(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], options: list[str],
) -> None:
    set_metadata(make_profile(style_library, "child"), inherits=["default"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    profile = tmp_path / "halcon-mcp"
    assert not (profile / "r02.json").exists() and (profile / "inherited/default/r02.json").exists()
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    args = ["style", "scan", str(file)]
    code, output, _ = call(args, capsys)
    assert code == 1 and json.loads(output)["checks"][0]["source"] == "halcon-mcp/inherited/default/r02.json"
    (profile / "metadata.json").unlink()
    code, output, error = call([*args, *options], capsys)
    assert code == 3 and not output and "missing_file" in error and "metadata.json" in error


@pytest.mark.parametrize("version", [None, "", "   ", False, {}])
def test_missing_rule_version_cannot_enable_hard_checks(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], version: object,
) -> None:
    child = make_profile(style_library, "child")
    set_metadata(child, inherits=["default"], version=version)
    confirm(child, indent_width=4)
    if version is None:
        path = child / "metadata.json"
        metadata = json.loads(path.read_bytes())
        del metadata["version"]
        path.write_text(json.dumps(metadata), encoding="utf-8")
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    code, output, _ = call(["style", "scan", str(file)], capsys)
    report = json.loads(output)
    rule = report["r02"]["rules"]["indent_width"]
    assert code == 0 and report["scan_verdict"] == "PASS"
    assert rule["reason"] == "missing_version" and rule["value"] is None and not rule["hard"]
    assert [c["body_line"] for c in report["checks"] if c["rule_id"] == "R02-INDENT"] == [2]
    assert all(c["verdict"] == "REVIEW" for c in report["checks"])
    assert report["enforced_files"][0]["procedures"][0]["typography"]["indent"]["passed"] is None


def test_unresolved_old_parent_and_missing_composed_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], style_library: Path,
) -> None:
    # A standalone legacy declaration has no project snapshot to inspect.
    profile = make_profile(tmp_path, "halcon-mcp")
    set_metadata(profile, inherits=["default"])
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    report = scan(file)
    assert report["scan_verdict"] == "PASS"
    assert report["r02"]["rules"]["indent_width"]["reason"] == "missing_parent"
    # A composed profile promises the inherited snapshot. Even a regenerated
    # files manifest must not conceal a lost dependency.
    set_metadata(make_profile(style_library, "child"), inherits=["default"])
    assert call(["style", "use", "child", "--dest", str(tmp_path), "--force"], capsys)[0] == 0
    (profile / "inherited/default").rename(tmp_path / "detached")
    files = json.loads((profile / "metadata.json").read_bytes())["files"]
    set_metadata(profile, files={k: v for k, v in files.items() if not k.startswith("inherited/default/")})
    for options in ([], ["--samples"]):
        code, _, error = call(["style", "scan", str(file), *options], capsys)
        assert code == 3 and "missing_file" in error


@pytest.mark.parametrize("options", [[], ["--samples"]])
@pytest.mark.parametrize("keep_composition_entry", [True, False])
def test_transitive_snapshot_missing_from_flattened_manifest(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
    options: list[str], keep_composition_entry: bool,
) -> None:
    set_metadata(make_profile(style_library, "middle"), inherits=["default"])
    set_metadata(make_profile(style_library, "child"), inherits=["middle"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    profile = tmp_path / "halcon-mcp"
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    args = ["style", "scan", str(file), *options]
    code, output, _ = call(args, capsys)
    assert code == (0 if options else 1)
    assert json.loads(output)["r02"]["rules"]["indent_width"]["profile"] == "default"
    (profile / "inherited/default").rename(tmp_path / "detached")
    metadata = json.loads((profile / "metadata.json").read_bytes())
    metadata["inherits"].remove("default")
    if not keep_composition_entry:
        metadata["composition"] = [c for c in metadata["composition"] if c["name"] != "default"]
    metadata["files"] = {k: v for k, v in metadata["files"].items() if not k.startswith("inherited/default/")}
    set_metadata(profile, **metadata)
    code, output, error = call(args, capsys)
    assert code == 3 and not output and "missing_file" in error and "default" in error


@pytest.mark.parametrize("options", [[], ["--samples"]])
def test_composition_must_list_declared_snapshots(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], options: list[str],
) -> None:
    set_metadata(make_profile(style_library, "child"), inherits=["default"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    profile = tmp_path / "halcon-mcp"
    composition = json.loads((profile / "metadata.json").read_bytes())["composition"]
    set_metadata(profile, composition=[c for c in composition if c["name"] != "default"])
    code, output, error = call(["style", "scan", str(tmp_path), *options], capsys)
    assert code == 3 and not output and "invalid_format" in error and "composition" in error


@pytest.mark.parametrize("options", [[], ["--samples"]])
def test_nested_exempt_csv_keeps_file_policy(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], options: list[str],
) -> None:
    root = tmp_path / "outer"
    child = root / "inner"
    confirm(make_profile(style_library, "two"), indent_width=2)
    for name, dest in (("default", root), ("two", child)):
        assert call(["style", "use", name, "--dest", str(dest)], capsys)[0] == 0
    (root / "probe_outer.hdev").write_bytes(source_lines("Value := 1"))
    (child / "probe").mkdir()
    (child / "main.hdev").write_bytes(source_lines("Value := 1"))
    (child / "probe/a.hdev").write_bytes(b"unread")
    (child / "probe_b.hdev").write_bytes(b"unread")
    (child / "marked.hdev").write_bytes(source_lines("* @halcon:probe", "Value := 1"))
    (root / "independent/.git").mkdir(parents=True)
    (root / "independent/test_example.hdev").write_bytes(b"unread")
    args = ["style", "scan", str(root), *options]
    code, output, _ = call([*args, "--format", "csv"], capsys)
    rows = {r["relative_path"]: r for r in csv.DictReader(io.StringIO(output))}
    assert code == 0 and len(rows) == 6
    assert json.loads(rows["probe_outer.hdev"]["r02"])["profile"] == "default"
    assert json.loads(rows["independent/test_example.hdev"]["r02"])["profile"] is None
    expected = json.loads(rows["inner/main.hdev"]["r02"])
    assert expected["profile"] == "two" and expected["mode"] == ("samples" if options else "project")
    for name in ("inner/probe/a.hdev", "inner/probe_b.hdev", "inner/marked.hdev"):
        assert rows[name]["status"] == "exempt" and json.loads(rows[name]["r02"]) == expected
    code, output, _ = call(args, capsys)
    report = json.loads(output)
    assert code == 0 and report["totals"]["exempt"] == 5
    for item in report["skipped_exempt"]:
        if item["relative_path"].startswith("inner/"):
            assert item["policy_source"] == report["enforced_files"][0]["policy_source"]
            assert item["r02"] == expected


@pytest.mark.parametrize("options", [[], ["--samples"]])
def test_nested_projects_resolve_policy_per_file(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], options: list[str],
) -> None:
    root = tmp_path / "outer"
    child = root / "inner"
    personal = make_profile(style_library, "two")
    confirm(personal, indent_width=2)
    set_metadata(personal, forbidden_operators=["dev_display"])
    for name, dest in (("default", root), ("two", child)):
        assert call(["style", "use", name, "--dest", str(dest)], capsys)[0] == 0
    (root / "main.hdev").write_bytes(source_lines("Value := 1"))
    file = child / "src/main.hdev"
    file.parent.mkdir()
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    file_digest = hashlib.sha256(file.read_bytes()).hexdigest()
    for entry in (root, child, file.parent, file):
        code, output, _ = call(["style", "scan", str(entry), *options], capsys)
        report = json.loads(output)
        assert code == 0 and report["scan_verdict"] == "PASS"
        nested = next(e for e in report["enforced_files"] if e["sha256"] == file_digest)
        policy = nested.get("r02", report["r02"])
        assert policy["profile"] == "two" and policy["rules"]["indent_width"]["value"] == 2
        assert nested.get("policy_source", report["policy_source"])["path"] == str(child / "halcon-mcp/metadata.json")
        assert nested["procedures"][0]["typography"]["indent"]["passed"] == (None if options else 3)
    code, output, _ = call(["style", "scan", str(root), "--format", "csv", *options], capsys)
    assert code == 0
    rows = {row["relative_path"]: json.loads(row["r02"])["profile"] for row in csv.DictReader(io.StringIO(output))}
    assert rows == {"main.hdev": "default", "inner/src/main.hdev": "two"}
    code, output, _ = call(["style", "scan", str(root), "--format", "table", *options], capsys)
    nested_line = next(line for line in output.splitlines() if line.startswith("r02[inner/src/main.hdev]="))
    assert code == 0 and json.loads(nested_line.split("=", 1)[1])["profile"] == "two"
    file.write_bytes(source_lines("dev_display (Image)"))
    for entry in (root, child, file):
        code, output, _ = call(["style", "scan", str(entry), *options], capsys)
        assert code == 1 and json.loads(output)["checks"][0]["rule_id"] == "R-OP"
    (child / "halcon-mcp/r02.json").write_bytes(b"damaged")
    for entry in (root, child, file):
        code, _, error = call(["style", "scan", str(entry), *options], capsys)
        assert code == 3 and "SHA-256" in error


@pytest.mark.parametrize("options", [[], ["--samples"]])
def test_subdirectory_inheritance_stops_at_project_boundary(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str], options: list[str],
) -> None:
    child = tmp_path / "child"
    child.mkdir()
    file = child / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    personal = make_profile(style_library, "two")
    confirm(personal, indent_width=2)
    assert call(["style", "use", "two", "--dest", str(tmp_path)], capsys)[0] == 0

    def verify(profile: str | None, expected: int) -> None:
        for entry in (tmp_path, child, file):
            code, output, _ = call(["style", "scan", str(entry), *options], capsys)
            report = json.loads(output)
            item, = report["enforced_files"]
            rule = item.get("r02", report["r02"])["rules"]["indent_width"]
            assert rule["profile"] == profile and code == expected
            assert rule["hard"] == (not options and profile is not None)
            assert [c["body_line"] for c in report["checks"] if c["severity"] == "hard"] == (
                [2] if expected else [])

    verify("two", 0)
    # A prose-only child profile has no machine-confirmed rules. It must
    # neither inherit the enclosing project implicitly nor be rewritten.
    document = child / "halcon-mcp/HALCON_CODING_STANDARDS.md"
    document.parent.mkdir()
    document.write_text("# 项目规范", encoding="utf-8")
    verify(None, 0)
    assert list(document.parent.iterdir()) == [document]
    document.unlink()
    document.parent.rmdir()
    (child / ".git").mkdir()
    verify(None, 0)
    assert call(["style", "use", "default", "--dest", str(child)], capsys)[0] == 0
    verify("default", 0 if options else 1)


def test_undeclared_parent_rule_cannot_activate_a_bundled_template(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    parent = make_profile(style_library, "parent")
    set_metadata(parent, template_source="default@6")
    confirm(parent, call_space=1)
    set_metadata(make_profile(style_library, "child"), inherits=["parent"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 1", "endif"))
    code, output, _ = call(["style", "scan", str(file)], capsys)
    report = json.loads(output)
    rules = report["r02"]["rules"]
    assert code == 0 and rules["indent_width"]["reason"] == "undeclared"
    assert rules["call_space"]["profile"] == "parent" and rules["call_space"]["hard"]
    assert [(c["body_line"], c["verdict"]) for c in report["checks"]
            if c["rule_id"] == "R02-INDENT"] == [(2, "REVIEW")]


def test_unversioned_parent_does_not_displace_confirmed_child(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    parent = make_profile(style_library, "parent")
    confirm(parent, indent_width=4, call_space=0)
    set_metadata(parent, version=None)
    child = make_profile(style_library, "child")
    confirm(child, indent_width=2)
    set_metadata(child, inherits=["parent"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "    Value := 1", "endif"))
    report = scan(file)
    rules = report["r02"]["rules"]
    assert rules["call_space"]["reason"] == "missing_version"
    assert rules["indent_width"]["value"] == 2 and rules["indent_width"]["hard"]
    assert [(c["rule_id"], c["body_line"]) for c in report["checks"] if c["hard"]] == [("R02-INDENT", 2)]


def test_partial_parameters_template_does_not_imply_inheritance(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    profile = make_profile(style_library, "personal")
    set_metadata(profile, template_source="default@6")
    confirm(profile, call_space=0, assign_before=0, assign_after=0, layout_threshold=2)
    assert call(["style", "use", "personal", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if(Ready)", "  A:=1", "endif"))
    report = scan(file)
    assert report["scan_verdict"] == "PASS"
    assert report["r02"]["rules"]["indent_width"]["reason"] == "undeclared"
    assert {c["rule_id"] for c in report["checks"]} == {"R02-INDENT", "R02-LAYOUT"}
    typography = report["enforced_files"][0]["procedures"][0]["typography"]
    assert typography["indent"]["passed"] is None
    assert typography["call"]["passed"] == typography["assign"]["passed"] == 1
    file.write_bytes(source_lines("if (Ready)", "  A := 1", "endif"))
    assert {c["rule_id"] for c in scan(file)["checks"] if c["hard"]} == {"R02-CALL-SPACE", "R02-ASSIGN-SPACE"}


def test_conflicting_inherited_parameters_remain_advisory(
    tmp_path: Path, style_library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    confirm(make_profile(style_library, "two"), indent_width=2)
    set_metadata(make_profile(style_library, "child"), inherits=["default", "two"])
    assert call(["style", "use", "child", "--dest", str(tmp_path)], capsys)[0] == 0
    file = tmp_path / "main.hdev"
    file.write_bytes(source_lines("if (Ready)", "  Value := 0", "endif"))
    report = scan(file)
    assert report["scan_verdict"] == "PASS"
    rule = report["r02"]["rules"]["indent_width"]
    assert rule["reason"] == "conflict" and rule["value"] is None
    assert {candidate["value"] for candidate in rule["candidates"]} == {2, 4}
    assert report["checks"][0]["verdict"] == "REVIEW"
    assert report["r02"]["rules"]["call_space"]["value"] == 1


@pytest.mark.parametrize("parameters", [
    {"indent_width": True}, {"allow_tabs": 0}, {"comma_before": -1},
    {"layout_threshold": 0}, {"call_space": "1"}, {"unknown": 2},
])
def test_invalid_declared_parameters_are_damaged_assets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], parameters: dict[str, object],
) -> None:
    profile = make_profile(tmp_path, "halcon-mcp")
    confirm(profile, **parameters)
    code, _, error = call(["style", "scan", str(tmp_path), "--samples"], capsys)
    assert code == 3 and "invalid_format" in error and "r02.json" in error


def test_rule_hash_errors_cannot_fall_back_to_review(v6_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    v6_file.write_bytes(source_lines("Value := 1"))
    asset = v6_file.parent / "halcon-mcp/r02.json"
    asset.write_bytes(asset.read_bytes() + b" ")
    for mode in ([], ["--samples"]):
        code, _, error = call(["style", "scan", str(v6_file), *mode], capsys)
        assert code == 3 and "SHA-256" in error
    asset.unlink()
    code, _, error = call(["style", "scan", str(v6_file)], capsys)
    assert code == 3 and "missing_file" in error


def test_all_default_template_examples(v6_file: Path) -> None:
    template = (DEFAULT / "templates_and_checklist.md").read_text(encoding="utf-8")
    examples = re.findall(r"```hdevelop\n(.*?)\n```", template, flags=re.S)
    assert len(examples) >= 7 and "MinArea := 100" in examples[0]
    for index, example in enumerate(examples):
        v6_file.write_bytes(source_lines(*example.splitlines()))
        report = scan(v6_file)
        assert report["scan_verdict"] == "PASS", (index, report["checks"])
        if not index:
            assert not report["checks"]


@pytest.mark.skipif(not os.getenv("HALCON_MCP_RUNTIME_PYTHON"), reason="UNVERIFIED: 未指定真实 Runtime")
def test_real_v6_template(v6_file: Path, tmp_path: Path) -> None:
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
    from halcon_mcp.runtime.tools import (
        RuntimeToolContext,
        edit_hdevelop_code,
        read_hdevelop_code,
        run_hdevelop,
        validate_hdevelop,
    )

    config = RuntimeWorkerConfig(
        python=Path(os.environ["HALCON_MCP_RUNTIME_PYTHON"]), home=tmp_path, allowed_roots=(tmp_path,),
    )
    controller = RuntimeController(config)
    ctx = RuntimeToolContext(controller, config.resolved_runs_dir(), home=tmp_path, allowed_roots=(tmp_path,))
    template = (DEFAULT / "templates_and_checklist.md").read_text(encoding="utf-8")
    example = template.split("```hdevelop\n", 1)[1].split("\n```", 1)[0]
    try:
        for size, expected in [(10, [[1], [15], [35]]), (4, [[0], [], []])]:
            path = str(v6_file.with_name(f"rectangle_{size}.hdev"))
            code = f"gen_rectangle1 (Region, 10, 30, {10 + size}, {30 + size})\n\n{example}"
            preview = edit_hdevelop_code(ctx, path, mode="create", code=code, dry_run=True)
            assert preview["ok"] and preview["preview"]["code"] == code
            commit = edit_hdevelop_code(ctx, path, mode="create", code=code, dry_run=False)
            sha = preview["predicted_sha256"]
            assert commit["ok"] and commit["file_sha256"] == sha and commit["validation"]["status"] == "PASS"
            read = read_hdevelop_code(ctx, path, "main", expected_sha256=sha, format="json")
            assert read["ok"] and not read["incomplete_semantic_view"]
            assert [line["text"] for line in read["lines"]] == code.splitlines()
            parsed = validate_hdevelop(ctx, path, "main", validation_level="body", expected_sha256=sha)
            assert parsed["ok"] and parsed["body_verified"] and parsed["script_sha256"] == sha
            report = scan(Path(path))
            assert report["enforced_files"][0]["sha256"] == sha and not report["checks"]
            outputs = ["Number", "Row", "Column"]
            result = run_hdevelop(ctx, path, outputs=outputs, capture_policy="none")
            assert result["ok"] and result["executed_script_sha256"] == sha, result
            actual = [result["variables"][key]["items"] for key in outputs]
            assert actual == expected
            print(result["halcon_version"], sha, actual)
    finally:
        controller.close()
