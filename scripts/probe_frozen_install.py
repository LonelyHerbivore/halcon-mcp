"""M5 探针：用**冻结产物**完成安装后初始化、自检与 MCP stdio 往返。

验证的是发行形态（无 Python 预装时用户实际拿到的 exe），而不是源码运行：

1. `halcon-mcp.exe setup --halcon-root <合成 HALCON 树>`：写配置 + 建索引 + 自检；
2. `halcon-mcp.exe doctor --json`：配置/资源/索引可用；
3. `halcon-mcp.exe serve`：真实 MCP 客户端 initialize → tools/list → tools/call；
4. stdout 只含协议消息（诊断走 stderr）。

全部产物落在项目 `tmp/` 内，结束删除。用法::

    python scripts/probe_frozen_install.py [--exe <路径>]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tests.test_knowledge_index import _build_tree  # noqa: E402

DEFAULT_EXE = PROJECT_ROOT / "build/pyinstaller/dist/halcon-mcp/halcon-mcp.exe"


def _run(exe: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [str(exe), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=600,
        check=False,
    )


async def _mcp_roundtrip(exe: Path, home: Path) -> dict[str, object]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=str(exe),
        args=["--home", str(home), "serve"],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        tools = await session.list_tools()
        result = await session.call_tool("get_operator", {"name": "threshold"})
        return {
            "server_name": init.server_info.name,
            "version": init.server_info.version,
            "tools": sorted(tool.name for tool in tools.tools),
            "operator_status": json.loads(result.content[0].text).get("status"),  # type: ignore[union-attr]
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", default=str(DEFAULT_EXE))
    args = parser.parse_args()
    exe = Path(args.exe)
    if not exe.is_file():
        print(f"PROBE: SKIP（冻结产物不存在: {exe}）")
        return 0

    workspace = PROJECT_ROOT / "tmp" / "frozen-probe"
    shutil.rmtree(workspace, ignore_errors=True)
    workspace.mkdir(parents=True)
    home = workspace / "home"
    halcon = _build_tree(workspace)

    checks: dict[str, object] = {}
    ok = True
    try:
        setup = _run(
            exe,
            [
                "--home", str(home), "setup",
                "--halcon-root", str(halcon),
                "--examples", str(workspace / "AppData" / "examples"),
                "--no-registry", "--json",
            ],
        )
        payload = json.loads(setup.stdout) if setup.stdout.strip() else {}
        checks["setup_rc"] = setup.returncode
        checks["setup_ok"] = payload.get("ok")
        checks["setup_index"] = payload.get("index")
        ok = ok and setup.returncode == 0 and payload.get("ok") is True

        doctor = _run(exe, ["--home", str(home), "doctor", "--json"])
        report = json.loads(doctor.stdout)
        checks["doctor_rc"] = doctor.returncode
        checks["doctor_halcon_ok"] = report.get("halcon_ok")
        checks["doctor_counts"] = (report.get("index") or {}).get("counts")
        ok = ok and doctor.returncode == 0 and report.get("halcon_ok") is True

        roundtrip = asyncio.run(_mcp_roundtrip(exe, home))
        checks["mcp"] = roundtrip
        ok = ok and roundtrip["operator_status"] == "ok" and len(roundtrip["tools"]) == 7

        # 目录无关性：客户端从任意 cwd 启动 exe（不加 --home）时，安装根必须
        # 解析为 exe 所在目录，而不是调用者的工作目录。
        elsewhere = _run(exe, ["doctor", "--json"])
        resolved_home = (
            json.loads(elsewhere.stdout).get("home") if elsewhere.stdout.strip() else None
        )
        checks["default_home"] = resolved_home
        checks["exe_dir"] = str(exe.parent)
        ok = ok and resolved_home is not None and (
            Path(str(resolved_home)).resolve() == exe.parent.resolve()
        )
    finally:
        shutil.rmtree(workspace, ignore_errors=True)

    print(json.dumps(checks, ensure_ascii=False, indent=2, default=str))
    print("FROZEN_INSTALL_PROBE:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
