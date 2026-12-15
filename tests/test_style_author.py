"""#107 — 合成确认、落盘、组合及实际扫描。绝不使用真实风格库。"""

from __future__ import annotations

import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.assets import bundled_files
from halcon_mcp.cli.main import main
from halcon_mcp.runtime.tools import (
    RuntimeToolContext,
    edit_hdevelop_code,
    read_hdevelop_code,
    run_hdevelop,
    validate_hdevelop,
)

ROOT = Path(__file__).parents[1]
FIXTURE = runpy.run_path(str(ROOT / "scripts/style_author_fixture.py"))
MAIN = "HALCON_CODING_STANDARDS.md"
TEMPLATE = "templates_and_checklist.md"


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".git").mkdir()
    path = tmp_path / "library"
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(path))
    return path


def cli(capsys: pytest.CaptureFixture[str], *args: str, code: int = 0) -> Any:
    actual = main(["style", *args])
    output = capsys.readouterr()
    assert actual == code, output
    assert "PRIVATE" not in output.out + output.err
    return json.loads(output.out)


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def manifest(root: Path) -> dict[str, Any]:
    actual = snapshot(root)
    data = json.loads(actual.pop("metadata.json"))
    assert data["files"] == {k: hashlib.sha256(v).hexdigest() for k, v in actual.items()}
    return data


@pytest.mark.parametrize("redirect", [False, True], ids=["pipe", "file"])
def test_fixture_cli_utf8_receipt_and_exclusive_retry(tmp_path: Path, redirect: bool) -> None:
    script = ROOT / "scripts/style_author_fixture.py"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "cp950"}
    library = tmp_path / "合成库"
    command = [sys.executable, str(script), "--dest", str(library)]
    receipt_path = tmp_path / "receipt.json"
    with receipt_path.open("wb") as output:
        first = subprocess.run(command, env=env, stdout=output if redirect else subprocess.PIPE,
                               stderr=subprocess.PIPE, check=False)
    assert first.returncode == 0, first.stderr
    raw = receipt_path.read_bytes() if redirect else first.stdout
    receipt = json.loads(raw.decode("utf-8"))
    assert receipt["manual"] == ["阶段之间至少一个空行", "每个阶段前有说明目的的注释"]
    assert receipt["approved_count"] == 3
    profile = library / "two-space"
    assert receipt["global_sha256"] == manifest(profile)["origin_sha256"]
    assert receipt["files"] == {k: hashlib.sha256(v).hexdigest() for k, v in snapshot(profile).items()}
    reference = tmp_path / "reference"
    expected = FIXTURE["build"](reference, FIXTURE["decisions"]())
    assert receipt == expected and snapshot(library) == snapshot(reference)

    (library / "keep.txt").write_bytes(b"keep existing data")
    before = snapshot(library)
    retry = subprocess.run(command, env=env, capture_output=True, check=False)
    assert retry.returncode != 0 and retry.stdout == b""
    assert "已存在" in retry.stderr.decode("utf-8") and b"Traceback" not in retry.stderr
    assert snapshot(library) == before


