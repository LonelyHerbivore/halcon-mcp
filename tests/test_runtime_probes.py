"""M8：Runtime 探针的纯逻辑契约（不需要 HALCON）。

真实 HDevEngine 行为由 ``scripts/probe_m8_hdevengine.py`` 在装了
``mvtec-halcon`` 的独立虚拟环境里验证；这里只守住"归因规则、状态纪律、
探针资产的生成形态"这三件不依赖 HALCON 就能测的事——它们是报告结论的骨架，
一旦被改坏，报告里的 PASS/FAIL 就会变味。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from halcon_mcp.readers.hdevelop import HDevelopParseError, read_hdevelop
from halcon_mcp.runtime import probes
from halcon_mcp.runtime.worker_isolation import DEFAULT_ATTRIBUTES, PROBE_ATTRIBUTES


class _FakeError(Exception):
    """伪造 HALCON 异常：只复制真实异常的类型名/字段，不依赖安装。"""

    def __init__(self, message: str, *, error_code: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


class HDevEngineError(_FakeError):
    pass


class HOperatorError(_FakeError):
    pass


class HError(_FakeError):
    pass


class HTupleConversionError(_FakeError):
    pass


def _classify(exc: BaseException) -> str:
    """用真实类名调用 classify_failure。

    伪造类的 ``__module__`` 是 ``tests.test_runtime_probes``，所以这里手工把
    类名替换成绑定里的名字再比较——归因规则本身只看类型名与消息。
    """
    return probes.classify_failure(exc)[0]


def test_status_vocabulary_is_exactly_four_values() -> None:
    assert probes.STATUSES == ("PASS", "FAIL", "SKIP", "UNVERIFIED")


def test_probe_result_rejects_unknown_status() -> None:
    with pytest.raises(ValueError, match="未知状态"):
        probes.ProbeResult(name="x", status="OK", detail="")


def test_probe_result_serializes_evidence() -> None:
    result = probes.ProbeResult(
        name="T8-x", status=probes.PASS, detail="ok", evidence={"count": 16}
    )
    assert result.as_dict() == {
        "name": "T8-x",
        "status": "PASS",
        "detail": "ok",
        "evidence": {"count": 16},
    }


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            ModuleNotFoundError("No module named 'halcon'"),
            probes.KIND_PACKAGE_MISSING,
        ),
        (
            HError("Unable to find any HALCON library.\nCurrent value of PATH=..."),
            probes.KIND_LIBRARY_MISSING,
        ),
        (
            HError("Incompatible HALCON library versions. Expected version 25.11.0"),
            probes.KIND_VERSION_MISMATCH,
        ),
        (
            HDevEngineError(
                "In HDevEngine::GetEngineAttribute: ... license ...", error_code=4
            ),
            probes.KIND_LICENSE,
        ),
        (
            HTupleConversionError("Invalid tuple length: 16, expected single value."),
            probes.KIND_UNKNOWN,
        ),
        (
            OSError("exception: access violation reading 0x0000000000000000"),
            probes.KIND_NATIVE_CRASH,
        ),
        (
            HDevEngineError(
                "Iconic variable is not instantiated (no value)", error_code=21060
            ),
            probes.KIND_INPUT_NOT_INITIALIZED,
        ),
        (
            HDevEngineError("The file is not a valid XML file.", error_code=4),
            probes.KIND_PROGRAM_FORMAT,
        ),
        (
            HDevEngineError("Unable to open file 'x.hdev' for reading", error_code=4),
            probes.KIND_PROGRAM_MISSING,
        ),
        (
            HDevEngineError(
                "In program 'detect_coins' no ctrl variable with name='Nope' "
                "in main procedure found",
                error_code=4,
            ),
            probes.KIND_VARIABLE_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "In procedure 'p' access to unknown control input parameter: 'Nope'",
                error_code=4,
            ),
            probes.KIND_PARAM_NOT_FOUND,
        ),
        (
            HDevEngineError("No external procedure 'nope' found", error_code=4),
            probes.KIND_PARAM_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "In program 'p' index of iconic variable out of range: idx=99",
                error_code=4,
            ),
            probes.KIND_VARIABLE_NOT_FOUND,
        ),
        (
            HDevEngineError(
                "HALCON error #1201: ... in procedure: 'main' line: 64, "
                "set_tposition: Wrong type of control parameter 1",
                error_code=1201,
            ),
            probes.KIND_OPERATOR_PARAM,
        ),
        (
            HOperatorError(
                "HALCON error #1303: ... in procedure: 'p' line: 8, select_shape:",
                error_code=1303,
            ),
            probes.KIND_OPERATOR_PARAM,
        ),
        (
            HDevEngineError(
                "HALCON error #1501: User defined error during execution "
                "in procedure: 'main' line: 36, dev_open_window:",
                error_code=1501,
            ),
            probes.KIND_DEV_OPERATOR,
        ),
        (
            # D2 本机实测原文：dev_clear_window 未被覆盖时基类抛 not implemented，
            # HALCON 包成 #5。
            HDevEngineError(
                "HDevEngine error #5: User defined error during execution  "
                "in procedure: 'main' line: 7, dev_clear_window: \n"
                "Operator failed (FAIL)",
                error_code=5,
            ),
            probes.KIND_DEV_OPERATOR,
        ),
        (
            HDevEngineError("something entirely new", error_code=4),
            probes.KIND_UNKNOWN,
        ),
    ],
)
def test_classify_failure_matches_measured_errors(
    exc: BaseException, expected: str
) -> None:
    """每条规则都对应本机实测到的一条真实错误消息（见 M8 报告 §4）。"""
    assert _classify(exc) == expected


def test_classify_failure_returns_human_detail() -> None:
    kind, detail = probes.classify_failure(
        HDevEngineError("The file is not a valid XML file.", error_code=4)
    )
    assert kind == probes.KIND_PROGRAM_FORMAT
    assert "XML" in detail


def test_require_binding_raises_probe_unavailable_name() -> None:
    """缺包时必须是 ProbeUnavailable（→ SKIP），而不是任意异常（→ 崩溃）。"""
    import sys

    saved = {name: sys.modules.get(name) for name in ("halcon", "halcon.meta")}
    for name in saved:
        sys.modules[name] = None  # type: ignore[assignment]
    try:
        with pytest.raises(probes.ProbeUnavailable):
            probes.require_binding()
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def test_write_probe_sources_produces_loadable_hdevelop_assets(tmp_path: Path) -> None:
    """探针资产必须由 M7 生成器产出：结构正确、procedure 名与文件名一致。"""
    written = probes.write_probe_sources(tmp_path)
    procedure = written["procedure"]
    driver = written["driver"]
    assert procedure.name == f"{probes.COIN_PROCEDURE_NAME}.hdvp"
    assert driver.name == "m8_driver.hdev"

    parsed = read_hdevelop(procedure)
    assert [p.name for p in parsed.procedures] == [probes.COIN_PROCEDURE_NAME]
    # 读取器只解析 body 行；接口签名用容器 XML 直接断言，避免依赖读取器的
    # 数据模型细节（M8 不扩展 M1-M3 的读取器契约）。
    import xml.etree.ElementTree as ET

    root = ET.parse(procedure).getroot()
    interface = root.find("./procedure/interface")
    assert interface is not None
    pairs = {
        (par.find("par").get("name"), par.find("par").get("base_type"), par.tag)
        for par in interface
    }  # type: ignore[union-attr]
    assert ("Image", "iconic", "io") in pairs
    assert ("MinArea", "ctrl", "ic") in pairs
    assert ("Coins", "iconic", "oo") in pairs
    assert ("Count", "ctrl", "oc") in pairs

    driver_text = driver.read_text(encoding="utf-8")
    assert "<procedure name=\"main\">" in driver_text
    assert "dev_update_off ()" in driver_text


def test_write_broken_program_is_plain_text_not_xml(tmp_path: Path) -> None:
    """T8-3 的"错误 HDevelop 程序"必须真的是纯文本，否则测的就不是格式问题。"""
    path = probes.write_broken_program(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert path.suffix == ".hdev"
    assert "<hdevelop" not in text
    with pytest.raises(HDevelopParseError):
        read_hdevelop(path)


def test_worker_probe_defaults_are_documented_engine_attributes() -> None:
    """跨进程探针比较的是两个有官方文档的属性，且默认值来自实测。"""
    assert PROBE_ATTRIBUTES == ("ignore_invalid_lines", "debug_port")
    assert DEFAULT_ATTRIBUTES == {"ignore_invalid_lines": 0, "debug_port": 57786}


def test_recording_dev_operators_cover_every_declared_name() -> None:
    """D2 回归：``DEV_OPERATOR_NAMES`` 里的每一项都必须真的有实现。

    少一个就会在运行期落到基类的 ``not implemented``，被 HALCON 包成 #5——
    整份 HDevelop 程序在那一行失败。这条不依赖 HALCON，守住静态覆盖。
    """
    missing = [
        name for name in probes.DEV_OPERATOR_NAMES
        if not callable(getattr(probes.RecordingDevOperators, name, None))
    ]
    assert missing == []


def test_recording_dev_operators_include_clear_window() -> None:
    """D2 的核心：``dev_clear_window`` 必须在覆盖清单里。"""
    assert "dev_clear_window" in probes.DEV_OPERATOR_NAMES
    recorder = probes.RecordingDevOperators()
    recorder.dev_clear_window()
    assert [name for name, _ in recorder.calls] == ["dev_clear_window"]


def test_official_dev_examples_list_is_non_empty_and_unique() -> None:
    """D2 的真实 HALCON 证据来自这批官方示例；清单不能被清空或重复。"""
    examples = probes.OFFICIAL_DEV_EXAMPLES
    assert len(examples) >= 10
    assert len(set(examples)) == len(examples)
    assert all(path.endswith(".hdev") for path in examples)


def test_dev_operator_names_match_binding_base_class() -> None:
    """D2 回归（需 HALCON）：清单必须与绑定基类声明的方法一一对应。

    绑定升级后若新增 ``dev_*``，这条会失败，提醒补齐实现而不是等运行期 #5。
    """
    pytest.importorskip("halcon")
    coverage = probes.dev_operator_coverage()
    assert coverage["missing"] == []
    assert coverage["unexpected"] == []
    assert coverage["covered"] is True


def test_make_dev_operator_impl_rejects_incomplete_recorder() -> None:
    """D2 回归（需 HALCON）：漏实现时立刻报错，而不是等 HALCON 包成 #5。"""
    pytest.importorskip("halcon")

    class _Incomplete:
        pass

    with pytest.raises(TypeError, match="缺少 dev_"):
        probes.make_dev_operator_impl(_Incomplete())  # type: ignore[arg-type]
