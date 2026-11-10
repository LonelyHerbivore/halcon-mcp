"""Read-only DSH compatibility inspection and official Settings handoff.

The DSH 0.2.2-rc.1 launcher exposes profile/plugin management and config dumps,
but no external, revision-safe Settings mutation command. Accordingly this
adapter only inspects a *pre-existing* profile and prepares exact server entries.
It never writes a user profile or claims that an MCP connection was activated.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

PROFILE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
OFFICIAL_MANAGER = "@deepseek-ai/dsh-mcp-manager"
OFFICIAL_SETTINGS = "@deepseek-ai/dsh-settings"


def dsh_home_path(*, env: dict[str, str] | None = None) -> Path:
    values = os.environ if env is None else env
    home = Path(values.get("USERPROFILE") or Path.home())
    target = Path(values.get("DSH_HOME") or home / ".dsh")
    if not target.is_absolute():
        raise ValueError(f"DSH_HOME must be an absolute path: {target}")
    return target


def suggested_servers(executable: Path, runtime_python: Path | None) -> dict[str, dict[str, Any]]:
    """Generate native official Manager Settings entries; caller must apply them."""
    result: dict[str, dict[str, Any]] = {
        "halcon": {
            "transport": "stdio",
            "enabled": True,
            "command": str(executable),
            "args": ["serve"],
        }
    }
    if runtime_python is not None and runtime_python.is_file():
        result["halcon-runtime"] = {
            "transport": "stdio",
            "enabled": True,
            "command": str(executable),
            "args": ["runtime", "serve"],
            "env": {"HALCON_MCP_RUNTIME_PYTHON": str(runtime_python)},
        }
    return result


def _base(profile: str, home: Path) -> dict[str, Any]:
    return {
        "profile": profile,
        "dsh_home": str(home),
        "version": None,
        "manager_package_installed": False,
        "manager_mounted": False,
        "settings_mounted": False,
        "external_settings_write": False,
        "ready": False,
        "status": "unverified",
        "instructions": (
            "使用 DeepSeek Harness 官方 Settings → MCP 编辑器，分别添加 halcon 与 "
            "halcon-runtime。先确认官方 @deepseek-ai/dsh-mcp-manager 已挂载。"
            "外部安装器尚无官方受支持的 Settings 写入接口；请将"
            "安装根内 dsh-manual-servers.json 的条目逐项填入。"
        ),
        "documentation": (
            "https://github.com/deepseek-ai/deepseek-harness/blob/master/"
            "packages/mcp/mcp-manager/README.md"
        ),
    }


def inspect_dsh(
    profile: str = "web", *, home: Path | None = None, dsh_command: str | None = None
) -> dict[str, Any]:
    """Inspect DSH without writing, initializing, or booting a user profile."""
    target = home if home is not None else dsh_home_path()
    result = _base(profile, target)
    if not PROFILE_NAME.fullmatch(profile):
        result["status"] = "unsupported_profile"
        return result
    if not target.is_absolute():
        result["status"] = "invalid_home"
        return result
    command = dsh_command if dsh_command is not None else shutil.which("dsh")
    if not command:
        result["status"] = "dsh_not_installed"
        return result
    profile_dir = target / "profiles" / profile
    if not (profile_dir / "package.json").is_file():
        result["status"] = "profile_missing"
        return result
    try:
        version = subprocess.run(
            [command, "--version"], capture_output=True, text=True, timeout=10,
            check=False,
        )
        if version.returncode != 0:
            result["status"] = "version_probe_failed"
            return result
        result["version"] = version.stdout.strip()
        # Only inspect an already-existing profile. --dump-config does not boot
        # the Host; no Settings/Manager lifecycle is started by this operation.
        snapshot = subprocess.run(
            [command, "--profile", profile, "--dump-config"],
            capture_output=True, text=True, timeout=20, check=False,
            env={**os.environ, "DSH_HOME": str(target)},
        )
        if snapshot.returncode != 0:
            result["status"] = "profile_probe_failed"
            return result
    except (OSError, subprocess.TimeoutExpired):
        result["status"] = "dsh_probe_failed"
        return result

    # Never report or persist config-dump data: it can contain credentials.
    result["manager_mounted"] = bool(
        re.search(r"(?m)^\s*name:\s*['\"]?" + re.escape(OFFICIAL_MANAGER) + r"['\"]?\s*$",
                  snapshot.stdout)
    )
    result["settings_mounted"] = OFFICIAL_SETTINGS in snapshot.stdout
    package = profile_dir / "node_modules" / "@deepseek-ai" / "dsh-mcp-manager"
    bundled = (
        Path(command).parent / "node_modules" / "@deepseek-ai" / "dsh"
        / "node_modules" / "@deepseek-ai" / "dsh-mcp-manager"
    )
    result["manager_package_installed"] = (
        package.exists() or bundled.exists() or result["manager_mounted"]
    )
    if not result["manager_mounted"]:
        result["status"] = (
            "manager_not_mounted" if result["manager_package_installed"] else "manager_missing"
        )
    elif not result["settings_mounted"]:
        result["status"] = "settings_not_mounted"
    else:
        # The public CLI documents no external Settings/ConfigEditor mutation
        # entrypoint; do not simulate one by rewriting profile YAML or config.
        result["status"] = "external_settings_unavailable"
    return result


def manual_receipt(
    home: Path, runtime_python: Path | None, *,
    profile: str = "web", dsh_home: Path | None = None,
) -> dict[str, Any]:
    """Create data suitable for a receipt in the HALCON install root."""
    result = inspect_dsh(profile, home=dsh_home)
    result["servers"] = suggested_servers(home / "halcon-mcp.exe", runtime_python)
    result["runtime_status"] = (
        "ready" if "halcon-runtime" in result["servers"] else "bootstrap_missing"
    )
    result["knowledge_registration"] = "manual_required"
    result["runtime_registration"] = (
        "manual_required" if result["runtime_status"] == "ready" else "blocked_bootstrap"
    )
    result["guidance_registration"] = "pending_knowledge_verification"
    result["tool_probe"] = "unverified"
    return result


def encode_receipt(receipt: dict[str, Any]) -> bytes:
    return (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
