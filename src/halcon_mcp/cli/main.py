"""CLI 入口：init / doctor / index / serve / hdev / style scan|list|use。

约定：
- 诊断信息一律走 stderr；``serve`` 的 stdout 只输出 MCP 协议消息；
- 普通命令成功返回 0，失败返回非 0 并给出可操作原因；
- 安装器按向导选择注册 Agent 全局 MCP；CLI 本身不写客户端配置，不写系统环境变量；
- ``hdev`` 提供纯代码读取、生成与结构校验；执行由 Runtime 承担，官方资源保持只读。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from halcon_mcp import __version__
from halcon_mcp.config import AppConfig, load_config, render_config
from halcon_mcp.discovery import discover, probe_root
from halcon_mcp.knowledge.build import BuildError, build_index
from halcon_mcp.knowledge.publish import index_status, resolve_db_path
from halcon_mcp.knowledge.schema import KnowledgeError, connect_readonly, schema_problem
from halcon_mcp.writers.hdevelop import ProcedureSpec

COMMANDS = ("init", "doctor", "serve", "index", "setup", "hdev", "runtime", "guidance", "lifecycle", "style")


def _err(message: str) -> None:
    print(f"[halcon-mcp] {message}", file=sys.stderr)


def _info(message: str) -> None:
    print(f"[halcon-mcp] {message}", file=sys.stderr)


def _golden_purpose_choices() -> tuple[str, tuple[str, ...]]:
    """``--purpose`` 的默认值与可选值，直接取自契约层，避免两处枚举走偏。

    延迟导入是刻意的：知识 MCP 的 CLI 不必在启动时加载 Runtime 契约模块。
    """
    from halcon_mcp.runtime.experiment_contract import (
        GOLDEN_PURPOSE_CANDIDATE,
        GOLDEN_PURPOSES,
    )

    return GOLDEN_PURPOSE_CANDIDATE, GOLDEN_PURPOSES


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="halcon-mcp",
        description="HALCON official knowledge MCP server (stdio), with local 20.11+ resources.",
    )
    parser.add_argument("--version", action="version", version=f"halcon-mcp {__version__}")
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="安装根目录（含 config/ data/ users/）；默认自动推断",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="发现 HALCON 安装并写入配置")
    init_parser.add_argument("--halcon-root", type=Path, default=None, help="HALCON 安装根")
    init_parser.add_argument("--examples", type=Path, default=None, help="官方示例目录")
    init_parser.add_argument("--force", action="store_true", help="覆盖已存在的 config.toml")
    init_parser.add_argument("--json", action="store_true", help="以 JSON 输出发现结果到 stdout")

    doctor_parser = sub.add_parser("doctor", help="只读诊断环境、配置与索引")
    doctor_parser.add_argument("--json", action="store_true", help="以 JSON 输出")

    setup_parser = sub.add_parser(
        "setup", help="安装后初始化：发现 HALCON、写配置、建索引、自检、输出接入命令"
    )
    setup_parser.add_argument("--halcon-root", type=Path, default=None, help="HALCON 安装根")
    setup_parser.add_argument("--examples", type=Path, default=None, help="官方示例目录")
    setup_parser.add_argument("--force", action="store_true", help="覆盖已存在的 config.toml")
    setup_parser.add_argument("--skip-index", action="store_true", help="只写配置，不构建索引")
    setup_parser.add_argument(
        "--no-registry", action="store_true", help="不查询 Windows 卸载注册表项"
    )
    setup_parser.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    guidance_parser = sub.add_parser(
        "guidance", help="管理当前用户的 HALCON MCP 全局 Agent 指导区块"
    )
    guidance_parser.add_argument("action", choices=("install", "remove"))
    guidance_parser.add_argument("--client", choices=("codex", "claude", "dsh", "antigravity"), required=True)

    lifecycle_parser = sub.add_parser("lifecycle", help="安装器的 Agent 注册和卸载进程管理")
    lifecycle_parser.add_argument(
        "action", choices=("sync", "remove", "processes", "stop", "same-user", "skills-sync", "assets-verify", "assets-remove", "dsh-probe", "dsh-sync", "dsh-remove", "antigravity-probe", "antigravity-tracked")
    )
    lifecycle_parser.add_argument("--client", choices=("codex", "claude", "dsh", "antigravity"))
    lifecycle_parser.add_argument("--runtime-python", type=Path)
    lifecycle_parser.add_argument("--profile", type=Path)
    lifecycle_parser.add_argument("--dsh-profile", default="web")
    lifecycle_parser.add_argument("--dsh-home", type=Path)
    lifecycle_parser.add_argument("--report", action="store_true", help="将 DSH 兼容性与手动接入指引写入安装根")
    lifecycle_parser.add_argument("--force", action="store_true")
    lifecycle_parser.add_argument("--json", action="store_true")
    lifecycle_parser.add_argument("--asset-report", action="store_true", help="保存资源同步或可读性校验回执")
    lifecycle_parser.add_argument("--asset-report-path", type=Path, help="指定 assets-verify 回执 JSON 路径")

    style_parser = sub.add_parser(
        "style", help="扫描 HDevelop 风格并管理全局风格库",
        description="通过 PATH 中的 halcon-mcp 调用；输出统一为 UTF-8。",
        epilog="退出码：0 通过，1 规则 hard FAIL，2 覆盖 UNVERIFIED，3 编码或调用错误。",
    )
    style_sub = style_parser.add_subparsers(dest="style_action", required=True)

    style_scan = style_sub.add_parser("scan", help="只读统计 .hdev/.hdpl/.hdvp 风格")
    style_scan.add_argument("path", type=Path, help="待扫描的源码文件或目录")
    style_scan.add_argument("--format", choices=("json", "table", "csv"), default="json")
    style_scan.add_argument("--samples", action="store_true",
                            help="提炼参考样本，保留排版频次与分母，R02 只统计，其他规则照常检查")
    style_scan.add_argument("--compact", action=argparse.BooleanOptionalAction, default=True)
    style_scan.add_argument("--max-files", type=int, default=200)
    style_scan.add_argument("--forbid-operator", action="append", default=[],
                            help="追加禁用算子名称，可重复；同时读取项目 profile 配置")
    style_scan.add_argument("--include-skipped-dirs", action="store_true",
                            help="包含默认跳过的 .git、__pycache__ 目录，tmp 等豁免目录仍豁免")

    style_list = style_sub.add_parser("list", help="列出全局风格 profile")
    style_list.add_argument("--format", choices=("json", "table"), default="table")

    style_use = style_sub.add_parser("use", help="复制风格 profile 到当前目录")
    style_use.add_argument("name", help="风格 profile slug")
    style_use.add_argument("--dest", type=Path, default=Path.cwd(), help="复制目标父目录（默认当前目录）")
    style_use.add_argument("--force", action="store_true", help="备份并替换现有 halcon-mcp 目录")
    style_use.add_argument("--json", action="store_true", help="输出包含来源回退与错误原因的 JSON 回执")

    sub.add_parser("serve", help="以 stdio 启动 MCP Server")

    index_parser = sub.add_parser("index", help="索引管理")
    index_parser.add_argument(
        "action", choices=("update", "verify", "status", "cleanup"), help="索引动作"
    )
    index_parser.add_argument("--halcon-root", type=Path, default=None, help="HALCON 安装根")
    index_parser.add_argument("--examples", type=Path, default=None, help="官方示例目录")
    index_parser.add_argument(
        "--keep",
        type=int,
        default=None,
        help="保留多少个索引版本（默认 2；含当前版本）",
    )
    index_parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")

    hdev_parser = sub.add_parser(
        "hdev", help="生成/校验 HALCON 原生 .hdev / .hdvp XML（不执行）"
    )
    hdev_sub = hdev_parser.add_subparsers(dest="hdev_action", required=True)

    new_parser = hdev_sub.add_parser(
        "new", help="生成最小可加载脚本（含 main），随后可逐步扩展算法"
    )
    new_parser.add_argument("output", type=Path, help="输出 .hdev 路径")
    new_parser.add_argument(
        "--halcon-version",
        default=None,
        help="写入的 halcon_version（默认从 Runtime、HALCON 配置或知识索引动态读取）",
    )
    new_parser.add_argument(
        "--procedure", action="append", default=None, help="额外写入一个 procedure 骨架"
    )
    new_parser.add_argument("--overwrite", action="store_true", help="允许覆盖已有文件")
    new_parser.add_argument(
        "--verify-driver",
        action="store_true",
        help="额外生成验证 .hdvp 用的 driver .hdev（import + 真实调用；.hdvp 不能被直接运行）",
    )
    new_parser.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    check_parser = hdev_sub.add_parser(
        "check", help="校验已有 .hdev/.hdvp 的 XML 与结构，并给出错误定位"
    )
    check_parser.add_argument("path", type=Path, help="待检查文件")
    check_parser.add_argument(
        "--require-main",
        action="store_true",
        help="要求存在 main procedure（用于可执行脚本，而不是 .hdvp 库）",
    )
    check_parser.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    show_parser = hdev_sub.add_parser("show", help="只读展示纯 HDevelop 代码与 Procedure 接口")
    show_parser.add_argument("path", type=Path, help="待展示的 .hdev/.hdvp/.hdpl")
    show_parser.add_argument("--procedure", default=None, help="选择 Procedure，默认第一个")
    show_parser.add_argument("--start-line", type=int, default=1)
    show_parser.add_argument("--limit", type=int, default=100)
    show_parser.add_argument("--search", default=None, help="按解码后的代码做字面搜索")
    show_parser.add_argument("--expected-sha256", default=None, help="后续分页的文件版本")
    show_parser.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    convert_parser = hdev_sub.add_parser("convert", help="授权官方解锁副本、复保提交或清理候选")
    convert_parser.add_argument("path", type=Path)
    convert_parser.add_argument("--action", choices=("unprotect", "reprotect", "discard"), required=True)
    convert_parser.add_argument("--expected-sha256", required=True)
    convert_parser.add_argument("--work-dir", required=True, type=Path)
    convert_parser.add_argument("--protection-scope", action="append", required=True)
    convert_parser.add_argument("--password-stdin", action="store_true",
                                help="从 stdin 读取本次密码；官方转换进程命令行仍可见密码")
    convert_parser.add_argument("--candidate-path", default=None)
    convert_parser.add_argument("--candidate-sha256", default=None)
    convert_parser.add_argument("--procedure", action="append", default=None)
    convert_parser.add_argument("--add-procedure", action="append", default=None,
                                help="全库单密码 .hdpl 显式授权新增的 Procedure 名（可重复）")
    convert_parser.add_argument("--rename-procedure", action="append", default=None, metavar="OLD=NEW",
                                help="全库单密码 .hdpl 显式授权改名的 Procedure（OLD=NEW，可重复）")
    convert_parser.add_argument("--interface-procedure", action="append", default=None,
                                help="全库单密码 .hdpl 显式授权调整接口的 Procedure 名（可重复）")
    convert_parser.add_argument("--verification-code", default=None, help="显式授权执行的验证 HDevelop 正文")
    convert_parser.add_argument("--verification-check", default=None, help="应为真的验证输出变量")
    convert_parser.add_argument("--timeout", type=float, default=60)
    convert_parser.add_argument("--json", action="store_true")

    runtime_parser = sub.add_parser(
        "runtime",
        help="可选执行服务：真实运行 HDevelop 脚本（需显式启用，与只读知识 MCP 分离）",
    )
    runtime_sub = runtime_parser.add_subparsers(dest="runtime_action", required=True)

    runtime_bootstrap = runtime_sub.add_parser(
        "bootstrap", help="在安装根准备 Python、HALCON 绑定并实际执行 HDevelop"
    )
    runtime_bootstrap.add_argument("--halcon-root", type=Path, required=True)
    python_group = runtime_bootstrap.add_mutually_exclusive_group()
    python_group.add_argument("--python", type=Path, default=None)
    python_group.add_argument("--python-candidate", action="append", type=Path, default=[])
    runtime_bootstrap.add_argument("--wheel-dir", type=Path, default=None)
    runtime_bootstrap.add_argument("--no-download", action="store_true")
    runtime_bootstrap.add_argument("--json", action="store_true")

    runtime_serve = runtime_sub.add_parser(
        "serve", help="以 stdio 启动 Runtime MCP（validate/run/get_run_variables）"
    )
    runtime_serve.add_argument(
        "--allow-root",
        action="append",
        type=Path,
        default=None,
        help="授权工作目录（可重复）；脚本必须位于其中之一",
    )
    runtime_serve.add_argument(
        "--runtime-python",
        type=Path,
        default=None,
        help="装了 mvtec-halcon 的解释器（默认自动发现 .venv-runtime）",
    )
    runtime_serve.add_argument(
        "--runs-dir", type=Path, default=None, help="运行记录目录（默认 <home>/users/runtime/runs）"
    )

    runtime_validate = runtime_sub.add_parser(
        "validate", help="指定 .hdev/.hdvp/.hdpl 文件及过程，分层验证（不执行）"
    )
    runtime_validate.add_argument("path", type=Path, help="待验证的 .hdev/.hdvp/.hdpl")
    runtime_validate.add_argument(
        "--procedure", default=None, help="目标过程名（hdev 默认 main，库默认文件 stem）"
    )
    runtime_validate.add_argument("--validation-level", choices=("structure", "load", "body"), default="body")
    runtime_validate.add_argument("--expected-sha256", default=None)
    runtime_validate.add_argument("--timeout", type=float, default=None, help="超时秒数")
    runtime_validate.add_argument("--runtime-python", type=Path, default=None)
    runtime_validate.add_argument("--runs-dir", type=Path, default=None)
    runtime_validate.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_run = runtime_sub.add_parser("run", help="真实执行 HDevelop 脚本并采集变量")
    runtime_run.add_argument("path", type=Path, help=".hdev/.hdvp（绝对路径最稳）")
    runtime_run.add_argument(
        "--procedure", default=None, help="执行的 procedure 名；省略时执行 main 程序"
    )
    runtime_run.add_argument(
        "--param",
        action="append",
        default=None,
        metavar="NAME=VALUE",
        help="Procedure 输入控制参数（可重复；value 按 int/float/bool/str 解析）",
    )
    runtime_run.add_argument(
        "--iconic",
        action="append",
        default=None,
        metavar="NAME=PATH",
        help="Procedure 输入图标参数：名称 → 本机图像文件路径（可重复）",
    )
    runtime_run.add_argument(
        "--capture-iconic",
        action="append",
        default=None,
        metavar="NAME",
        help="执行成功后留在 Worker 里的图标对象名（供 runtime inspect 使用，可重复）",
    )
    runtime_run.add_argument(
        "--capture-control",
        action="append",
        default=None,
        metavar="NAME",
        help="执行成功后留在 Worker 里的控制变量名（供 runtime inspect 使用，可重复）",
    )
    runtime_run.add_argument(
        "--constant",
        action="append",
        default=None,
        metavar="NAME=VALUE",
        help="隔离副本中改写的常量（可重复；原文件保持不变）",
    )
    runtime_run.add_argument(
        "--output",
        action="append",
        default=None,
        metavar="NAME",
        help="要采集的控制变量名（可重复；省略时采集脚本声明的全部控制变量）",
    )
    runtime_run.add_argument("--limit", type=int, default=16, help="每个变量的采样条数（默认 16）")
    runtime_run.add_argument("--offset", type=int, default=0, help="采样起始位置")
    runtime_run.add_argument(
        "--mode",
        choices=("summary", "items"),
        default="summary",
        help="summary=摘要，items=按页取真实值",
    )
    runtime_run.add_argument(
        "--timeout", type=float, default=None, help="超时秒数（超时强制结束进程树）"
    )
    runtime_run.add_argument("--runtime-python", type=Path, default=None)
    runtime_run.add_argument("--runs-dir", type=Path, default=None)
    runtime_run.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_vars = runtime_sub.add_parser(
        "variables", help="读取已采集的运行变量（不重新执行 HALCON）"
    )
    runtime_vars.add_argument("run_id", help="run_hdevelop 返回的 run_id")
    runtime_vars.add_argument(
        "--name", action="append", default=None, metavar="NAME", help="变量名（可重复）"
    )
    runtime_vars.add_argument("--limit", type=int, default=16)
    runtime_vars.add_argument("--offset", type=int, default=0)
    runtime_vars.add_argument("--mode", choices=("summary", "items"), default="items")
    runtime_vars.add_argument("--runs-dir", type=Path, default=None)
    runtime_vars.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_inspect = runtime_sub.add_parser(
        "inspect", help="检查 run 里的 HTuple/Image/Region/XLD 或做 Region×Image 灰度统计"
    )
    runtime_inspect.add_argument(
        "run_id",
        nargs="?",
        default=None,
        help="run_hdevelop 返回的 run_id（与 --script 二选一）",
    )
    runtime_inspect.add_argument(
        "--script",
        type=Path,
        default=None,
        help="先真实执行该脚本，再在同一 Worker 会话里检查（引用不跨进程）",
    )
    runtime_inspect.add_argument(
        "--param",
        action="append",
        default=None,
        metavar="NAME=VALUE",
        help="配合 --script：Procedure 输入控制参数（可重复）",
    )
    runtime_inspect.add_argument(
        "--iconic",
        action="append",
        default=None,
        metavar="NAME=PATH",
        help="配合 --script：Procedure 输入图标参数（可重复）",
    )
    runtime_inspect.add_argument(
        "--constant",
        action="append",
        default=None,
        metavar="NAME=VALUE",
        help="配合 --script：隔离副本中改写的常量（可重复）",
    )
    runtime_inspect.add_argument(
        "--output",
        action="append",
        default=None,
        metavar="NAME",
        help="配合 --script：额外采集的控制变量名（可重复）",
    )
    runtime_inspect.add_argument(
        "--object", default=None, metavar="NAME", help="要检查的对象/控制变量名"
    )
    runtime_inspect.add_argument(
        "--object-type", default=None, choices=("tuple", "image", "region", "xld", "other")
    )
    runtime_inspect.add_argument(
        "--metric", action="append", default=None, metavar="NAME", help="指标名（可重复）"
    )
    runtime_inspect.add_argument("--region", default=None, metavar="NAME", help="Region 对象名")
    runtime_inspect.add_argument("--image", default=None, metavar="NAME", help="Image 对象名")
    runtime_inspect.add_argument(
        "--channel", default=None, help="通道号（1 起）或 'all'（逐通道汇总）"
    )
    runtime_inspect.add_argument(
        "--index",
        action="append",
        default=None,
        type=int,
        metavar="N",
        help="对象索引（1 起，可重复）",
    )
    runtime_inspect.add_argument(
        "--domain-policy", choices=("intersection", "region_only"), default="intersection"
    )
    runtime_inspect.add_argument("--detail", choices=("summary", "items"), default="summary")
    runtime_inspect.add_argument("--limit", type=int, default=16)
    runtime_inspect.add_argument("--offset", type=int, default=0)
    runtime_inspect.add_argument(
        "--point-offset",
        type=int,
        default=0,
        help="点集（points/contours）的点偏移；与对象分页 offset 解耦，续页用容器返回的 next_offset",
    )
    runtime_inspect.add_argument(
        "--pixel",
        action="append",
        default=None,
        metavar="ROW,COLUMN",
        help="按原始坐标逐点取像素（可重复）",
    )
    runtime_inspect.add_argument(
        "--percentile",
        action="append",
        default=None,
        type=float,
        metavar="P",
        help="百分位（0..100，可重复）",
    )
    runtime_inspect.add_argument("--max-bytes", type=int, default=131072)
    runtime_inspect.add_argument("--time-budget-ms", type=float, default=5000.0)
    runtime_inspect.add_argument("--timeout", type=float, default=None)
    runtime_inspect.add_argument("--runtime-python", type=Path, default=None)
    runtime_inspect.add_argument("--runs-dir", type=Path, default=None)
    runtime_inspect.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_release = runtime_sub.add_parser(
        "release", help="释放 Worker 里某个 run（或全部）的对象引用"
    )
    runtime_release.add_argument("run_id", nargs="?", default=None)
    runtime_release.add_argument("--runtime-python", type=Path, default=None)
    runtime_release.add_argument("--runs-dir", type=Path, default=None)
    runtime_release.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    # -- M11 Agent Viewport（CLI 等价入口，供人工复核与证据脚本使用） ---------
    runtime_view = runtime_sub.add_parser(
        "view",
        help="M11 Viewport：打开视图/更新视野/输出原尺寸 ROI 与显示图",
    )
    runtime_view.add_argument(
        "action",
        choices=("open", "capture"),
        help="open 建立视图并输出 view_id；capture 在给定 view 上直接取图",
    )
    runtime_view.add_argument(
        "--image", type=Path, default=None, help="图像文件路径（与 --image-ref 二选一）"
    )
    runtime_view.add_argument(
        "--image-ref", default=None, metavar="[RUN_ID:]NAME", help="已捕获的 Image 对象引用"
    )
    runtime_view.add_argument("--run-id", default=None, help="image_ref 所属 run")
    runtime_view.add_argument("--view-id", default=None, help="capture 动作的目标视图")
    runtime_view.add_argument("--viewport-width", type=int, default=800)
    runtime_view.add_argument("--viewport-height", type=int, default=600)
    runtime_view.add_argument("--zoom", type=float, default=None, help="绝对倍率（open 默认 1.0）")
    runtime_view.add_argument(
        "--zoom-factor", type=float, default=None, help="相对倍率（capture 前调整）"
    )
    runtime_view.add_argument("--center-row", type=float, default=None)
    runtime_view.add_argument("--center-column", type=float, default=None)
    runtime_view.add_argument("--pan-row", type=float, default=None)
    runtime_view.add_argument("--pan-column", type=float, default=None)
    runtime_view.add_argument(
        "--focus", default=None, metavar="[RUN_ID:]NAME", help="focus 到某个 Region/XLD 对象"
    )
    runtime_view.add_argument("--focus-index", type=int, default=None)
    runtime_view.add_argument("--focus-padding", type=float, default=0.1)
    runtime_view.add_argument(
        "--mode", choices=("display", "native_roi", "both"), default="display"
    )
    runtime_view.add_argument(
        "--roi", default=None, metavar="R1,C1,R2,C2", help="按原图坐标直接取无损 ROI"
    )
    runtime_view.add_argument(
        "--region-overlay", default=None, metavar="[RUN_ID:]NAME", help="打开 regions 图层"
    )
    runtime_view.add_argument(
        "--xld-overlay", default=None, metavar="[RUN_ID:]NAME", help="打开 xld 图层"
    )
    runtime_view.add_argument(
        "--indices-overlay", default=None, metavar="[RUN_ID:]NAME", help="打开编号图层"
    )
    runtime_view.add_argument(
        "--allow-root",
        action="append",
        default=None,
        type=Path,
        help="授权工作目录（图像文件必须位于其内）",
    )
    runtime_view.add_argument("--runtime-python", type=Path, default=None)
    runtime_view.add_argument("--runs-dir", type=Path, default=None)
    runtime_view.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    # -- M12 实验引擎（受限网格搜索 / 运行比较 / Golden 构建） ----------------
    runtime_sweep = runtime_sub.add_parser(
        "sweep", help="M12 受限网格搜索参数：真实运行 + 独立 Golden 空间判定"
    )
    runtime_sweep.add_argument("path", type=Path, help="待执行的 .hdev（绝对路径最稳）")
    runtime_sweep.add_argument(
        "--grid",
        action="append",
        default=None,
        metavar="NAME={...}",
        help=(
            '参数网格（JSON，可重复）：{"values":[3,5,7]} 或 '
            '{"start":3,"stop":7,"step":1,"integer":true}'
        ),
    )
    runtime_sweep.add_argument(
        "--constant",
        action="append",
        default=None,
        metavar="NAME=VALUE",
        help="公共常量（每个候选都套用；可重复）",
    )
    runtime_sweep.add_argument(
        "--golden", type=Path, default=None, help="独立 Golden JSON（缺省即探索模式）"
    )
    runtime_sweep.add_argument("--object", default="SelectedRegions", help="要比较的 Region 对象名")
    runtime_sweep.add_argument("--image-object", default="Image", help="原图对象名")
    runtime_sweep.add_argument(
        "--output",
        action="append",
        default=None,
        metavar="NAME",
        help="额外要采集的控制变量名（映射之外的变量；可重复）",
    )
    runtime_sweep.add_argument(
        "--output-map",
        action="append",
        default=None,
        metavar="ROLE=NAME",
        help=(
            "输出映射（可重复）：count/areas/rows/columns 各对应程序里的变量名，"
            "例如 --output-map count=BlobCount --output-map areas=BlobArea。"
            "省略时沿用硬币案例配置 CoinCount/Area/Row/Column"
        ),
    )
    runtime_sweep.add_argument("--max-runs", type=int, default=None, help="试验次数预算")
    runtime_sweep.add_argument("--max-seconds", type=float, default=None, help="时间预算")
    runtime_sweep.add_argument("--timeout", type=float, default=None, help="单次运行超时秒数")
    runtime_sweep.add_argument(
        "--no-stop-on-pass", action="store_true", help="找到通过项后仍继续跑完预算"
    )
    runtime_sweep.add_argument("--iou", type=float, default=0.5, help="IoU 匹配阈值")
    runtime_sweep.add_argument(
        "--center-tolerance", type=float, default=3.0, help="中心距离容差（像素）"
    )
    runtime_sweep.add_argument("--name", default=None, help="证据目录名后缀")
    runtime_sweep.add_argument(
        "--evidence-dir", type=Path, default=None, help="证据输出目录（默认 tmp/m12-sweep）"
    )
    runtime_sweep.add_argument("--no-overlay", action="store_true", help="不生成叠加证据图")
    runtime_sweep.add_argument(
        "--input",
        action="append",
        default=None,
        type=Path,
        metavar="PATH",
        help="显式输入图（参与运行前后 SHA-256 核对；可重复）",
    )
    runtime_sweep.add_argument(
        "--image",
        type=Path,
        default=None,
        metavar="PATH",
        help="声明哪张输入图是 Golden 的来源原图（多图时必须显式指定）",
    )
    runtime_sweep.add_argument("--runtime-python", type=Path, default=None)
    runtime_sweep.add_argument("--runs-dir", type=Path, default=None)
    runtime_sweep.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_compare = runtime_sub.add_parser(
        "compare", help="M12 比较多个 run 的分割轮廓（拒绝数量正确即通过）"
    )
    runtime_compare.add_argument("run_ids", nargs="+", help="两个及以上 run_id")
    runtime_compare.add_argument("--golden", type=Path, default=None)
    runtime_compare.add_argument("--object", default="SelectedRegions")
    runtime_compare.add_argument("--image-object", default="Image")
    runtime_compare.add_argument("--iou", type=float, default=0.5)
    runtime_compare.add_argument("--center-tolerance", type=float, default=3.0)
    runtime_compare.add_argument("--evidence-dir", type=Path, default=None)
    runtime_compare.add_argument("--timeout", type=float, default=None)
    runtime_compare.add_argument(
        "--image",
        type=Path,
        default=None,
        metavar="PATH",
        help="声明哪张输入图是 Golden 的来源原图（与 sweep 同一套身份判定）",
    )
    runtime_compare.add_argument("--runtime-python", type=Path, default=None)
    runtime_compare.add_argument("--runs-dir", type=Path, default=None)
    runtime_compare.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    runtime_golden = runtime_sub.add_parser(
        "golden", help="M12 用独立管线生成候选 Golden（默认不标 verified）"
    )
    runtime_golden.add_argument("image", type=Path, help="原图路径")
    runtime_golden.add_argument("--output", type=Path, default=None, help="写出的 Golden JSON")
    runtime_golden.add_argument("--background-mask", type=int, default=41)
    runtime_golden.add_argument("--offset", type=float, default=4.0)
    runtime_golden.add_argument("--min-area", type=int, default=1300)
    runtime_golden.add_argument("--max-area", type=int, default=2100)
    runtime_golden.add_argument(
        "--mark-verified",
        action="store_true",
        help="标记 verified（必须同时给 --review-json，否则结构化拒绝且不落盘）",
    )
    runtime_golden.add_argument("--verified-by", default=None)
    purpose_default, purpose_choices = _golden_purpose_choices()
    runtime_golden.add_argument(
        "--purpose",
        default=purpose_default,
        choices=list(purpose_choices),
        help="Golden 用途：候选 / 机制测试 / 正式人工审核",
    )
    runtime_golden.add_argument(
        "--review-json",
        default=None,
        metavar="JSON",
        help=(
            "审核证据（JSON 对象）："
            '{"reviewer":..., "reviewed_at":带时区, "method":..., '
            '"annotation_sha256":...}'
        ),
    )
    runtime_golden.add_argument("--runtime-python", type=Path, default=None)
    runtime_golden.add_argument("--runs-dir", type=Path, default=None)
    runtime_golden.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    # -- Ticket #10：证据保留与清理（CLI 管理入口，不新增 MCP 工具） ----------
    runtime_evidence = runtime_sub.add_parser(
        "evidence", help="证据保留管理：查看余量/记录、预览并确认清理（默认不删）"
    )
    evidence_sub = runtime_evidence.add_subparsers(dest="evidence_action", required=True)

    evidence_status = evidence_sub.add_parser(
        "status", help="显示证据目录余量、阈值与是否足以启动新实验"
    )
    evidence_status.add_argument("--dir", type=Path, default=None, help="检查的目录（默认 home）")
    evidence_status.add_argument("--min-free-bytes", type=int, default=None)
    evidence_status.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    evidence_list = evidence_sub.add_parser("list", help="列出证据根下的记录及其所有权状态（只读）")
    evidence_list.add_argument("--dir", type=Path, required=True, help="证据根目录")
    evidence_list.add_argument(
        "--force-stale",
        action="store_true",
        help="把「PID 已确认死亡」的 active 记录标为可清理（不解除未知状态）",
    )
    evidence_list.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")

    evidence_clean = evidence_sub.add_parser(
        "clean",
        help="清理选中的证据记录：不带 --yes 只预览；带 --yes 需同时给预览指纹",
    )
    evidence_clean.add_argument("--dir", type=Path, required=True, help="证据根目录")
    evidence_clean.add_argument(
        "--target",
        action="append",
        default=None,
        metavar="NAME",
        help="要清理的记录目录名（--dir 的直接子目录，可重复）；省略表示 --dir 下全部记录",
    )
    evidence_clean.add_argument(
        "--fingerprint",
        default=None,
        help="预览输出的 fingerprint；--yes 时必填，范围变化会被拒绝",
    )
    evidence_clean.add_argument(
        "--force-stale",
        action="store_true",
        help="只解除「PID 已确认死亡」的 active 状态；不跳过路径与活跃校验",
    )
    evidence_clean.add_argument("--yes", action="store_true", help="确认执行删除")
    evidence_clean.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")
    return parser


def _resolve_config(args: argparse.Namespace) -> AppConfig:
    config = load_config(args.home)
    if args.home is not None:
        config = config.with_home(Path(args.home).expanduser())
    return config


def cmd_init(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    result = discover(
        explicit_root=args.halcon_root or config.halcon_root,
        explicit_examples=args.examples or config.examples_root,
    )
    if not result.ok or result.layout is None:
        for problem in result.errors:
            _err(problem)
        _err("未找到可用的 HALCON 20.11 或更高版本安装；请用 --halcon-root 指定。")
        return 2
    layout = result.layout
    if args.halcon_root is None and config.halcon_root is not None:
        # 显式配置优先，但仍复核一次，避免旧配置指向已卸载/已改版本的目录。
        probed, problems = probe_root(args.halcon_root or config.halcon_root)
        if probed is None:
            for problem in problems:
                _err(problem)
            return 2

    config_file = config.config_path
    if config_file.exists() and not args.force:
        _err(f"配置已存在: {config_file}（使用 --force 覆盖）")
        return 1
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(
        render_config(
            halcon_root=layout.root,
            examples_root=layout.examples_dir,
            language=config.language,
        ),
        encoding="utf-8",
    )
    _info(f"HALCON {layout.version} 位于 {layout.root}")
    for note in result.notes:
        _info(note)
    missing = layout.missing()
    for kind, absent in missing.items():
        if absent:
            _info(f"资源缺失: {kind}（对应工具将降级）")
    _info(f"配置已写入: {config_file}")
    _info("下一步：以管理员身份运行 `halcon-mcp index update` 生成知识库")
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "halcon_root": str(layout.root),
                    "halcon_version": str(layout.version),
                    "examples_root": str(layout.examples_dir) if layout.examples_dir else None,
                    "operators_dir": str(layout.operators_dir) if layout.operators_dir else None,
                    "missing": missing,
                    "config": str(config_file),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


def _doctor_runtime_identity(
    config: AppConfig, layout: Any, knowledge_version: str | None,
) -> dict[str, object]:
    from halcon_mcp.versioning import knowledge_compatibility, read_bootstrap_result

    install_version = str(layout.version) if layout is not None else None
    receipt = None
    if layout is not None:
        receipt = read_bootstrap_result(
            config.home / "runtime" / "bootstrap-result.json",
            current_install_version=install_version,
            current_install_root=layout.root,
        )
    identity = {
        "install_version": install_version,
        "binding_version": receipt.get("binding_version") if receipt else None,
        "native_version": receipt.get("native_version") if receipt else None,
        "compatibility": receipt.get("compatibility", "UNVERIFIED") if receipt else "UNVERIFIED",
    }
    runtime_version = identity["native_version"]
    compatibility = (
        knowledge_compatibility(knowledge_version, runtime_version)
        if isinstance(knowledge_version, str) and isinstance(runtime_version, str)
        else None
    )
    return {
        "identity": identity,
        "knowledge_version": knowledge_version,
        "knowledge_compatibility": compatibility.compatibility if compatibility else "UNVERIFIED",
        "knowledge_warnings": list(compatibility.warnings) if compatibility else [
            "索引版本或当前 Runtime 身份回执不可用。"
        ],
    }


def _doctor_report(config: AppConfig) -> dict[str, object]:
    report: dict[str, object] = {
        "home": str(config.home),
        "config_file": str(config.config_path),
        "config_exists": config.config_path.is_file(),
        "halcon_root": str(config.halcon_root) if config.halcon_root else None,
        "examples_root": str(config.examples_root) if config.examples_root else None,
        "db_path": str(config.db_path),
        "db_exists": config.db_path.is_file(),
    }
    knowledge_version: str | None = None
    # 用 discover 而不是裸 probe_root：示例目录要靠候选位置+特征确认，
    # probe_root 只验证安装根本身，会把已安装的 examples 误报成缺失。
    layout = None
    problems: list[str] = []
    if config.halcon_root is not None:
        result = discover(explicit_root=config.halcon_root, explicit_examples=config.examples_root)
        layout = result.layout
        problems = list(result.errors)
    report["halcon_ok"] = layout is not None
    report["halcon_problems"] = problems
    if layout is not None:
        report["halcon_version"] = str(layout.version)
        report["resources"] = {
            "operators": str(layout.operators_dir) if layout.operators_dir else None,
            "examples": str(layout.examples_dir) if layout.examples_dir else None,
            "guides": [str(path) for path in layout.manual_indexes],
            # M13：procedure 只用于诊断，缺失不降低算子查询能力。
            "procedures": str(layout.procedures_dir) if layout.procedures_dir else None,
        }
    # 索引入口可能是 legacy knowledge.db，也可能由 current.json 指向 versions/。
    try:
        resolved = resolve_db_path(config.db_path)
    except KnowledgeError as exc:
        report["db_exists"] = False
        report["db_error"] = str(exc)
        resolved = None
    else:
        report["db_exists"] = True
        report["db_file"] = str(resolved)
    report["index_status"] = index_status(config.db_path.parent)
    if resolved is not None:
        try:
            conn = connect_readonly(resolved)
        except KnowledgeError as exc:
            report["db_error"] = str(exc)
        else:
            try:
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
                knowledge_version = meta.get("halcon_version")
                # 旧 schema 在版本层面报原因，避免在缺表时抛出无上下文的 sqlite 错误。
                schema_issue = schema_problem(conn)
                if schema_issue is not None:
                    report["index"] = {"meta": meta, "schema_error": schema_issue}
                    report["index_matches_install"] = False
                    report["runtime"] = _doctor_runtime_identity(config, layout, knowledge_version)
                    return report
                counts = {
                    "operators": conn.execute("SELECT count(*) FROM operators").fetchone()[0],
                    "examples": conn.execute("SELECT count(*) FROM examples").fetchone()[0],
                    "guides": conn.execute("SELECT count(*) FROM guides").fetchone()[0],
                    "procedures": conn.execute("SELECT count(*) FROM procedures").fetchone()[0],
                }
                report["index"] = {"meta": meta, "counts": counts}
                mismatch = (
                    layout is not None
                    and meta.get("halcon_version")
                    and meta["halcon_version"] != str(layout.version)
                )
                report["index_matches_install"] = not mismatch
            except sqlite3.Error as exc:
                report["db_error"] = str(exc)
            finally:
                conn.close()
    else:
        report["index_matches_install"] = False
    report["runtime"] = _doctor_runtime_identity(config, layout, knowledge_version)
    return report


def cmd_doctor(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    report = _doctor_report(config)
    healthy = bool(
        report.get("config_exists")
        and report.get("halcon_ok")
        and report.get("db_exists")
        and "db_error" not in report
        and report.get("index_matches_install")
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for key, value in report.items():
            _info(f"{key}: {value}")
        if not healthy:
            _info("诊断结果: 存在缺失或版本不匹配，请按上面提示处理")
    return 0 if healthy else 1


def cmd_setup(args: argparse.Namespace) -> int:
    """安装后初始化：发现 → 写配置 → 建索引 → 自检 → 输出接入命令。"""
    from halcon_mcp.install import run_setup

    config = _resolve_config(args)
    result = run_setup(
        config,
        explicit_root=args.halcon_root,
        explicit_examples=args.examples,
        force=args.force,
        skip_index=args.skip_index,
        scan_registry=not args.no_registry,
    )
    if args.json:
        payload = {
            "ok": result.ok,
            "config_written": result.config_written,
            "config": str(result.config_path),
            "halcon_root": str(result.layout_root) if result.layout_root else None,
            "halcon_version": result.halcon_version,
            "verify": result.verify,
            "commands": [
                {"client": c.client, "server": c.server, "command": c.command}
                for c in result.commands
            ],
            "errors": list(result.errors),
            "notes": list(result.notes),
        }
        if result.stats is not None:
            payload["index"] = {
                "db_file": result.stats.db_file,
                "new_version": result.stats.new_version,
                "operators": result.stats.operators,
                "examples": result.stats.examples,
                "guides": result.stats.guides,
            }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _info(f"安装根: {config.home}")
        if result.halcon_version:
            _info(f"HALCON {result.halcon_version} 位于 {result.layout_root}")
        for note in result.notes:
            _info(note)
        for problem in result.errors:
            _err(problem)
        if result.config_written:
            _info(f"配置已写入: {result.config_path}")
        if result.stats is not None:
            _info(f"索引: {result.stats.summary()}")
        if result.verify:
            _info(
                "自检: "
                f"integrity={result.verify.get('integrity')} "
                f"fts={'ok' if result.verify.get('fts_available') else 'unavailable'} "
                f"counts={result.verify.get('counts')}"
            )
        if result.ok:
            _info("接入命令（安装器按向导选择注册；也可手动执行）：")
            for item in result.commands:
                _info(f"  [{item.client}/{item.server}] {item.command}")
            _info("启动后可为任意 stdio MCP 客户端提供 7 个 HALCON 知识工具。")
        else:
            _info("初始化未完成，请按上面的错误处理后重新运行 `halcon-mcp setup`。")
    return 0 if result.ok else 1


def cmd_index(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    if args.action == "verify":
        return _verify_index(config, json_output=args.json)
    if args.action == "status":
        return _index_status(config, json_output=args.json)
    if args.action == "cleanup":
        return _index_cleanup(config, json_output=args.json)

    result = discover(
        explicit_root=args.halcon_root or config.halcon_root,
        explicit_examples=args.examples or config.examples_root,
    )
    if not result.ok or result.layout is None:
        for problem in result.errors:
            _err(problem)
        _err("无法建索引：未找到可用的 HALCON 20.11 或更高版本安装")
        return 2
    try:
        stats = build_index(
            result.layout,
            config.db_path,
            keep_versions=args.keep if args.keep is not None else None,
        )
    except BuildError as exc:
        _err(f"建索引失败: {exc}")
        return 1
    _info(f"索引完成: {stats.summary()}")
    if stats.new_version:
        _info(f"已发布新版本: {stats.db_file}")
    else:
        _info(f"内容未变化，沿用当前版本: {stats.db_file}")
    for failure in stats.failed[:10]:
        _err(f"跳过: {failure}")
    if len(stats.failed) > 10:
        _err(f"... 另有 {len(stats.failed) - 10} 条失败")
    if stats.skipped_versions:
        _info(
            "以下旧版本仍被客户端占用，暂未清理（下次更新会自动重试）: "
            + ", ".join(stats.skipped_versions)
        )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "db": str(config.db_path),
                    "db_file": stats.db_file,
                    "sha256": stats.sha256,
                    "operators": stats.operators,
                    "examples": stats.examples,
                    "guides": stats.guides,
                    "procedures": stats.procedures,
                    "params": stats.params,
                    "reused": stats.reused,
                    "parsed": stats.parsed,
                    "skipped": stats.skipped,
                    "failed": stats.failed,
                    "elapsed": round(stats.elapsed, 2),
                    "db_bytes": stats.db_bytes,
                    "halcon_version": stats.version,
                    "new_version": stats.new_version,
                    "removed_versions": stats.removed_versions,
                    "locked_versions": stats.skipped_versions,
                    "stale_temp_files": stats.stale_temp_files,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


def _index_status(config: AppConfig, *, json_output: bool) -> int:
    """只读报告当前生效版本、可用版本、指针一致性与残渣。"""
    report = index_status(config.db_path.parent)
    # 没有指针时退回 M1–M3 的单一 knowledge.db（resolve_db_path 支持）：这种
    # 旧布局是可用的，不能因为「未发布新版本」就报不可用。
    published_ok = bool(
        report.get("pointer_exists")
        and report.get("db_exists")
        and report.get("sha256_matches", False)
    )
    legacy_ok = bool(not report.get("pointer_exists") and report.get("legacy_db_exists"))
    healthy = bool("pointer_error" not in report and (published_ok or legacy_ok))
    if "pointer_error" in report:
        # 指针存在但读不出来（截断、非 UTF-8、越界）：不能说成 versioned，
        # 否则 mode 会与 pointer_error 自相矛盾。
        report["mode"] = "pointer_error"
    elif report.get("pointer_exists"):
        report["mode"] = "versioned"
    else:
        report["mode"] = "legacy" if legacy_ok else "unavailable"
    report["ok"] = healthy
    if json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        for key in (
            "data_dir",
            "pointer_file",
            "pointer_exists",
            "db_file",
            "db_exists",
            "db_bytes",
            "sha256_matches",
            "versions",
            "legacy_db_exists",
            "stale_temp_files",
            "mode",
        ):
            if key in report:
                _info(f"{key}: {report[key]}")
        pointer = report.get("pointer")
        if isinstance(pointer, dict):
            _info(
                f"halcon_version: {pointer.get('halcon_version', '')} "
                f"built_at: {pointer.get('built_at', '')}"
            )
        if report.get("pointer_error"):
            _err(f"指针错误: {report['pointer_error']}")
        if not healthy:
            _info("索引状态: 不可用或未发布（先以管理员身份运行 index update）")
    return 0 if healthy else 1


def _index_cleanup(config: AppConfig, *, json_output: bool) -> int:
    """删除未被占用的旧版本与残渣，保留当前生效版本（不改变生效版本）。"""
    from halcon_mcp.knowledge import publish as publish_module

    data_dir = config.db_path.parent
    if not data_dir.is_dir():
        _err(f"数据目录不存在: {data_dir}")
        return 1
    # min_age_seconds=0：清理是用户显式动作，应立刻回收残渣。并发 `index update`
    # 正在写的文件由 cleanup_stale_temp_files 里的 PID 存活判定保护，不靠静置时长。
    locked_stale = publish_module.cleanup_stale_temp_files(data_dir, min_age_seconds=0)
    removed_versions, locked_versions = publish_module.cleanup_old_versions(data_dir)
    # 版本与临时文件任一删不掉都算清理未完成：否则会一边报「仍被占用」一边说
    # 「清理完成」，并在脚本里返回 0。
    ok = not locked_versions and not locked_stale
    removed_names = [path.name for path in removed_versions]
    locked_names = [path.name for path in locked_versions]
    stale_names = [path.name for path in locked_stale]
    report = {
        "ok": ok,
        "removed_versions": removed_names,
        "locked_versions": locked_names,
        "locked_stale": stale_names,
    }
    if json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if removed_names:
            _info("已删除旧版本: " + ", ".join(removed_names))
        if locked_names:
            _err("旧版本仍被占用，未删除: " + ", ".join(locked_names))
        if stale_names:
            _err("临时文件仍被占用，未删除: " + ", ".join(stale_names))
        _info("清理完成" if ok else "清理未完全成功（关闭客户端后重试）")
    return 0 if ok else 1


def _verify_index(config: AppConfig, *, json_output: bool) -> int:
    try:
        db_file = resolve_db_path(config.db_path)
        conn = connect_readonly(db_file)
    except KnowledgeError as exc:
        _err(str(exc))
        return 1
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        schema_issue = schema_problem(conn)
        if schema_issue is not None:
            _err(f"索引不可用: {schema_issue}")
            return 1
        counts = {
            "operators": conn.execute("SELECT count(*) FROM operators").fetchone()[0],
            "examples": conn.execute("SELECT count(*) FROM examples").fetchone()[0],
            "guides": conn.execute("SELECT count(*) FROM guides").fetchone()[0],
            "procedures": conn.execute("SELECT count(*) FROM procedures").fetchone()[0],
        }
        fts_ok = True
        try:
            conn.execute("SELECT count(*) FROM operator_fts").fetchone()
        except sqlite3.Error:
            fts_ok = False
    except sqlite3.Error as exc:
        # 打开成功但读页失败（半损坏、被就地覆盖）时给结构化原因，不要打印堆栈。
        _err(f"索引不可用: {exc}")
        return 1
    finally:
        conn.close()

    status = index_status(config.db_path.parent)
    # 指针声明的 sha256 与实际文件不符 ⇒ 版本文件被篡改或只替换了一半。
    integrity_mismatch = status.get("pointer_exists") and not status.get("sha256_matches", True)
    ok = integrity == "ok" and fts_ok and counts["operators"] > 0 and not integrity_mismatch
    if integrity_mismatch:
        _err(f"索引文件哈希与指针记录不一致: {status.get('db_file')}（可能被手工替换或复制中断）")
    if json_output:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "db": str(config.db_path),
                    "db_file": str(db_file),
                    "integrity": integrity,
                    "fts_available": fts_ok,
                    "meta": meta,
                    "counts": counts,
                    "index_status": status,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _info(f"integrity: {integrity}")
        _info(f"fts: {'ok' if fts_ok else 'unavailable'}")
        _info(f"counts: {counts}")
        _info(f"halcon_version: {meta.get('halcon_version', '')}")
        _info(f"db_file: {db_file}")
        if status.get("pointer_exists"):
            _info(f"versions: {status.get('versions')} legacy_db: {status.get('legacy_db_exists')}")
    return 0 if ok else 1


def _procedure_skeleton(name: str) -> ProcedureSpec:
    from halcon_mcp.writers.hdevelop import BodyItem

    return ProcedureSpec(
        name=name,
        body=(
            BodyItem(
                "comment",
                f"{name} 骨架：先把这里的注释替换成真实算法，再用 hrun 验证。",
            ),
            BodyItem("statement", "return ()"),
        ),
    )


def _verification_hint(path: Path, *, is_library: bool) -> str:
    """给出**实际可执行**的验证命令。

    `.hdvp` 不能被 `hrun` 直接运行（实测 exit 127），所以绝不能把
    `hrun.exe -b -P "lib.hdvp"` 当成验证命令；库文件要靠 import + 真实调用验证。
    """
    if not is_library:
        return f'hrun.exe -b -P "{path}"'
    driver = path.with_name(f"{path.stem}_verify.hdev")
    return f'hrun.exe -b -P "{driver}"'


def cmd_hdev(args: argparse.Namespace) -> int:
    if args.hdev_action == "convert":
        from halcon_mcp.runtime.protection import convert_hdevelop_source

        renamed: dict[str, str] | None = None
        if args.rename_procedure:
            renamed = {}
            for item in args.rename_procedure:
                if "=" not in item:
                    _err(f"--rename-procedure 须为 OLD=NEW 格式: {item!r}")
                    return 2
                old_name, new_name = item.split("=", 1)
                if old_name in renamed:
                    _err(f"--rename-procedure 原过程名重复: {old_name!r}")
                    return 2
                renamed[old_name] = new_name
        password = sys.stdin.readline(1026).rstrip("\r\n") if args.password_stdin else None
        converted = convert_hdevelop_source(
            str(args.path), args.action, args.expected_sha256, str(args.work_dir),
            args.protection_scope, password, candidate_path=args.candidate_path,
            candidate_sha256=args.candidate_sha256, procedures=args.procedure,
            verification_code=args.verification_code, verification_check=args.verification_check,
            timeout_seconds=args.timeout, added_procedures=args.add_procedure,
            renamed_procedures=renamed, interface_procedures=args.interface_procedure,
            home=args.home,
        )
        print(json.dumps(converted, ensure_ascii=False, indent=2))
        return 0 if converted["ok"] else 1
    if args.hdev_action == "show":
        from halcon_mcp.readers.code import read_code

        view = read_code(
            str(args.path), procedure=args.procedure, start_line=args.start_line,
            limit=args.limit, search=args.search, expected_sha256=args.expected_sha256,
            allowed_roots=(args.path.absolute().parent,),
            detail="full", format="json",
        )
        if args.json:
            print(json.dumps(view, ensure_ascii=False, indent=2))
        elif view["ok"]:
            print(f"Procedure: {view['procedure']}")
            for item in view["procedures"]:
                print(f"{item['name']} [{item['visibility']}]: {json.dumps(item['interface'], ensure_ascii=False)}")
                if item["locked"]:
                    _err(f"{item['name']}: locked")
            for line in view["lines"]:
                print(f"{line['body_line']:>5}  {line['text']}")
            _info(f"file_sha256={view['file_sha256']} next_line={view['next_line']}")
            for warning in view["semantic_warnings"]:
                _err(f"incomplete_semantic_view: {warning}")
        else:
            _err(f"[{view['error']['code']}] {view['error']['message']}")
        return 0 if view["ok"] else 1

    from halcon_mcp.writers.hdevelop import (
        HDevelopWriteError,
        minimal_program,
        render_procedure,
        render_verification_driver,
        resolve_halcon_version,
        write_source,
    )
    from halcon_mcp.writers.validate import validate_file, validate_text

    if args.hdev_action == "check":
        result = validate_file(args.path, require_main=args.require_main)
        is_library = args.path.suffix.lower() == ".hdvp"
        report: dict[str, object] = {
            "ok": result.ok,
            "path": str(args.path),
            **result.as_dict(),
        }
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for item in result.errors:
                _err(f"[{item.code}] {item.message}  ({item.describe()})")
            for item in result.warnings:
                _info(f"[{item.code}] {item.message}  ({item.describe()})")
            _info(
                f"procedures={list(result.procedures)} body_lines={result.body_lines} "
                f"has_main={result.has_main}"
            )
            if result.ok:
                hint = _verification_hint(args.path, is_library=is_library)
                if is_library:
                    driver = args.path.with_name(f"{args.path.stem}_verify.hdev")
                    _info(
                        "结构检查通过。注意：这不等于 HALCON 能执行——"
                        "`.hdvp` 是库文件，**不能被直接运行**；请先建立 import 它的 "
                        f'driver（如 `{driver.name}`：用 `hdev new "{args.path}" '
                        f"--procedure {args.path.stem} --verify-driver --overwrite` 生成），"
                        f"再运行那个 driver，例如：\n  {hint}\n并核对退出码为 0。"
                    )
                else:
                    _info(
                        "结构检查通过。注意：这不等于 HALCON 能执行——"
                        "请在装有匹配 HALCON Runtime 的机器上运行 "
                        f"`{hint}` 并核对退出码为 0。"
                    )
        return 0 if result.ok else 1

    output: Path = args.output
    config = _resolve_config(args)
    version = ""
    is_library = output.suffix.lower() == ".hdvp"
    driver_path = output.with_name(f"{output.stem}_verify.hdev")
    try:
        version = resolve_halcon_version(args.halcon_version, home=config.home)
        if is_library:
            names = list(args.procedure or [])
            if len(names) != 1:
                _err("生成 .hdvp 时必须用 --procedure 指定且仅指定一个 procedure 名")
                return 2
            text = render_procedure(
                _procedure_skeleton(names[0]), halcon_version=version, home=config.home,
            )
            if names[0] != output.stem:
                # 实测：外部调用名是库文件主文件名（stem），不是文件内的
                # <procedure name>。二者不一致时按内部名调用会 unresolved，
                # 按 stem 调用才能通过——提示而不拒绝，保持既有 CLI 行为。
                _info(
                    f"提示：HALCON 的外部调用名取文件主名 `{output.stem}`，"
                    f'不是 <procedure name="{names[0]}">；'
                    f"建议改为 --procedure {output.stem} 使二者一致。"
                )
        else:
            extra = tuple(_procedure_skeleton(name) for name in (args.procedure or []))
            text = minimal_program(
                halcon_version=version, extra_procedures=extra, home=config.home,
            )
        # 先渲染（含重名检查）再写盘：渲染失败不会留下半成品文件。
        write_source(output, text, overwrite=args.overwrite)
        if is_library and args.verify_driver:
            write_source(
                driver_path,
                render_verification_driver(output.name, halcon_version=version, home=config.home),
                overwrite=args.overwrite,
            )
    except HDevelopWriteError as exc:
        location = f" [{exc.location}]" if getattr(exc, "location", None) else ""
        _err(f"生成失败: {exc}{location}")
        return 1

    check = validate_text(text, require_main=not is_library, source=str(output))
    payload: dict[str, object] = {
        "ok": check.ok,
        "path": str(output),
        "halcon_version": version,
        "kind": "hdvp" if is_library else "hdev",
        "bytes": len(text.encode("utf-8")),
        "procedures": list(check.procedures),
    }
    if is_library:
        payload["driver_path"] = str(driver_path) if args.verify_driver else None
        payload["verification_command"] = (
            f'hrun.exe -b -P "{driver_path}"' if args.verify_driver else None
        )
        payload["verification_note"] = (
            ".hdvp 是库文件，不能被 hrun 直接运行；必须通过 import + 真实调用验证。"
        )
    else:
        payload["verification_command"] = f'hrun.exe -b -P "{output}"'
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _info(f"已生成: {output}（HALCON {version}，{payload['bytes']} 字节）")
        if is_library:
            if args.verify_driver:
                _info(
                    "这是 .hdvp 库文件，不能被 hrun 直接运行；已同时生成验证 driver：\n"
                    f"  {driver_path}\n"
                    "先运行它确认退出码 0（import 只登记文件、不解析库内语句，"
                    "必须真实调用一次）：\n"
                    f'  hrun.exe -b -P "{driver_path}"\n'
                    "未真实运行过就不要声称脚本已通过验证。"
                )
            else:
                _info(
                    "这是 .hdvp 库文件，**不能被 hrun 直接运行**（会报 "
                    f"`file '{output.name}'`，exit 127）。验证方式：\n"
                    f"  1) 重新生成时加 --verify-driver，自动产出 {driver_path.name}；\n"
                    f"  2) 或在 .hdev 的 main 里 `import '{output.name}'` 后调用 "
                    f"`{output.stem} ()`，再运行那个 .hdev。\n"
                    "未真实运行过就不要声称脚本已通过验证。"
                )
        else:
            _info(
                "下一步：先用 HALCON 严格加载确认退出码 0，再扩展算法：\n"
                f"  {payload['verification_command']}\n"
                "未真实运行过就不要声称脚本已通过验证。"
            )
    return 0 if check.ok else 1


def _parse_assignments(items: list[str] | None, flag: str) -> dict[str, Any]:
    """解析 ``NAME=VALUE``：整数/浮点/true|false 按字面量，其余当字符串。"""
    result: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"{flag} 需要 NAME=VALUE 形式: {item!r}")
        name, _, raw = item.partition("=")
        name = name.strip()
        if not name:
            raise ValueError(f"{flag} 缺少名称: {item!r}")
        result[name] = _parse_scalar(raw)
    return result


def _parse_name_assignments(items: list[str] | None, flag: str) -> dict[str, str]:
    """解析 ``ROLE=NAME``，值**始终**按字符串处理。

    ``_parse_assignments`` 会把 ``5`` 转成整数、``true`` 转成布尔——那对常量正确，
    对变量名却是错的（变量名是标识符，不是字面量）。映射专用这一份。
    """
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"{flag} 需要 ROLE=NAME 形式: {item!r}")
        role, _, name = item.partition("=")
        role = role.strip()
        name = name.strip()
        if not role or not name:
            raise ValueError(f"{flag} 缺少角色或变量名: {item!r}")
        result[role] = name
    return result


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _cmd_runtime_bootstrap(args: argparse.Namespace) -> int:
    """Provision Python in installation root and test actual HDevelop execution."""
    from halcon_mcp.runtime.bootstrap import RuntimeBootstrapError, prepare_runtime
    from halcon_mcp.runtime.contract import RunRequest, ValidateRequest
    from halcon_mcp.runtime.controller import RuntimeController, RuntimeWorkerConfig
    from halcon_mcp.versioning import read_install_version

    config = _resolve_config(args)
    home = config.home.resolve()
    report_path = home / "runtime" / "bootstrap-result.json"
    runtime_python_path = home / "runtime" / "runtime-python.txt"
    runtime_python_write_attempted = False
    result: dict[str, object] = {"ok": False}
    controller: RuntimeController | None = None
    old_bin = os.environ.get("HALCON_MCP_HALCON_BIN")
    smoke = home / "runtime" / "tmp" / "bootstrap-smoke.hdev"
    try:
        prepared = prepare_runtime(
            home,
            args.halcon_root,
            base_python=args.python,
            base_python_explicit=args.python is not None,
            base_python_candidates=tuple(getattr(args, "python_candidate", ()) or ()),
            offline_wheels=args.wheel_dir,
            allow_download=not args.no_download,
        )
        os.environ["HALCON_MCP_HALCON_BIN"] = str(args.halcon_root.resolve() / "bin" / "x64-win64")
        smoke.parent.mkdir(parents=True, exist_ok=True)
        installed_version = str(read_install_version(args.halcon_root))
        smoke.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            f'<hdevelop file_version="1.2" halcon_version="{installed_version}">'
            '<procedure name="main"><interface/><body>'
            "<l>gen_circle (Circle, 8.0, 8.0, 4.0)</l>"
            "<l>count_obj (Circle, Count)</l>"
            '</body><docu id="main"><parameters/></docu></procedure></hdevelop>',
            encoding="utf-8",
        )
        controller = RuntimeController(
            RuntimeWorkerConfig(
                python=prepared.python,
                home=home,
                halcon_bin=args.halcon_root.resolve() / "bin" / "x64-win64",
                runs_dir=home / "runtime" / "tmp" / "smoke-runs",
            )
        )
        validation = controller.validate(ValidateRequest(script=smoke))
        if not validation.get("ok"):
            raise RuntimeBootstrapError(f"HDevelop 加载验证失败: {validation.get('failure')}")
        execution = controller.run(RunRequest(script=smoke, outputs=("Count",)))
        if not execution.get("ok"):
            raise RuntimeBootstrapError(f"HDevelop 执行验证失败: {execution.get('failure')}")
        count = execution.get("variables", {}).get("Count", {}).get("items")
        if count != [1]:
            raise RuntimeBootstrapError(f"HDevelop 执行结果异常: Count={count}")
        result = {
            **prepared.as_dict(), "halcon_root": str(args.halcon_root.resolve()),
            "hdevelop_validated": True, "hdevelop_executed": True,
        }
        runtime_python_write_attempted = True
        runtime_python_path.write_text(str(prepared.python), encoding="utf-8-sig")
    except (RuntimeBootstrapError, OSError, ValueError, RuntimeError) as exc:
        result = {"ok": False, "error": str(exc)}
        if runtime_python_write_attempted:
            with suppress(OSError):
                runtime_python_path.unlink(missing_ok=True)
    finally:
        if controller is not None:
            controller.close()
        smoke.unlink(missing_ok=True)
        if old_bin is None:
            os.environ.pop("HALCON_MCP_HALCON_BIN", None)
        else:
            os.environ["HALCON_MCP_HALCON_BIN"] = old_bin
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        _info(f"Runtime bootstrap: {result}")
    return 0 if result["ok"] else 2


def cmd_runtime(args: argparse.Namespace) -> int:
    """执行服务 CLI：``runtime validate|run|variables|serve``。

    与 ``serve`` 一样，stdout 在 ``--json`` 下只输出结果 JSON；``runtime serve``
    的 stdout 只承载 MCP 协议消息，诊断走 stderr。
    """
    if args.runtime_action == "bootstrap":
        return _cmd_runtime_bootstrap(args)

    from halcon_mcp.runtime import tools as runtime_tools
    from halcon_mcp.runtime.controller import (
        RuntimeController,
        RuntimeUnavailable,
        RuntimeWorkerConfig,
    )

    config = _resolve_config(args)
    if args.runtime_action == "evidence":
        return _cmd_runtime_evidence(args, config)
    if args.runtime_action == "serve":
        from halcon_mcp.server.runtime_mcp_server import serve

        roots = tuple(path.resolve() for path in (args.allow_root or ()))
        worker_config = RuntimeWorkerConfig(
            python=args.runtime_python,
            runs_dir=args.runs_dir,
            home=config.home,
            allowed_roots=roots,
        )
        return serve(worker_config, allow_roots=roots)

    worker_config = RuntimeWorkerConfig(
        python=getattr(args, "runtime_python", None),
        runs_dir=getattr(args, "runs_dir", None),
        home=config.home,
        allowed_roots=tuple(path.resolve() for path in (getattr(args, "allow_root", None) or ())),
    )
    runs_dir = worker_config.resolved_runs_dir()

    if args.runtime_action == "variables":
        ctx = runtime_tools.RuntimeToolContext(controller=None, runs_dir=runs_dir)
        # variables 只读本地运行记录，不需要执行能力：直接读文件而不启动 Worker。
        from halcon_mcp.runtime.controller import load_run, select_variables

        try:
            record = load_run(worker_config, args.run_id)
        except Exception as exc:
            _err(str(exc))
            return 1
        payload = select_variables(
            record,
            list(args.name or []) or None,
            limit=max(1, int(args.limit)),
            offset=max(0, int(args.offset)),
            mode=args.mode,
        )
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            _info(f"run_id: {payload.get('run_id')}  状态: {payload.get('status')}")
            for name, entry in payload["variables"].items():
                _info(f"{name}: length={entry.get('length')} items={entry.get('items')}")
            if payload.get("failure"):
                _err(
                    f"该 run 失败: {payload['failure'].get('kind')} {payload['failure'].get('message')}"
                )
        return 0

    try:
        controller = RuntimeController(worker_config)
    except RuntimeUnavailable as exc:
        _err(str(exc))
        return 2

    ctx = runtime_tools.RuntimeToolContext(controller=controller, runs_dir=runs_dir)
    try:
        if args.runtime_action == "validate":
            payload = runtime_tools.validate_hdevelop(
                ctx,
                str(args.path),
                procedure=args.procedure,
                timeout_seconds=args.timeout,
                validation_level=args.validation_level,
                expected_sha256=args.expected_sha256,
            )
        elif args.runtime_action == "inspect":
            payload = _cmd_runtime_inspect(ctx, args)
            return _report_inspect(payload, args.json)
        elif args.runtime_action == "view":
            payload = _cmd_runtime_view(ctx, args)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
            else:
                _report_view(payload)
            return 0 if payload.get("ok") else 1
        elif args.runtime_action in ("sweep", "compare", "golden"):
            payload = _cmd_runtime_experiment(ctx, args)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
            else:
                _report_experiment(payload)
            return 0 if payload.get("ok") else 1
        elif args.runtime_action == "release":
            payload = runtime_tools.release_runtime_objects(ctx, args.run_id)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
            else:
                _info(
                    f"释放: {payload.get('released_runs') or payload.get('run_id')} "
                    f"released={payload.get('released', payload.get('released_count'))}"
                )
            return 0 if payload.get("ok") else 1
        else:
            try:
                parameters = _parse_assignments(args.param, "--param")
                constants = _parse_assignments(args.constant, "--constant")
                iconic_inputs = _parse_assignments(args.iconic, "--iconic")
            except ValueError as exc:
                _err(str(exc))
                return 2
            payload = runtime_tools.run_hdevelop(
                ctx,
                str(args.path),
                procedure=args.procedure,
                parameters=parameters,
                iconic_inputs={name: str(value) for name, value in iconic_inputs.items()},
                constants=constants,
                outputs=args.output,
                limit=args.limit,
                offset=args.offset,
                mode=args.mode,
                timeout_seconds=args.timeout,
                capture_iconic=args.capture_iconic,
                capture_control=args.capture_control,
            )
    finally:
        controller.close()

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        _info(
            f"run_id: {payload.get('run_id')}  状态: {payload.get('status')} "
            f"exit={payload.get('exit_status')} 耗时={payload.get('duration_ms')}ms"
        )
        _info(f"HALCON {payload.get('halcon_version')}  脚本 sha256={payload.get('script_sha256')}")
        if payload.get("failure"):
            failure = payload["failure"]
            _err(f"失败: [{failure.get('kind')}] {failure.get('message')}")
            if failure.get("physical_line"):
                _err(
                    f"位置: procedure={failure.get('procedure')} "
                    f"body_line={failure.get('body_line')} "
                    f"physical_line={failure.get('physical_line')}"
                )
        for name, entry in (payload.get("variables") or {}).items():
            _info(f"{name}: length={entry.get('length')} items={entry.get('items')}")
        for note in payload.get("notes") or []:
            _info(f"注意: {note}")
    return 0 if payload.get("ok") else 1


def _evidence_policy(args: argparse.Namespace) -> Any:
    """CLI 的空间策略：``--min-free-bytes`` 优先，其次环境变量，最后默认值。"""
    from halcon_mcp.runtime import evidence

    return evidence.resolve_policy(getattr(args, "min_free_bytes", None))


def _evidence_root(value: Path | None, config: AppConfig) -> Path:
    """证据根目录：显式 ``--dir`` 优先，否则用安装根（``home``）。

    默认落在安装根而不是 ``Path.cwd()``：MCP 服务进程的 CWD 不保证是项目目录，
    按 CWD 放证据会让「默认保留在项目目录」失效。
    """
    base = value if value is not None else config.home
    return Path(base).expanduser().resolve()


def _evidence_targets(args: argparse.Namespace, root: Path) -> tuple[list[Path], str | None]:
    """把 ``--target`` 解析成 ``--dir`` 的直接子目录；非法名称返回错误说明。

    只接受单段名称（不含分隔符、不是 ``.``/``..``）：清理永远是「选中的记录」，
    不允许顺着参数走到别的目录去。
    """
    names = getattr(args, "target", None)
    if not names:
        if not root.is_dir():
            return [], f"证据根目录不存在: {root}"
        return sorted(path for path in root.iterdir() if path.is_dir()), None
    targets: list[Path] = []
    for raw in names:
        name = str(raw).strip()
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            return [], f"非法的 --target（只接受 --dir 下的单段目录名）: {raw!r}"
        candidate = (root / name).resolve()
        if candidate.parent != root:
            return [], f"非法的 --target（越出 --dir）: {raw!r}"
        if not candidate.is_dir():
            return [], f"清理目标不存在: {candidate}"
        targets.append(candidate)
    return targets, None


def _emit(payload: Any, as_json: bool) -> None:
    """``--json`` 时整份打印结果；否则由调用方的文本分支负责显示。"""
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


def _cmd_runtime_evidence(args: argparse.Namespace, config: AppConfig) -> int:
    """``runtime evidence status|list|clean``（Ticket #10）的统一入口。"""
    action = args.evidence_action
    if action == "status":
        return _evidence_status(args, config)
    if action == "list":
        return _evidence_list(args, config)
    return _evidence_clean(args, config)


