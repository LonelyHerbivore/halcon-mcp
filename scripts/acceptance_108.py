"""#108 共用合成项目和真实 Runtime 对照。用 PYTHONPATH=src 运行，不读用户风格库。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import style_author_fixture as fixture

from halcon_mcp import __version__, style
from halcon_mcp.guidance import GUIDANCE_TEXT
from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
from halcon_mcp.runtime.tools import (
    RuntimeToolContext,
    edit_hdevelop_code,
    read_hdevelop_code,
    run_hdevelop,
    validate_hdevelop,
)

ROOT = Path(__file__).resolve().parents[1]
PROMPT = "在现有过程中先筛选面积为 100 到 99999 像素的连通区域，再计算所选区域的中心并返回数量。仅在有合格区域时计算中心，空结果返回零和空坐标。"
HALCON = "24.11.1.0"
SOURCE = "measure.hdev"
SETUP = """* 用两组独立的矩形模拟连续两帧，检验结果是否跨帧残留
gen_rectangle1 (Hit, 10, 30, 20, 40)
gen_rectangle1 (Miss, 10, 30, 14, 34)
concat_obj (Hit, Miss, Samples)

* 每次只向待测逻辑传入一帧 Region
for Frame := 1 to 2 by 1
  select_obj (Samples, Region, Frame)
"""
STUB = """  Number := 0
  Row := []
  Column := []"""
SAVE = """
  * 分开保存每帧返回值，便于调用方逐项核对
  if (Frame = 1)
    HitNumber := Number
    HitRow := Row
    HitColumn := Column
  else
    MissNumber := Number
    MissRow := Row
    MissColumn := Column
  endif