def test_fixture_failed_write_allows_retry(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write = Path.write_bytes

    def fail_late(path: Path, raw: bytes) -> int:
        if path.name == "examples.md":
            raise OSError("simulated write failure")
        return write(path, raw)

    before = set(library.parent.iterdir())
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", fail_late)
        with pytest.raises(OSError, match="simulated write failure"):
            FIXTURE["build"](library, FIXTURE["decisions"]())
    assert set(library.parent.iterdir()) == before
    assert FIXTURE["build"](library, FIXTURE["decisions"]())["approved_count"] == 3


def create(ctx: RuntimeToolContext, path: Path, lines: list[str]) -> str:
    code = "\n".join(lines)
    options = {"mode": "create", "code": code, "halcon_version": None if ctx.enabled else "24.11.1.0"}
    preview = edit_hdevelop_code(ctx, str(path), dry_run=True, **options)
    assert preview["ok"] and preview["preview"]["code"] == code and not path.exists()
    written = edit_hdevelop_code(ctx, str(path), dry_run=False, **options)
    assert written["ok"] and written["file_sha256"] == preview["predicted_sha256"], written
    sha = written["file_sha256"]
    read = read_hdevelop_code(ctx, str(path), "main", expected_sha256=sha, format="json")
    assert read["ok"] and not read["incomplete_semantic_view"]
    assert read["lines"] == [
        {"procedure": "main", "body_line": n, "text": line,
         "kind": "comment" if not line.strip() or line.lstrip().startswith("*") else "statement"}
        for n, line in enumerate(lines, 1)
    ]
    return sha


def test_mixed_samples_and_independent_readback(
    tmp_path: Path, library: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    ctx = RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,), home=tmp_path)
    samples = FIXTURE["decisions"]()
    hashes = [create(ctx, tmp_path / item["path"], item["lines"]) for item in samples]
    report = cli(capsys, "scan", str(tmp_path), "--samples", "--format", "json")
    assert report["schema_version"] == 3 and report["r02"]["mode"] == "samples"
    assert report["totals"]["ok"] == 4 and not report["skipped"] and not report["skipped_exempt"]
    widths = []
    for entry, sha in zip(report["enforced_files"], hashes, strict=True):
        assert entry["sha256"] == sha
        facts = entry["procedures"][0]["typography"]
        assert (facts["statement_lines"], facts["blank_lines"], facts["comments"]) == (6, 1, 2)
        # 第三段另有 min2(8, Upper)，表达式内部逗号也计入分母。
        commas = 3 if entry["relative_path"] == "sample-03.hdev" else 2
        for field, value, count in (("call", "1", 2), ("comma", "0,1", commas),
                                    ("assign", "1,1", 3), ("comment", "1", 2)):
            assert facts[field]["distribution"] == {value: count}
            assert facts[field]["total"] == count and facts[field]["passed"] is None
        view = read_hdevelop_code(ctx, str(tmp_path / entry["relative_path"]), "main",
                                  expected_sha256=sha, format="json")
        body = [line["text"] for line in view["lines"]]
        assert body[3] == "" and body[0].startswith("* ") and body[4].startswith("* ")
        assert body[6].startswith("if (") and body[8] == "endif"
        width = len(body[7]) - len(body[7].lstrip())
        widths.append(width)
        assert facts["indent"]["distribution"] == {"0": 7, str(width): 1}
    assert widths == [2, 2, 2, 4]
    FIXTURE["build"](library, samples)
    text = (library / "two-space" / MAIN).read_text(encoding="utf-8")
    assert "2 空格 3/4，4 空格 1/4，中" in text and "未确认" in text and "样本不足" in text
    assert "阶段之间至少一个空行" in text and "阶段前有说明目的的注释" in text
    assert all(label in text for label in (
        "适用对象", "满足条件", "反例", "所需证据", "PASS·FAIL·UNVERIFIED",
    ))