def _evidence_status(args: argparse.Namespace, config: AppConfig) -> int:
    """只读：报告证据根所在卷的余量与阈值，不做任何删除。"""
    from halcon_mcp.runtime import evidence

    root = _evidence_root(getattr(args, "dir", None), config)
    policy = _evidence_policy(args)
    shortage = evidence.check_space(root, policy)
    payload: dict[str, Any] = {
        "ok": shortage is None,
        "dir": str(root),
        "min_free_bytes": policy.min_free_bytes,
        **({"note": policy.note} if policy.note else {}),
        "free_bytes": None,
        "total_bytes": None,
    }
    try:
        usage = shutil.disk_usage(evidence.existing_ancestor(root))
        payload["free_bytes"] = int(usage.free)
        payload["total_bytes"] = int(usage.total)
    except OSError as exc:
        payload["note"] = f"{payload.get('note') or ''} 无法读取余量: {exc}".strip()
    payload["sufficient"] = shortage is None
    if shortage is not None:
        # ``error`` 里只放 code/kind/…，与其余回执一致；``ok`` 是外层字段。
        payload["error"] = {key: value for key, value in shortage.items() if key != "ok"}
    if args.json:
        _emit(payload, True)
    else:
        _info(
            f"证据根: {root}  余量 {payload['free_bytes']} / 总 {payload['total_bytes']} 字节"
            f"  阈值 {payload['min_free_bytes']}  充足={payload['sufficient']}"
        )
        if payload.get("note"):
            _info(payload["note"])
    return 0 if payload["ok"] else 1


