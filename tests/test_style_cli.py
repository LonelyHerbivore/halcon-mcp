import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from halcon_mcp.cli.main import main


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
    assert set(report) == {"schema_version", "root", "totals", "heuristic", "files", "skipped", "compact"}
    assert report["schema_version"] == 1
    assert report["heuristic"] is True
    entry = report["files"][0]
    assert set(entry) == {
        "relative_path", "sha256", "role_hint", "status", "reason", "procedures",
        "proc_prefixes_top", "var_prefixes_top",
    }
    procedure = entry["procedures"][0]
    assert procedure["interface_counts"] == {
        "iconic_in": 1, "iconic_out": 1, "ctrl_in": 1, "ctrl_out": 1,
    }
    assert (procedure["for_count"], procedure["max_for_depth"], procedure["comments"]) == (1, 1, 1)
    assert procedure["dev_ops"] == ["dev_display"]
    assert procedure["tuple_ops"] == ["tuple_length"]
    assert report["files"] == json.loads(output)["files"]
    assert "SECRET_BODY_MARKER" not in output
    assert "write_string" not in output
    assert entry["sha256"] == hashlib.sha256(file.read_bytes()).hexdigest()


def test_style_scan_directory_hdpl_skips_and_max_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "tmp").mkdir()
    (tmp_path / ".git" / "hidden.hdev").write_bytes(source("Hidden"))
    (tmp_path / "tmp" / "temporary.hdvp").write_bytes(source("Temporary"))
    (tmp_path / "a.hdev").write_bytes(source("Main"))
    (tmp_path / "b.hdpl").write_bytes(source("First", "Second", library=True))
    code, output, _ = call(["style", "scan", str(tmp_path), "--format", "json"], capsys)
    report = json.loads(output)
    assert code == 0
    assert [item["relative_path"] for item in report["files"]] == ["a.hdev", "b.hdpl"]
    assert report["files"][1]["role_hint"] == "library"
    assert [item["name"] for item in report["files"][1]["procedures"]] == ["First", "Second"]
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
    assert len(report["files"]) == 4
    assert report["totals"]["skipped"] == 2
    assert all(item["reason"] == "max_files" for item in report["files"] if item["status"] == "skipped")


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
    statuses = {item["relative_path"]: item for item in report["files"]}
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
    assert call(["style", "scan", str(file), "--max-files", "0"], capsys)[0] == 1
    assert call(["style", "scan", str(file), "--format", "invalid"], capsys)[0] == 1
    code, output, _ = call(["style", "scan", str(file), "--format", "table", "--no-compact"], capsys)
    assert code == 0
    assert "interface_counts" in output
    assert "SECRET_BODY_MARKER" not in output
    code, output, _ = call(["style", "scan", str(file), "--no-compact"], capsys)
    report = json.loads(output)
    assert code == 0 and report["compact"] is False
    assert "Image" in report["files"][0]["procedures"][0]["variables"]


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
    assert code == 0 and json.loads(output) == []
    assert "不存在" in error
    style_home.mkdir()
    make_profile(style_home, "zeta")
    make_profile(style_home, "alpha")
    code, output, _ = call(["style", "list", "--format", "json"], capsys)
    profiles = json.loads(output)
    assert code == 0
    assert [profile["name"] for profile in profiles] == ["alpha", "zeta"]
    assert set(profiles[0]) == {"name", "version", "updated_at", "source_summary", "path"}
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
    assert call(["style", "use", "default", "--dest", str(destination_root)], capsys)[0] == 1
    (installed / "keep.txt").write_text("backup", encoding="utf-8")
    assert call(["style", "use", "default", "--dest", str(destination_root), "--force"], capsys)[0] == 0
    assert (destination_root / "halcon-mcp.bak" / "keep.txt").read_text(encoding="utf-8") == "backup"
    assert call(["style", "use", "../default", "--dest", str(tmp_path)], capsys)[0] == 1
    assert call(["style", "use", "C:\\absolute", "--dest", str(tmp_path)], capsys)[0] == 1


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
    assert code == 1 and "SHA-256" in error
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
    assert code == 1 and "路径" in error
    assert not (destination / "halcon-mcp").exists()


def test_style_use_requires_files_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    profile = make_profile(tmp_path / "styles")
    (profile / "metadata.json").write_text('{"schema_version": 1}', encoding="utf-8")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(profile.parent))
    code, _, error = call(["style", "use", "default", "--dest", str(tmp_path)], capsys)
    assert code == 1 and "files" in error


def test_old_hdev_cli_remains_available(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "existing.hdev"
    file.write_bytes(source("main"))
    assert call(["hdev", "check", str(file), "--require-main", "--json"], capsys)[0] == 0