@pytest.mark.parametrize(("selected", "reason"), [
    ((0, 1, 2), ""), ((1,), ""), ((0, 2), ""),
    ((), "样本不足"), ((), "拒绝留存"), ((), "无片段获批"),
])
def test_retention_receipt_and_application(
    library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture, selected: tuple[int, ...], reason: str,
) -> None:
    choices = FIXTURE["decisions"]()
    if reason == "样本不足":
        choices = []  # 没有可安全提供的连续五行
    for i, item in enumerate(choices):
        if i not in selected:
            item.update(approved=False, path="D:/PRIVATE-client/project.hdev", note="PRIVATE-note",
                        procedure="PRIVATE-order", lines=["* PRIVATE-credential"] * 9)
    receipt = FIXTURE["build"](library, choices, reason)
    logs = capsys.readouterr()
    assert "PRIVATE" not in logs.out + logs.err + caplog.text + json.dumps(receipt)
    assert receipt["approved_count"] == len(selected)
    assert receipt.get("zero_reason", "") == reason
    personal = library / "two-space"
    assets = snapshot(personal)
    assert receipt["files"] == {k: hashlib.sha256(v).hexdigest() for k, v in assets.items()}
    data = manifest(personal)
    assert data["origin_sha256"] == data["files"][MAIN] == receipt["global_sha256"]
    assert data["template_source"] == receipt["template_source"] == "default@6"
    assert assets[TEMPLATE] == (library / "default" / TEMPLATE).read_bytes()
    assert assets[TEMPLATE] == bundled_files("style/default")[TEMPLATE]
    expected = {
        "indent_width": 2, "allow_tabs": False, "call_space": 1,
        "comma_before": 0, "comma_after": 1, "assign_before": 1, "assign_after": 1,
        "comment_space": 1,
    }
    assert json.loads(assets["r02.json"]) == {"schema_version": 1, "confirmed": expected}
    assert receipt["confirmed"] == expected and len(receipt["manual"]) == 2
    text = assets[MAIN].decode()
    assert "[r02.json](r02.json)" in text and "(templates_and_checklist.md)" in text
    assert f"获批 {len(selected)} 段" in text and reason in text
    if selected:
        assert text.count("[个人示例](examples.md)") == 1
        example = assets["examples.md"].decode()
        assert example.count("```hdevelop") == len(selected)
        for i in selected:
            item = choices[i]
            assert f"`{item['path']}` · Procedure `main` · body_line 1–9 · {item['note']}" in example
            assert "\n".join(item["lines"]) in example
        assert b"sample-04" not in assets["examples.md"]
    else:
        assert "examples.md" not in json.dumps(receipt)
        assert all(b"examples.md" not in raw for raw in assets.values())
        assert "examples.md" not in assets

    profiles = cli(capsys, "list", "--format", "json")
    assert {p["name"] for p in profiles if "status" not in p} == {"engineering", "default", "two-space"}
    project = tmp_path / "project"
    applied = cli(capsys, "use", "two-space", "--dest", str(project), "--json")
    destination = Path(applied["destination"])
    assert destination == project / "halcon-mcp" and applied["backup"] is None
    installed = manifest(destination)
    assert installed["origin_sha256"] == data["origin_sha256"]
    assert installed["template_source"] == "default@6" and installed["direct_inherits"] == ["engineering"]
    assert installed["composition"][-1] == {
        "name": "two-space", "version": "1", "main_sha256": data["origin_sha256"],
    }
    assert (destination / MAIN).read_bytes().startswith(assets[MAIN])
    for key in (TEMPLATE, "examples.md", "r02.json"):
        assert installed["files"].get(key) == data["files"].get(key)
    assert snapshot(personal) == assets
    assert all(b"PRIVATE" not in raw for raw in snapshot(tmp_path).values())

    ctx = RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,), home=tmp_path)
    source = project / "entry.hdev"
    sha = create(ctx, source, FIXTURE["sample"](0))
    scan = cli(capsys, "scan", str(project), "--format", "json")
    assert scan["scan_verdict"] == "PASS" and scan["r02"]["mode"] == "project"
    rules = scan["r02"]["rules"]
    for key, value in expected.items():
        rule = rules[key]
        assert rule["value"] == value and rule["hard"] and rule["source"] == "halcon-mcp/r02.json"
        assert rule["profile"] == "two-space" and rule["version"] == "1"
    for key in ("layout_threshold", "comment_threshold"):
        assert rules[key]["value"] is None and rules[key]["reason"] == "undeclared"
    entry = scan["enforced_files"][0]
    assert entry["sha256"] == sha and entry["procedures"][0]["typography"]["indent"]["passed"] == 8
    create(ctx, project / "wrong.hdev", FIXTURE["sample"](3))
    failure = cli(capsys, "scan", str(project), code=1)
    assert [(check["location"], check["parameter"]) for check in failure["checks"]
            if check["severity"] == "hard"] == [("wrong.hdev:main:8", "indent_width")]


