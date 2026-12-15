"""安装后初始化与手动客户端接入说明（M5）。

Setup.exe 安装完成后调用本模块的一条命令完成：

1. 发现可解析且不低于 20.11 的 HALCON（显式路径 → 配置 → 环境变量 → 注册表安装信息）；
2. 写成 ``config/config.toml``（升级安装时沿用已有配置，除非显式 ``--force``）；
3. 构建并发布知识索引（M4 的版本化发布，重复执行幂等）；
4. 自检 ``PRAGMA integrity_check``、FTS5 与 meta/计数；
5. 输出 Codex CLI / Claude Code 的**手动**接入命令。

本模块**不执行**任何客户端注册命令，不写系统环境变量，不修改 HALCON 安装。
"""

from __future__ import annotations

import os
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from halcon_mcp.config import AppConfig, render_config
from halcon_mcp.discovery import (
    DiscoveryResult,
    ResourceLayout,
    discover,
    registry_candidates,
)
from halcon_mcp.knowledge.build import BuildError, BuildStats, build_index
from halcon_mcp.knowledge.publish import index_status, resolve_db_path
from halcon_mcp.knowledge.schema import (
    OPERATOR_CONTENT_REVISION,
    KnowledgeError,
    connect_readonly,
    schema_problem,
)

SERVER_NAME = "halcon"


@dataclass(frozen=True)
class ClientCommand:
    """一条需要用户**手动**执行的客户端接入命令。"""

    client: str
    command: str
    server: str = SERVER_NAME