def _evidence_root_checked(args: argparse.Namespace, config: AppConfig) -> tuple[Path, int | None]:
    """解析证据根并拒绝重解析点；返回 ``(root, 出错时的退出码)``。"""
    from halcon_mcp.runtime import evidence

    root = _evidence_root(getattr(args, "dir", None), config)
    if evidence.is_reparse_point(root):
        _err(f"拒绝把重解析点当作证据根（可能重定向到别处）: {root}")
        return root, 2
    return root, None


def _evidence_list(args: argparse.Namespace, config: AppConfig) -> int:
    """只读：逐条列出证据目录的所有权判定与体积。"""
    from halcon_mcp.runtime import evidence

    root, failure = _evidence_root_checked(args, config)
    if failure is not None:
        return failure
    if not root.is_dir():
        _err(f"证据根目录不存在: {root}")
        return 2
    plan = evidence.plan_cleanup(
        [path for path in sorted(root.iterdir()) if path.is_dir()],
        force_stale=args.force_stale,
    )
    if args.json:
        _emit({"ok": True, "dir": str(root), **plan}, True)
    else:
        for entry in plan["entries"]:
            _info(
                f"{entry['name']}  {entry['state']} ({entry['reason']})  "
                f"{entry['files']} files / {entry['bytes']} bytes"
            )
        _info(
            f"可清理 {plan['cleanable_count']} 条，拒绝 {plan['refused_count']} 条；"
            f"fingerprint={plan['fingerprint']}"
        )
    return 0


