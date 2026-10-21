"""CLI 入口占位实现。

M0 只保证可安装、可执行、参数路由清晰；
真正的 init/doctor/index/serve 行为在 M1-M5 实现。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from halcon_mcp import __version__

COMMANDS = ("init", "doctor", "serve", "index")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="halcon-mcp",
        description="HALCON 24.11 official knowledge MCP server (stdio).",
    )
    parser.add_argument("--version", action="version", version=f"halcon-mcp {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="发现 HALCON 安装并初始化配置（M1）")
    sub.add_parser("doctor", help="只读诊断环境、配置与索引（M1）")
    sub.add_parser("serve", help="以 stdio 启动 MCP Server（M3）")

    index_parser = sub.add_parser("index", help="索引管理（M2/M4）")
    index_parser.add_argument("action", choices=("update", "verify"), help="索引动作")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # M0：尚未实现业务逻辑，统一在 stderr 报错并返回非零，绝不污染 stdout。
    print(
        f"[halcon-mcp] command '{args.command}' is not implemented yet (M0 skeleton).",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
