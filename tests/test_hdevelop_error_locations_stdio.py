"""Ticket #38：真实 MCP stdio 客户端下的 HDevelop 多错误定位回归。

走**公开调用链**：真实 ``runtime serve`` 子进程 → MCP initialize / tools/call →
``validate_hdevelop`` 与 ``run_hdevelop`` 都返回同一套 ``failure.errors[]``；
同时验证整轮会话里 stdout 只承载 JSON-RPC（诊断不得污染协议流）。

依赖真实 HALCON 绑定与 ``mcp`` SDK，缺失时整体 SKIP。夹具在测试内生成
（仓库排除 ``*.hdev``）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from halcon_mcp.runtime.controller import DEFAULT_HALCON_BIN  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_PYTHON = Path(
    os.environ.get(
        "HALCON_MCP_RUNTIME_PYTHON", r"D:\Halcon MCP\.venv-runtime\Scripts\python.exe"
    )
)

EXPECTED_ORDER = [44, 42, 45, 43]
EXPECTED_STATEMENTS = {
    42: "for Index := 1 to CoinCount by 1",
    43: "area_center (Index, SingleArea, SingleRow, SingleColumn)",
    45: "endfor",
}


def _coin_like_xml() -> str:
    body: list[str] = []
    for node in range(1, 42):
        if node % 3 == 1:
            body.append(f"      <c>* filler {node}</c>")
        elif node == 38:
            body.append("      <l>dev_set_color ('red')</l>")
        elif node == 39:
            body.append("      <l>dev_set_line_width (1)</l>")
        elif node == 41:
            body.append("      <l>CoinCount := 3</l>")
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


def _env() -> dict[str, str]:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(PROJECT_ROOT / "src"),
    }
    if RUNTIME_PYTHON.is_file():
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(RUNTIME_PYTHON)
    system_path = os.pathsep.join(
        filter(
            None,
            [
                os.environ.get("HALCON_MCP_HALCON_BIN", ""),
                str(Path(os.environ["HALCONROOT"]) / "bin" / "x64-win64")
                if os.environ.get("HALCONROOT")
                else "",
                None if DEFAULT_HALCON_BIN is None else str(DEFAULT_HALCON_BIN),
            ],
        )
    )
    if system_path:
        env["PATH"] = system_path + os.pathsep + env.get("PATH", "")
    return env


def _runtime_server(home: Path, runs_dir: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "halcon_mcp.cli.main",
        "--home",
        str(home),
        "runtime",
        "serve",
        "--allow-root",
        str(PROJECT_ROOT),
        "--runs-dir",
        str(runs_dir),
        "--runtime-python",
        str(RUNTIME_PYTHON),
    ]


def _text(result: object) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)  # type: ignore[attr-defined]


def _halcon_reported_order(message: str) -> list[int]:
    """从真实 HALCON 消息里取它这一次报出的行号顺序（顺序本身不稳定）。"""
    match = re.search(r"invalid program lines?:\s*([0-9][0-9,\s]*)", message)
    assert match, message
    return [int(token) for token in match.group(1).split(",") if token.strip().isdigit()]


def _assert_four_nodes(body: dict) -> None:
    assert body["status"] == "failed"
    failure = body["failure"]
    assert failure["kind"] == "program_syntax"
    errors = failure["errors"]
    # 映射层必须逐条保持 HALCON 本次报出的原顺序（HALCON 自身可能给
    # 44,42,45,43 或 44,42,43,45，约 8% 概率互换，故不写死）。
    reported = _halcon_reported_order(failure["message"])
    assert [item["body_line"] for item in errors] == reported
    assert sorted(item["body_line"] for item in errors) == sorted(EXPECTED_ORDER)
    assert all(item["resolved"] for item in errors)
    by_line = {item["body_line"]: item for item in errors}
    for line, statement in EXPECTED_STATEMENTS.items():
        assert by_line[line]["statement"] == statement
    assert by_line[44]["statement"].startswith("disp_message (WindowHandle, Index")
    assert not any("dev_set_color" in item["statement"] for item in errors)
    assert not any("dev_set_line_width" in item["statement"] for item in errors)
    # 旧标量字段保持第一条。
    assert (failure["procedure"], failure["body_line"]) == ("main", reported[0])
    assert failure["body_line_scheme"] == "procedure_body_node_index"


async def _session(home: Path, runs_dir: Path, script: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=_runtime_server(home, runs_dir)[1:],
        env=_env(),
        cwd=str(PROJECT_ROOT),
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        source = await session.call_tool("read_hdevelop_code", {"path": str(script)})
        captured["source"] = json.loads(_text(source))
        validated = await session.call_tool(
            "validate_hdevelop", {"path": str(script), "timeout_seconds": 60}
        )
        captured["validate"] = json.loads(_text(validated))
        ran = await session.call_tool(
            "run_hdevelop", {"path": str(script), "timeout_seconds": 60}
        )
        captured["run"] = json.loads(_text(ran))
    return captured


def test_stdio_validate_and_run_expose_same_multi_error_diagnostics(workdir: Path) -> None:
    home = workdir / "home"
    runs_dir = workdir / "runs"
    home.mkdir(parents=True, exist_ok=True)
    script = workdir / "coin38.hdev"
    script.write_text(_coin_like_xml(), encoding="utf-8")

    captured = asyncio.run(_session(home, runs_dir, script))

    _assert_four_nodes(captured["validate"])  # type: ignore[arg-type]
    _assert_four_nodes(captured["run"])  # type: ignore[arg-type]
    source = captured["source"]
    assert source["ok"] is True
    by_line = {line["body_line"]: line for line in source["lines"]}
    for item in captured["validate"]["failure"]["errors"]:
        assert item["procedure"] == source["procedure"]
        assert by_line[item["body_line"]]["text"].strip() == item["statement"]
    # 两条入口给出同一套位置（顺序与物理行都一致）。
    assert [
        (item["body_line"], item["physical_line"])
        for item in captured["validate"]["failure"]["errors"]  # type: ignore[index]
    ] == [
        (item["body_line"], item["physical_line"])
        for item in captured["run"]["failure"]["errors"]  # type: ignore[index]
    ]


@pytest.mark.parametrize(
    ("relative", "procedure"),
    [("examples/hdevelop/Image/Acquisition/file.hdev", "main"),
     ("procedures/general/disp_message.hdvp", "disp_message")],
)
def test_stdio_reads_native_saved_sources(
    workdir: Path, relative: str, procedure: str
) -> None:
    import hashlib

    official_root = Path(os.environ.get(
        "HALCONROOT", "F:/Halcon24/MVTec/HALCON-24.11-Progress-Steady"))
    original = official_root / relative
    if not original.is_file():
        pytest.skip(f"本机缺少官方保存源: {original}")
    raw = original.read_bytes()
    script = workdir / original.name
    script.write_bytes(raw)
    home = workdir / "home"
    home.mkdir()
    runs_dir = workdir / "runs"

    async def read_saved() -> dict:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        params = StdioServerParameters(
            command=sys.executable, args=_runtime_server(home, runs_dir)[1:],
            env=_env(), cwd=str(PROJECT_ROOT),
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(
                "read_hdevelop_code", {"path": str(script), "limit": 500})
            return json.loads(_text(result))

    view = asyncio.run(read_saved())
    assert view["ok"] is True
    assert view["procedure"] == procedure
    assert view["incomplete_semantic_view"] is False
    assert view["file_sha256"] == hashlib.sha256(raw).hexdigest()
    assert view["returned"] > 0
    assert [line["body_line"] for line in view["lines"]] == list(
        range(1, view["returned"] + 1))
    assert all("physical_line" not in line for line in view["lines"])
    if procedure == "disp_message":
        assert view["procedures"][0]["interface"]["control_inputs"] == [
            "WindowHandle", "String", "CoordSystem", "Row", "Column", "Color", "Box"]
    assert script.read_bytes() == raw
    assert original.read_bytes() == raw
    assert not list(runs_dir.iterdir())


def test_stdio_stdout_stays_protocol_pure_on_diagnostics(workdir: Path) -> None:
    """多错误诊断路径下 stdout 仍逐行可解析：诊断不得混进协议流。"""
    home = workdir / "home"
    home.mkdir(parents=True, exist_ok=True)
    script = workdir / "coin38pure.hdev"
    script.write_text(_coin_like_xml(), encoding="utf-8")

    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "issue38", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "validate_hdevelop", "arguments": {"path": str(script)}},
        },
    ]
    payload = "\n".join(json.dumps(item) for item in requests) + "\n"
    proc = subprocess.Popen(
        _runtime_server(home, workdir / "runs"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env=_env(),
    )
    assert proc.stdin is not None and proc.stdout is not None
    out_lines: list[str] = []
    try:
        proc.stdin.write(payload.encode("utf-8"))
        proc.stdin.flush()
        deadline = time.monotonic() + 120
        while len(out_lines) < 2:
            if time.monotonic() > deadline:  # pragma: no cover - 防御
                pytest.fail(f"等待 JSON-RPC 响应超时: {out_lines}")
            line = proc.stdout.readline()
            if not line:
                pytest.fail(f"服务提前结束，只收到 {len(out_lines)} 条响应")
            out_lines.append(line.decode("utf-8"))
    finally:
        proc.stdin.close()
        with contextlib.suppress(Exception):
            proc.wait(timeout=30)
        if proc.poll() is None:  # pragma: no cover - 防御
            proc.kill()
    lines = [line for line in "".join(out_lines).splitlines() if line.strip()]
    assert len(lines) >= 2
    for line in lines:
        assert json.loads(line).get("jsonrpc") == "2.0", line
    responses = {json.loads(line).get("id"): json.loads(line) for line in lines}
    body = json.loads("".join(block["text"] for block in responses[2]["result"]["content"]))
    _assert_four_nodes(body)