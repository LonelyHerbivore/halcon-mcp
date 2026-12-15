"""#105 — 通过 Runtime 工具回执、SHA 和文件字节验证混合行编辑。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.assets import bundled_files
from halcon_mcp.runtime.tools import (
    RuntimeToolContext,
    edit_hdevelop_code,
    read_hdevelop_code,
    run_hdevelop,
    validate_hdevelop,
)

BEFORE = "Before := 0"
AFTER = "After := 2"
OLD = ["* 原注释", "", "A := 1"]
INSERT = {"procedure": "main", "operation": "insert", "start_line": 2}
REPLACE = {
    "procedure": "main", "operation": "replace", "start_line": 2, "end_line": 4,
    "expected_text": "\n".join(OLD),
}
COMMENT = {**REPLACE, "end_line": 2, "expected_text": OLD[0]}


@pytest.fixture
def ctx(tmp_path: Path) -> RuntimeToolContext:
    return RuntimeToolContext(None, tmp_path / "runs", allowed_roots=(tmp_path,), home=tmp_path)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "mixed.hdev"
    # 外层 XML 缩进、元数据、自闭合行和实体拼写都不能由整文件序列化替代。
    path.write_bytes((
        '\ufeff<hdevelop><procedure name="main"><interface/><body>\n'
        '  <l>Before := &#48;</l>\n'
        '  <c as_id="1">* 原注释</c>\n'
        '  <c/>\n'
        '  <l as_id="2">A := 1</l>\n'
        '  <l>After := &#50;</l>\n'
        '</body></procedure></hdevelop>\n'
    ).encode())
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(ctx: RuntimeToolContext, path: Path, sha: str | None = None) -> dict[str, Any]:
    result = read_hdevelop_code(ctx, str(path), "main", expected_sha256=sha, format="json")
    assert result["ok"] and not result["incomplete_semantic_view"], result
    assert result["file_sha256"] == _sha(path)
    return result


def _check_lines(read: dict[str, Any], kinds: str, texts: list[str]) -> None:
    assert read["lines"] == [
        {"procedure": "main", "body_line": i, "kind": "comment" if k == "c" else "statement",
         "text": text}
        for i, (k, text) in enumerate(zip(kinds, texts, strict=True), 1)
    ]


def _apply(
    ctx: RuntimeToolContext, path: Path, edits: list[dict[str, Any]], *,
    removed: list[str], added: list[str], detail: str = "full",
    hunk_header: str | None = None,
) -> dict[str, Any]:
    sha = _read(ctx, path)["file_sha256"]
    preview = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=True, detail=detail)
    assert preview["ok"] and preview["validation"]["status"] == "UNVERIFIED", preview
    assert preview["edits_applied"] == len(edits) and not preview["validation"]["executed"]
    diff = preview["diff"].splitlines()[2:]
    assert "\0" not in preview["diff"]
    if hunk_header is not None:
        assert [line for line in diff if line.startswith("@@")] == [hunk_header], diff
    assert [line[1:] for line in diff if line.startswith("-")] == removed
    assert [line[1:] for line in diff if line.startswith("+")] == added
    assert _sha(path) == sha
    commit = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=False, detail=detail)
    assert commit["ok"] and commit["source_sha256"] == sha, commit
    assert commit["new_file_sha256"] == preview["new_file_sha256"] == _sha(path)
    assert commit["edits_applied"] == len(edits) and not commit["validation"]["executed"]
    if ctx.enabled:
        assert commit["validation"]["status"] == "PASS"
    if detail == "full":
        assert commit["diff"] == preview["diff"]
    else:
        assert "diff" not in commit
        assert commit["diff_summary"] == {
            "files_changed": 1, "hunks": 1, "lines_added": len(added), "lines_removed": len(removed),
        }
    return _read(ctx, path, commit["new_file_sha256"])


@pytest.mark.parametrize("operation,kind", [("insert", {}), ("insert", {"kind": "auto"}),
                                            ("replace", {"kind": "auto"})])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_mixed_block_preserves_layout_and_all_other_bytes(
    ctx: RuntimeToolContext, source: Path, operation: str, kind: dict[str, str], newline: str,
) -> None:
    eol = newline.encode()
    raw = source.read_bytes().replace(b"\n", eol)
    source.write_bytes(raw)
    lines = ["    * 中文  ", "    Label := 'a*b'  ", "", "", "  \t", "        B := 3"]
    block = ["<c>    * 中文  </c>", "<l>    Label := 'a*b'  </l>", "<c></c>", "<c></c>",
             "<c>  \t</c>", "<l>        B := 3</l>"]
    insert = operation == "insert"
    edit = {**(INSERT if insert else REPLACE), **kind, "new_text": newline.join([*lines, ""])}
    # 替换时原选区和新文本共有的一条空行在统一差异中作为上下文保留。
    read = _apply(ctx, source, [edit], removed=[] if insert else [OLD[0], OLD[2]],
                  added=lines if insert else lines[:2] + lines[3:])
    start = raw.index(b'  <c as_id')
    end = start if insert else raw.index(b"  <l>After")
    assert source.read_bytes() == raw[:start] + b"".join(
        b"  " + node.encode() + eol for node in block
    ) + raw[end:]
    _check_lines(read, "lclcccl" + ("ccl" if insert else "") + "l",
                 [BEFORE, *lines, *(OLD if insert else []), AFTER])


@pytest.mark.parametrize("kind", ["auto", "statement"])
@pytest.mark.parametrize("detail", ["full", "compact"])
def test_pure_statements_remove_comments_and_blanks(
    ctx: RuntimeToolContext, source: Path, kind: str, detail: str,
) -> None:
    lines = ["A := 3", "B := A * 2"]
    edit = {**REPLACE, "kind": kind, "new_lines": lines}
    read = _apply(ctx, source, [edit], removed=OLD, added=lines, detail=detail)
    _check_lines(read, "llll", [BEFORE, *lines, AFTER])


@pytest.mark.parametrize("kind", ["auto", "statement"])
@pytest.mark.parametrize("detail", ["compact", "full"])
def test_repeated_block_diff_removes_only_selected_lines(
    ctx: RuntimeToolContext, tmp_path: Path, kind: str, detail: str,
) -> None:
    path = tmp_path / "repeated.hdev"
    block = ["* 分段", "", "Tail := 8"]
    lines = ["", *block, "", *block, ""]
    _check_lines(_create(ctx, path, "\n".join(lines)), "ccclccclc", lines)
    edit = {**REPLACE, "kind": kind, "expected_text": "\n".join(block), "new_text": "B := 4"}
    # 统一差异包含三行 Procedure 元数据。正文 2–4 行在差异视图中为 5–7 行。
    read = _apply(ctx, path, [edit], removed=block, added=["B := 4"], detail=detail,
                  hunk_header="@@ -2,9 +2,7 @@")
    _check_lines(read, "clccclc", ["", "B := 4", "", *block, ""])


def test_identical_lines_in_separate_edits_do_not_cancel_each_other(
    ctx: RuntimeToolContext, source: Path,
) -> None:
    edits = [
        {**INSERT, "start_line": 5, "position": "after", "new_lines": OLD},
        {**REPLACE, "operation": "delete"},
    ]
    read = _apply(ctx, source, edits, removed=OLD, added=OLD, detail="compact")
    _check_lines(read, "llccl", [BEFORE, AFTER, *OLD])


def test_identical_result_keeps_empty_preview_and_summary(
    ctx: RuntimeToolContext, tmp_path: Path,
) -> None:
    path = tmp_path / "unchanged.hdev"
    sha = _create(ctx, path, "A := 1\nA := 1")["file_sha256"]
    edits = [
        {**INSERT, "start_line": 1, "new_text": "A := 1"},
        {"procedure": "main", "operation": "delete", "start_line": 2, "expected_text": "A := 1"},
    ]
    preview = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=True)
    assert preview["ok"] and not preview["changed"] and preview["diff"] == ""
    commit = edit_hdevelop_code(ctx, str(path), sha, edits, dry_run=False)
    assert commit["ok"] and commit["new_file_sha256"] == _sha(path) == sha
    assert commit["diff_summary"] == {
        "files_changed": 0, "hunks": 0, "lines_added": 0, "lines_removed": 0,
    }


@pytest.mark.parametrize("kind", [{}, {"kind": "auto"}])
@pytest.mark.parametrize("index,old,new", [(2, OLD[0], "* 说明  "), (4, OLD[2], "B := 5")])
def test_same_kind_only_patches_node_text(
    ctx: RuntimeToolContext, source: Path, kind: dict[str, str], index: int, old: str, new: str,
) -> None:
    raw = source.read_bytes()
    edit = {**REPLACE, **kind, "start_line": index, "end_line": index,
            "expected_text": old, "new_text": new}
    _apply(ctx, source, [edit], removed=[old], added=[new])
    assert source.read_bytes() == raw.replace(old.encode(), new.encode())


@pytest.mark.parametrize("fields,kinds,lines", [
    ({"new_text": "A := 1\n"}, "l", ["A := 1"]),
    ({"new_text": "A := 1\n\n"}, "lc", ["A := 1", ""]),
    ({"new_lines": ["A := 1", "", "  "]}, "lcc", ["A := 1", "", "  "]),
    ({"new_lines": ["B := 3", ""]}, "lc", ["B := 3", ""]),
])
def test_auto_converts_comment_and_counts_terminators(
    ctx: RuntimeToolContext, source: Path, fields: dict[str, Any], kinds: str, lines: list[str],
) -> None:
    read = _apply(ctx, source, [{**COMMENT, "kind": "auto", **fields}],
                  removed=[OLD[0]], added=lines)
    _check_lines(read, "l" + kinds + "cll", [BEFORE, *lines, *OLD[1:], AFTER])


def test_auto_converts_statement_to_comment(ctx: RuntimeToolContext, source: Path) -> None:
    edit = {**REPLACE, "start_line": 4, "expected_text": OLD[2], "kind": "auto", "new_text": "* 新"}
    read = _apply(ctx, source, [edit], removed=[OLD[2]], added=["* 新"])
    _check_lines(read, "lcccl", [BEFORE, *OLD[:2], "* 新", AFTER])


def test_preview_exposes_type_change_even_if_text_is_identical(
    ctx: RuntimeToolContext, source: Path,
) -> None:
    # 旧文件有不带星号的注释，改成语句后不能给出空 diff。
    source.write_bytes(source.read_bytes().replace(OLD[0].encode(), b"B := 3"))
    edit = {**COMMENT, "expected_text": "B := 3", "kind": "auto", "new_text": "B := 3"}
    read = _apply(ctx, source, [edit], removed=["[comment] B := 3"], added=["[statement] B := 3"])
    _check_lines(read, "llcll", [BEFORE, "B := 3", *OLD[1:], AFTER])


def test_explicit_comment_accepts_blanks(ctx: RuntimeToolContext, source: Path) -> None:
    lines = ["  * 说明", "  "]
    read = _apply(ctx, source, [{**REPLACE, "kind": "comment", "new_lines": lines}],
                  removed=OLD, added=lines)
    _check_lines(read, "lccl", [BEFORE, *lines, AFTER])


def test_delete_keeps_adjacent_bytes(ctx: RuntimeToolContext, source: Path) -> None:
    raw = source.read_bytes()
    read = _apply(ctx, source, [{**REPLACE, "operation": "delete"}], removed=OLD, added=[])
    _check_lines(read, "ll", [BEFORE, AFTER])
    assert source.read_bytes() == raw[:raw.index(b'  <c as_id')] + raw[raw.index(b"  <l>After"):]


def _reject(
    ctx: RuntimeToolContext, path: Path, edits: list[dict[str, Any]], code: str = "invalid_edit",
    *, sha: str | None = None, detail: str = "compact",
) -> dict[str, Any]:
    original = _sha(path)
    errors = []
    for dry_run in (True, False):
        result = edit_hdevelop_code(ctx, str(path), sha or original, edits,
                                     dry_run=dry_run, detail=detail)
        assert not result["ok"] and result["error"]["code"] == code, result
        assert _sha(path) == original
        if code == "file_changed":
            assert result["file_sha256"] == original
        errors.append(result["error"])
    assert errors[0] == errors[1]
    return errors[0]


@pytest.mark.parametrize("target", [INSERT, REPLACE])
@pytest.mark.parametrize("kind,lines", [
    ("statement", ["A := 2", "  * 非语句"]), ("statement", ["A := 2", ""]),
    ("statement", ["  "]), ("comment", ["* 合法", "B := 3"]),
    ("auto", ["A := 2", "* 含\n换行"]), ("auto", ["\r"]), ("auto", ["B := 3\r\n"]),
])
def test_invalid_new_lines_do_not_report_selection_conflict(
    ctx: RuntimeToolContext, source: Path, target: dict[str, Any], kind: str, lines: list[str],
) -> None:
    error = _reject(ctx, source, [{**target, "kind": kind, "new_lines": lines}])
    assert "lines" not in error


@pytest.mark.parametrize("target", [INSERT, REPLACE])
@pytest.mark.parametrize("fields", [{}, {"new_lines": []}])
def test_missing_payload_and_empty_array_reject_without_writing(
    ctx: RuntimeToolContext, source: Path, target: dict[str, Any], fields: dict[str, Any],
) -> None:
    edit = {**target, "kind": "auto", **fields}
    error = _reject(ctx, source, [edit])
    assert "lines" not in error
    _reject(ctx, source, [{**INSERT, "start_line": 1, "new_text": "X := 1"}, edit], detail="full")
    omitted = _reject(ctx, source, [{**target, **fields}])
    if target == REPLACE:
        assert [line["text"] for line in omitted["lines"]] == OLD
        _reject(ctx, source, [{**edit, "expected_text": "stale"}], "expected_text_mismatch")


@pytest.mark.parametrize("fields", [{"new_text": ""}, {"new_lines": [""]}, {"text": ""}])
def test_explicit_blank_still_writes_one_line(
    ctx: RuntimeToolContext, source: Path, fields: dict[str, Any],
) -> None:
    edit = {**REPLACE, "kind": "auto", **fields}
    read = _apply(ctx, source, [edit], removed=[OLD[0], OLD[2]], added=[], detail="compact")
    _check_lines(read, "lcl", [BEFORE, "", AFTER])


@pytest.mark.parametrize("detail", ["compact", "full"])
def test_omitted_kind_protects_selection_and_keeps_diagnostics(
    ctx: RuntimeToolContext, source: Path, detail: str,
) -> None:
    mixed = _reject(ctx, source, [{**REPLACE, "new_text": "B := 2"}], detail=detail)
    assert mixed["procedure"] == "main" and mixed["suggestion"]
    assert (mixed["start_line"], mixed["end_line"]) == (2, 4)
    assert mixed["lines"] == [
        {"body_line": 2, "kind": "comment", "text": OLD[0]},
        {"body_line": 3, "kind": "comment", "text": ""},
        {"body_line": 4, "kind": "statement", "text": OLD[2]},
    ]
    missing_star = _reject(ctx, source, [{**COMMENT, "new_text": "B := 2"}], detail=detail)
    assert "lines" not in missing_star and "*" in missing_star["message"]
    explicit = _reject(ctx, source, [{**COMMENT, "kind": "statement", "new_text": "B := 2"}])
    assert explicit["lines"] == mixed["lines"][:1]


def test_error_order_and_atomic_batch(ctx: RuntimeToolContext, source: Path) -> None:
    first = {**INSERT, "kind": "auto", "new_lines": ["* 头部", "", "B := 2"]}
    wrong = {**REPLACE, "expected_text": AFTER, "new_lines": ["A := 3"]}
    _reject(ctx, source, [wrong], "invalid_argument", sha="wrong")
    _reject(ctx, source, [wrong], "invalid_argument", sha="0" * 64, detail="other")
    _reject(ctx, source, [wrong], "file_changed", sha="0" * 64)
    mismatch = _reject(ctx, source, [first, wrong], "expected_text_mismatch")
    assert mismatch["expected_text"] == AFTER and mismatch["actual_text"] == "\n".join(OLD)
    assert [item["text"] for item in mismatch["context"]] == [BEFORE, *OLD, AFTER]
    assert mismatch["closest_match"]["status"] == "unique"
    assert mismatch["closest_match"]["start_line"] == 5
    assert "lines" not in mismatch
    replacement = {**REPLACE, "kind": "auto", "new_text": "* 新\nB := 2"}
    for edits in ([first, first], [replacement, {**COMMENT, "operation": "delete"}]):
        assert "重叠" in _reject(ctx, source, edits)["message"]
    _reject(ctx, source, [first, {**replacement, "new_lines": ["B := 3\n"]}])


def _create(ctx: RuntimeToolContext, path: Path, code: str) -> dict[str, Any]:
    version = None if ctx.enabled else "24.11.1.0"
    preview = edit_hdevelop_code(ctx, str(path), mode="create", code=code,
                                 halcon_version=version, dry_run=True)
    assert preview["ok"] and preview["preview"]["code"] == code, preview
    assert preview["validation"]["status"] == "UNVERIFIED" and not path.exists()
    commit = edit_hdevelop_code(ctx, str(path), mode="create", code=code,
                                halcon_version=version, dry_run=False)
    assert commit["ok"] and commit["created"] and not commit["validation"]["executed"], commit
    assert commit["file_sha256"] == preview["predicted_sha256"] == _sha(path)
    if ctx.enabled:
        assert commit["validation"]["status"] == "PASS"
    return _read(ctx, path, commit["file_sha256"])


def _compare_paths(ctx: RuntimeToolContext, folder: Path) -> tuple[Path, Path, str]:
    direct, staged = folder / "direct.hdev", folder / "staged.hdev"
    head = ["* 记录计算上限", "Base := 2", ""]
    anchor = "Label := 'a*b'  "
    body = [
        "* 仅累计正区间的整数", "Result := 0", "if (Base > 0)",
        "    for I := 1 to Base by 1", "        Result := Result + I", "    endfor", "endif",
    ]
    lines = [*head, anchor, *body]
    created = _create(ctx, direct, "\r\n".join(lines))
    _check_lines(created, "clclcllllll", lines)
    old = ["* 占位", "Result := -1"]
    initial = _create(ctx, staged, "\n".join([anchor, *old]))
    _check_lines(initial, "lcl", [anchor, *old])
    edits = [
        {**INSERT, "start_line": 1, "kind": "auto", "new_lines": head},
        {**REPLACE, "end_line": 3, "expected_text": "\n".join(old), "kind": "auto",
         "new_text": "\r\n".join(body) + "\r\n"},
    ]
    edited = _apply(ctx, staged, edits, removed=old, added=head + body, detail="compact")
    _check_lines(edited, "clclcllllll", lines)
    assert direct.read_bytes() == staged.read_bytes()
    assert created["file_sha256"] == edited["file_sha256"]
    return direct, staged, edited["file_sha256"]


def test_batch_uses_original_snapshot_and_matches_create(ctx: RuntimeToolContext, tmp_path: Path) -> None:
    _compare_paths(ctx, tmp_path)


def test_create_and_insert_classify_whitespace_and_literals_identically(
    ctx: RuntimeToolContext, tmp_path: Path,
) -> None:
    direct, staged = tmp_path / "full.hdev", tmp_path / "append.hdev"
    block = ["    * 中文注释  ", "", "", " \t ", "    A := 'a*b & <x>'  "]
    created = _create(ctx, direct, "\n".join([BEFORE, *block]))
    _create(ctx, staged, BEFORE)
    edit = {**INSERT, "start_line": 1, "position": "after", "new_lines": block}
    edited = _apply(ctx, staged, [edit], removed=[], added=block)
    for read in (created, edited):
        _check_lines(read, "lccccl", [BEFORE, *block])
    assert direct.read_bytes() == staged.read_bytes()


def test_bundled_manual_skill_edit_example(ctx: RuntimeToolContext, tmp_path: Path) -> None:
    skill = bundled_files("skills/halcon-style-develop")["SKILL.md"].decode()
    edits = json.loads(skill.split("```json", 1)[1].split("```", 1)[0])
    assert [(item["operation"], item["kind"]) for item in edits] == [
        ("insert", "auto"), ("replace", "auto"),
    ]
    path = tmp_path / "example.hdev"
    old = ["* 占位", "Result := -1"]
    _create(ctx, path, "\n".join([BEFORE, *old]))
    head = edits[0]["new_lines"]
    body = edits[1]["new_text"].splitlines()
    read = _apply(ctx, path, edits, removed=old, added=head + body)
    _check_lines(read, "clclcllllll", [*head, BEFORE, *body])


@pytest.mark.skipif(not os.getenv("HALCON_MCP_RUNTIME_PYTHON"), reason="UNVERIFIED: 未指定真实 Runtime")
def test_real_hdevengine_mixed_edit(tmp_path: Path) -> None:
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig

    config = RuntimeWorkerConfig(
        python=Path(os.environ["HALCON_MCP_RUNTIME_PYTHON"]), home=tmp_path, allowed_roots=(tmp_path,),
    )
    controller = RuntimeController(config)
    ctx = RuntimeToolContext(controller, config.resolved_runs_dir(), home=tmp_path, allowed_roots=(tmp_path,))
    try:
        direct, staged, sha = _compare_paths(ctx, tmp_path)
        for path in (direct, staged):
            parsed = validate_hdevelop(ctx, str(path), "main", validation_level="body", expected_sha256=sha)
            assert parsed["ok"] and parsed["script_sha256"] == sha, parsed
            assert not parsed["executed"] and parsed["body_verified"]
            assert parsed["coverage"]["body_parse"]["status"] == "PASS", parsed["coverage"]
            result = run_hdevelop(ctx, str(path), outputs=["Result", "Label"], capture_policy="none")
            assert result["ok"] and result["script_sha256"] == result["executed_script_sha256"] == sha, result
            assert result["variables"]["Result"]["items"] == [3]
            assert result["variables"]["Label"]["items"] == ["a*b"]
            print(path.name, result["halcon_version"], sha, "Result=3 Label=a*b")
    finally:
        controller.close()