def _explain_cleanup(result: dict[str, Any]) -> None:
    """给「没删成/只删了一部分」补一个结构化原因，退出码 1 时调用方有据可查。

    整理逻辑本身已经把逐条原因写在 ``skipped``/``failed`` 里；这里只在 JSON
    回执里补一层 ``error``，不改动任何删除判定。
    """
    if result.get("error"):
        return
    if result.get("failed"):
        result["error"] = {
            "code": "cleanup_failed",
            "kind": "cleanup_failed",
            "message": "部分或全部选中的记录删除失败；已删除的不会回滚",
            "paths": [item["path"] for item in result["failed"]],
            "reasons": sorted({str(item["reason"]) for item in result["failed"]}),
        }
    elif result.get("skipped") and result.get("removed_count"):
        result["error"] = {
            "code": "cleanup_partial",
            "kind": "cleanup_partial",
            "message": "部分选中的记录受保护而保留；已删除的记录保持删除结果",
            "paths": [item["path"] for item in result["skipped"]],
            "reasons": sorted({str(item["reason"]) for item in result["skipped"]}),
        }
    elif not result.get("removed_count"):
        result["error"] = {
            "code": "cleanup_nothing_removed",
            "kind": "cleanup_nothing_removed",
            "message": "未删除任何记录：全部候选都被保护性拒绝或范围已变化",
            "paths": [item["path"] for item in result.get("skipped") or []],
            "reasons": sorted({str(item["reason"]) for item in result.get("skipped") or []}),
        }


