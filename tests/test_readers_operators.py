"""算子 HTML 解析：只取 HDevelop 签名，参数与关联算子正确。

测试用**合成页面**（结构照官方 24.11 页面精简），不引用 MVTec 原始资料。
"""

from __future__ import annotations

import pytest

from halcon_mcp.readers.operators import OperatorParseError, parse_operator_html

PAGE = """<!DOCTYPE html><html><head>
<title>threshold [HALCON Operator Reference / Version 24.11.1.0]</title></head>
<body><div class="body_main">
<h1 id="sec_name"><span data-if="hdevelop">threshold</span>
<span data-if="cpp" style="display:none">Threshold</span> (Operator)</h1>
<h2>Name</h2>
<p><code><span data-if="hdevelop">threshold</span></code> — Segment an image using global threshold.</p>
<h2 id="sec_synopsis">Signature</h2>
<div data-if="hdevelop"><p><code><b>threshold</b>(<a href="#Image"><i>Image</i></a> :
<a href="#Region"><i>Region</i></a> : <a href="#MinGray"><i>MinGray</i></a>,
<a href="#MaxGray"><i>MaxGray</i></a> : )</code></p></div>
<div data-if="cpp" style="display:none"><p><code>void <b>Threshold</b>(...)</code></p></div>
<h2 id="sec_description">Description</h2>
<p><code>threshold</code> selects the pixels whose gray values g fulfill a condition.</p>
<h2 id="sec_parameters">Parameters</h2>
<div class="par"><div class="parhead">
<span id="Image" class="parname"><b><code><span data-if="hdevelop">Image</span></code></b>
 (input_object) </span><span>singlechannelimage(-array) <code>→</code> object</span></div>
<p class="pardesc">Input image.</p></div>
<div class="par"><div class="parhead">
<span id="Region" class="parname"><b><code>Region</code></b> (output_object) </span>
<span>region(-array) <code>→</code> object</span></div>
<p class="pardesc">Segmented region.</p></div>
<div class="par"><div class="parhead">
<span id="MinGray" class="parname"><b><code>MinGray</code></b> (input_control) </span>
<span>number(-array) <code>→</code> (real / integer)</span></div>
<p class="pardesc">Lower threshold.</p>
<p class="pardesc"><span class="parcat">Default:</span>128.0</p>
<p class="pardesc"><span class="parcat">Suggested values:</span>0.0, 64.0, 128.0</p></div>
<h2 id="sec_see">See also</h2>
<p><code><a href="zero_crossing.html">zero_crossing</a></code>,
<code><a href="dyn_threshold.html">dyn_threshold</a></code></p>
<h2 id="sec_successors">Possible Successors</h2>
<p><code><a href="connection.html">connection</a></code></p>
<h2 id="sec_module">Module</h2><p>Foundation</p>
<div class="footer"><div class="copyright">Copyright © MVTec</div></div>
</div></body></html>"""


def test_parses_hdevelop_signature_only() -> None:
    doc = parse_operator_html(PAGE)
    assert doc.name == "threshold"
    assert doc.signature == "threshold(Image : Region : MinGray, MaxGray : )"
    # 非 HDevelop 子树必须被剔除，不能把 C++ 重载当签名。
    assert "void" not in (doc.signature or "")


def test_parses_parameters_kinds_and_defaults() -> None:
    doc = parse_operator_html(PAGE)
    kinds = [(param.name, param.kind) for param in doc.parameters]
    assert kinds == [
        ("Image", "input_object"),
        ("Region", "output_object"),
        ("MinGray", "input_control"),
    ]
    min_gray = doc.parameters[2]
    assert min_gray.default == "128.0"
    assert min_gray.suggested == "0.0, 64.0, 128.0"
    assert min_gray.type_name == "number(-array)"
    assert min_gray.description == "Lower threshold."


def test_signature_parameters_split() -> None:
    doc = parse_operator_html(PAGE)
    assert doc.image_params == ("Image",)
    assert doc.control_params == ("MinGray", "MaxGray")


def test_related_operators_and_module_excludes_footer() -> None:
    doc = parse_operator_html(PAGE)
    assert doc.see_also == ("zero_crossing", "dyn_threshold")
    assert doc.successors == ("connection",)
    assert doc.module == "Foundation"
    assert "Copyright" not in doc.module


def test_version_from_title() -> None:
    doc = parse_operator_html(PAGE)
    assert doc.version == "24.11.1.0"


def test_page_without_operator_has_no_signature() -> None:
    html = "<html><head><title>HBarCode (Class)</title></head><body><h1>HBarCode</h1></body></html>"
    doc = parse_operator_html(html)
    assert doc.signature is None


def test_parse_error_when_name_undeterminable() -> None:
    with pytest.raises(OperatorParseError):
        parse_operator_html("<html><body></body></html>")


# 24.11 官方页面存在带修饰的参数头 `(input_control, state is modified)`，
# 结构照 abs_matrix_mod.html 精简；不能因为不是 `(input_control)` 全等就丢弃。
MODIFIED_STATE_PAGE = """<!DOCTYPE html><html><head>
<title>abs_matrix_mod [HALCON Operator Reference / Version 24.11.1.0]</title></head>
<body><div class="body_main">
<h1 id="sec_name">abs_matrix_mod (Operator)</h1>
<h2>Name</h2>
<p><code>abs_matrix_mod</code> — Absolute values of a matrix.</p>
<h2 id="sec_synopsis">Signature</h2>
<div data-if="hdevelop"><p><code><b>abs_matrix_mod</b>( : : <a href="#MatrixID"><i>MatrixID</i></a> : )</code></p></div>
<h2 id="sec_parameters">Parameters</h2>
<div class="par"><div class="parhead">
<span id="MatrixID" class="parname"><b><code>MatrixID</code></b>
 (input_control, state is modified) </span><span>matrix <code>→</code> (handle)</span></div>
<p class="pardesc">Matrix handle of the input matrix.</p></div>
<div class="par"><div class="parhead">
<span id="ResultID" class="parname"><b><code>ResultID</code></b>
 (output_control, state is modified) </span><span>matrix <code>→</code> (handle)</span></div>
<p class="pardesc">Matrix handle of the output matrix.</p></div>
</div></body></html>"""


def test_modified_state_parameters_are_not_dropped() -> None:
    doc = parse_operator_html(MODIFIED_STATE_PAGE)
    kinds = [(param.name, param.kind) for param in doc.parameters]
    assert kinds == [("MatrixID", "input_control"), ("ResultID", "output_control")]


def test_modified_state_param_type_excludes_modifier() -> None:
    doc = parse_operator_html(MODIFIED_STATE_PAGE)
    matrix_id = doc.parameters[0]
    assert matrix_id.type_name == "matrix"
    assert "state is modified" not in matrix_id.type_name
    assert matrix_id.description == "Matrix handle of the input matrix."


def test_signature_names_match_param_names() -> None:
    """签名里的参数名必须都能在参数表里找到，不能出现「签名有、参数表没有」。"""
    doc = parse_operator_html(MODIFIED_STATE_PAGE)
    assert doc.control_params == ("MatrixID",)
    indexed = {param.name for param in doc.parameters}
    assert set(doc.control_params) <= indexed
    assert {param.name for param in doc.parameters if param.kind == "input_control"} == {
        "MatrixID"
    }
