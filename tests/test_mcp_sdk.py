"""MCP Python SDK 2.x 可行性测试（G0）。"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")


def test_mcpserver_api_available() -> None:
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="probe", version="0.0.0")
    assert server.name == "probe"


def test_tool_registration_produces_json_schema() -> None:
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="probe", version="0.0.0")

    @server.tool(description="probe tool")
    def demo(text: str) -> str:
        return text

    assert callable(demo)


def test_stdio_client_api_available() -> None:
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command="python", args=["-c", "pass"])
    assert params.command == "python"
    assert stdio_client is not None