def _evidence_clean(args: argparse.Namespace, config: AppConfig) -> int:
    """两步清理：不带 ``--yes`` 只预览，带 ``--yes`` 必须回传同一预览指纹。"""
    from halcon_mcp.runtime import evidence

    root, failure = _evidence_root_checked(args, config)
    if failure is not None:
        return failure
    targets, problem = _evidence_targets(args, root)
    if problem is not None:
        _err(problem)
        return 2
    if not targets:
        _err(f"没有可清理的记录: {root}")
        return 1

    if not args.yes:
        plan = evidence.plan_cleanup(targets, force_stale=args.force_stale)
        if args.json:
            _emit({"ok": True, "dir": str(root), **plan}, True)
        else:
            for entry in plan["entries"]:
                _info(
                    f"{'将删除' if entry['deletable'] else '保留  '} {entry['name']}  "
                    f"({entry['reason']})  {entry['files']} files / {entry['bytes']} bytes"
                )
            _info(
                f"预览：将删除 {plan['cleanable_count']} 条 / {plan['total_bytes']} 字节；"
                f"确认请加 --yes --fingerprint {plan['fingerprint']}"
            )
        return 0

    if not args.fingerprint:
        _err("拒绝删除：--yes 必须同时给出预览输出的 --fingerprint（先不带 --yes 预览一次）")
        return 2
    result = evidence.execute_cleanup(
        targets,
        expected_fingerprint=args.fingerprint,
        allowed_roots=(root,),
        force_stale=args.force_stale,
    )
    _explain_cleanup(result)
    if args.json:
        _emit(result, True)
    else:
        for path in result.get("removed") or []:
            _info(f"已删除: {path}")
        for item in result.get("skipped") or []:
            _info(f"保留: {item['path']}（{item['reason']}）")
        for item in result.get("failed") or []:
            _err(f"删除失败: {item['path']}（{item['reason']}）")
        if result.get("error"):
            _err(f"{result['error'].get('kind')}: {result['error'].get('message')}")
        elif result.get("removed_count"):
            _info(
                f"清理完成：删除 {result['removed_count']} 条 / "
                f"{result.get('reclaimed_bytes', 0)} 字节"
            )
        elif result.get("skipped"):
            _err("未删除任何记录：全部候选都被保护性拒绝（上面列出的原因）")
    # 部分跳过、删除失败与全部拒绝均按共享清理结果失败退出。
    return 0 if result.get("ok") and result.get("removed_count") else 1


