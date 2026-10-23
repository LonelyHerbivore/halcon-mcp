"""M0 可行性探针：MCP Python SDK 2.x 的 stdio 服务器 + 客户端完整往返。

验证点：
1. 服务器进程经 stdio 完成 initialize；
2. tools/list 返回 JSON Schema；
3. tools/call 返回结构化结果；
4. 服务器 stdout 只有协议消息（诊断走 stderr）。

本脚本不是产品服务器，仅证明 SDK 与本机 Python 3.12 可用。
运行：python scripts/probe_mcp_sdk.py
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

SERVER_SNIPPET = r'''
import sys
from mcp.server.mcpserver import MCPServer

server = MCPServer(
    name="halcon-mcp-probe",
    version="0.0.0",
    instructions="M0 probe server. Not a product server.",
)


@server.tool(description="Echo text back. M0 feasibility probe only.")
def echo(text: str) -> str:
    print(f"[stderr] echo called with {text!r}", file=sys.stderr)
    return f"echo:{text}"


server.run()  # 同步 stdio 入口（mcp 2.x）
'''


async def _run_client(workspace: Path) -> dict[str, object]:
    script = workspace / "probe_server.py"
    script.write_text(SERVER_SNIPPET, encoding="utf-8")

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(script)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        captured["server_name"] = init.server_info.name
        captured["protocol_version"] = session.protocol_version

        tools = await session.list_tools()
        captured["tools"] = [t.name for t in tools.tools]
        captured["schema"] = tools.tools[0].input_schema if tools.tools else None

        result = await session.call_tool("echo", {"text": "阈值 threshold"})
        blocks = [getattr(c, "text", None) for c in result.content]
        captured["call_result"] = blocks
        captured["is_error"] = bool(result.is_error)
    return captured


def main() -> int:
    # 探针回显含中文；控制台代码页为 cp950 时直接 print 会 UnicodeEncodeError，
    # 让门禁因「终端编码」而非「SDK 不可用」失败。显式固定 stdout 为 UTF-8。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    # 每次运行用唯一子目录：并发跑本探针（或并发 check.sh）时，两个进程不会
    # 争用同一个 probe_server.py（一个在写、另一个的子进程在读）。
    workspace = (
        Path(__file__).resolve().parent.parent
        / "tmp"
        / "mcp-probe"
        / f"run-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    )
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(_run_client(workspace))
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))

    ok = (
        result.get("tools") == ["echo"]
        and result.get("call_result") == ["echo:阈值 threshold"]
        and result.get("is_error") is False
        and isinstance(result.get("schema"), dict)
    )
    print("MCP_SDK_STDIO_PROBE:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
