"""#51：通过公共 Runtime 创建入口覆盖 Tuple 长度表达式。"""

from __future__ import annotations

from pathlib import Path

import pytest

from halcon_mcp.runtime import tools as runtime_tools


@pytest.mark.parametrize("dry_run", [True, False])
def test_create_accepts_tuple_length_assignment(tmp_path: Path, dry_run: bool) -> None:
    ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    path = tmp_path / "tuple_length.hdev"
    code = "RunRow := [10, 20, 30]\nNumRuns := |RunRow|"

    result = runtime_tools.edit_hdevelop_code(
        ctx, str(path), mode="create", code=code, dry_run=dry_run,
    )

    assert result["ok"] is True, result
    assert result["committed"] is (not dry_run)
    assert result["preview"]["code"] == code
    assert path.exists() is (not dry_run)
    if not dry_run:
        readback = runtime_tools.read_hdevelop_code(ctx, str(path))
        assert readback["ok"] is True
        assert [line["text"] for line in readback["lines"]] == code.split("\n")


@pytest.mark.parametrize("suffix", [".hdev", ".hdvp"])
def test_create_preserves_tuple_expressions_and_source(tmp_path: Path, suffix: str) -> None:
    ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    path = tmp_path / f"tuple_expressions{suffix}"
    code = "\n".join([
        "* 中文注释：长度 |Tuple| 与 XML <>&",
        "",
        "RunRow := [10, 20, 30]",
        "NumRuns := |RunRow|",
        "SameLength := |RunRow| = |RunRow|",
        "CombinedLength := |RunRow| + |RunRow|",
        "NestedLength := (|RunRow| + (|RunRow| * 2))",
        "if (|RunRow| > 0)",
        "    Text := '中文 <>& \\'引号\\' |'",
        '    DoubleQuoted := "中文 <>& |"',
        "    NumRuns := |RunRow|   ",
        "endif",
    ])
    kwargs = {} if suffix == ".hdev" else {
        "procedure": path.stem,
        "parameters": [{"name": "OutputLength", "direction": "out"}],
    }
    preview = runtime_tools.edit_hdevelop_code(
        ctx, str(path), mode="create", code=code, dry_run=True, **kwargs,
    )
    assert preview["ok"] is True, preview
    assert not path.exists()
    created = runtime_tools.edit_hdevelop_code(
        ctx, str(path), mode="create", code=code, **kwargs,
    )
    assert created["ok"] is True, created
    assert created["file_sha256"] == preview["predicted_sha256"]
    readback = runtime_tools.read_hdevelop_code(ctx, str(path))
    assert readback["ok"] is True
    assert [line["text"] for line in readback["lines"]] == code.split("\n")
    if suffix == ".hdvp":
        assert readback["procedures"][0]["name"] == path.stem
        assert readback["procedures"][0]["interface"]["control_outputs"] == ["OutputLength"]


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("statement", [
    "Value := '未闭合", 'Value := "未闭合', "Value := (|Tuple|", "Value := [1, 2",
    "Value := 1)", "Value :=", "Value := |Tuple| +", "Value := |Tuple|,",
    "Value := 1 \\",
])
def test_create_rejects_incomplete_source_at_code_line(
    tmp_path: Path, dry_run: bool, statement: str,
) -> None:
    ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    path = tmp_path / "invalid.hdev"
    result = runtime_tools.edit_hdevelop_code(
        ctx, str(path), mode="create", code=f"* 中文注释\n{statement}", dry_run=dry_run,
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_source"
    assert result["location"] == "code 第 2 行"
    assert not path.exists()
