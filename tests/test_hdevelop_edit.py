"""#41：HDevelop 编辑公共 Runtime seam 测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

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




def test_runtime_default_uses_current_user_permissions(tmp_path: Path) -> None:
    """没有 --allow-root 时也能对当前账户可访问的目录完成创建、读取和编辑。"""
    workspace = tmp_path / "arbitrary-project" / "nested"
    ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=tmp_path / "runs")
    path = workspace / "generated.hdev"
    original = "Value := 1"

    preview = runtime_tools.edit_hdevelop_code(
        ctx, str(path), mode="create", code=original, dry_run=True,
    )
    assert preview["ok"] is True
    assert not path.exists()

    created = runtime_tools.edit_hdevelop_code(ctx, str(path), mode="create", code=original)
    assert created["ok"] is True
    assert path.is_file()
    assert created["file_sha256"] == preview["predicted_sha256"]

    readback = runtime_tools.read_hdevelop_code(ctx, str(path))
    assert readback["ok"] is True
    assert readback["lines"][0]["text"] == original
    edited = runtime_tools.edit_hdevelop_code(
        ctx, str(path), readback["file_sha256"],
        [{"procedure": "main", "operation": "replace", "start_line": 1,
          "expected_text": original, "new_text": "Value := 2"}],
    )
    assert edited["ok"] is True
    assert runtime_tools.read_hdevelop_code(ctx, str(path))["lines"][0]["text"] == "Value := 2"
    refused = runtime_tools.edit_hdevelop_code(ctx, str(path), mode="create", code=original)
    assert refused["error"]["code"] == "target_exists"

    procedure = workspace / "sample_procedure.hdvp"
    lib = runtime_tools.edit_hdevelop_code(
        ctx, str(procedure), mode="create", code="OutValue := InValue + 1",
        procedure="sample_procedure",
        parameters=[{"name": "InValue", "base_type": "ctrl", "direction": "in"},
                    {"name": "OutValue", "base_type": "ctrl", "direction": "out"}],
    )
    assert lib["ok"] is True
    assert runtime_tools.read_hdevelop_code(ctx, str(procedure))["ok"] is True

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


def test_edit_duplicate_positions_are_rejected_not_crashing(workdir: Path) -> None:
    """同一位置的两次插入必须结构化拒绝：旧实现会抛 TypeError 冒出协议层。"""
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[
            {"procedure": "main", "operation": "insert", "start_line": 2, "new_text": "A := 0"},
            {"procedure": "main", "operation": "insert", "start_line": 2, "new_text": "B := 0"},
        ],
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_edit"
    assert path.read_bytes() == before


def test_edit_multiline_replaces_tags_not_escaped_text(workdir: Path) -> None:
    """多行替换必须重建 <l> 标签；旧实现把 "A := 9" 当正文写进 <body>。"""
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[{
            "procedure": "main", "operation": "replace", "start_line": 2, "end_line": 3,
            "new_lines": ["Value := 9", "* 新注释", "Value := 10"],
        }],
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_edit"
    assert path.read_bytes() == before

    ok = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[{
            "procedure": "main", "operation": "replace", "start_line": 2, "end_line": 3,
            "new_lines": ["Value := 9", "Value := 10"],
        }],
    )
    assert ok["ok"] is True
    after = path.read_bytes()
    assert b"<l>Value := 9</l>" in after and b"<l>Value := 10</l>" in after
    reread = runtime_tools.read_hdevelop_code(_ctx(workdir), str(path))
    assert [line["text"] for line in reread["lines"]] == [
        "* keep & comment", "Value := 9", "Value := 10",
    ]


def test_edit_delete_on_shared_line_keeps_sibling_nodes(workdir: Path) -> None:
    """同一物理行上的两个节点：删除其一不得连带删掉另一个（旧实现整行删除）。"""
    path = workdir / "shared.hdev"
    path.write_text(
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '<procedure name="main"><interface/><body>\n'
        '<c>* a</c><c/>\n<l>A := 1</l><l>B := 2</l>\n</body></procedure>\n</hdevelop>\n',
        encoding="utf-8",
    )
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
        edits=[{"procedure": "main", "operation": "delete", "start_line": 2}],
    )
    assert result["ok"] is True
    after = path.read_bytes()
    assert b"<c>* a</c>" in after and b"<c/>" not in after
    assert b"<l>A := 1</l>" in after and b"<l>B := 2</l>" in after
    reread = runtime_tools.read_hdevelop_code(_ctx(workdir), str(path))
    assert [line["text"] for line in reread["lines"]] == ["* a", "A := 1", "B := 2"]


def test_edit_insert_into_empty_body_keeps_valid_xml(workdir: Path) -> None:
    path = workdir / "empty.hdev"
    path.write_text(
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '<procedure name="main"><interface/><body>\n    </body></procedure>\n</hdevelop>\n',
        encoding="utf-8",
    )
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
        edits=[{"procedure": "main", "operation": "insert", "start_line": 1,
                "new_text": "Value := 1"}],
    )
    assert result["ok"] is True
    reread = runtime_tools.read_hdevelop_code(_ctx(workdir), str(path))
    assert reread["ok"] is True
    assert [line["text"] for line in reread["lines"]] == ["Value := 1"]


def test_edit_rejects_node_kind_change_without_delete_insert(workdir: Path) -> None:
    """把注释原地改成语句会写出不合法的 <c> 文本；必须显式 delete + insert。"""
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[{"procedure": "main", "operation": "replace", "start_line": 1,
                "kind": "statement", "new_text": "Value := 0"}],
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_edit"
    assert path.read_bytes() == before


def test_edit_rejects_utf16_source_instead_of_mis_encoding(workdir: Path) -> None:
    path = workdir / "utf16.hdev"
    raw = SOURCE.decode("utf-8").replace('encoding="utf-8"', 'encoding="utf-16"')
    path.write_bytes(raw.encode("utf-16"))
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[{"procedure": "main", "operation": "replace", "start_line": 2,
                "new_text": "Value := 9"}],
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "unsupported_encoding"
    assert path.read_bytes() == before


def test_edit_validation_is_explicit_and_never_claims_execution(workdir: Path) -> None:
    """执行未启用时只能报结构校验；dry_run 不启动校验也不写文件。"""
    path = _write(workdir)
    before = path.read_bytes()
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(before).hexdigest(),
        edits=[{"procedure": "main", "operation": "replace", "start_line": 2,
                "new_text": "Value := 9"}],
        dry_run=True,
    )
    assert result["ok"] is True
    assert result["validation"]["validation_level"] == "structure"
    assert result["validation"]["executed"] is False
    assert result["validation"]["status"] == "UNVERIFIED"
    assert path.read_bytes() == before


def test_edit_failure_before_load_validation_leaves_file_untouched(workdir: Path) -> None:
    """候选未通过非执行加载时不得落盘，并带回校验证据。"""
    path = _write(workdir)
    before = path.read_bytes()
    calls: list[Path] = []

    def validator(candidate: Path) -> dict[str, object]:
        calls.append(candidate)
        return {"ok": False, "status": "FAIL", "validation_level": "hdevengine_load",
                "executed": False, "failure": {"kind": "program_syntax"}}

    from halcon_mcp.readers import edit as edit_module

    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := ("}],
        allowed_roots=(workdir,), validator=validator,
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "validation_failed"
    assert result["validation"]["validation_level"] == "hdevengine_load"
    assert result["validation"]["candidate_sha256"] == result["new_file_sha256"]
    assert len(calls) == 1
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("RuntimeUnavailable: HALCON 解释器不存在"),
        OSError("mkdtemp 失败"),
        b"not a mapping",
    ],
    ids=["runtime-error", "os-error", "non-mapping"],
)
def test_edit_validator_failure_is_structured_and_keeps_file(
    workdir: Path, failure: object
) -> None:
    """校验器抛错或返回非 mapping 时不得把异常穿透到工具层，原文件保持不变。"""
    path = _write(workdir)
    before = path.read_bytes()
    from halcon_mcp.readers import edit as edit_module

    def validator(candidate: Path) -> object:
        if isinstance(failure, BaseException):
            raise failure
        return failure

    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,), validator=validator,
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "validation_failed"
    assert result["validation"]["validation_level"] == "hdevengine_load"
    assert result["validation"]["executed"] is False
    assert result["validation"]["candidate_sha256"] == result["new_file_sha256"]
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


def test_edit_mkdtemp_failure_is_structured_and_keeps_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """候选临时目录创建失败时不得把 OSError 穿透到 MCP 层。"""
    path = _write(workdir)
    before = path.read_bytes()
    from halcon_mcp.readers import edit as edit_module

    def deny_mkdtemp(*args: object, **kwargs: object) -> str:
        raise OSError("PROBE_mkdtemp_denied")

    monkeypatch.setattr(edit_module.tempfile, "mkdtemp", deny_mkdtemp)
    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,), validator=lambda candidate: {"ok": True},
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "validation_failed"
    assert result["validation"]["failure"]["kind"] == "candidate_preparation_error"
    assert "PROBE_mkdtemp_denied" in result["validation"]["failure"]["message"]
    assert result["validation"]["candidate_sha256"] == result["new_file_sha256"]
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


def test_edit_candidate_write_failure_is_structured_and_keeps_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """候选临时文件写入失败时必须清理临时目录并保持源文件不变。"""
    path = _write(workdir)
    before = path.read_bytes()
    from halcon_mcp.readers import edit as edit_module

    original_write_bytes = Path.write_bytes

    def deny_candidate_write(candidate: Path, data: bytes) -> int:
        if candidate.parent.name.startswith(".hdevelop-edit-"):
            raise OSError("PROBE_candidate_write_denied")
        return original_write_bytes(candidate, data)

    monkeypatch.setattr(Path, "write_bytes", deny_candidate_write)
    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,), validator=lambda candidate: {"ok": True},
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "validation_failed"
    assert result["validation"]["failure"]["kind"] == "candidate_preparation_error"
    assert "PROBE_candidate_write_denied" in result["validation"]["failure"]["message"]
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


def test_edit_close_failure_is_structured_and_cleans_temp_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mkstemp 的 close 失败也必须清理候选并保持源文件不变。"""
    path = _write(workdir)
    before = path.read_bytes()
    from halcon_mcp.readers import edit as edit_module

    real_close = edit_module.os.close

    def deny_close(fd: int) -> None:
        raise OSError("PROBE_close_denied")

    monkeypatch.setattr(edit_module.os, "close", deny_close)
    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,),
    )
    monkeypatch.setattr(edit_module.os, "close", real_close)
    assert result["ok"] is False
    assert result["error"]["code"] == "write_failed"
    assert "PROBE_close_denied" in result["error"]["message"]
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