def test_short_reference_no_eligible_excerpt_or_confirmed_parameter(
    library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "short"
    project.mkdir()
    ctx = RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,), home=tmp_path)
    lines = ["Base := 0", "if (Base > 0)", "  Base := 1", "endif"]
    sha = create(ctx, project / "short.hdev", lines)
    report = cli(capsys, "scan", str(project), "--samples")
    proc = report["enforced_files"][0]["procedures"][0]
    assert proc["lines"] == 4 and proc["typography"]["comment"]["total"] == 0
    assert proc["typography"]["comma"]["total"] == 0
    render = runpy.run_path(str(
        ROOT / "src/halcon_mcp/assets/skills/halcon-style-author/scripts/approved_examples.py"
    ))["render_examples"]
    index, assets = render([], zero_reason="样本不足")
    assert not assets
    doc = ("# 个人规范\n\n## 排版与注释\n\n层宽未确认。逗号与注释均为 0/0，样本不足。\n\n"
           + index + "\n\n[模板](templates_and_checklist.md)\n")
    assets.update({MAIN: doc.encode(), TEMPLATE: bundled_files("style/default")[TEMPLATE]})
    hashes = {key: hashlib.sha256(raw).hexdigest() for key, raw in assets.items()}
    profile = library / "short"
    profile.mkdir(parents=True)
    for key, raw in assets.items():
        (profile / key).write_bytes(raw)
    (profile / "metadata.json").write_bytes(json.dumps({
        "name": "short", "version": "1", "schema_version": 2, "inherits": ["engineering"],
        "template_source": "default@6", "origin_sha256": hashes[MAIN], "files": hashes,
    }).encode())
    cli(capsys, "use", "short", "--dest", str(project), "--json")
    installed = manifest(project / "halcon-mcp")
    assert not {"examples.md", "r02.json"}.intersection(installed["files"])
    scan = cli(capsys, "scan", str(project))
    assert scan["enforced_files"][0]["sha256"] == sha
    assert all(rule["reason"] == "undeclared" and rule["value"] is None
               for rule in scan["r02"]["rules"].values())


def test_switch_from_default_keeps_template_but_changes_indent_policy(
    library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    FIXTURE["build"](library, FIXTURE["decisions"]())
    project = tmp_path / "project"
    args = ("--dest", str(project), "--json")
    destination = Path(cli(capsys, "use", "default", *args)["destination"])
    old = snapshot(destination)
    ctx = RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,), home=tmp_path)
    sha = create(ctx, project / "entry.hdev", FIXTURE["sample"](0))
    before = cli(capsys, "scan", str(project), code=1)
    assert before["r02"]["rules"]["indent_width"]["value"] == 4
    assert [(item["rule_id"], item["location"]) for item in before["checks"]] == [
        ("R02-INDENT", "entry.hdev:main:8")
    ]
    applied = cli(capsys, "use", "two-space", *args, "--force")
    assert snapshot(Path(applied["backup"])) == old
    assert (destination / TEMPLATE).read_bytes() == old[TEMPLATE]
    after = cli(capsys, "scan", str(project))
    assert after["r02"]["rules"]["indent_width"]["value"] == 2
    assert after["enforced_files"][0]["sha256"] == before["enforced_files"][0]["sha256"] == sha
    assert after["scan_verdict"] == "PASS"