def _cmd_runtime_inspect(ctx: Any, args: argparse.Namespace) -> dict[str, Any]:
    """把 CLI 参数转成 ``inspect_runtime`` 调用（M10 / M10.1 共用同一入口）。

    ``--script`` 时先在**同一个** Controller（同一个 Worker 进程）里执行该脚本，
    再检查它留下的引用——这是 CLI 单进程能查到引用的唯一方式：引用不跨进程。
    """
    from halcon_mcp.runtime import tools as runtime_tools

    run_id = args.run_id
    if args.script is not None:
        wanted = [name for name in (args.object, args.region, args.image) if name]
        try:
            parameters = _parse_assignments(args.param, "--param")
            constants = _parse_assignments(args.constant, "--constant")
            iconic_inputs = _parse_assignments(args.iconic, "--iconic")
        except ValueError as exc:
            return {"ok": False, "error": {"kind": "invalid_argument", "message": str(exc)}}
        run = runtime_tools.run_hdevelop(
            ctx,
            str(args.script),
            parameters=parameters,
            iconic_inputs={name: str(value) for name, value in iconic_inputs.items()},
            constants=constants,
            outputs=list(args.output or []) or None,
            limit=args.limit,
            capture_iconic=wanted,
            capture_control=wanted,
        )
        if run.get("ok") is not True:
            return {
                "ok": False,
                "error": run.get("error")
                or {
                    "kind": (run.get("failure") or {}).get("kind", "run_failed"),
                    "message": (run.get("failure") or {}).get("message", "脚本执行失败"),
                },
                "run": {
                    "run_id": run.get("run_id"),
                    "status": run.get("status"),
                    "failure": run.get("failure"),
                },
            }
        run_id = run.get("run_id")
    if not run_id:
        return {
            "ok": False,
            "error": {
                "kind": "invalid_argument",
                "message": "需要 run_id 或 --script（对象引用不跨进程，跨进程请用 --script）",
            },
        }

    pixels: list[list[int]] = []
    for item in args.pixel or []:
        parts = item.split(",")
        try:
            if len(parts) != 2:
                raise ValueError
            pixels.append([int(parts[0]), int(parts[1])])
        except ValueError:
            return {
                "ok": False,
                "error": {
                    "kind": "invalid_argument",
                    "message": f"--pixel 需要 ROW,COLUMN 整数坐标: {item!r}",
                },
            }
    return runtime_tools.inspect_runtime(
        ctx,
        str(run_id),
        object_ref=args.object,
        object_type=args.object_type,
        metrics=list(args.metric or []) or None,
        region_ref=args.region,
        image_ref=args.image,
        channel=args.channel,
        object_indices=list(args.index or []) or None,
        domain_policy=args.domain_policy,
        detail=args.detail,
        limit=args.limit,
        offset=args.offset,
        point_offset=args.point_offset,
        pixels=pixels or None,
        percentiles=list(args.percentile or []) or None,
        max_bytes=args.max_bytes,
        time_budget_ms=args.time_budget_ms,
        timeout_seconds=args.timeout,
    )