def test_edit_atomic_replace_failure_is_structured_and_keeps_file(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """原子替换失败时必须返回 write_failed 并清理落盘候选。"""
    path = _write(workdir)
    before = path.read_bytes()
    from halcon_mcp.readers import edit as edit_module

    def deny_replace(source: Path, target: Path) -> None:
        raise OSError("PROBE_replace_denied")

    monkeypatch.setattr(edit_module.os, "replace", deny_replace)
    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,),
    )
    assert result["ok"] is False
    assert result["error"]["code"] == "write_failed"
    assert "PROBE_replace_denied" in result["error"]["message"]
    assert path.read_bytes() == before
    assert not list(workdir.glob(".hdevelop-edit-*"))


def test_edit_dry_run_does_not_call_load_validator(workdir: Path) -> None:
    path = _write(workdir)
    before = path.read_bytes()
    calls: list[Path] = []
    from halcon_mcp.readers import edit as edit_module

    result = edit_module.edit_hdevelop_code(
        str(path), hashlib.sha256(before).hexdigest(),
        [{"procedure": "main", "operation": "replace", "start_line": 2,
          "new_text": "Value := 9"}],
        allowed_roots=(workdir,), validator=lambda candidate: calls.append(candidate) or {"ok": True},
        dry_run=True,
    )
    assert result["ok"] is True
    assert result["dry_run"] is True
    assert calls == []
    assert path.read_bytes() == before