@dataclass(frozen=True)
class SetupResult:
    ok: bool
    config_written: bool
    config_path: Path
    layout_root: Path | None = None
    halcon_version: str | None = None
    stats: BuildStats | None = None
    verify: dict[str, object] = field(default_factory=dict)
    commands: tuple[ClientCommand, ...] = ()
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def executable_path(home: Path) -> Path:
    """发行版里客户端应启动的可执行文件。

    冻结后 ``sys.executable`` 就是安装根下的 ``halcon-mcp.exe``；源码运行时
    没有这个文件，按安装布局给出目标路径，便于打印可直接照抄的命令。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return (home / "halcon-mcp.exe").resolve()


def client_commands(
    executable: Path, runtime_python: Path | None = None
) -> tuple[ClientCommand, ...]:
    """返回知识与 Runtime MCP 的接入命令（只生成文本，绝不执行）。

    冻结版服务不携带 ``mvtec-halcon``，因此可选的 Runtime 解释器会作为
    两个 MCP server 的环境变量写入客户端配置。
    """
    quoted = f'"{executable}"'
    env = (
        f' --env "HALCON_MCP_RUNTIME_PYTHON={runtime_python}"'
        if runtime_python is not None
        else ""
    )
    claude_env = (
        f' -e "HALCON_MCP_RUNTIME_PYTHON={runtime_python}"'
        if runtime_python is not None
        else ""
    )
    return (
        ClientCommand(
            "codex",
            f"codex mcp add {SERVER_NAME}{env} -- {quoted} serve",
            SERVER_NAME,
        ),
        ClientCommand(
            "claude",
            f"claude mcp add --transport stdio --scope user {SERVER_NAME}{claude_env} -- "
            f"{quoted} serve",
            SERVER_NAME,
        ),
        ClientCommand(
            "codex",
            f"codex mcp add halcon-runtime{env} -- {quoted} runtime serve",
            "halcon-runtime",
        ),
        ClientCommand(
            "claude",
            f"claude mcp add --transport stdio --scope user halcon-runtime{claude_env} -- "
            f"{quoted} runtime serve",
            "halcon-runtime",
        ),
    )


def discover_halcon(
    *,
    explicit_root: Path | None = None,
    explicit_examples: Path | None = None,
    scan_registry: bool = True,
) -> DiscoveryResult:
    """按确定性顺序发现 HALCON；``scan_registry`` 只影响「没有显式根」的情况。"""
    extra = registry_candidates() if scan_registry and explicit_root is None else []
    return discover(
        explicit_root=explicit_root,
        explicit_examples=explicit_examples,
        extra_candidates=extra,
    )


def verify_index(db_path: Path) -> dict[str, object]:
    """只读校验当前索引；返回可序列化报告（不打印、不抛 sqlite 异常）。"""
    report: dict[str, object] = {"ok": False, "db": str(db_path)}
    try:
        db_file = resolve_db_path(db_path)
        conn = connect_readonly(db_file)
    except KnowledgeError as exc:
        report["error"] = str(exc)
        return report
    try:
        report["db_file"] = str(db_file)
        report["integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        report["meta"] = meta
        revision = meta.get("operator_content_revision", "")
        report["operator_migration"] = {
            "state": "current" if revision == OPERATOR_CONTENT_REVISION else "refresh_required",
            "current_revision": revision or "missing",
            "target_revision": OPERATOR_CONTENT_REVISION,
        }
        # 旧 schema 缺 procedures 表时要在版本层面说清楚，而不是在 count(*) 上
        # 抛「no such table」——那既解释不了原因，也给不出迁移动作。
        schema_issue = schema_problem(conn)
        if schema_issue is not None:
            report["schema_error"] = schema_issue
            return report
        report["counts"] = {
            "operators": conn.execute("SELECT count(*) FROM operators").fetchone()[0],
            "examples": conn.execute("SELECT count(*) FROM examples").fetchone()[0],
            "guides": conn.execute("SELECT count(*) FROM guides").fetchone()[0],
            "procedures": conn.execute("SELECT count(*) FROM procedures").fetchone()[0],
        }
        try:
            conn.execute("SELECT count(*) FROM operator_fts").fetchone()
        except sqlite3.Error:
            report["fts_available"] = False
        else:
            report["fts_available"] = True
    except sqlite3.Error as exc:
        report["error"] = f"索引不可用: {exc}"
        return report
    finally:
        conn.close()
    status = index_status(db_path.parent)
    report["status"] = status
    integrity_mismatch = bool(
        status.get("pointer_exists") and not status.get("sha256_matches", True)
    )
    counts = report["counts"]
    assert isinstance(counts, dict)
    report["ok"] = bool(
        report.get("integrity") == "ok"
        and report.get("fts_available")
        and counts.get("operators", 0) > 0
        and not integrity_mismatch
    )
    return report


def run_setup(
    config: AppConfig,
    *,
    explicit_root: Path | None = None,
    explicit_examples: Path | None = None,
    force: bool = False,
    skip_index: bool = False,
    scan_registry: bool = True,
) -> SetupResult:
    """执行安装后初始化；任何一步失败都返回结构化结果，不抛业务异常。"""
    errors: list[str] = []
    notes: list[str] = []

    if config.config_path.is_file() and not force:
        # 升级安装：保留用户已有的 HALCON 路径配置，不再重新猜测。
        from halcon_mcp.config import load_config

        existing = load_config(config.home)
        if existing.halcon_root is None:
            # 没有可沿用的路径：退回正常发现流程并重写配置（不是静默沿用空配置）。
            notes.append(
                f"现有配置缺少 halcon.root，将重新发现并重写: {config.config_path}"
            )
        else:
            # 显式 --halcon-root 与既有配置不一致（HALCON 重装到新目录）：索引会
            # 按新根重建，若不同步重写 config.toml，后续 serve/doctor 仍读旧路径，
            # 出现「索引内容来自 A、配置指向 B」的永久错配。旧配置里的 examples
            # 也可能属于旧安装，不能作为候选沿用。
            root_changed = explicit_root is not None and not _same_path(
                Path(explicit_root).expanduser(), existing.halcon_root
            )
            discovery = discover(
                explicit_root=explicit_root or existing.halcon_root,
                explicit_examples=(
                    explicit_examples
                    if explicit_examples is not None or root_changed
                    else existing.examples_root
                ),
            )
            layout = discovery.layout
            if layout is None:
                errors.extend(discovery.errors)
                errors.append(
                    "现有 config.toml 指向的 HALCON 安装不可用；请用 --halcon-root 重新指定。"
                )
                return SetupResult(
                    ok=False,
                    config_written=False,
                    config_path=config.config_path,
                    commands=client_commands(executable_path(config.home)),
                    errors=tuple(errors),
                    notes=tuple(notes),
                )
            if root_changed:
                notes.append(f"检测到 HALCON 安装根变化，将重写配置: {config.config_path}")
                # 先写配置再建索引：写失败时直接停下，避免「索引已按新根重建、
                # 配置仍指旧根」的错配。
                if not _rewrite_config(config, layout, errors, notes):
                    return _finish(
                        config, layout, stats=None, errors=errors, notes=notes
                    )
                config_written = True
            else:
                notes.append(f"沿用现有配置: {config.config_path}")
                config_written = False
            return _finish(
                config,
                layout,
                stats=None if skip_index else _build(config, layout, errors, notes),
                errors=errors,
                notes=notes,
                config_written=config_written,
            )

    discovery = discover_halcon(
        explicit_root=explicit_root,
        explicit_examples=explicit_examples,
        scan_registry=scan_registry,
    )
    if not discovery.ok or discovery.layout is None:
        errors.extend(discovery.errors)
        errors.append(
            "未找到可用的 HALCON 20.11 或更高版本安装。请运行 "
            "`halcon-mcp setup --halcon-root <HALCON 安装根>` 手动指定路径。"
        )
        return SetupResult(
            ok=False,
            config_written=False,
            config_path=config.config_path,
            commands=client_commands(executable_path(config.home)),
            errors=tuple(errors),
            notes=tuple(discovery.searched),
        )

    layout = discovery.layout
    notes.extend(discovery.notes)
    config_written = _rewrite_config(config, layout, errors, notes)
    stats = None if skip_index else _build(config, layout, errors, notes)
    return _finish(
        config, layout, stats=stats, errors=errors, notes=notes, config_written=config_written
    )


def _same_path(left: Path, right: Path) -> bool:
    """Windows 路径大小写不敏感，同一目录的不同写法要视为相同。"""
    try:
        return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))
    except OSError:  # pragma: no cover - 仅路径无法解析时
        return os.path.normcase(str(left)) == os.path.normcase(str(right))


def _rewrite_config(
    config: AppConfig, layout: ResourceLayout, errors: list[str], notes: list[str]
) -> bool:
    """写 config.toml；失败转成结构化错误而不是抛异常。

    安装根可能不可写（受保护目录、只读介质、安装根被同名文件占用）。此时
    `setup` 必须给出可操作原因，而不是让安装器看到一个 Python 堆栈。
    """
    try:
        config.config_path.parent.mkdir(parents=True, exist_ok=True)
        config.config_path.write_text(
            render_config(
                halcon_root=layout.root,
                examples_root=layout.examples_dir,
                language=config.language,
            ),
            encoding="utf-8",
        )
    except OSError as exc:
        errors.append(
            f"无法写入配置文件 {config.config_path}: {exc}。"
            "请确认安装根可写（必要时以管理员身份重新运行）。"
        )
        return False
    return True

def _build(
    config: AppConfig, layout: ResourceLayout, errors: list[str], notes: list[str]
) -> BuildStats | None:
    try:
        stats = build_index(layout, config.db_path)
    except BuildError as exc:
        errors.append(f"建索引失败: {exc}")
        return None
    except OSError as exc:
        # 数据目录不可创建/写入（只读安装根、同名文件占位）：同样要结构化。
        errors.append(f"建索引失败（数据目录不可写）: {exc}")
        return None
    if stats.new_version:
        notes.append(f"已发布新索引版本: {stats.db_file}")
    else:
        notes.append(f"索引内容未变化，沿用当前版本: {stats.db_file}")
    for failure in stats.failed[:10]:
        notes.append(f"跳过: {failure}")
    return stats


def _finish(
    config: AppConfig,
    layout: ResourceLayout,
    *,
    stats: BuildStats | None,
    errors: list[str],
    notes: list[str],
    config_written: bool = False,
) -> SetupResult:
    verify = {} if stats is None else verify_index(config.db_path)
    if verify and not verify.get("ok"):
        errors.append(f"索引自检未通过: {verify.get('error') or verify.get('integrity')}")
    return SetupResult(
        ok=not errors,
        config_written=config_written,
        config_path=config.config_path,
        layout_root=layout.root,
        halcon_version=str(layout.version) or None,
        stats=stats,
        verify=verify,
        commands=client_commands(executable_path(config.home)),
        errors=tuple(errors),
        notes=tuple(notes),
    )


__all__ = [
    "ClientCommand",
    "SetupResult",
    "client_commands",
    "discover_halcon",
    "executable_path",
    "run_setup",
    "verify_index",
]