def test_explicit_refresh_preserves_old_rules_examples_and_hashes(
    library: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project"
    args = ("use", "two-space", "--dest", str(project), "--json")
    FIXTURE["build"](library, FIXTURE["decisions"]()[:1])
    previous = Path(cli(capsys, *args)["destination"])
    old = snapshot(previous)
    updated = tmp_path / "new-library"
    FIXTURE["build"](updated, FIXTURE["decisions"]())
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(updated))
    assert not cli(capsys, *args, code=3)["ok"] and snapshot(previous) == old
    examples = updated / "two-space/examples.md"
    original = examples.read_bytes()
    examples.write_bytes(original + b"tampered")
    assert not cli(capsys, *args, "--force", code=3)["ok"]
    assert snapshot(previous) == old and not (project / "halcon-mcp.bak").exists()
    examples.write_bytes(original)
    result = cli(capsys, *args, "--force")
    backup = Path(result["backup"])
    assert backup == project / "halcon-mcp.bak" and snapshot(backup) == old
    assert manifest(backup)["files"]["examples.md"] != manifest(previous)["files"]["examples.md"]
    assert (previous / "examples.md").read_bytes() == original
    assert (previous / "r02.json").read_bytes() == old["r02.json"]


@pytest.mark.parametrize("changes", [
    {"redacted": False}, {"note": "D:/PRIVATE/file"}, {"path": "../PRIVATE.hdev"},
    {"procedure": "PRIVATE"}, {"lines": ["password=PRIVATE"] * 9}, {"start_line": 0},
    {"end_line": 8}, {"lines": ["A\nB"] * 9}, {"lines": [""] * 4, "end_line": 4},
    {"lines": [""] * 21, "end_line": 21},
])
def test_invalid_approved_excerpt_cannot_be_persisted(
    library: Path, changes: dict[str, Any],
) -> None:
    item = FIXTURE["decisions"]()[0]
    with pytest.raises(ValueError) as error:
        FIXTURE["build"](library, [{**item, **changes}])
    assert "PRIVATE" not in str(error.value) and not library.exists()


def test_retention_requires_explicit_approval_and_obeys_budget(library: Path) -> None:
    item = FIXTURE["decisions"]()[0]
    with pytest.raises(ValueError, match="零段原因"):
        FIXTURE["build"](library, [{**item, "approved": "true"}])
    with pytest.raises(ValueError, match="重复"):
        FIXTURE["build"](library, [item] * 2)
    choices = [
        {**item, "path": f"sample-{n}.hdev", "end_line": n,
         "lines": [f"Count := {i}" for i in range(n)]}
        for n in (5, 6, 7, 8, 20, 9)
    ]
    with pytest.raises(ValueError, match="5 段"):
        FIXTURE["build"](library, choices)
    assert not library.exists()
    assert FIXTURE["build"](library, choices[:5])["approved_count"] == 5
    assert (library / "two-space/examples.md").read_bytes().count(b"```hdevelop") == 5


@pytest.mark.skipif(not os.getenv("HALCON_MCP_RUNTIME_PYTHON"), reason="UNVERIFIED: 未指定真实 Runtime")
def test_real_synthetic_examples(tmp_path: Path, library: Path) -> None:
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

    config = RuntimeWorkerConfig(
        python=Path(os.environ["HALCON_MCP_RUNTIME_PYTHON"]), home=tmp_path, allowed_roots=(tmp_path,),
    )
    controller = RuntimeController(config)
    ctx = RuntimeToolContext(controller, config.resolved_runs_dir(), home=tmp_path, allowed_roots=(tmp_path,))
    try:
        FIXTURE["build"](library, FIXTURE["decisions"]())
        examples = (library / "two-space/examples.md").read_text(encoding="utf-8")
        blocks = examples.split("```hdevelop\n")[1:]
        for number, (block, expected) in enumerate(zip(blocks, [3, 0.375, 5], strict=True), 1):
            path = tmp_path / f"approved-{number}.hdev"
            sha = create(ctx, path, block.split("\n```")[0].splitlines())
            validation = validate_hdevelop(ctx, str(path), "main", validation_level="body", expected_sha256=sha)
            assert validation["ok"] and validation["body_verified"] and validation["script_sha256"] == sha
            result = run_hdevelop(ctx, str(path), outputs=["Result"], capture_policy="none")
            assert result["ok"] and result["script_sha256"] == result["executed_script_sha256"] == sha
            assert result["variables"]["Result"]["items"] == [expected]
            print(path.name, result["halcon_version"], sha, expected)
    finally:
        controller.close()