@pytest.mark.parametrize("encoding", ["utf-8-sig"])
def test_edit_preserves_bom_and_crlf(workdir: Path, encoding: str) -> None:
    path = workdir / "bom.hdev"
    raw = SOURCE.decode("utf-8").replace("\n", "\r\n").encode("utf-8-sig")
    path.write_bytes(raw)
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(raw).hexdigest(),
        edits=[{"procedure": "main", "operation": "replace", "start_line": 2,
                "new_text": "Value := 9"}],
    )
    assert result["ok"] is True
    after = path.read_bytes()
    assert after.startswith(b"\xef\xbb\xbf")
    assert b"<l>Value := 9</l>" in after
    assert b"\r\n" in after and b"\n" not in after.replace(b"\r\n", b"")
    assert after.count(b"<l>Value := 2</l>") == 1


def test_edit_replacing_self_closing_node_rebuilds_markup(workdir: Path) -> None:
    """``<c/>`` / ``<l/>`` 没有文本区：写入必须重建元素，否则得到 ``<c/>text`` 游离文本。"""
    for tag, text in (("c", "* note"), ("l", "A := 1")):
        expected = text
        path = workdir / f"empty-{tag}.hdev"
        path.write_text(
            '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
            f'<procedure name="main"><interface/><body>\n<{tag}/>\n<l>KEEP := 1</l>\n'
            "</body></procedure>\n</hdevelop>\n",
            encoding="utf-8",
        )
        result = runtime_tools.edit_hdevelop_code(
            _ctx(workdir), str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
            edits=[{"procedure": "main", "operation": "replace", "start_line": 1,
                    "new_text": text}],
        )
        assert result["ok"] is True
        after = path.read_text(encoding="utf-8")
        assert f"<{tag}>{expected}</{tag}>" in after
        assert f"<{tag}/>" not in after
        reread = runtime_tools.read_hdevelop_code(_ctx(workdir), str(path))
        assert reread["semantic_warnings"] == []
        assert [line["text"] for line in reread["lines"]] == [expected, "KEEP := 1"]


