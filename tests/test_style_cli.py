import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from halcon_mcp.cli.main import main
from halcon_mcp.style import scan


@pytest.fixture(autouse=True)
def isolate_project_root(tmp_path: Path) -> None:
    # 临时项目独立于宿主用户目录可能存在的 Git 根。
    (tmp_path / ".git").mkdir(exist_ok=True)


def source(*names: str, library: bool = False, locked: bool = False) -> bytes:
    root = ET.Element("hdevelop", {"file_version": "1.2", "halcon_version": "24.11.1.0"})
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
        ET.SubElement(body, "c" if text.lstrip().startswith("*") else "l").text = text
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
        "skipped", "checks", "scan_verdict", "policy_source", "forbidden_operators", "compact",
    }
    assert report["schema_version"] == 2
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
