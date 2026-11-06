"""Ticket #10：真实 MCP stdio 客户端验收（模拟空间不足拒绝新增实验）。

走**公开调用链**：真实 ``runtime serve`` 子进程 → MCP initialize / tools/list /
tools/call → 结构化拒绝；同时验证 stdout 在整轮会话中只承载 JSON-RPC。

故障注入只用可控输入：把空间阈值调到实际余量之上，不填盘、不删他人证据。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from halcon_mcp.runtime.controller import DEFAULT_HALCON_BIN  # noqa: E402
from halcon_mcp.writers.hdevelop import render_program, write_source  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# M9–M12 验收共用的、已安装官方绑定的 Runtime 解释器；缺失时整个文件跳过
# （没有执行能力就无法验证「空间拒绝发生在执行能力可用之后」）。
RUNTIME_PYTHON = Path(
    os.environ.get(
        "HALCON_MCP_RUNTIME_PYTHON", r"D:\Halcon MCP\.venv-runtime\Scripts\python.exe"
    )
)
TOOLS = [
    "build_golden",
    "capture_view",
    "compare_runs",
    # #40/#41 的源码读取与显式编辑；它们都不新增 Worker 执行路径。
    "edit_hdevelop_code",
    # Ticket #8 新增的归属与历史读取工具：工具集变化只来自 #8，不是 #10。
    "get_experiment_status",
    "get_run_variables",
    "inspect_runtime",
    "open_view",
    "read_hdevelop_code",
    "release_runtime_objects",
    "run_hdevelop",
    "sweep_parameters",
    "update_view",
    "validate_hdevelop",
]


def _env(**extra: str) -> dict[str, str]:
    """服务进程环境：本工作树源码 + 项目内 Runtime 解释器（若存在）。

    显式指定 ``--runtime-python`` 与这里的环境都是为了让「是否找到 HALCON
    解释器」变成确定条件——空间拒绝必须发生在执行能力可用之后，否则测到的
    只是 ``runtime_disabled``。
    """
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(PROJECT_ROOT / "src"),
    }
    if RUNTIME_PYTHON.is_file():
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(RUNTIME_PYTHON)
    # 绑定探测要能加载 HALCON DLL（与 dll_env 一样只看 PATH，不认 HALCONROOT）。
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
    env.update(extra)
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
        # 已知装了官方绑定的项目 Runtime 解释器（M9–M12 验收共用同一个）。
        "--runtime-python",
        str(RUNTIME_PYTHON),
    ]


def _text(result: object) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)  # type: ignore[attr-defined]


async def _session(home: Path, runs_dir: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=_runtime_server(home, runs_dir)[1:],
        env=_env(HALCON_MCP_MIN_FREE_BYTES=str(10**15)),
        cwd=str(PROJECT_ROOT),
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        captured["tools"] = sorted(tool.name for tool in listed.tools)

        script = PROJECT_ROOT / "tmp" / "ticket10-stdio" / "coin.hdev"
        # run_hdevelop 在**建立 run 目录之前**就该被拒绝。
        run = await session.call_tool(
            "run_hdevelop", {"path": str(script), "timeout_seconds": 10}
        )
        captured["run"] = json.loads(_text(run))

        sweep = await session.call_tool(
            "sweep_parameters",
            {
                "script": str(script),
                "grid": {"DynOffset": {"values": [5]}},
                "evidence_dir": str(PROJECT_ROOT / "tmp" / "ticket10-stdio" / "ev"),
                "include_overlay": False,
            },
        )
        captured["sweep"] = json.loads(_text(sweep))
    return captured


def test_runtime_mcp_refuses_new_experiment_when_space_is_low(workdir: Path) -> None:
    """真实 stdio 会话：空间不足时 run 与 sweep 都返回磁盘结构化拒绝。"""
    import asyncio

    home = workdir / "home"
    runs_dir = workdir / "runs"
    home.mkdir(parents=True, exist_ok=True)
    (PROJECT_ROOT / "tmp" / "ticket10-stdio").mkdir(parents=True, exist_ok=True)
    script = PROJECT_ROOT / "tmp" / "ticket10-stdio" / "coin.hdev"
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    captured = asyncio.run(_session(home, runs_dir))

    assert captured["tools"] == TOOLS, "Ticket #10 不新增 MCP 工具（清理走 CLI）"
    run = captured["run"]
    assert run["ok"] is False
    assert run["error"]["code"] == run["error"]["kind"] == "disk_space_insufficient"
    assert run["error"]["recovery"]
    # 服务启动时只会建空的 runs 根，拒绝发生在任何 run 目录之前。
    assert not runs_dir.exists() or not any(runs_dir.iterdir())

    sweep = captured["sweep"]
    assert sweep["ok"] is False
    assert sweep["error"]["code"] == "disk_space_insufficient"
    assert not (PROJECT_ROOT / "tmp" / "ticket10-stdio" / "ev").exists()


def test_runtime_stdout_stays_protocol_pure_on_space_refusal(workdir: Path) -> None:
    """拒绝路径下 stdout 仍然逐行可解析：诊断文字不得混进协议流。"""
    home = workdir / "home"
    home.mkdir(parents=True, exist_ok=True)
    (PROJECT_ROOT / "tmp" / "ticket10-stdio").mkdir(parents=True, exist_ok=True)
    script = PROJECT_ROOT / "tmp" / "ticket10-stdio" / "coin.hdev"
    write_source(script, render_program(statements=("A := 1",)), overwrite=True)

    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "ticket10", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "validate_hdevelop", "arguments": {"path": str(script)}}},
    ]
    payload = "\n".join(json.dumps(item) for item in requests) + "\n"
    proc = subprocess.Popen(
        _runtime_server(home, workdir / "runs"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env=_env(HALCON_MCP_MIN_FREE_BYTES=str(10**15)),
    )
    assert proc.stdin is not None and proc.stdout is not None
    # stdin 保持打开读到两条响应：服务在 stdin EOF 后可能先退出而丢掉最后一条。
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
        message = json.loads(line)
        assert message.get("jsonrpc") == "2.0", line
    responses = {json.loads(line).get("id"): json.loads(line) for line in lines}
    call = responses[2]["result"]
    body = json.loads("".join(block["text"] for block in call["content"]))
    assert body["ok"] is False
    assert body["error"]["kind"] == "disk_space_insufficient"