def test_edit_empty_body_insert_has_no_blank_lines(workdir: Path) -> None:
    """空 body 的缩进基准取 body 所在行；旧实现把换行符算进缩进，多出空行。"""
    for index, body in enumerate(("<body></body>", "<body/>", "<body>\n    </body>")):
        path = workdir / f"empty-body-{index}.hdev"
        path.write_text(
            '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
            f'<procedure name="main"><interface/>\n  {body}\n</procedure>\n</hdevelop>\n',
            encoding="utf-8",
        )
        result = runtime_tools.edit_hdevelop_code(
            _ctx(workdir), str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
            edits=[{"procedure": "main", "operation": "insert", "start_line": 1,
                    "new_lines": ["X := 1", "Y := 2"]}],
        )
        assert result["ok"] is True
        text = path.read_text(encoding="utf-8")
        assert "\n\n" not in text.replace("\r\n\r\n", "\n\n")
        reread = runtime_tools.read_hdevelop_code(_ctx(workdir), str(path))
        assert [line["text"] for line in reread["lines"]] == ["X := 1", "Y := 2"]


def test_edit_multi_line_replace_does_not_duplicate_indent(workdir: Path) -> None:
    """多行替换的区间从标签开始，首行缩进留在原文里，重建时不得再加一次。"""
    path = workdir / "multi-indent.hdev"
    path.write_text(
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '<procedure name="main"><interface/><body>\n'
        "    <l>A := 1</l>\n    <l>B := 2</l>\n</body></procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    result = runtime_tools.edit_hdevelop_code(
        _ctx(workdir), str(path), hashlib.sha256(path.read_bytes()).hexdigest(),
        edits=[{"procedure": "main", "operation": "replace", "start_line": 1,
                "end_line": 2, "new_lines": ["X := 1", "Y := 2"]}],
    )
    assert result["ok"] is True
    assert "\n    <l>X := 1</l>\n    <l>Y := 2</l>\n" in path.read_text(encoding="utf-8")


def test_edit_insert_uses_single_sibling_indent(workdir: Path) -> None:
    """插入行的缩进取自兄弟节点一次；重复插入不得让缩进逐次累积。"""
    path = workdir / "indent.hdev"
    path.write_text(
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '<procedure name="main"><interface/><body>\n'
        "    <l>A := 1</l>\n    <l>B := 2</l>\n</body></procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    for index in range(3):
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        result = runtime_tools.edit_hdevelop_code(
            _ctx(workdir), str(path), sha,
            edits=[{"procedure": "main", "operation": "insert", "start_line": 1,
                    "new_text": f"I{index} := 0"}],
        )
        assert result["ok"] is True
    body = path.read_text(encoding="utf-8")
    assert "\n    <l>I2 := 0</l>\n    <l>I1 := 0</l>\n    <l>I0 := 0</l>\n" in body
    assert "        <l>" not in body
