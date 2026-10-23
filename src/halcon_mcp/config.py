"""运行配置：安装根、HALCON 资源位置与知识库路径。

配置来源优先级（高到低）：
1. 显式构造参数（CLI `--home`）；
2. 环境变量 ``HALCON_MCP_HOME``；
3. **冻结发行版**：可执行文件所在目录（安装根，保证客户端从任意工作目录
   启动 `halcon-mcp.exe serve` 都能找到 config/ 与 data/）；
4. 源码树根（含 pyproject.toml 的最近祖先）；
5. 当前工作目录。

安装根下的布局与 docs/installer-security.md 一致：
``config/config.toml``、``data/knowledge.db`` 与运行日志目录。
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_ENV = "HALCON_MCP_HOME"
CONFIG_RELATIVE = Path("config") / "config.toml"
DB_RELATIVE = Path("data") / "knowledge.db"


def _source_root() -> Path | None:
    """源码树根：最近的含 pyproject.toml 的祖先目录。"""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return None


def frozen_home() -> Path | None:
    """冻结发行版的安装根：PyInstaller 把入口 exe 放在安装根顶层。"""
    if not getattr(sys, "frozen", False):
        return None
    executable = Path(sys.executable).resolve()
    return executable.parent


def default_home() -> Path:
    """确定默认安装根（不创建目录）。"""
    env = os.environ.get(CONFIG_ENV)
    if env:
        return Path(env).expanduser()
    frozen = frozen_home()
    if frozen is not None:
        return frozen
    source = _source_root()
    if source is not None:
        return source
    return Path.cwd()


@dataclass(frozen=True)
class AppConfig:
    """一次进程使用的配置快照。"""

    home: Path
    halcon_root: Path | None = None
    examples_root: Path | None = None
    db_path: Path = field(default_factory=lambda: Path(DB_RELATIVE))
    language: str = "en_US"
    source: str = "default"

    @property
    def config_path(self) -> Path:
        return self.home / CONFIG_RELATIVE

    def with_home(self, home: Path) -> AppConfig:
        return AppConfig(
            home=home,
            halcon_root=self.halcon_root,
            examples_root=self.examples_root,
            db_path=home / DB_RELATIVE,
            language=self.language,
            source=self.source,
        )


def _as_path(value: object) -> Path | None:
    if isinstance(value, str) and value.strip():
        return Path(value.strip()).expanduser()
    return None


def load_config(home: Path | None = None) -> AppConfig:
    """读取配置；文件不存在时返回仅含默认路径的配置，不抛异常。"""
    base = (home or default_home()).expanduser()
    config_file = base / CONFIG_RELATIVE
    halcon_root: Path | None = None
    examples_root: Path | None = None
    language = "en_US"
    source = "default"
    if config_file.is_file():
        try:
            raw = tomllib.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            raw = {}
        halcon = raw.get("halcon")
        if isinstance(halcon, dict):
            halcon_root = _as_path(halcon.get("root"))
            examples_root = _as_path(halcon.get("examples"))
            lang = halcon.get("language")
            if isinstance(lang, str) and lang.strip():
                language = lang.strip()
        source = str(config_file)
    return AppConfig(
        home=base,
        halcon_root=halcon_root,
        examples_root=examples_root,
        db_path=base / DB_RELATIVE,
        language=language,
        source=source,
    )


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_config(
    *, halcon_root: Path, examples_root: Path | None, language: str = "en_US"
) -> str:
    """生成 config.toml 文本（仅含官方资源位置，不含开发机固定盘符）。"""
    lines = [
        "# HALCON Knowledge MCP 配置（由 `halcon-mcp init` 生成）",
        "# 修改后需以管理员身份重新执行 `halcon-mcp index update`。",
        "[halcon]",
        f"root = {_toml_quote(str(halcon_root))}",
    ]
    if examples_root is not None:
        lines.append(f"examples = {_toml_quote(str(examples_root))}")
    lines.append(f"language = {_toml_quote(language)}")
    return "\n".join(lines) + "\n"
