"""Ticket #38：HDevelop 多行语法错误的源码定位（纯解析，不需要 HALCON）。

覆盖的规格要求：

- 复数的 ``invalid program lines: 44, 42, 45, 43`` 按**原顺序**全部解析，去重，
  超长显式截断；
- ``body_line`` 是**该 Procedure** body 直接子节点序号（含 ``<c>`` 注释），不同
  Procedure 各自编号，不能拼成一个索引；
- Procedure 身份不明或多 Procedure 且无法唯一确定时 ``resolved=false`` 并给出
  ``reason``，绝不猜「附近的 dev_* 调用」；
- XML 转义（``&lt;`` ``&amp;``）解码成可编辑的 HDevelop 语句；
- 旧标量字段（``procedure`` / ``body_line`` / ``physical_line`` / ``statement``）
  语义不变，只映射主错误。

所有夹具在测试内生成：仓库 `.gitignore` 排除 `*.hdev`，不能提交固定文件。
"""

from __future__ import annotations

import json

import pytest

from halcon_mcp.runtime import contract
from halcon_mcp.writers.hdevelop import render_program

COIN_MESSAGE = (
    "HDevEngine error #4: Error(s) in procedure 'main': \n"
    "there are invalid program lines: 44, 42, 45, 43"
)


def _program(body: list[str], *, extra_procedures: str = "") -> str:
    """按 HALCON 24.11 的真实 XML 形状拼一份脚本（含注释与转义）。"""
    lines = [
        "<?xml version='1.0' encoding='utf-8'?>",
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">',
        '  <procedure name="main">',
        "    <interface />",
        "    <body>",
        *body,
        "    </body>",
        '    <docu id="main"><parameters /></docu>',
        "  </procedure>",
    ]
    if extra_procedures:
        lines.append(extra_procedures.rstrip("\n"))
    lines.append("</hdevelop>")
    return "\n".join(lines) + "\n"


def _coin_like_body() -> list[str]:
    """按 #36 实物脚本的节点位置重建：问题节点正落在 42/43/44/45。

    42=``for``、43=``area_center(Index,...)``、44=``disp_message``、45=``endfor``；
    前面 41 个 filler 里混有 ``<c>`` 注释与合法的 ``dev_set_color`` /
    ``dev_set_line_width``，用来证明注释参与编号、且合法 dev_* 不被误报。
    """
    body: list[str] = []
    for node in range(1, 42):  # 节点 1..41
        if node % 3 == 1:
            body.append(f"      <c>* filler {node}</c>")
        elif node in (38, 39):  # 合法的 dev_* 调用：绝不能被归因成错误
            call = "dev_set_color ('red')" if node == 38 else "dev_set_line_width (1)"
            body.append(f"      <l>{call}</l>")
        else:
            body.append(f"      <l>Value{node} := {node}</l>")
    body += [
        "      <l>for Index := 1 to CoinCount by 1</l>",  # 42
        "      <l>    area_center (Index, SingleArea, SingleRow, SingleColumn)</l>",  # 43
        "      <l>    disp_message (WindowHandle, Index, 'image', R, C, 'yellow', 'false')</l>",  # 44
        "      <l>endfor</l>",  # 45
    ]
    return body


# ---------------------------------------------------------------------------
# 多行解析：顺序 / 去重 / 截断
# ---------------------------------------------------------------------------


def test_multiline_message_keeps_halcon_order() -> None:
    lines = contract.parse_error_locations(COIN_MESSAGE)
    assert lines == (("main", 44), ("main", 42), ("main", 45), ("main", 43))


def test_singular_and_plural_shapes_are_both_supported() -> None:
    assert contract.parse_error_locations(
        "HDevEngine error #4: Error(s) in procedure 'main':\n"
        "there is an invalid program line: 4"
    ) == (("main", 4),)
    assert contract.parse_error_locations("no location here") == ()


def test_repeated_line_numbers_are_deduplicated_and_disclosed() -> None:
    errors, _scalar, meta = contract.map_error_locations(
        _program(["      <l>A := 1</l>", "      <l>B := )(</l>"]),
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there are invalid program lines: 2, 2, 2",
    )
    assert [item["body_line"] for item in errors] == [2]
    assert meta["duplicates_removed"] is True
    assert meta["raw_entries"] == 3
    assert meta["kept"] == 1