def _parse_roi(text: str | None) -> list[int] | None:
    if not text:
        return None
    parts = [part.strip() for part in text.split(",")]
    try:
        if len(parts) != 4:
            raise ValueError
        return [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"--roi 需要 R1,C1,R2,C2 四个整数: {text!r}") from exc


def _layer_overlays(args: argparse.Namespace) -> dict[str, Any] | None:
    """把 ``--region-overlay/--xld-overlay/--indices-overlay`` 转成 layers 更新。"""
    layers: dict[str, Any] = {}
    if args.region_overlay:
        layers["regions"] = {"enabled": True, "region_ref": args.region_overlay}
    if args.xld_overlay:
        layers["xld"] = {"enabled": True, "xld_ref": args.xld_overlay}
    if args.indices_overlay:
        layers["indices"] = {"enabled": True, "region_ref": args.indices_overlay}
    return layers or None


def _cmd_runtime_view(ctx: Any, args: argparse.Namespace) -> dict[str, Any]:
    """``runtime view open|capture``：CLI 侧把一串操作串起来后取图。

    capture 动作会先按参数做一次 update（center/pan/zoom/focus/图层），再取图——
    这样一条命令就能复现「聚焦→放大→取原尺寸 ROI」的完整人工复核路径。
    """
    from halcon_mcp.runtime import tools as runtime_tools

    try:
        roi = _parse_roi(args.roi)
    except ValueError as exc:
        return {"ok": False, "error": {"kind": "invalid_argument", "message": str(exc)}}
    layers = _layer_overlays(args)
    if args.action == "open":
        return runtime_tools.open_view(
            ctx,
            image_path=str(args.image) if args.image else None,
            image_ref=args.image_ref,
            run_id=args.run_id,
            viewport_width=args.viewport_width,
            viewport_height=args.viewport_height,
            zoom=args.zoom if args.zoom is not None else 1.0,
            center_row=args.center_row,
            center_column=args.center_column,
            layers=layers,
        )
    view_id = args.view_id
    if not view_id:
        # CLI 每条命令都是一个新进程 = 新 Worker，view 状态不跨进程；因此没有
        # --view-id 时，用 --image/--image-ref 在**本进程**先 open 再 capture。
        if not (args.image or args.image_ref):
            return {
                "ok": False,
                "error": {
                    "kind": "invalid_argument",
                    "message": (
                        "capture 需要 --view-id；CLI 每条命令都是新 Worker，"
                        "跨进程 view_id 会失效，请改用 --image/--image-ref 在本次调用内自建视图"
                    ),
                },
            }
        opened = runtime_tools.open_view(
            ctx,
            image_path=str(args.image) if args.image else None,
            image_ref=args.image_ref,
            run_id=args.run_id,
            viewport_width=args.viewport_width,
            viewport_height=args.viewport_height,
            zoom=args.zoom if args.zoom is not None else 1.0,
            layers=layers,
        )
        if not opened.get("ok"):
            return opened
        view_id = opened["view_id"]
    # capture 的「先调整再取图」：任一视野参数出现就 update 一次。pan 必须单独
    # 列入——只给 --pan-row/--pan-column 却不触发 update 会让参数静默失效。
    wants_update = (
        args.zoom_factor is not None
        or args.zoom is not None
        or args.center_row is not None
        or args.center_column is not None
        or args.pan_row is not None
        or args.pan_column is not None
        or args.focus is not None
    )
    if wants_update:
        update = runtime_tools.update_view(
            ctx,
            view_id,
            center_row=args.center_row,
            center_column=args.center_column,
            pan_row=args.pan_row,
            pan_column=args.pan_column,
            zoom=args.zoom,
            zoom_factor=args.zoom_factor,
            focus_object_ref=args.focus,
            focus_index=args.focus_index,
            focus_padding=args.focus_padding,
            layers=layers,
        )
        if not update.get("ok"):
            return update
    return runtime_tools.capture_view(
        ctx,
        view_id,
        mode=args.mode,
        roi=roi,
        layers=layers,
    )


def _report_view(payload: dict[str, Any]) -> None:
    if payload.get("error"):
        _err(f"{payload['error'].get('kind')}: {payload['error'].get('message')}")
    _info(f"view_id: {payload.get('view_id')}  ok={payload.get('ok')}")
    geometry = payload.get("geometry") or {}
    roi = geometry.get("native_roi") or {}
    if roi:
        _info(
            f"native_roi: ({roi.get('row1')},{roi.get('column1')}).."
            f"({roi.get('row2')},{roi.get('column2')}) {roi.get('width')}x{roi.get('height')}"
        )
    for key in ("display", "native_roi"):
        entry = payload.get(key)
        if not isinstance(entry, dict):
            continue
        _info(
            f"{key}: {entry.get('width')}x{entry.get('height')} "
            f"fidelity={entry.get('fidelity')} path={entry.get('path')}"
        )


def _parse_grid_specs(items: list[str] | None) -> dict[str, Any]:
    """把 ``--grid NAME={json}`` 解析成 sweep 的 grid 对象。"""
    grid: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--grid 需要 NAME={{...}} 形式: {item!r}")
        name, _, raw = item.partition("=")
        name = name.strip()
        if not name:
            raise ValueError(f"--grid 缺少参数名: {item!r}")
        try:
            spec = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"--grid {name} 的取值不是合法 JSON: {exc}") from exc
        if not isinstance(spec, dict):
            raise ValueError(f"--grid {name} 必须是 JSON 对象")
        grid[name] = spec
    return grid


def _cmd_runtime_experiment(ctx: Any, args: argparse.Namespace) -> dict[str, Any]:
    """``runtime sweep|compare|golden`` 的 CLI 入口（与 MCP 工具同一实现）。"""
    from halcon_mcp.runtime import tools as runtime_tools

    if args.runtime_action == "sweep":
        try:
            grid = _parse_grid_specs(args.grid)
            constants = _parse_assignments(args.constant, "--constant")
            output_mapping = _parse_name_assignments(args.output_map, "--output-map")
        except ValueError as exc:
            return {"ok": False, "error": {"kind": "invalid_argument", "message": str(exc)}}
        return runtime_tools.sweep_parameters(
            ctx,
            str(args.path),
            grid,
            base_constants=constants,
            outputs=args.output,
            output_mapping=output_mapping or None,
            object_name=args.object,
            image_name=args.image_object,
            golden_path=str(args.golden) if args.golden else None,
            max_runs=args.max_runs,
            max_seconds=args.max_seconds,
            timeout_seconds=args.timeout,
            stop_on_pass=not args.no_stop_on_pass,
            iou_threshold=args.iou,
            center_tolerance=args.center_tolerance,
            name=args.name,
            evidence_dir=str(args.evidence_dir) if args.evidence_dir else None,
            include_overlay=not args.no_overlay,
            input_paths=[str(path) for path in (args.input or ())],
            image_path=str(args.image) if args.image else None,
        )
    if args.runtime_action == "compare":
        return runtime_tools.compare_runs(
            ctx,
            list(args.run_ids),
            golden_path=str(args.golden) if args.golden else None,
            object_name=args.object,
            image_name=args.image_object,
            iou_threshold=args.iou,
            center_tolerance=args.center_tolerance,
            evidence_dir=str(args.evidence_dir) if args.evidence_dir else None,
            timeout_seconds=args.timeout,
            image_path=str(args.image) if args.image else None,
        )
    review: dict[str, Any] | None = None
    if getattr(args, "review_json", None):
        try:
            parsed = json.loads(args.review_json)
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "error": {
                    "code": "invalid_argument",
                    "kind": "invalid_argument",
                    "message": f"--review-json 不是合法 JSON: {exc}",
                },
            }
        if not isinstance(parsed, dict):
            return {
                "ok": False,
                "error": {
                    "code": "invalid_argument",
                    "kind": "invalid_argument",
                    "message": "--review-json 必须是 JSON 对象",
                },
            }
        review = parsed
    return runtime_tools.build_golden(
        ctx,
        str(args.image),
        output_path=str(args.output) if args.output else None,
        background_mask=args.background_mask,
        offset=args.offset,
        min_area=args.min_area,
        max_area=args.max_area,
        mark_verified=args.mark_verified,
        verified_by=args.verified_by,
        purpose=args.purpose,
        review=review,
    )


def _report_experiment(payload: dict[str, Any]) -> None:
    """实验类结果的终端摘要（详细数据由 --json 或证据目录提供）。"""
    if payload.get("error"):
        _err(f"{payload['error'].get('kind')}: {payload['error'].get('message')}")
    action = (
        "sweep" if "sweep_id" in payload else ("compare" if "comparisons" in payload else "golden")
    )
    if action == "golden":
        _info(
            f"golden: count={payload.get('count')} purpose={payload.get('purpose')} "
            f"verified={payload.get('verified')} image_sha256={payload.get('image_sha256')}"
        )
        note = payload.get("verification_note")
        if note:
            _info(note)
        saved = payload.get("saved") or {}
        if saved:
            _info(f"已写出: {saved.get('path')} sha256={saved.get('sha256')}")
        return
    if action == "compare":
        summary = payload.get("summary") or {}
        _info(
            f"compare: runs={summary.get('runs')} passing={summary.get('passing')} "
            f"geometry_failed={summary.get('geometry_failed')} "
            f"basis={summary.get('selection_basis')} acceptance={summary.get('acceptance')}"
        )
        for trap in payload.get("count_only_trap") or []:
            _err(f"数量陷阱: {trap.get('label')} count={trap.get('count')} — {trap.get('message')}")
        for entry in payload.get("verdicts") or []:
            _info(
                f"{entry.get('label')} {entry.get('run_id')}: count={entry.get('count')} "
                f"verdict={entry.get('verdict')}"
            )
        return
    summary = payload.get("summary") or {}
    selection = payload.get("selection") or {}
    _info(
        f"sweep: runs={summary.get('runs')}/{payload.get('candidates_total')} "
        f"passing={summary.get('passing_candidates')} basis={summary.get('selection_basis')} "
        f"acceptance={summary.get('acceptance')}"
    )
    _err(
        f"最优候选: {selection.get('best_parameters')} "
        f"verdict={summary.get('best_verdict')} run_id={summary.get('best_run_id')}"
    )
    if payload.get("stop_reason"):
        _info(f"提前结束: {payload['stop_reason']}")
    evidence = payload.get("evidence") or {}
    _info(f"证据: {evidence.get('json')} / {evidence.get('csv')}")