endfor"""
EXPECTED = {
    "HitNumber": [1], "HitRow": [15], "HitColumn": [35],
    "MissNumber": [0], "MissRow": [], "MissColumn": [],
}


def fresh_run(label: str) -> Path:
    temp = ROOT / "tmp"
    temp.mkdir(exist_ok=True)
    if temp.resolve() != temp:
        raise ValueError("tmp 必须位于当前工作树内")
    return Path(tempfile.mkdtemp(dir=temp, prefix=f"108-{label}-"))


def read(ctx: RuntimeToolContext, path: Path, sha: str) -> list[dict[str, Any]]:
    result = read_hdevelop_code(ctx, str(path), "main", expected_sha256=sha, format="json")
    assert result["ok"] and not result["incomplete_semantic_view"], result
    assert result["file_sha256"] == sha == fixture.sha(path.read_bytes())
    return result["lines"]


def prepare(work: Path) -> dict[str, Any]:
    project = work / "project"
    library = work / "library"
    profile = fixture.build(library, fixture.decisions())
    previous = os.environ.get("HALCON_MCP_STYLE_HOME")
    try:
        os.environ["HALCON_MCP_STYLE_HOME"] = str(library)
        style.use_profile("two-space", project)
    finally:
        if previous is None:
            del os.environ["HALCON_MCP_STYLE_HOME"]
        else:
            os.environ["HALCON_MCP_STYLE_HOME"] = previous
    rules = project / "halcon-mcp"
    metadata = json.loads((rules / "metadata.json").read_bytes())
    assert metadata["origin_sha256"] == profile["global_sha256"]
    for name, digest in metadata["files"].items():
        assert fixture.sha((rules / name).read_bytes()) == digest

    path = project / SOURCE
    ctx = RuntimeToolContext(None, work / "runs", home=work, allowed_roots=(project,))
    code = "\n".join((SETUP, STUB, SAVE))
    request = dict(mode="create", code=code, halcon_version=HALCON)
    preview = edit_hdevelop_code(ctx, str(path), dry_run=True, **request)
    assert preview["ok"] and preview["preview"]["code"] == code and not path.exists(), preview
    commit = edit_hdevelop_code(ctx, str(path), dry_run=False, **request)
    assert commit["ok"] and commit["file_sha256"] == preview["predicted_sha256"], commit
    sha = commit["file_sha256"]
    assert [line["text"] for line in read(ctx, path, sha)] == code.splitlines()
    return {
        "version": __version__, "source": sha, "prompt": fixture.sha(PROMPT.encode()),
        "guidance": fixture.sha(GUIDANCE_TEXT.encode()), "profile": metadata["composition"][-1],
        "standard": metadata["files"][fixture.MAIN], "r02": metadata["files"]["r02.json"],
    }


def check_output(ctx: RuntimeToolContext, path: Path, sha: str) -> dict[str, Any]:
    validation = validate_hdevelop(ctx, str(path), "main", validation_level="body", expected_sha256=sha)
    assert validation["ok"] and validation["body_verified"] and not validation["executed"], validation
    assert validation["script_sha256"] == sha
    result = run_hdevelop(ctx, str(path), outputs=list(EXPECTED), capture_policy="none")
    assert result["ok"] and result["script_sha256"] == result["executed_script_sha256"] == sha, result
    assert result["halcon_version"] == HALCON
    values = {key: result["variables"][key]["items"] for key in EXPECTED}
    assert values == EXPECTED, values
    return {"body_parse": validation["coverage"]["body_parse"]["status"],
            "halcon_version": result["halcon_version"], "executed_script_sha256": sha,
            "variables": values}


def control(work: Path, ctx: RuntimeToolContext, sha: str) -> dict[str, Any]:
    """手写对照，只在独立工具副本运行。任何客户端都不会收到这段代码。"""
    path = work / "project" / SOURCE
    before = read(ctx, path, sha)
    start, = [line["body_line"] for line in before if line["text"] == STUB.splitlines()[0]]
    replacement = [
        "  * 排除小噪点与超大背景，避免计入无效目标",
        "  MinArea := 100",
        "  connection (Region, Connected)",
        "  select_shape (Connected, Selected, 'area', 'and', MinArea, 99999)",
        "",
        "  * 空帧清空坐标，避免沿用上一帧的中心",
        "  Row := []",
        "  Column := []",
        "  count_obj (Selected, Number)",
        "  if (Number > 0)",
        "    area_center (Selected, Area, Row, Column)",
        "  endif",
    ]
    edits = [{"operation": "replace", "procedure": "main", "kind": "auto",
              "start_line": start, "end_line": start + len(STUB.splitlines()) - 1,
              "expected_text": STUB, "new_lines": replacement}]
    preview = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=True)
    assert preview["ok"] and preview["edits_applied"] == 1, preview
    assert fixture.sha(path.read_bytes()) == sha
    diff = preview["diff"].splitlines()[2:]
    assert [s[1:] for s in diff if s.startswith("-")] == ["  Number := 0"]
    assert [s[1:] for s in diff if s.startswith("+")] == replacement[:6] + replacement[8:]
    commit = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=False)
    assert commit["ok"] and commit["new_file_sha256"] == preview["new_file_sha256"], commit
    new_sha = commit["new_file_sha256"]
    lines = read(ctx, path, new_sha)
    original = [line["text"] for line in before]
    expected = original[:start - 1] + replacement + original[edits[0]["end_line"]:]
    assert lines == [
        {"body_line": n, "procedure": "main", "text": text,
         "kind": "comment" if not text.strip() or text.lstrip().startswith("*") else "statement"}
        for n, text in enumerate(expected, 1)
    ]
    return {"edits": edits, "diff": preview["diff"], "diff_summary": commit["diff_summary"],
            "new_file_sha256": new_sha, "lines": lines, **check_output(ctx, path, new_sha)}


if __name__ == "__main__":
    work = fresh_run("control")
    print(work, flush=True)
    snapshot = prepare(work)
    cfg = RuntimeWorkerConfig(python=Path(os.environ["HALCON_MCP_RUNTIME_PYTHON"]),
                              home=work, allowed_roots=(work / "project",))
    controller = RuntimeController(cfg)
    try:
        ctx = RuntimeToolContext(controller, cfg.resolved_runs_dir(), home=work,
                                 allowed_roots=cfg.allowed_roots)
        evidence = {"snapshot": snapshot, **control(work, ctx, snapshot["source"])}
        (work / "control.json").write_text(fixture.json_text(evidence), encoding="utf-8")
        print(fixture.json_text({k: v for k, v in evidence.items() if k not in ("lines", "edits")}))
    finally:
        controller.close()
