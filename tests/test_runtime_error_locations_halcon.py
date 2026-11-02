"""Ticket #38：真实 HALCON 24.11 下的 HDevelop 多错误定位回归。

覆盖规格的**真实**验收缝隙（本机没有 ``halcon`` 绑定时整体 SKIP）：

- #36 硬币失败的四个节点（``for`` / ``area_center(Index,...)`` / ``disp_message`` /
  ``endfor``）在真实 HDevEngine 报 ``invalid program lines: 44, 42, 45, 43`` 时被
  正确还原，且**不**误判合法的 ``dev_set_color`` / ``dev_set_line_width``；
- ``validate_hdevelop`` 与 ``run_hdevelop`` 两条入口给出**同一套**诊断；
- constants 改写走隔离副本：错误位置归属副本，原件 SHA-256 保持不变。

运行方式（借用独立 Runtime 环境的绑定）::

    PYTHONPATH="src;D:/Halcon MCP/.venv-runtime/Lib/site-packages" \\
    HALCON_MCP_RUNTIME_PYTHON="D:/Halcon MCP/.venv-runtime/Scripts/python.exe" \\
    D:/Halcon MCP/.venv/Scripts/python.exe -m pytest tests/test_runtime_error_locations_halcon.py -q

夹具在测试内生成：仓库 `.gitignore` 排除 `*.hdev`，不能提交固定的 HALCON 文件。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime.contract import (
    KIND_PROGRAM_SYNTAX,
    STATUS_FAILED,
    RunRequest,
    ValidateRequest,
)

pytest.importorskip("halcon")

# 真实 HALCON 24.11 对本夹具报出的四个节点（集合固定）。
# 注意：HALCON 自身报错**顺序不稳定**——实测约 8% 的运行给出 ``44, 42, 43, 45``
# 而非 ``44, 42, 45, 43``（同机、同夹具、重复运行多次复现）。规格要求映射层
# 「顺序永远保持 HALCON 原样、不排序」，因此断言必须对照消息里的实际顺序，
# 不能把某一次的顺序写死成期望值。
EXPECTED_LINES = (44, 42, 45, 43)
EXPECTED_STATEMENTS = {
    42: "for Index := 1 to CoinCount by 1",
    43: "area_center (Index, SingleArea, SingleRow, SingleColumn)",
    44: "disp_message (WindowHandle, Index, 'image', SingleRow, SingleColumn, 'yellow', 'false')",
    45: "endfor",
}
EXPECTED_STATEMENTS = {
    42: "for Index := 1 to CoinCount by 1",
    43: "area_center (Index, SingleArea, SingleRow, SingleColumn)",
    44: "disp_message (WindowHandle, Index, 'image', SingleRow, SingleColumn, 'yellow', 'false')",
    45: "endfor",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _coin_like_xml(*, dyn_offset: int = 3) -> str:
    """把四个问题节点放在 42..45，并混入注释与合法 dev_* 调用（节点 38/39）。"""
    body: list[str] = []
    for node in range(1, 42):
        if node % 3 == 1:
            body.append(f"      <c>* filler {node}</c>")
        elif node == 38:
            body.append("      <l>dev_set_color ('red')</l>")
        elif node == 39:
            body.append("      <l>dev_set_line_width (1)</l>")
        elif node == 41:
            # 供 constants 改写：字面量赋值，改写后只换数值、不增删节点。
            body.append(f"      <l>CoinCount := {dyn_offset}</l>")
        else:
            body.append(f"      <l>Value{node} := {node}</l>")
    body += [
        "      <l>for Index := 1 to CoinCount by 1</l>",
        "      <l>    area_center (Index, SingleArea, SingleRow, SingleColumn)</l>",
        "      <l>    disp_message (WindowHandle, Index, 'image', SingleRow, SingleColumn, 'yellow', 'false')</l>",
        "      <l>endfor</l>",
    ]
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main">\n    <interface />\n    <body>\n'
        + "\n".join(body)
        + "\n    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n</hdevelop>\n"
    )


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("issue38-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


def _halcon_reported_order(message: str) -> list[int]:
    """从真实 HALCON 消息里取它这一次报出的行号顺序（不假设固定顺序）。"""
    match = re.search(r"invalid program lines?:\s*([0-9][0-9,\s]*)", message)
    assert match, message
    return [int(token) for token in match.group(1).split(",") if token.strip().isdigit()]


def _assert_four_nodes(failure: dict) -> None:
    assert failure["kind"] == KIND_PROGRAM_SYNTAX
    assert failure["procedure"] == "main"
    errors = failure["errors"]
    # 映射层必须逐条保持 HALCON 本次报出的原顺序（不排序、不重排）。
    reported = _halcon_reported_order(failure["message"])
    assert [item["body_line"] for item in errors] == reported
    # 四个节点集合固定（HALCON 报的顺序可变，见 EXPECTED_LINES 注释）。
    assert sorted(item["body_line"] for item in errors) == sorted(EXPECTED_LINES)
    assert all(item["resolved"] for item in errors)
    assert all(item["procedure"] == "main" for item in errors)
    by_line = {item["body_line"]: item for item in errors}
    for line, statement in EXPECTED_STATEMENTS.items():
        assert by_line[line]["statement"] == statement
        assert by_line[line]["physical_line"] is not None
    # 反证：合法的 dev_* 调用不是错误来源。
    assert not any("dev_set_color" in item["statement"] for item in errors)
    assert not any("dev_set_line_width" in item["statement"] for item in errors)
    # 旧标量字段 = 主错误（HALCON 报的第一条）。
    assert (failure["procedure"], failure["body_line"]) == ("main", reported[0])
    assert failure["physical_line"] == by_line[reported[0]]["physical_line"]


def test_validate_reports_all_four_nodes_in_order(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    script = workdir / "coin38.hdev"
    script.write_text(_coin_like_xml(), encoding="utf-8")
    result = runtime.validate(ValidateRequest(script=script))
    assert result["status"] == STATUS_FAILED
    _assert_four_nodes(result["failure"])
    assert result["failure"]["errors_meta"]["kept"] == 4


def test_run_and_validate_agree_on_diagnostics(
    runtime: controller.RuntimeController, workdir: Path, tmp_path: Path
) -> None:
    """两条入口（validate / run）给出同一套错误位置。"""
    script = workdir / "coin38run.hdev"
    script.write_text(_coin_like_xml(), encoding="utf-8")
    validated = runtime.validate(ValidateRequest(script=script))
    ran = runtime.run(RunRequest(script=script, timeout_seconds=60))
    assert ran["status"] == STATUS_FAILED
    _assert_four_nodes(ran["failure"])
    assert [
        (item["body_line"], item["physical_line"]) for item in ran["failure"]["errors"]
    ] == [
        (item["body_line"], item["physical_line"])
        for item in validated["failure"]["errors"]
    ]


def test_constants_rewrite_isolated_copy_with_original_sha_unchanged(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """改写后的隔离副本执行失败：位置归属副本，原件 SHA-256 不变。"""
    script = workdir / "coin38const.hdev"
    script.write_text(_coin_like_xml(dyn_offset=3), encoding="utf-8")
    before = _sha(script)
    result = runtime.run(RunRequest(script=script, constants={"CoinCount": 7}, timeout_seconds=60))
    assert result["status"] == STATUS_FAILED
    failure = result["failure"]
    _assert_four_nodes(failure)
    source = failure["location_source"]
    assert source["isolated_copy"] is True
    assert source["constants_rewritten"] is True
    assert Path(source["executed_file"]) != Path(source["original_file"])
    # 改写只换字面量、不增删节点：同一 physical_line 也适用于原件。
    assert source["original_matches_executed"] is True
    assert result["isolated_copy"] is True
    # 原件字节不变。
    assert _sha(script) == before
    assert result["source_unchanged"] is True


def test_unresolvable_message_keeps_original_error(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """HALCON 认不出的位置格式：不覆盖原始错误，也不新增异常。"""
    script = workdir / "coin38u.hdev"
    script.write_text(_coin_like_xml(), encoding="utf-8")
    errors, _scalar, _meta = contract.map_error_locations(
        script.read_text(encoding="utf-8-sig"),
        "HDevEngine error #4: Error(s) in procedure 'main': \n"
        "there is an invalid program line: 999",
    )
    assert errors and errors[0]["resolved"] is False
    assert errors[0]["reason"] == "line_out_of_range"


def test_named_runtime_error_keeps_legacy_fields_real_halcon(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """#38 P0 回归：真 HALCON 的算子级错误必须保留旧定位字段。

    ``read_image`` 指向不存在的文件 → 真实 HDevEngine 报
    ``HALCON error #5200: ... in procedure: 'main' line: N, read_image:``。修复前
    ``failure.procedure/body_line/physical_line/statement`` 全为 None、``errors`` 为空。
    """
    script = workdir / "named_err.hdev"
    script.write_text(
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main">\n    <interface />\n    <body>\n'
        "      <l>A := 1</l>\n"
        "      <l>read_image (Image, 'C:/definitely_missing_issue38.png')</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    result = runtime.run(RunRequest(script=script, timeout_seconds=60))
    assert result["status"] == STATUS_FAILED
    failure = result["failure"]
    assert failure["kind"] == "input_missing"
    # 旧标量字段必须恢复（修复前均为 None）。
    assert failure["procedure"] == "main"
    assert failure["body_line"] == 2
    assert failure["physical_line"] is not None
    assert failure["statement"] == "read_image (Image, 'C:/definitely_missing_issue38.png')"
    assert failure["operator"] == "read_image"
    # errors[] 同步给出同一位置。
    assert len(failure["errors"]) == 1
    assert failure["errors"][0]["resolved"] is True
    assert failure["errors"][0]["body_line"] == 2