def test_long_error_list_is_truncated_with_explicit_flag() -> None:
    body = [f"      <l>X{i} := {i}</l>" for i in range(1, contract.MAX_ERRORS + 6)]
    numbers = ", ".join(str(i) for i in range(1, contract.MAX_ERRORS + 6))
    errors, _scalar, meta = contract.map_error_locations(
        _program(body),
        f"HDevEngine error #4: Error(s) in procedure 'main': \n"
        f"there are invalid program lines: {numbers}",
    )
    assert len(errors) == contract.MAX_ERRORS
    assert meta["truncated"] is True
    assert meta["reported"] == contract.MAX_ERRORS + 5
    assert meta["note"] and str(contract.MAX_ERRORS) in meta["note"]


# ---------------------------------------------------------------------------
# 硬币实物回归：四个问题节点 + dev_* 不被误判
# ---------------------------------------------------------------------------


def test_coin_failure_maps_for_loop_nodes_not_dev_calls() -> None:
    """#36 的四个行号必须落到 for / area_center / disp_message / endfor。"""
    script = _program(_coin_like_body())
    errors, scalar, _meta = contract.map_error_locations(script, COIN_MESSAGE)

    by_line = {item["body_line"]: item for item in errors}
    assert [item["body_line"] for item in errors] == [44, 42, 45, 43]
    assert all(item["resolved"] for item in errors)
    assert all(item["procedure"] == "main" for item in errors)
    assert by_line[42]["statement"] == "for Index := 1 to CoinCount by 1"
    assert by_line[43]["statement"] == (
        "area_center (Index, SingleArea, SingleRow, SingleColumn)"
    )
    assert by_line[44]["statement"].startswith("disp_message (WindowHandle, Index")
    assert by_line[45]["statement"] == "endfor"

    # 关键反证：合法的 dev_* 调用绝不能被当成错误来源。
    statements = [item["statement"] for item in errors]
    assert not any("dev_set_color" in text for text in statements)
    assert not any("dev_set_line_width" in text for text in statements)

    # 物理行号确实是 XML 行，且指向同一语句。
    physical_lines = script.split("\n")
    for item in errors:
        assert item["physical_line"] is not None
        assert item["statement"] in physical_lines[item["physical_line"] - 1]

    # 旧标量字段取第一条（HALCON 报的第一个），语义与 #38 之前一致。
    assert (scalar["procedure"], scalar["body_line"]) == ("main", 44)
    assert scalar["physical_line"] == by_line[44]["physical_line"]


def test_comments_are_counted_in_body_line_scheme() -> None:
    """``<c>`` 注释参与 body 节点编号（M9 既有口径），不能跳过。"""
    script = _program(
        ["      <c>* 一</c>", "      <c>* 二</c>", "      <l>A := 1</l>", "      <l>B := )(</l>"]
    )
    errors, _scalar, _meta = contract.map_error_locations(
        script,
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there is an invalid program line: 4",
    )
    assert errors[0]["body_line"] == 4
    assert errors[0]["statement"] == "B := )("
    assert errors[0]["body_line_scheme"] == "procedure_body_node_index"


# ---------------------------------------------------------------------------
# Procedure 身份：各自编号 / 歧义 / 找不到
# ---------------------------------------------------------------------------

_LIB = """  <procedure name="lib">
    <interface />
    <body>
      <c>* lib1</c>
      <l>C := )(</l>
    </body>
    <docu id="lib"><parameters /></docu>
  </procedure>"""


def test_same_body_line_resolves_within_its_own_procedure() -> None:
    """两个 Procedure 各自的 2 号节点必须是不同的语句。"""
    script = _program(["      <l>A := 1</l>", "      <l>B := )(</l>"], extra_procedures=_LIB)
    errors, _scalar, _meta = contract.map_error_locations(
        script,
        "HDevEngine error #4: Error(s) in procedure 'lib': \n"
        "there is an invalid program line: 2",
    )
    assert errors[0]["procedure"] == "lib"
    assert errors[0]["statement"] == "C := )("
    assert errors[0]["resolved"] is True

    # 同一个 line=2 在 main 里是另一条语句 —— 证明没有跨 procedure 串号。
    main_only = contract.map_error_locations(
        _program(["      <l>A := 1</l>", "      <l>B := )(</l>"]),
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there is an invalid program line: 2",
    )[0][0]
    assert main_only["statement"] == "B := )("
    assert main_only["physical_line"] != errors[0]["physical_line"]


def test_missing_procedure_identity_with_multiple_procedures_is_unresolved() -> None:
    """HALCON 没给 procedure 且文件里有多个：明确 unresolved，不猜。"""
    script = _program(["      <l>A := 1</l>", "      <l>B := 2</l>"], extra_procedures=_LIB)
    errors, _scalar, _meta = contract.map_error_locations(
        script, "there are invalid program lines: 2"
    )
    item = errors[0]
    assert item["resolved"] is False
    assert item["reason"] == "procedure_ambiguous"
    assert item["physical_line"] is None
    assert item["statement"] is None
    assert item["candidate_procedures"] == ["main", "lib"]


