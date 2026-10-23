"""stdio 协议冒烟：initialize → tools/list → tools/call（M3 门禁 G3）。

同时验证 stdout 只承载 MCP 协议消息：诊断文本若混入 stdout，客户端在解析
第一条 JSON-RPC 之外的内容时会失败，这里通过真实子进程往返来守住这条约束。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from halcon_mcp.discovery import discover
from halcon_mcp.knowledge.build import build_index
from tests.test_knowledge_index import _build_tree

pytest.importorskip("mcp")


@pytest.fixture(scope="module")
def server_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("stdio-home")
    halcon = _build_tree(base)
    result = discover(explicit_root=halcon, explicit_examples=base / "AppData" / "examples")
    assert result.layout is not None
    home = base / "home"
    db = home / "data" / "knowledge.db"
    build_index(result.layout, db)
    config_dir = home / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "config.toml").write_text(
        "[halcon]\n"
        f'root = "{halcon.as_posix()}"\n'
        f'examples = "{(base / "AppData" / "examples").as_posix()}"\n',
        encoding="utf-8",
    )
    return home


def _run(coro: object) -> object:
    return asyncio.run(coro)  # type: ignore[arg-type]


async def _session_roundtrip(home: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    project_root = Path(__file__).resolve().parent.parent
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "halcon_mcp.cli.main", "--home", str(home), "serve"],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=str(project_root),
    )
    captured: dict[str, object] = {}
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        captured["server_name"] = init.server_info.name
        tools_list = await session.list_tools()
        captured["tools"] = sorted(tool.name for tool in tools_list.tools)
        captured["schemas"] = {
            tool.name: sorted(tool.input_schema.get("properties", {}))
            for tool in tools_list.tools
        }

        async def call(name: str, args: dict[str, object]) -> dict[str, object]:
            result = await session.call_tool(name, args)
            text = "".join(getattr(block, "text", "") for block in result.content)
            payload = json.loads(text)
            assert isinstance(payload, dict)
            return payload

        captured["operator"] = await call("get_operator", {"name": "threshold"})
        captured["search"] = await call("search_knowledge", {"query": "threshold"})
        examples = await call("search_examples", {"operator": "threshold"})
        captured["examples"] = examples
        captured["read"] = await call(
            "read_example", {"example_id": "threshold_demo", "max_lines": 2}
        )
        captured["guides"] = await call("get_guide_links", {"topic": "Calibration"})
        captured["usage"] = await call("halcon_usage_guide", {})
    return captured


def test_stdio_server_end_to_end(server_home: Path) -> None:
    captured = _run(_session_roundtrip(server_home))
    assert captured["server_name"] == "halcon-knowledge"
    assert captured["tools"] == [
        "get_guide_links",
        "get_operator",
        "halcon_usage_guide",
        "read_example",
        "read_guide_section",
        "search_examples",
        "search_knowledge",
    ]
    schemas = captured["schemas"]
    assert schemas["get_operator"] == ["name"]
    assert schemas["read_example"] == ["example_id", "max_lines", "start_line"]
    # 分页参数必须真的暴露在协议 schema 上，否则客户端无法翻页。
    assert schemas["get_guide_links"] == ["limit", "offset", "topic"]

    operator = captured["operator"]
    assert operator["status"] == "ok"
    assert operator["signature"].startswith("threshold(")

    assert captured["search"]["results"]
    assert captured["examples"]["results"][0]["example_id"] == "threshold_demo"
    assert captured["read"]["line_scheme"] == "procedure_body_flattened"
    assert captured["read"]["lines"]
    assert captured["guides"]["results"]
    assert captured["usage"]["content"]


def test_stdout_contains_only_protocol(server_home: Path) -> None:
    """直接抓子进程 stdout：每一行都必须是可解析的 JSON-RPC 对象。"""
    import subprocess

    project_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "halcon_mcp.cli.main",
            "--home",
            str(server_home),
            "serve",
        ],
        input=b"",
        capture_output=True,
        cwd=str(project_root),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=60,
        check=False,
    )
    stdout_lines = [line for line in proc.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    for line in stdout_lines:
        parsed = json.loads(line)
        assert isinstance(parsed, dict)
    # 启动诊断必须走 stderr，而不是 stdout。
    assert "索引已加载" in proc.stderr.decode("utf-8", "replace")
