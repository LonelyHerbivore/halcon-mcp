"""M7 T7-1：HDevelop XML 生成器的结构与稳定性契约。

覆盖中文注释、尖括号转义、换行、空输入、错误 XML、重复生成等场景。
这些用例不需要 HALCON；真实加载由 scripts/e2e_real_halcon.py 的 T7-2 负责。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from halcon_mcp.readers.hdevelop import read_hdevelop
from halcon_mcp.writers.hdevelop import (
    BodyItem,
    HDevelopWriteError,
    Parameter,
    ProcedureSpec,
    minimal_program,
    render,
    render_procedure,
    render_program,
    render_verification_driver,
    write_source,
)
from halcon_mcp.writers.validate import validate_file, validate_text


def _root(text: str) -> ET.Element:
    return ET.fromstring(text)


def test_minimal_program_has_required_structure() -> None:
    text = minimal_program()
    root = _root(text)
    assert root.tag == "hdevelop"
    assert root.get("halcon_version") == "24.11.1.0"
    assert root.get("file_version") == "1.2"
    procedure = root.find("procedure")
    assert procedure is not None and procedure.get("name") == "main"
    body = procedure.find("body")
    assert body is not None
    assert [child.tag for child in body] == ["c", "l", "l"]


def test_statement_goes_into_l_and_comment_into_c() -> None:
    text = render_program(
        statements=("read_image (Image, 'part')",),
        comments=("准备输入",),
    )
    body = _root(text).find("procedure/body")
    assert body is not None
    tags = [child.tag for child in body]
    assert tags == ["c", "l"], "注释必须排在语句前，且分别进 c / l"
    assert body[0].text is not None and body[0].text.startswith("*")
    assert body[1].text == "read_image (Image, 'part')"


def test_comment_star_is_normalized_and_not_doubled() -> None:
    """调用方写不写 * 都要得到规范的 ``* 文本``，且不会叠加成 ** 。"""
    for source in ("普通注释", "* 普通注释", "** 普通注释", "  * 普通注释"):
        text = render_program(comments=(source,))
        body = _root(text).find("procedure/body")
        assert body is not None
        assert body[0].text == "* 普通注释"


def test_multiline_comment_becomes_multiple_c_nodes() -> None:
    text = render_program(comments=("第一行\n第二行",))
    body = _root(text).find("procedure/body")
    assert body is not None
    assert [child.tag for child in body] == ["c", "c"]
    assert body[0].text == "* 第一行"
    assert body[1].text == "* 第二行"


def test_empty_comment_line_renders_as_bare_star() -> None:
    text = render_program(comments=("第一行\n\n第三行",))
    body = _root(text).find("procedure/body")
    assert body is not None
    assert [child.text for child in body] == ["* 第一行", "*", "* 第三行"]


def test_chinese_comment_round_trips_through_parser() -> None:
    text = render_program(comments=("中文注释：硬币检测 阈值 < 10 & 圆度 > 0.7",))
    parsed = validate_text(text)
    assert parsed.ok is True
    root = _root(text)
    comment = root.find("procedure/body/c")
    assert comment is not None
    assert comment.text == "* 中文注释：硬币检测 阈值 < 10 & 圆度 > 0.7"


def test_angle_brackets_and_ampersand_are_escaped() -> None:
    text = render_program(
        statements=("Message := 'a<b&c>d'",),
        comments=("<tag> & 符号",),
    )
    assert "&lt;" in text and "&gt;" in text and "&amp;" in text
    # 转义后仍是合法 XML：能解析回来且文本原样
    body = _root(text).find("procedure/body")
    assert body is not None
    assert body[0].text == "* <tag> & 符号"
    assert body[1].text == "Message := 'a<b&c>d'"


def test_statement_with_newline_is_rejected() -> None:
    with pytest.raises(HDevelopWriteError) as exc:
        render_program(statements=("a := 1 +\n  2",))
    assert exc.value.location is not None
    assert "换行" in str(exc.value)


def test_empty_statement_is_rejected() -> None:
    with pytest.raises(HDevelopWriteError):
        render_program(statements=("   ",))


def test_empty_input_is_rejected() -> None:
    """空输入不能产出一个“看起来像 .hdev”的空文件。"""
    with pytest.raises(HDevelopWriteError):
        render(())


def test_empty_body_still_renders_valid_xml() -> None:
    text = render((ProcedureSpec(name="main"),))
    body = _root(text).find("procedure/body")
    assert body is not None
    assert body.get("tag") is None and len(body) == 0
    assert validate_text(text, require_main=True).ok is True


def test_procedure_parameters_are_grouped_in_hdevelop_order() -> None:
    spec = ProcedureSpec(
        name="measure",
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("MinArea", "ctrl", "in"),
            Parameter("Regions", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
        ),
        body=(BodyItem("statement", "return ()"),),
    )
    text = render_procedure(spec)
    interface = _root(text).find("procedure/interface")
    assert interface is not None
    # HDevelop 的固定顺序：iconic-in, iconic-out, ctrl-in, ctrl-out
    assert [child.tag for child in interface] == ["io", "oo", "ic", "oc"]
    docu = _root(text).find("procedure/docu/parameters")
    assert docu is not None
    assert [item.get("id") for item in docu] == ["Image", "MinArea", "Regions", "Count"]


def test_parameter_without_body_uses_self_closing_parameters() -> None:
    text = render_procedure(ProcedureSpec(name="helper"))
    root = _root(text)
    parameters = root.find("procedure/docu/parameters")
    assert parameters is not None and len(parameters) == 0


def test_procedure_named_main_is_rejected_for_hdvp() -> None:
    with pytest.raises(HDevelopWriteError):
        render_procedure(ProcedureSpec(name="main"))


@pytest.mark.parametrize(
    "bad_name", ["1abc", "has space", "", "a-b", "中文名"]
)
def test_invalid_procedure_names_are_rejected(bad_name: str) -> None:
    with pytest.raises(HDevelopWriteError):
        ProcedureSpec(name=bad_name)


def test_duplicate_parameter_names_are_rejected() -> None:
    with pytest.raises(HDevelopWriteError):
        ProcedureSpec(
            name="dup",
            parameters=(Parameter("A"), Parameter("A", "iconic", "out")),
        )


def test_invalid_base_type_is_rejected() -> None:
    with pytest.raises(HDevelopWriteError):
        Parameter("A", base_type="real")


def test_extra_procedures_are_rendered_after_main() -> None:
    text = minimal_program(
        extra_procedures=(ProcedureSpec(name="helper", body=(BodyItem("comment", "占位"),)),)
    )
    names = [item.get("name") for item in _root(text).findall("procedure")]
    assert names == ["main", "helper"]


def test_repeated_generation_is_byte_identical() -> None:
    """同样输入必须逐字节相同：否则“可复现”无法断言。"""
    first = render_program(statements=("a := 1",), comments=("注释",))
    second = render_program(statements=("a := 1",), comments=("注释",))
    assert first == second
    assert first.encode("utf-8") == second.encode("utf-8")


def test_output_uses_lf_only_and_ends_with_newline() -> None:
    text = render_program(statements=("a := 1",))
    assert "\r" not in text
    assert text.endswith("\n")


def test_written_file_is_utf8_without_bom(workdir: Path) -> None:
    path = workdir / "out.hdev"
    write_source(path, minimal_program())
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.decode("utf-8").endswith("\n")
    assert b"\r\n" not in raw


def test_write_source_refuses_overwrite_without_flag(workdir: Path) -> None:
    path = workdir / "out.hdev"
    write_source(path, minimal_program())
    with pytest.raises(HDevelopWriteError):
        write_source(path, minimal_program())
    write_source(path, minimal_program(), overwrite=True)


def test_generated_file_is_readable_by_existing_reader(workdir: Path) -> None:
    """生成物必须能被项目已有的 .hdev 解析器读回（读/写两侧对齐）。"""
    path = workdir / "roundtrip.hdev"
    write_source(
        path,
        render_program(
            statements=("dev_update_off ()", "dev_update_on ()"),
            comments=("中文 <注释> & 符号",),
        ),
    )
    parsed = read_hdevelop(path)
    assert parsed.halcon_version == "24.11.1.0"
    assert parsed.file_version == "1.2"
    assert [proc.name for proc in parsed.procedures] == ["main"]
    assert [line.kind for line in parsed.lines] == ["comment", "statement", "statement"]
    assert parsed.lines[0].text == "* 中文 <注释> & 符号"


# ---- 校验器（错误定位）----


def test_validate_accepts_generated_minimal_program() -> None:
    result = validate_text(minimal_program(), require_main=True)
    assert result.ok is True
    assert result.has_main is True
    assert result.procedures == ("main",)
    assert result.errors == ()


def test_validate_rejects_plain_text_with_actionable_message() -> None:
    result = validate_text("read_image (Image, 'part')\nthreshold (...)\n")
    assert result.ok is False
    assert result.errors[0].code == "not_xml"
    assert "not a valid XML file" in result.errors[0].message


def test_validate_reports_xml_physical_line() -> None:
    broken = "<hdevelop>\n  <procedure name=\"main\">\n</hdevelop>\n"
    result = validate_text(broken)
    assert result.ok is False
    codes = {item.code for item in result.errors}
    assert "xml_parse_error" in codes
    error = next(item for item in result.errors if item.code == "xml_parse_error")
    assert error.physical_line is not None and error.physical_line >= 1


def test_validate_flags_comment_without_star() -> None:
    text = render_program(comments=("会被自动加星号",))
    broken = text.replace("<c>* 会被自动加星号</c>", "<c>没有星号</c>")
    result = validate_text(broken)
    assert result.ok is False
    error = result.errors[0]
    assert error.code == "comment_without_star"
    assert error.body_line == 1
    assert error.physical_line is not None
    assert "body_line=1" in error.describe()
    # 措辞必须只约束**非空**注释：空注释 HALCON 接受（见下一条用例）。
    assert "非空注释" in error.message


@pytest.mark.parametrize("comment_xml", ["<c></c>", "<c>   </c>", "<c/>", "<c>\n  </c>"])
def test_validate_accepts_empty_or_blank_comment(comment_xml: str) -> None:
    """D1 回归：空 / 纯空白 / 自闭合 <c> 经 HALCON 24.11 实测可加载（exit 0）。

    HDevelop 自己保存的官方示例里也存在这类节点；静态检查若判 error，
    Agent 会去「修」一个本来能加载的文件——正是 M7 要消除的反模式。
    """
    text = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main"><interface /><body>\n'
        f"    {comment_xml}\n"
        "    <l>a := 1</l>\n"
        '  </body><docu id="main"><parameters /></docu></procedure>\n'
        "</hdevelop>\n"
    )
    result = validate_text(text, require_main=True)
    assert result.ok is True, result.diagnostics
    assert not any(item.code == "comment_without_star" for item in result.diagnostics)


def test_validate_still_flags_non_empty_comment_without_star_after_blank_one() -> None:
    """放行空注释不能顺带放过真正的无星号注释。"""
    text = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main"><interface /><body>\n'
        "    <c>   </c>\n"
        "    <c>真的没有星号</c>\n"
        "  </body><docu id=\"main\"><parameters /></docu></procedure>\n"
        "</hdevelop>\n"
    )
    result = validate_text(text)
    assert result.ok is False
    errors = [item for item in result.errors if item.code == "comment_without_star"]
    assert len(errors) == 1
    assert errors[0].body_line == 2


def test_duplicate_procedure_is_rejected_before_rendering() -> None:
    """D3 回归：重名 procedure 必须在渲染阶段拒绝，调用方拿不到半成品文本。"""
    spec = ProcedureSpec(name="dup", body=(BodyItem("statement", "return ()"),))
    with pytest.raises(HDevelopWriteError) as exc:
        render((spec, spec))
    assert "重名" in str(exc.value)


def test_duplicate_main_from_render_program_extra_is_rejected() -> None:
    with pytest.raises(HDevelopWriteError):
        render_program(
            statements=("a := 1",),
            extra_procedures=(ProcedureSpec(name="main"),),
        )


def test_verification_driver_imports_and_calls_library() -> None:
    """D2 回归：.hdvp 的验证必须走 import + 真实调用，而不是直接运行库文件。"""
    text = render_verification_driver("count_dark.hdvp")
    result = validate_text(text, require_main=True)
    assert result.ok is True, result.diagnostics
    body = _root(text).find("procedure/body")
    assert body is not None
    statements = [child.text for child in body if child.tag == "l"]
    assert statements == ["import 'count_dark.hdvp'", "count_dark ()"]
    # 没有直接运行 .hdvp 之类不可执行的写法。
    assert all(not text_line.endswith(".hdvp\"") for text_line in statements)


def test_verification_driver_works_with_full_path_and_case() -> None:
    text = render_verification_driver("C:/tmp/Count_Dark.HDVP")
    body = _root(text).find("procedure/body")
    assert body is not None
    statements = [child.text for child in body if child.tag == "l"]
    assert statements[0] == "import 'Count_Dark.HDVP'"
    assert statements[1] == "Count_Dark ()"


def test_validate_warns_on_multiline_statement() -> None:
    """折行的单条语句 HALCON 能加载（换行当空白），所以只警告不判错。

    但两条语句写进同一 <l> 会报 invalid program line，静态检查无法区分，
    因此警告文案必须说明这一风险。
    """
    text = render_program(statements=("a := 1",)).replace("<l>a := 1</l>", "<l>a := 1\n+2</l>")
    result = validate_text(text)
    assert result.ok is True
    warning = next(item for item in result.warnings if item.code == "multiline_statement")
    assert "invalid program line" in warning.message


def test_validate_requires_main_only_when_asked() -> None:
    text = render_procedure(ProcedureSpec(name="helper", body=(BodyItem("comment", "x"),)))
    assert validate_text(text).ok is True
    result = validate_text(text, require_main=True)
    assert result.ok is False
    assert any(item.code == "missing_main" for item in result.errors)


def test_validate_flags_duplicate_procedure_and_missing_body() -> None:
    text = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main"><body><l>a := 1</l></body></procedure>\n'
        '  <procedure name="main"><body><l>b := 2</l></body></procedure>\n'
        '  <procedure name="other"></procedure>\n'
        "</hdevelop>\n"
    )
    codes = {item.code for item in validate_text(text).diagnostics}
    assert {"duplicate_procedure", "missing_body"} <= codes


def test_validate_file_reports_missing_file_and_bad_encoding(workdir: Path) -> None:
    missing = validate_file(workdir / "nope.hdev")
    assert missing.ok is False
    assert missing.errors[0].code == "unreadable"

    bad = workdir / "gbk.hdev"
    bad.write_bytes("<hdevelop>中文</hdevelop>".encode("gbk"))
    result = validate_file(bad)
    assert result.ok is False
    assert result.errors[0].code == "not_utf8"


def test_validate_file_accepts_bom_encoded_input(workdir: Path) -> None:
    """HALCON 能读带 BOM 的文件，校验器同样不应误判。"""
    path = workdir / "bom.hdev"
    path.write_bytes(b"\xef\xbb\xbf" + minimal_program().encode("utf-8"))
    assert validate_file(path, require_main=True).ok is True
