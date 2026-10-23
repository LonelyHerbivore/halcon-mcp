"""CLI 入口：init / doctor / index update|verify / serve。

约定：
- 诊断信息一律走 stderr；``serve`` 的 stdout 只输出 MCP 协议消息；
- 普通命令成功返回 0，失败返回非 0 并给出可操作原因；
- 不自动修改任何 Agent 客户端配置，不写系统环境变量。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from halcon_mcp import __version__
from halcon_mcp.config import AppConfig, load_config, render_config
from halcon_mcp.discovery import discover, probe_root
from halcon_mcp.knowledge.build import BuildError, build_index
from halcon_mcp.knowledge.schema import KnowledgeError, connect_readonly

COMMANDS = ("init", "doctor", "serve", "index")


def _err(message: str) -> None:
    print(f"[halcon-mcp] {message}", file=sys.stderr)


def _info(message: str) -> None:
    print(f"[halcon-mcp] {message}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="halcon-mcp",
        description="HALCON 24.11 official knowledge MCP server (stdio).",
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
    init_parser.add_argument(
        "--force", action="store_true", help="覆盖已存在的 config.toml"
    )
    init_parser.add_argument(
        "--json", action="store_true", help="以 JSON 输出发现结果到 stdout"
    )

    doctor_parser = sub.add_parser("doctor", help="只读诊断环境、配置与索引")
    doctor_parser.add_argument("--json", action="store_true", help="以 JSON 输出")

    sub.add_parser("serve", help="以 stdio 启动 MCP Server")

    index_parser = sub.add_parser("index", help="索引管理")
    index_parser.add_argument("action", choices=("update", "verify"), help="索引动作")
    index_parser.add_argument("--halcon-root", type=Path, default=None, help="HALCON 安装根")
    index_parser.add_argument("--examples", type=Path, default=None, help="官方示例目录")
    index_parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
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
        _err("未找到可用的 HALCON 24.11 安装；请用 --halcon-root 指定。")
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
    # 用 discover 而不是裸 probe_root：示例目录要靠候选位置+特征确认，
    # probe_root 只验证安装根本身，会把已安装的 examples 误报成缺失。
    layout = None
    problems: list[str] = []
    if config.halcon_root is not None:
        result = discover(
            explicit_root=config.halcon_root, explicit_examples=config.examples_root
        )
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
        }
    if config.db_path.is_file():
        try:
            conn = connect_readonly(config.db_path)
        except KnowledgeError as exc:
            report["db_error"] = str(exc)
        else:
            try:
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
                counts = {
                    "operators": conn.execute("SELECT count(*) FROM operators").fetchone()[0],
                    "examples": conn.execute("SELECT count(*) FROM examples").fetchone()[0],
                    "guides": conn.execute("SELECT count(*) FROM guides").fetchone()[0],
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


def cmd_index(args: argparse.Namespace) -> int:
    config = _resolve_config(args)
    if args.action == "verify":
        return _verify_index(config, json_output=args.json)

    result = discover(
        explicit_root=args.halcon_root or config.halcon_root,
        explicit_examples=args.examples or config.examples_root,
    )
    if not result.ok or result.layout is None:
        for problem in result.errors:
            _err(problem)
        _err("无法建索引：未找到可用的 HALCON 24.11 安装")
        return 2
    try:
        stats = build_index(result.layout, config.db_path)
    except BuildError as exc:
        _err(f"建索引失败: {exc}")
        return 1
    _info(f"索引完成: {stats.summary()}")
    for failure in stats.failed[:10]:
        _err(f"跳过: {failure}")
    if len(stats.failed) > 10:
        _err(f"... 另有 {len(stats.failed) - 10} 条失败")
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "db": str(config.db_path),
                    "operators": stats.operators,
                    "examples": stats.examples,
                    "guides": stats.guides,
                    "params": stats.params,
                    "reused": stats.reused,
                    "parsed": stats.parsed,
                    "skipped": stats.skipped,
                    "failed": stats.failed,
                    "elapsed": round(stats.elapsed, 2),
                    "db_bytes": stats.db_bytes,
                    "halcon_version": stats.version,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


def _verify_index(config: AppConfig, *, json_output: bool) -> int:
    if not config.db_path.is_file():
        _err(f"知识库不存在: {config.db_path}")
        return 1
    try:
        conn = connect_readonly(config.db_path)
    except KnowledgeError as exc:
        _err(str(exc))
        return 1
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        counts = {
            "operators": conn.execute("SELECT count(*) FROM operators").fetchone()[0],
            "examples": conn.execute("SELECT count(*) FROM examples").fetchone()[0],
            "guides": conn.execute("SELECT count(*) FROM guides").fetchone()[0],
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

    ok = integrity == "ok" and fts_ok and counts["operators"] > 0
    if json_output:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "db": str(config.db_path),
                    "integrity": integrity,
                    "fts_available": fts_ok,
                    "meta": meta,
                    "counts": counts,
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
    return 0 if ok else 1


def cmd_serve(args: argparse.Namespace) -> int:
    from halcon_mcp.server.mcp_server import serve

    return serve(_resolve_config(args))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "init": cmd_init,
        "doctor": cmd_doctor,
        "index": cmd_index,
        "serve": cmd_serve,
    }
    handler = handlers.get(args.command)
    if handler is None:  # pragma: no cover - argparse 已限制
        _err(f"未知命令: {args.command}")
        return 2
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