def test_unknown_procedure_name_is_unresolved() -> None:
    errors, _scalar, _meta = contract.map_error_locations(
        _program(["      <l>A := 1</l>"]),
        "HDevEngine error #4: Error(s) in procedure 'ghost': \n"
        "there is an invalid program line: 1",
    )
    assert errors[0]["resolved"] is False
    assert errors[0]["reason"] == "procedure_not_found"


def test_out_of_range_line_reports_range_instead_of_neighbour() -> None:
    errors, scalar, _meta = contract.map_error_locations(
        _program(["      <l>A := 1</l>"]),
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there is an invalid program line: 9",
    )
    assert errors[0]["resolved"] is False
    assert errors[0]["reason"] == "line_out_of_range"
    assert errors[0]["physical_line"] is None
    assert "超出" in errors[0]["note"]
    assert scalar["physical_line"] is None


def test_malformed_xml_degrades_without_losing_the_message() -> None:
    broken = "<hdevelop><procedure name='main'><body><l>A := 1</l></body>"
    errors, scalar, _meta = contract.map_error_locations(broken, COIN_MESSAGE)
    assert errors and all(item["resolved"] is False for item in errors)
    assert {item["reason"] for item in errors} == {"xml_unparsable"}
    assert scalar["resolved"] is False
    # 原消息不在映射层改写，仍由调用方原样保留。
    assert "invalid program lines" in COIN_MESSAGE


def test_parser_failure_keeps_multiline_order_limits_and_serializable_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#46：附加解析失败只降级物理定位，#38 的原始行号和预算仍保留。"""
    from halcon_mcp.readers import source

    def broken_parser(_text: str) -> None:
        raise RuntimeError("parser failure " + "x" * 5000)

    monkeypatch.setattr(source, "parse_source", broken_parser)
    message = (
        "HDevEngine error #4: Error(s) in procedure 'main':\n"
        "there are invalid program lines: 2, 1, 2, "
        + ", ".join(str(line) for line in range(3, 21))
    )
    errors, scalar, meta = contract.map_error_locations("<hdevelop />", message)
    assert [item["body_line"] for item in errors] == [2, 1, *range(3, 17)]
    assert all(item["procedure"] == "main" for item in errors)
    assert all(item["resolved"] is False for item in errors)
    assert all(item["reason"] == "diagnostic_failed" for item in errors)
    assert all(item["physical_line"] is None for item in errors)
    assert scalar["body_line"] == 2
    assert meta["reported"] == 20
    assert meta["kept"] == 16
    assert meta["raw_entries"] == 21
    assert meta["dropped"] == 4
    assert meta["truncated"] is True
    diagnostic = meta["diagnostics"][0]
    assert diagnostic["stage"] == "source_mapping"
    assert diagnostic["error_type"] == "RuntimeError"
    assert len(diagnostic["message"]) <= 500
    assert diagnostic["message_truncated"] is True
    failure = contract.RuntimeFailure(
        kind="program_syntax", message=message, errors=tuple(errors), errors_meta=meta
    )
    restored = contract.RuntimeFailure.from_dict(json.loads(contract.dumps(failure.as_dict())))
    assert restored.errors_meta == meta
    assert restored.errors == tuple(errors)


# ---------------------------------------------------------------------------
# 语法结构：嵌套 for/if、XML 转义
# ---------------------------------------------------------------------------


def test_nested_control_structures_and_escapes_map_to_the_right_statement() -> None:
    script = _program(
        [
            "      <c>* 嵌套</c>",
            "      <l>if (A &lt; 2) and (B &amp; C)</l>",
            "      <l>    for I := 1 to 2 by 1</l>",
            "      <l>        B := )(</l>",
            "      <l>    endfor</l>",
            "      <l>endif</l>",
        ]
    )
    errors, _scalar, _meta = contract.map_error_locations(
        script,
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there are invalid program lines: 4, 2",
    )
    assert [item["body_line"] for item in errors] == [4, 2]
    assert errors[0]["statement"] == "B := )("
    # XML 转义必须解码成可直接编辑的 HDevelop 语句。
    assert errors[1]["statement"] == "if (A < 2) and (B & C)"
    lines = script.split("\n")
    assert "&lt;" in lines[errors[1]["physical_line"] - 1]


def test_statement_and_error_list_are_bounded() -> None:
    long_statement = "X := " + " + ".join(["1"] * 200)
    errors, _scalar, _meta = contract.map_error_locations(
        _program([f"      <l>{long_statement}</l>"]),
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there is an invalid program line: 1",
    )
    item = errors[0]
    assert len(item["statement"]) == contract.MAX_STATEMENT_CHARS
    assert item["statement_truncated"] is True


