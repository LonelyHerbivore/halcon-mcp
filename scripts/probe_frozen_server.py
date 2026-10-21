"""M0 探针：用 MCP 客户端连接 PyInstaller 冻结产物，验证 stdio 协议未被破坏。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

EXE = Path(__file__).resolve().parent.parent / "build/pyinstaller/dist/halcon-mcp-serve-probe/halcon-mcp-serve-probe.exe"


async def run() -> dict[str, object]:
    params = StdioServerParameters(command=str(EXE), args=[])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        tools = await session.list_tools()
        result = await session.call_tool("echo", {"text": "frozen"})
        return {
            "server_name": init.server_info.name,
            "tools": [t.name for t in tools.tools],
            "content": [getattr(c, "text", None) for c in result.content],
        }


if __name__ == "__main__":
    out = asyncio.run(run())
    print(json.dumps(out, ensure_ascii=False, indent=2))
    ok = out["tools"] == ["echo"] and out["content"] == ["frozen:frozen"]
    print("FROZEN_STDIO_PROBE:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
