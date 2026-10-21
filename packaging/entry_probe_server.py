"""M0 打包探针：验证 PyInstaller 冻结后的进程可运行 stdio MCP Server。"""

from __future__ import annotations

import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer(
    name="halcon-mcp-frozen-probe",
    version="0.0.0",
    instructions="M0 frozen probe only.",
)


@server.tool(description="Echo text back. M0 frozen probe only.")
def echo(text: str) -> str:
    print(f"[stderr] frozen echo {text!r}", file=sys.stderr)
    return f"frozen:{text}"


if __name__ == "__main__":
    server.run()