# ---------------------------------------------------------------------------
# 契约层字段：旧字段兼容与 JSON 安全
# ---------------------------------------------------------------------------


def test_failure_payload_keeps_legacy_fields_and_adds_errors() -> None:
    script = _program(_coin_like_body())
    errors, scalar, meta = contract.map_error_locations(script, COIN_MESSAGE)
    failure = contract.RuntimeFailure(
        kind=contract.KIND_PROGRAM_SYNTAX,
        message=COIN_MESSAGE,
        procedure=scalar["procedure"],
        body_line=scalar["body_line"],
        physical_line=scalar["physical_line"],
        statement=scalar["statement"],
        errors=tuple(errors),
        errors_meta=meta,
        location_source={"executed_file": "copy.hdev", "original_matches_executed": True},
    )
    payload = failure.as_dict()
    for legacy in (
        "kind",
        "message",
        "detail",
        "error_code",
        "error_type",
        "operator",
        "procedure",
        "body_line",
        "body_line_scheme",
        "physical_line",
        "statement",
        "process_alive",
    ):
        assert legacy in payload, legacy
    assert len(payload["errors"]) == 4
    assert payload["errors_meta"]["kept"] == 4
    assert payload["location_source"]["original_matches_executed"] is True

    # 往返：RunRecord 落盘再读回，新字段不得丢失。
    restored = contract.RuntimeFailure.from_dict(json.loads(contract.dumps(payload)))
    assert len(restored.errors) == 4
    assert restored.errors[0]["body_line"] == 44
    assert restored.errors_meta == payload["errors_meta"]
    assert restored.location_source == payload["location_source"]


def test_old_failure_payloads_without_new_fields_still_load() -> None:
    """旧 run.json 没有 errors/errors_meta/location_source：照常读回。"""
    restored = contract.RuntimeFailure.from_dict(
        {"kind": "program_syntax", "message": "m", "body_line": 4}
    )
    assert restored.body_line == 4
    assert restored.errors == ()
    assert restored.errors_meta == {}
    assert restored.location_source == {}


def test_multi_procedure_writer_output_shares_no_index() -> None:
    """M7 生成器产出的单 procedure 仍按 1 起编号（跨模块一致性）。

    生成器的 body 顺序是「先注释，后语句」，本断言据其真实输出而非播种顺序。
    """
    text = render_program(
        statements=("A := 1", "if (A == 1)", "B := )(", "endif"),
        comments=("first",),
    )
    per_procedure = dict(contract.body_nodes_per_procedure(text))
    assert list(per_procedure) == ["main"]
    assert [node.index for node in per_procedure["main"]] == [1, 2, 3, 4, 5]
    # 1 号是注释，2 号起才是语句。
    assert per_procedure["main"][0].kind == "comment"
    assert per_procedure["main"][3].text == "B := )("


# ---------------------------------------------------------------------------
# P0 回归（#38 Reviewer）：具名运行错误的旧标量字段不得退化为 None
# ---------------------------------------------------------------------------

def test_named_runtime_error_keeps_legacy_scalar_fields() -> None:
    """``in procedure: 'main' line: N`` 形状（#1201 / #1303 / #5200）必须照旧解析。

    #38 修前 ``map_error_locations`` 只认复数装载期形状，worker 又改用它产出旧
    标量字段，导致所有算子级运行错误的 procedure/body_line/physical_line/
    statement 全部退化为 None（相对基线 ed8aa1d 的实质倒退）。
    """
    script = _program(["      <l>A := 1</l>", "      <l>read_image (Im, 'x.png')</l>"])
    message = (
        "HALCON error #1201: HALCON operator error  "
        "in procedure: 'main' line: 2, read_image: \nWrong type of control parameter 1"
    )
    errors, scalar, meta = contract.map_error_locations(script, message)
    assert len(errors) == 1
    item = errors[0]
    assert item["procedure"] == "main"
    assert item["body_line"] == 2
    assert item["resolved"] is True
    assert item["statement"] == "read_image (Im, 'x.png')"
    assert item["physical_line"] is not None
    # 旧标量字段逐一回填，语义与 #38 之前一致。
    assert scalar["procedure"] == "main"
    assert scalar["body_line"] == 2
    assert scalar["physical_line"] == item["physical_line"]
    assert scalar["statement"] == "read_image (Im, 'x.png')"
    assert meta["kept"] == 1
    # 与基线等价路径（parse_error_location + map_error_location）逐字段一致。
    baseline = contract.map_error_location(script, *contract.parse_error_location(message))
    for key in ("procedure", "body_line", "physical_line", "statement"):
        assert scalar[key] == baseline[key], key
