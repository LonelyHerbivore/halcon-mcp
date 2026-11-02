"""M9：Runtime 契约层纯逻辑测试（不需要 HALCON，不需要 Worker）。

覆盖 T9-1 与 T9-3 里**不依赖真实执行**的部分：错误行号映射、失败归因（含 N2 的
CWD 边界）、Tuple 采样/分页/截断、常量改写只动内存副本、输入文件哈希、请求校验、
运行记录回读与重新分页。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from halcon_mcp.runtime import contract
from halcon_mcp.writers.hdevelop import BodyItem, ProcedureSpec, render_procedure, render_program


class _FakeError(Exception):
    def __init__(self, message: str, *, error_code: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


class HDevEngineError(_FakeError):
    pass


class HOperatorError(_FakeError):
    pass


class HError(_FakeError):
    pass


# ---------------------------------------------------------------------------
# 状态与退出码
# ---------------------------------------------------------------------------


def test_status_exit_codes_are_distinct() -> None:
    assert contract.STATUS_EXIT_CODES[contract.STATUS_OK] == 0
    assert contract.STATUS_EXIT_CODES[contract.STATUS_FAILED] == 1
    assert contract.STATUS_EXIT_CODES[contract.STATUS_TIMEOUT] == 124
    assert contract.STATUS_EXIT_CODES[contract.STATUS_CANCELLED] == 130
    assert contract.STATUS_EXIT_CODES[contract.STATUS_WORKER_CRASHED] == -1
    # 四种「非成功」必须能互相区分，否则 T9-2 无法判定超时 vs 取消 vs 崩溃。
    assert len({0, 1, 124, 130, -1}) == 5


def test_all_statuses_have_exit_codes() -> None:
    missing = [status for status in contract.STATUSES if status not in contract.STATUS_EXIT_CODES]
    assert missing == []


# ---------------------------------------------------------------------------
# 失败归因
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "kwargs", "expected"),
    [
        (
            ModuleNotFoundError("No module named 'halcon'"),
            {},
            contract.KIND_PACKAGE_MISSING,
        ),
        (
            HError("Unable to find any HALCON library.\nCurrent value of PATH=..."),
            {},
            contract.KIND_LIBRARY_MISSING,
        ),
        (
            HError("Incompatible HALCON library versions. Expected version 25.11.0"),
            {},
            contract.KIND_VERSION_MISMATCH,
        ),
        (
            HDevEngineError("In HDevEngine::Init: license problem", error_code=4),
            {},
            contract.KIND_LICENSE,
        ),
        (
            HDevEngineError("something", error_code=2106),
            {},
            contract.KIND_LICENSE,
        ),
        (
            HDevEngineError(
                "HDevEngine error #4: Reading of file 'x.hdev' failed:\n"
                "The file is not a valid XML file.",
                error_code=4,
            ),
            {},
            contract.KIND_PROGRAM_FORMAT,
        ),
        (
            HDevEngineError(
                "HDevEngine error #4: Error(s) in procedure 'main':\n"
                "there is an invalid program line: 4",
                error_code=4,
            ),
            {},
            contract.KIND_PROGRAM_SYNTAX,
        ),
        (
            HDevEngineError(
                "HALCON error #5200: HALCON operator error  in procedure: 'main' "
                "line: 5, read_image:\nFile not found",
                error_code=5200,
            ),
            {},
            contract.KIND_INPUT_MISSING,
        ),
        (
            HDevEngineError(
                "In program 'p' no ctrl variable with name='Nope' in main procedure found",
                error_code=4,
            ),
            {},
            contract.KIND_VARIABLE_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "In procedure 'p' access to unknown control input parameter: 'Nope'",
                error_code=4,
            ),
            {},
            contract.KIND_PARAM_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "In procedure 'p' access to unknown control output parameter: 'Y'",
                error_code=4,
            ),
            {},
            contract.KIND_PARAM_NOT_FOUND,
        ),
        (
            HDevEngineError("No external procedure 'nope' found", error_code=4),
            {},
            contract.KIND_PARAM_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "HALCON error #1201: ... in procedure: 'main' line: 64, set_tposition:",
                error_code=1201,
            ),
            {},
            contract.KIND_OPERATOR_PARAM,
        ),
        (
            HOperatorError(
                "HALCON error #1303: ... in procedure: 'p' line: 8, select_shape:",
                error_code=1303,
            ),
            {},
            contract.KIND_OPERATOR_PARAM,
        ),
        (
            HDevEngineError(
                "HALCON error #21060: Iconic variable is not instantiated",
                error_code=21060,
            ),
            {},
            contract.KIND_INPUT_NOT_INITIALIZED,
        ),
        (
            HDevEngineError(
                "HDevEngine error #5: User defined error during execution  "
                "in procedure: 'main' line: 7, dev_clear_window:",
                error_code=5,
            ),
            {},
            contract.KIND_DEV_OPERATOR,
        ),
        (
            OSError("exception: access violation reading 0x0000000000000000"),
            {},
            contract.KIND_NATIVE_CRASH,
        ),
        (
            HDevEngineError("something entirely new", error_code=4),
            {},
            contract.KIND_UNKNOWN,
        ),
    ],
)
def test_classify_runtime_error_matches_measured_errors(
    exc: BaseException, kwargs: dict[str, object], expected: str
) -> None:
    assert contract.classify_runtime_error(exc, **kwargs)[0] == expected


def test_missing_program_file_is_program_missing_without_relative_hint() -> None:
    exc = HDevEngineError(
        "HDevEngine error #4: Unable to open file 'D:/x/nope.hdev' for reading", error_code=4
    )
    kind, detail = contract.classify_runtime_error(exc)
    assert kind == contract.KIND_PROGRAM_MISSING
    assert "不存在" in detail


def test_relative_path_failure_is_cwd_dependent_not_path_missing() -> None:
    """N2：相对路径 + CWD 漂移必须与「文件真不存在」分开归因。"""
    exc = HDevEngineError(
        "HDevEngine error #4: Unable to open file 'halcon test/nope.hdev' for reading",
        error_code=4,
    )
    kind, detail = contract.classify_runtime_error(exc, relative_path_used=True)
    assert kind == contract.KIND_CWD_DEPENDENT_PATH
    assert "绝对路径" in detail
    # CWD 被 HALCON 改过、但路径本身是绝对的，同样按 CWD 相关处理（可诊断性优先）。
    kind2, _ = contract.classify_runtime_error(exc, cwd_changed=True)
    assert kind2 == contract.KIND_CWD_DEPENDENT_PATH
    # 两个开关都不开会退回 program_missing——不能把不存在的文件误说成 CWD 问题。
    kind3, _ = contract.classify_runtime_error(exc)
    assert kind3 == contract.KIND_PROGRAM_MISSING


# ---------------------------------------------------------------------------
# 错误位置映射（body 节点序号 = HALCON 的 line:）
# ---------------------------------------------------------------------------

_SCRIPT = render_program(
    statements=(
        "A := 1",
        "if (A == 1)",
        "read_image (Im, 'nope.png')",
        "endif",
    ),
    comments=("first", "second"),
)


def test_body_nodes_include_comments_and_start_at_one() -> None:
    nodes = contract.body_nodes(_SCRIPT)
    assert [node.index for node in nodes] == [1, 2, 3, 4, 5, 6]
    assert [node.kind for node in nodes] == [
        "comment",
        "comment",
        "statement",
        "statement",
        "statement",
        "statement",
    ]
    assert nodes[0].text == "* first"


def test_body_nodes_physical_lines_point_at_xml_lines() -> None:
    nodes = contract.body_nodes(_SCRIPT)
    lines = _SCRIPT.split("\n")
    for node in nodes:
        assert node.physical_line is not None
        assert node.text in lines[node.physical_line - 1]


def test_map_error_location_resolves_body_line_to_physical_line() -> None:
    location = contract.map_error_location(_SCRIPT, "main", 5)
    assert location["resolved"] is True
    assert location["statement"] == "read_image (Im, 'nope.png')"
    assert _SCRIPT.split("\n")[location["physical_line"] - 1].startswith("      <l>read_image")


def test_map_error_location_out_of_range_is_reported_not_guessed() -> None:
    location = contract.map_error_location(_SCRIPT, "main", 99)
    assert location["resolved"] is False
    assert "超出" in location["note"]
    assert location["physical_line"] is None


def test_parse_error_location_handles_both_message_shapes() -> None:
    procedure, line = contract.parse_error_location(
        "HALCON error #5200: ... in procedure: 'main' line: 5, read_image:\nFile not found"
    )
    assert (procedure, line) == ("main", 5)
    procedure2, line2 = contract.parse_error_location(
        "HDevEngine error #4: Error(s) in procedure 'main':\n"
        "there is an invalid program line: 4"
    )
    # Ticket #38：装载期错误消息自带 ``Error(s) in procedure 'main'``，因此 procedure
    # 可确定时必须给出（#38 之前这里返回 None，属已被规格取代的旧口径）。
    assert procedure2 == "main" and line2 == 4
    assert contract.parse_error_location("no location here") == (None, None)


def test_parse_operator_name() -> None:
    assert (
        contract.parse_operator_name("in procedure: 'main' line: 64, set_tposition: \nWrong type")
        == "set_tposition"
    )
    assert contract.parse_operator_name("nothing") is None


# ---------------------------------------------------------------------------
# Tuple 编码与采样
# ---------------------------------------------------------------------------


def test_encode_scalar_handles_non_finite_floats() -> None:
    assert contract.encode_scalar(1) == 1
    assert contract.encode_scalar("x") == "x"
    assert contract.encode_scalar(True) is True
    assert contract.encode_scalar(float("nan")) == "NaN"
    assert contract.encode_scalar(float("inf")) == "Infinity"
    assert contract.encode_scalar(float("-inf")) == "-Infinity"
    assert contract.encode_scalar(1.5) == 1.5


def test_encode_scalar_does_not_leak_handles_or_objects() -> None:
    class HHandle:
        type = "window"

    encoded = contract.encode_scalar(HHandle())
    assert encoded == {"$type": "handle", "handle_type": "window"}
    # 其他不可序列化对象也必须变成可 JSON 的结构，绝不静默丢弃。
    encoded2 = contract.encode_scalar(object())
    assert encoded2["$type"] == "object"
    assert "repr" in encoded2


def test_dumps_rejects_nan_payload() -> None:
    """JSON 标准不支持 NaN；allow_nan=False 让问题在写盘前暴露。"""
    with pytest.raises(ValueError):
        contract.dumps({"value": float("nan")})


def test_summarize_values_summary_mode_truncates_and_reports_next_offset() -> None:
    payload = contract.summarize_values(list(range(100)), limit=5)
    assert payload["length"] == 100
    assert payload["returned"] == 5
    assert payload["items"] == [0, 1, 2, 3, 4]
    assert payload["truncated"] is True
    assert payload["next_offset"] == 5
    assert payload["mode"] == contract.MODE_SUMMARY


def test_summarize_values_items_mode_pages_by_offset() -> None:
    payload = contract.summarize_values(list(range(10)), limit=3, offset=6, mode="items")
    assert payload["items"] == [6, 7, 8]
    assert payload["returned"] == 3
    assert payload["offset"] == 6
    assert payload["next_offset"] == 9


def test_summarize_values_last_page_has_no_next_offset() -> None:
    payload = contract.summarize_values(list(range(10)), limit=4, offset=8, mode="items")
    assert payload["items"] == [8, 9]
    assert payload["truncated"] is False
    assert payload["next_offset"] is None


def test_summarize_values_rejects_bad_mode_and_oversized_limit() -> None:
    with pytest.raises(contract.ContractError):
        contract.summarize_values([1], mode="full")
    # 超过上限会被夹到 MAX_SAMPLE_LIMIT，而不是静默返回全部或报错。
    payload = contract.summarize_values(list(range(1000)), limit=contract.MAX_SAMPLE_LIMIT + 1)
    assert payload["limit"] == contract.MAX_SAMPLE_LIMIT
    with pytest.raises(contract.ContractError):
        contract.summarize_values([1], limit=0)


def test_describe_value_reports_element_types_and_float_flag() -> None:
    payload = contract.describe_value([1, 2.5, 3], limit=10, offset=0, mode="items")
    assert payload["element_types"] == ["float", "int"]
    assert payload["contains_float"] is True
    assert payload["items"] == [1, 2.5, 3]


def test_describe_value_wraps_scalar() -> None:
    payload = contract.describe_value(42, limit=5, offset=0, mode="summary")
    assert payload["length"] == 1
    assert payload["items"] == [42]


# ---------------------------------------------------------------------------
# 常量改写（只在内存副本里改）
# ---------------------------------------------------------------------------


def test_rewrite_constants_changes_only_literal_assignment() -> None:
    text = render_program(statements=("DynOffset := 5", "read_image (I, 'a.png')"))
    result = contract.rewrite_constants(text, {"DynOffset": 12})
    assert result.changed is True
    assert "<l>DynOffset := 12</l>" in result.text
    assert result.applied["DynOffset"]["previous_literal"] == "5"
    assert result.applied["DynOffset"]["new_literal"] == "12"
    assert result.source_sha256 != result.rewritten_sha256


def test_rewrite_constants_is_noop_without_constants() -> None:
    text = render_program(statements=("A := 1",))
    result = contract.rewrite_constants(text, {})
    assert result.changed is False
    assert result.text == text
    assert result.source_sha256 == result.rewritten_sha256


def test_rewrite_constants_refuses_expression_rhs() -> None:
    """右侧是表达式时改写会静默改变语义，必须拒绝并说明。"""
    text = render_program(statements=("MinArea := Base * 2",))
    result = contract.rewrite_constants(text, {"MinArea": 900})
    assert result.changed is False
    assert "不是字面量" in result.skipped["MinArea"]


def test_rewrite_constants_reports_unknown_name() -> None:
    text = render_program(statements=("A := 1",))
    result = contract.rewrite_constants(text, {"Missing": 3})
    assert result.changed is False
    assert "没有找到" in result.skipped["Missing"]


def test_rewrite_constants_only_rewrites_first_assignment() -> None:
    text = render_program(statements=("N := 1", "N := 2"))
    result = contract.rewrite_constants(text, {"N": 9})
    assert result.text.count("<l>N := 9</l>") == 1
    assert "<l>N := 2</l>" in result.text
    assert "后续同名赋值" in result.skipped["N"]


@pytest.mark.parametrize(
    ("value", "literal"),
    [
        (5, "5"),
        (2.5, "2.5"),
        (True, "true"),
        (False, "false"),
        ("abc", "'abc'"),
        ("it's", "'it''s'"),
    ],
)
def test_rewrite_constants_renders_literals(value: object, literal: str) -> None:
    text = render_program(statements=("V := 0",))
    result = contract.rewrite_constants(text, {"V": value})
    assert f"<l>V := {literal}</l>" in result.text


def test_rewrite_constants_rejects_nan_and_unknown_types() -> None:
    text = render_program(statements=("V := 0",))
    with pytest.raises(contract.ContractError):
        contract.rewrite_constants(text, {"V": math.nan})
    with pytest.raises(contract.ContractError):
        contract.rewrite_constants(text, {"V": [1, 2]})


# ---------------------------------------------------------------------------
# 输入文件发现与哈希
# ---------------------------------------------------------------------------


def test_discover_input_paths_resolves_relative_against_script_dir(tmp_path: Path) -> None:
    text = render_program(statements=("read_image (Image, 'test img.png')",))
    found = contract.discover_input_paths(text, tmp_path)
    assert found == ((tmp_path / "test img.png").resolve(),)


def test_discover_input_paths_ignores_variable_image_paths() -> None:
    """路径来自变量时静态发现不到——调用方必须把结果标成 best_effort。"""
    text = render_program(statements=("read_image (Image, ImagePath)",))
    assert contract.discover_input_paths(text, Path.cwd()) == ()


def test_discover_input_paths_deduplicates(tmp_path: Path) -> None:
    text = render_program(
        statements=(
            "read_image (A, 'x.png')",
            "read_image (B, 'x.png')",
        )
    )
    assert len(contract.discover_input_paths(text, tmp_path)) == 1


def test_hash_inputs_marks_missing_files_instead_of_failing(tmp_path: Path) -> None:
    present = tmp_path / "a.bin"
    present.write_bytes(b"abc")
    entries = contract.hash_inputs([present, tmp_path / "missing.bin"])
    assert entries[0]["exists"] is True
    assert entries[0]["sha256"] == contract.file_sha256(present)
    assert entries[0]["bytes"] == 3
    assert entries[1]["exists"] is False
    assert "sha256" not in entries[1]


# ---------------------------------------------------------------------------
# 请求校验
# ---------------------------------------------------------------------------


def test_sample_spec_rejects_bad_values() -> None:
    with pytest.raises(contract.ContractError):
        contract.SampleSpec(mode="all")
    with pytest.raises(contract.ContractError):
        contract.SampleSpec(limit=0)
    with pytest.raises(contract.ContractError):
        contract.SampleSpec(limit=contract.MAX_SAMPLE_LIMIT + 1)
    with pytest.raises(contract.ContractError):
        contract.SampleSpec(offset=-1)


@pytest.mark.parametrize("timeout", [0, -1, contract.MAX_TIMEOUT_SECONDS + 1])
def test_run_request_rejects_bad_timeout(tmp_path: Path, timeout: float) -> None:
    with pytest.raises(contract.ContractError):
        contract.RunRequest(script=tmp_path / "a.hdev", timeout_seconds=timeout)


def test_run_request_rejects_non_scalar_parameter(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError, match="类型"):
        contract.RunRequest(script=tmp_path / "a.hdev", parameters={"X": [1, 2]})


def test_run_request_rejects_bad_identifier(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError):
        contract.RunRequest(script=tmp_path / "a.hdev", parameters={"1bad": 2})
    with pytest.raises(contract.ContractError):
        contract.RunRequest(script=tmp_path / "a.hdev", outputs=["bad name"])


def test_run_request_rejects_missing_iconic_input(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError, match="不存在") as exc:
        contract.RunRequest(
            script=tmp_path / "a.hdev", iconic_inputs={"Image": tmp_path / "nope.png"}
        )
    assert exc.value.kind == "input_missing"


def test_run_request_iconic_input_accepts_existing_file(tmp_path: Path) -> None:
    image = tmp_path / "img.png"
    image.write_bytes(b"x")
    request = contract.RunRequest(script=tmp_path / "a.hdev", iconic_inputs={"Image": image})
    assert request.iconic_inputs["Image"] == image


def test_targets_procedure_is_true_for_hdvp_even_without_procedure_name(tmp_path: Path) -> None:
    request = contract.RunRequest(script=tmp_path / "lib.hdvp")
    assert request.targets_procedure is True


def test_targets_procedure_is_false_for_main_program(tmp_path: Path) -> None:
    assert contract.RunRequest(script=tmp_path / "p.hdev").targets_procedure is False
    assert (
        contract.RunRequest(script=tmp_path / "p.hdev", procedure="main").targets_procedure
        is False
    )
    assert (
        contract.RunRequest(script=tmp_path / "p.hdev", procedure="helper").targets_procedure
        is True
    )


def test_validate_request_checks_timeout(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError):
        contract.ValidateRequest(script=tmp_path / "a.hdev", timeout_seconds=0)


# ---------------------------------------------------------------------------
# 运行记录与失败对象
# ---------------------------------------------------------------------------


def test_run_id_is_sortable_and_unique() -> None:
    first = contract.new_run_id()
    second = contract.new_run_id()
    assert first.startswith("run_") and second.startswith("run_")
    assert first != second
    assert len(first.split("_")) == 3


def test_runtime_failure_roundtrip() -> None:
    failure = contract.RuntimeFailure(
        kind=contract.KIND_PROGRAM_SYNTAX,
        message="invalid program line: 4",
        detail="HDevelop 语句语法错误",
        error_code=4,
        error_type="HDevEngineError",
        procedure="main",
        body_line=4,
        physical_line=9,
        statement="B := )(",
        process_alive=True,
    )
    restored = contract.RuntimeFailure.from_dict(failure.as_dict())
    assert restored == failure
    assert restored.as_dict()["body_line_scheme"] == "procedure_body_node_index"


def test_run_record_roundtrip_preserves_failure_and_hashes() -> None:
    failure = contract.RuntimeFailure(
        kind=contract.KIND_TIMEOUT, message="超时", process_alive=False
    )
    record = contract.RunRecord(
        run_id="run_x",
        status=contract.STATUS_TIMEOUT,
        exit_status=contract.EXIT_TIMEOUT,
        script="a.hdev",
        procedure=None,
        mode="program",
        halcon_version="24.11.1.0",
        started_at="t0",
        finished_at="t1",
        duration_ms=12.5,
        script_sha256="s",
        executed_script_sha256="e",
        executed_script="a.hdev",
        isolated_copy=False,
        failure=failure,
    )
    payload = record.as_dict()
    assert payload["failure"]["kind"] == contract.KIND_TIMEOUT
    restored = contract.RunRecord.from_dict(payload)
    assert restored.run_id == "run_x"
    assert restored.exit_status == contract.EXIT_TIMEOUT
    assert restored.failure is not None and restored.failure.process_alive is False


def test_run_record_from_dict_tolerates_missing_fields() -> None:
    restored = contract.RunRecord.from_dict({"run_id": "run_y"})
    assert restored.run_id == "run_y"
    assert restored.status == contract.STATUS_FAILED
    assert restored.failure is None


def test_procedure_assets_are_valid_for_contract_parsing(tmp_path: Path) -> None:
    """契约层的 body_nodes 必须能解析 M7 生成器产出的 .hdvp（跨模块一致性）。"""
    text = render_procedure(
        ProcedureSpec(
            name="lib",
            body=(BodyItem("comment", "hello"), BodyItem("statement", "A := 1")),
        )
    )
    nodes = contract.body_nodes(text)
    assert [node.kind for node in nodes] == ["comment", "statement"]
    assert json.loads(contract.dumps({"nodes": len(nodes)}))["nodes"] == 2