def _report_inspect(payload: dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        _info(
            f"run_id: {payload.get('run_id')}  object_type: {payload.get('object_type')}  "
            f"ok={payload.get('ok')}"
        )
        if payload.get("error"):
            _err(f"{payload['error'].get('kind')}: {payload['error'].get('message')}")
        if payload.get("unsupported_metrics"):
            _info(f"不适用指标: {payload['unsupported_metrics']}")
        if payload.get("allowed_metrics"):
            _info(f"可用指标: {payload['allowed_metrics']}")
        for entry in payload.get("objects") or []:
            _info(str(entry))
        for entry in payload.get("items") or []:
            _info(str(entry))
    return 0 if payload.get("ok") else 1


def cmd_style(args: argparse.Namespace) -> int:
    from halcon_mcp import style

    try:
        if args.style_action == "scan":
            report = style.scan(
                args.path, max_files=args.max_files,
                include_skipped_dirs=args.include_skipped_dirs, compact=args.compact,
                forbidden_operators=args.forbid_operator, samples=args.samples,
            )
            if args.format == "json":
                print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                columns: tuple[str, ...] = (
                    "relative_path", "sha256", "role_hint", "status", "reason", "procedure",
                    "visibility", "lines", "comments", "blank_lines", "comment_lines",
                    "statement_lines", "typography", "interface_counts", "has_docu",
                    "for_count", "max_for_depth", "has_try_catch", "dev_ops", "tuple_ops",
                    "tuple_count", "variables", "proc_prefixes_top", "var_prefixes_top",
                )
                as_csv = args.format == "csv"
                if as_csv:
                    columns += ("schema_version", "scan_verdict", "r02", "checks")
                writer = csv.writer(sys.stdout, delimiter="," if as_csv else "\t", lineterminator="\n")
                writer.writerow(columns)
                entries = report["enforced_files"]
                if as_csv:
                    entries = [*entries, *({**e, "status": "exempt", "procedures": [], "checks": []}
                                           for e in report["skipped_exempt"])]
                for item in entries:
                    procedures = item["procedures"] or [{}]
                    checks: dict[str, list[dict[str, Any]]] = {}
                    for check in item["checks"]:
                        checks.setdefault(check["procedure"], []).append(check)
                    for proc in procedures:
                        row = {
                            **{key: item.get(key) for key in (
                                "relative_path", "sha256", "role_hint", "status", "reason",
                                "proc_prefixes_top", "var_prefixes_top",
                            )},
                            **proc,
                            "procedure": proc.get("name"),
                            "schema_version": report["schema_version"],
                            "scan_verdict": report["scan_verdict"],
                            "r02": item.get("r02", report["r02"]),
                            "checks": checks.get(proc.get("name"), []),
                        }
                        cells = [
                            json.dumps(row[key], ensure_ascii=False, separators=(",", ":"))
                            if isinstance(row.get(key), (list, dict))
                            else "" if row.get(key) is None else str(row[key])
                            for key in columns
                        ]
                        if as_csv:
                            writer.writerow(cells)
                        else:
                            print("\t".join(cells))
                if not as_csv:
                    print(
                        f"heuristic={report['heuristic']} compact={report['compact']} "
                        f"totals={report['totals']} schema_version={report['schema_version']} "
                        f"scan_verdict={report['scan_verdict']}"
                    )
                    print("r02=" + json.dumps(report["r02"], ensure_ascii=False, separators=(",", ":")))
                    for item in entries:
                        if "r02" in item:
                            print(f"r02[{item['relative_path']}]="
                                  + json.dumps(item["r02"], ensure_ascii=False, separators=(",", ":")))
                    for check in report["checks"]:
                        print(f"{check['severity']}\t{check['rule_id']}\t{check['location']}\t{check['message']}")
            if report["scan_verdict"] == "FAIL":
                return 1
            return 2 if report["scan_verdict"] == "UNVERIFIED" else 0
        if args.style_action == "list":
            profiles = style.list_profiles()
            if args.format == "json":
                print(json.dumps(profiles, ensure_ascii=False, indent=2, sort_keys=True))
            elif profiles:
                list_columns = ("name", "version", "updated_at", "source_summary", "path", "builtin",
                                "inherits", "status", "reason", "message", "repair")
                print("\t".join(list_columns))
                for item in profiles:
                    print("\t".join(str(item.get(key, "ok" if key == "status" else ""))
                                    for key in list_columns))
            return 0
        receipt = style.use_profile(args.name, args.dest, force=args.force)
        for fallback in receipt["fallbacks"]:
            _err(f"警告 [{fallback['reason']}]: {fallback['from']} 读取失败，"
                 f"已回退到包内 {fallback['to']}（origin_sha256={fallback['origin_sha256']}）。"
                 f"{fallback['message']}；{fallback['repair']}")
        if args.json:
            print(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(receipt["destination"])
        if receipt["backup"]:
            _err(f"原风格目录已备份: {receipt['backup']}")
        return 0
    except style.ProfileError as exc:
        if getattr(args, "json", False) or (
            args.style_action == "list" and args.format == "json"
        ):
            print(json.dumps({"ok": False, **exc.details}, ensure_ascii=False, indent=2, sort_keys=True))
        _err(f"style {args.style_action} 失败 [{exc.details['reason']}]: "
             f"{exc}；{exc.details['repair']}")
        return 3
    except (OSError, ValueError, json.JSONDecodeError, UnicodeError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False, indent=2))
        _err(f"style {args.style_action} 失败: {exc}")
        return 3


def cmd_guidance(args: argparse.Namespace) -> int:
    """由安装器使用原始用户上下文调用；只更新本产品标记区块。"""
    from halcon_mcp.guidance import GuidanceConflict, guidance_path, update_guidance

    try:
        result = update_guidance(guidance_path(args.client), args.action)
    except (GuidanceConflict, OSError, UnicodeError, ValueError) as exc:
        _err(f"guidance {args.action} failed ({args.client}): {exc}")
        return 1
    _info(f"guidance {args.action}: {result.status}: {result.path}")
    return 0


def cmd_lifecycle(args: argparse.Namespace) -> int:
    """Installer-only actions; caller must pass the exact install root."""
    from halcon_mcp.installer.lifecycle import (
        LifecycleError,
        _norm,
        _read_file,
        _replace,
        active_processes,
        remove_assets,
        remove_client,
        stop_processes,
        sync_assets,
        sync_client,
        verify_assets,
    )

    if args.home is None and args.action not in ("dsh-probe", "antigravity-probe"):
        _err("lifecycle 要求显式 --home 指向安装根目录")
        return 2
    home = args.home.resolve() if args.home is not None else Path.cwd()
    is_antigravity_sync = args.action == "sync" and args.client == "antigravity"
    failure_report = home / "logs" / ("antigravity-sync-error.txt" if is_antigravity_sync else "dsh-sync-error.txt")
    if args.action == "dsh-sync" or is_antigravity_sync:
        with suppress(OSError):
            failure_report.unlink(missing_ok=True)
    try:
        if args.asset_report and args.action not in ("skills-sync", "assets-verify"):
            raise LifecycleError("--asset-report 仅适用于 skills-sync 或 assets-verify")
        if args.asset_report_path is not None and (
            args.action != "assets-verify" or not args.asset_report
        ):
            raise LifecycleError("--asset-report-path 必须与 assets-verify --asset-report 同用")
        if args.action == "dsh-probe":
            from halcon_mcp.installer.dsh import encode_receipt, inspect_dsh, manual_receipt

            if args.report and args.home is None:
                raise LifecycleError("dsh-probe --report 必须提供安装根 --home")
            if args.report and args.home is not None:
                from halcon_mcp.installer.lifecycle import _read_file, _replace

                payload = manual_receipt(
                    home,
                    args.runtime_python.resolve() if args.runtime_python is not None else None,
                    profile=args.dsh_profile,
                    dsh_home=args.dsh_home,
                )
                path = home / "dsh-manual-servers.json"
                _replace(path, _read_file(path), encode_receipt(payload))
            else:
                payload = inspect_dsh(args.dsh_profile, home=args.dsh_home)
        elif args.action == "dsh-sync":
            from halcon_mcp.installer.dsh_client_bundle import sync_dsh

            payload = sync_dsh(
                home,
                args.runtime_python.resolve() if args.runtime_python else None,
                profile=args.dsh_profile,
                dsh_home=args.dsh_home,
            )
        elif args.action == "dsh-remove":
            from halcon_mcp.installer.dsh_client_bundle import remove_dsh

            payload = remove_dsh(home)
        elif args.action == "antigravity-probe":
            from halcon_mcp.installer.lifecycle import inspect_antigravity

            payload = inspect_antigravity()
        elif args.action == "antigravity-tracked":
            from halcon_mcp.installer.lifecycle import antigravity_tracked

            payload = {"tracked": antigravity_tracked(home)}
        elif args.action == "skills-sync":
            if args.client is None:
                raise LifecycleError("skills-sync 必须提供 --client")
            payload = sync_assets(args.client, home)
            if args.asset_report:
                report = home / "logs" / "skills-sync-result.json"
                report_raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
                _replace(report, _read_file(report), report_raw)
        elif args.action == "assets-verify":
            if args.client is None:
                raise LifecycleError("assets-verify 必须提供 --client")
            payload = verify_assets(args.client, home)
            if args.asset_report:
                if args.asset_report_path is None:
                    from halcon_mcp.style import style_home

                    report = style_home().absolute().parent / "logs" / "assets-verify-result.json"
                else:
                    report = args.asset_report_path
                report_raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                _replace(report, _read_file(report), report_raw)
                receipt = report.with_suffix(".txt")
                receipt_lines = []
                for item in payload["items"]:
                    status = "OK" if item["status"] == "ok" else "FAILED"
                    line = (
                        f"[{status}] {args.client}/{item['name']} path=\"{item['path']}\" "
                        f"sha256={item['sha256'] or '-'} "
                        f"expected_sha256={item['expected_sha256'] or '-'} "
                        f"profile={item['profile'] or '-'} "
                        f"readable={str(item['readable']).lower()}"
                    )
                    if item["failure"]:
                        failure = str(item["failure"]).replace("\r", " ").replace("\n", " ")
                        line += f" failure={failure}"
                    receipt_lines.append(line)
                _replace(
                    receipt, _read_file(receipt), ("\n".join(receipt_lines) + "\n").encode("utf-8"),
                )
        elif args.action == "assets-remove":
            payload = remove_assets(home)
        elif args.action == "sync":
            if args.client is None or (args.runtime_python is None and args.client != "antigravity"):
                raise LifecycleError("sync 必须提供 --client 和 --runtime-python（Antigravity 可仅接入 Knowledge）")
            payload = sync_client(args.client, home, args.runtime_python.resolve() if args.runtime_python else None)
        elif args.action == "remove":
            if args.client is None:
                raise LifecycleError("remove 必须提供 --client")
            payload = remove_client(args.client, home)
        elif args.action == "same-user":
            if args.profile is None:
                raise LifecycleError("same-user 必须指定 --profile")
            actual = os.environ.get("USERPROFILE") or str(Path.home())
            if _norm(actual) != _norm(args.profile):
                raise LifecycleError("原始用户账户与管理员安装账户不同")
            payload = {"same_user": True}
        elif args.action == "processes":
            entries = active_processes(home)
            payload = {"count": len(entries), "processes": entries}
        elif args.action == "stop":
            if not args.force:
                raise LifecycleError("停止进程必须明确传入 --force")
            payload = stop_processes(home)
        else:
            raise LifecycleError(f"未知生命周期操作: {args.action}")
    except (LifecycleError, OSError, ValueError, json.JSONDecodeError) as exc:
        _err(f"lifecycle {args.action} failed: {exc}")
        if args.action == "dsh-sync" or is_antigravity_sync:
            try:
                failure_report.parent.mkdir(parents=True, exist_ok=True)
                failure_report.write_text(
                    (f"Antigravity 注册失败: {exc}\n" if is_antigravity_sync else
                     f"DSH 注册失败: {exc}\n检查 DSH >=0.2.0、web Profile、DSH CLI 与原始用户环境。\n"),
                    encoding="utf-8",
                )
            except OSError:
                pass
        return 2
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        _info(json.dumps(payload, ensure_ascii=False))
    if args.action == "assets-verify" and not payload["ok"]:
        return 1
    if args.action == "antigravity-probe" and not payload["supported"]:
        return 12
    if args.action == "antigravity-tracked" and payload["tracked"]:
        return 10
    if args.action == "dsh-sync" and payload["status"] != "configured":
        return 12
    if args.action == "processes" and payload["count"]:
        return 10
    if args.action == "stop" and not payload["ok"]:
        return 11
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from halcon_mcp.server.mcp_server import serve

    return serve(_resolve_config(args))


def main(argv: Sequence[str] | None = None) -> int:
    cli_args = list(argv) if argv is not None else sys.argv[1:]
    command_args = cli_args[:]
    while command_args and command_args[0].startswith("--home"):
        option = command_args.pop(0)
        if option == "--home" and command_args:
            command_args.pop(0)
        elif option == "--home" or "=" not in option:
            break
    is_style = bool(command_args and command_args[0] == "style")
    if is_style:
        try:
            for stream in (sys.stdout, sys.stderr):
                reconfigure = getattr(stream, "reconfigure", None)
                if reconfigure is not None:
                    reconfigure(encoding="utf-8")
        except (OSError, ValueError) as exc:
            _err(f"style UTF-8 configuration failed: {ascii(str(exc))}")
            return 3
    parser = build_parser()
    try:
        args = parser.parse_args(cli_args)
    except SystemExit as exc:
        if exc.code == 2 and is_style:
            return 3
        raise
    handlers = {
        "init": cmd_init,
        "doctor": cmd_doctor,
        "index": cmd_index,
        "setup": cmd_setup,
        "serve": cmd_serve,
        "hdev": cmd_hdev,
        "runtime": cmd_runtime,
        "guidance": cmd_guidance,
        "lifecycle": cmd_lifecycle,
        "style": cmd_style,
    }
    handler = handlers.get(args.command)
    if handler is None:  # pragma: no cover - argparse 已限制
        _err(f"未知命令: {args.command}")
        return 2
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
