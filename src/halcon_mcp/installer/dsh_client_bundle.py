"""DSH 0.2.x integration through the published official MCP client.

The upstream MCP Manager package is not published for DSH 0.2.2-rc.1.
Use a standard DSH plugin bundle, installed and removed by the official CLI.
Never write DSH's profile manifest or YAML directly.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Any

from halcon_mcp.guidance import guidance_path, update_guidance
from halcon_mcp.installer.dsh import PROFILE_NAME, dsh_home_path, suggested_servers
from halcon_mcp.installer.lifecycle import (
    LifecycleError,
    _norm,
    _owners_path,
    _read_file,
    _read_owners,
    _replace,
)

BUNDLE_NAME = "halcon-mcp-dsh-bundle"
BUNDLE_RELATIVE = Path("dsh") / "halcon-mcp-bundle"
def _bundle_for_profile(install: Path, profile: str) -> Path:
    # Keep the old web bundle location compatible with existing installations.
    return install / (BUNDLE_RELATIVE if profile == "web" else Path("dsh") / f"halcon-mcp-{profile}-bundle")


def _desktop_cli(command: str) -> bool:
    # Desktop installations may use either "DeepSeek Harness" or
    # "DeepSeekHarness" under any drive and parent directory.
    from pathlib import PureWindowsPath

    path = PureWindowsPath(command)
    parts = [piece.casefold().replace(" ", "") for piece in path.parts]
    return path.is_absolute() and parts[-6:] == [
        "deepseekharness", "resources", "runtime", "cli", "bin", "dsh.cmd",
    ]

NAME_PATTERN = re.compile(r"(?m)^\s*serverName:\s*['\"]?(halcon(?:-runtime)?)['\"]?\s*$")
VERSION_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.+-]+)?$")
MIN_DSH_VERSION = (0, 2, 0)


def _cli(command: str, home: Path, args: list[str], timeout: int = 120) -> str:
    try:
        completed = subprocess.run(
            [command, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
            timeout=timeout, env={**os.environ, "DSH_HOME": str(home)},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LifecycleError(f"DSH CLI 执行失败: {type(exc).__name__}") from exc
    if completed.returncode:
        # Third-party plugin output may contain credentials; never save it.
        raise LifecycleError(f"DSH CLI {args[0]} 退出码 {completed.returncode}")
    return completed.stdout


def _profile_dir(home: Path, profile: str) -> Path:
    if not PROFILE_NAME.fullmatch(profile) or not home.is_absolute():
        raise LifecycleError("DSH Home 或 Profile 非法")
    directory = home / "profiles" / profile
    if not (directory / "package.json").is_file():
        raise LifecycleError(f"DSH Profile 不存在: {directory}")
    return directory


def _manifest(directory: Path) -> dict[str, Any]:
    raw = _read_file(directory / "package.json")
    result = json.loads(raw.decode("utf-8-sig")) if raw else None
    if not isinstance(result, dict) or not isinstance(result.get("dependencies", {}), dict):
        raise LifecycleError("DSH Profile package.json 无效")
    return result


def _our_link(directory: Path, bundle: Path) -> bool:
    data = _manifest(directory)
    linked = data.get("dependencies", {}).get(BUNDLE_NAME)
    bundles = data.get("dsh", {}).get("profile", {}).get("bundles", [])
    return (
        isinstance(linked, str) and linked.startswith("link:")
        and _norm(linked[5:]) == _norm(bundle)
        and isinstance(bundles, list) and BUNDLE_NAME in bundles
    )


def _package_bytes() -> bytes:
    return (json.dumps({
        "name": BUNDLE_NAME, "version": "0.1.0", "private": True,
        "type": "module", "engines": {"dsh": ">=0.2.0-rc.1"},
        "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
    }, indent=2) + "\n").encode("utf-8")


def _patch_bytes(servers: dict[str, dict[str, Any]]) -> bytes:
    lines = ["- insert:"]
    for name, row_id in (("halcon", "halcon-mcp-knowledge"),
                         ("halcon-runtime", "halcon-mcp-runtime")):
        if name not in servers:
            continue
        entry = servers[name]
        lines.extend([
            f"    - id: {row_id}",
            "      name: '@deepseek-ai/dsh-mcp-client'",
            "      config:",
            f"        serverName: {name}",
            "        transport: stdio",
            "        command: " + json.dumps(entry["command"], ensure_ascii=False),
            "        args: " + json.dumps(entry["args"]),
        ])
        if "env" in entry:
            lines.extend([
                "        env:",
                "          HALCON_MCP_RUNTIME_PYTHON: "
                + json.dumps(entry["env"]["HALCON_MCP_RUNTIME_PYTHON"], ensure_ascii=False),
            ])
    return ("\n".join(lines) + "\n").encode("utf-8")


def _names(dump: str) -> dict[str, int]:
    matched = NAME_PATTERN.findall(dump)
    return {name: matched.count(name) for name in ("halcon", "halcon-runtime")}


def _ownership_key(home: Path, profile: str) -> str:
    return f"dsh:{_norm(home)}:{profile.lower()}"




CLIENT_PACKAGE = "@deepseek-ai/dsh-mcp-client"


def _ensure_official_client(
    command: str, home: Path, directory: Path, profile: str, version: str,
) -> str:
    """Install the exact host-version official client before linking a bundle.

    DSH's npm dist-tag may lag the host; never rely on unpinned `latest`.
    Keep the official dependency when HALCON's own bundle is removed.
    """
    dependency = _manifest(directory)["dependencies"].get(CLIENT_PACKAGE)
    if dependency is not None and dependency != version:
        raise LifecycleError(
            f"DSH 官方 MCP Client 版本冲突: {dependency}，宿主版本为 {version}"
        )
    package_path = (
        directory / "node_modules" / "@deepseek-ai" / "dsh-mcp-client" / "package.json"
    )
    package = _read_file(package_path)
    if package is not None:
        try:
            installed = json.loads(package.decode("utf-8-sig"))
        except (ValueError, UnicodeError) as exc:
            raise LifecycleError("官方 MCP Client 安装元数据损坏，拒绝覆盖") from exc
        if (not isinstance(installed, dict) or installed.get("name") != CLIENT_PACKAGE
                or installed.get("version") != version):
            raise LifecycleError("官方 MCP Client 已安装但版本冲突，拒绝覆盖")
        if dependency == version:
            return "reused"
    try:
        _cli(command, home, [
            "plugin", "--profile", profile, "add", f"{CLIENT_PACKAGE}@{version}",
        ])
    except LifecycleError as exc:
        raise LifecycleError(
            f"官方 MCP Client 安装失败（版本 {version}）；"
            "检查 DSH 的 npm 源/网络并重试"
        ) from exc
    dependency = _manifest(directory)["dependencies"].get(CLIENT_PACKAGE)
    package = _read_file(package_path)
    try:
        actual = json.loads(package.decode("utf-8-sig")) if package else {}
    except (ValueError, UnicodeError) as exc:
        raise LifecycleError("官方 MCP Client 安装后元数据无效") from exc
    if (dependency != version or not isinstance(actual, dict)
            or actual.get("name") != CLIENT_PACKAGE or actual.get("version") != version):
        raise LifecycleError("官方 MCP Client CLI 返回成功但版本未就绪")
    return "installed"

def _desktop_registry_roots() -> list[Path]:
    """Discover per-user or machine-wide Desktop installation directories."""
    if os.name != "nt":
        return []
    import winreg

    roots: list[Path] = []
    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view) as parent:
                    index = 0
                    while True:
                        try:
                            name = winreg.EnumKey(parent, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(parent, name) as entry:
                                display = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                                if not display.casefold().replace(" ", "").startswith("deepseekharness"):
                                    continue
                                for field in ("InstallLocation", "DisplayIcon"):
                                    try:
                                        value = str(winreg.QueryValueEx(entry, field)[0]).strip()
                                    except OSError:
                                        continue
                                    if field == "DisplayIcon":
                                        value = value.rsplit(",", 1)[0].strip('"')
                                        roots.append(Path(value).parent)
                                    else:
                                        roots.append(Path(value.strip('"')))
                        except OSError:
                            continue
            except OSError:
                continue
    return roots


def _find_desktop_cli() -> str | None:
    roots: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.extend([
            Path(local) / "Programs" / name
            for name in ("DeepSeek Harness", "DeepSeekHarness")
        ])
    roots.extend(_desktop_registry_roots())
    for root in roots:
        candidate = root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
        if candidate.is_file() and _desktop_cli(str(candidate)):
            return str(candidate)
    return None


def sync_dsh(
    install: Path, runtime_python: Path | None, *,
    profile: str = "web", dsh_home: Path | None = None, dsh_command: str | None = None,
) -> dict[str, Any]:
    home = dsh_home if dsh_home is not None else dsh_home_path()
    directory = _profile_dir(home, profile)
    command = (dsh_command if dsh_command is not None else
               (_find_desktop_cli() or shutil.which("dsh") if profile == "desktop"
                else shutil.which("dsh") or _find_desktop_cli()))
    if profile == "desktop" and (not command or not _desktop_cli(command)):
        raise LifecycleError("Desktop Profile 必须由桌面端内置 dsh.cmd 管理")
    if not command:
        raise LifecycleError("未找到 DSH CLI")
    version = _cli(command, home, ["--version"], timeout=10).strip()
    match = VERSION_PATTERN.fullmatch(version)
    if match is None or tuple(int(match.group(i)) for i in (1, 2, 3)) < MIN_DSH_VERSION:
        raise LifecycleError(f"DSH 版本过低或无效，要求 0.2.0 及以上；当前: {version}")
    exe = install / "halcon-mcp.exe"
    if not exe.is_file():
        raise LifecycleError(f"HALCON MCP 不存在: {exe}")
    if runtime_python is not None and not runtime_python.is_file():
        raise LifecycleError(f"Runtime Python 未就绪: {runtime_python}")

    bundle = _bundle_for_profile(install, profile)
    owners = _read_owners(install, exe)
    key = _ownership_key(home, profile)
    prior = owners["clients"].get(key)
    if prior and prior.get("removal_pending"):
        raise LifecycleError("DSH 卸载仍未完成，请先执行 dsh-remove 清理")
    if prior and (prior.get("bundle") != str(bundle)
                  or prior.get("profile") != profile
                  or prior.get("dsh_home") != str(home)):
        raise LifecycleError("DSH 既有归属与当前 Profile 不一致")
    if prior:
        # An installation owns only the exact bytes it installed. Never replace
        # a user-modified linked bundle while its profile still references it.
        source_patch = _read_file(bundle / "cordis.patch.yml")
        source_package = _read_file(bundle / "package.json")
        if (source_patch is None or source_package is None
                or hashlib.sha256(source_patch).hexdigest() != prior.get("patch_sha256")
                or hashlib.sha256(source_package).hexdigest() != prior.get("package_sha256")):
            raise LifecycleError("受管 DSH Bundle 已被修改，拒绝升级覆盖")
    installed = _manifest(directory).get("dependencies", {}).get(BUNDLE_NAME)
    if installed and not _our_link(directory, bundle):
        raise LifecycleError("同名 Bundle 已被第三方占用")
    if installed and not prior:
        raise LifecycleError("发现无安装归属的同名 Bundle，拒绝接管")

    if profile == "desktop":
        # The Desktop dispatcher refuses config-dump. Check the user-owned
        # profile and home patch before writing; the mounted bundle is checked
        # against the official CLI-managed manifest afterwards.
        external_patches = [home / "cordis.patch.yml", directory / "cordis.patch.yml"]
        if not installed and any(any(_names((data or b"").decode("utf-8-sig")).values())
                                 for data in (_read_file(path) for path in external_patches)):
            raise LifecycleError("Desktop Profile 已有同名 MCP Server，拒绝接管")
    else:
        before_names = _names(_cli(command, home, [
            "--profile", profile, "--dump-config",
        ], timeout=25))
        if not installed and any(before_names.values()):
            raise LifecycleError(f"DSH 已有同名 MCP Server: {before_names}")
        if installed and (before_names["halcon"] != 1 or before_names["halcon-runtime"] > 1):
            raise LifecycleError("DSH 已有的 MCP Server 与安装归属不符")

    client_status = _ensure_official_client(command, home, directory, profile, version)
    servers = suggested_servers(exe, runtime_python)
    bundle_package = bundle / "package.json"
    bundle_patch = bundle / "cordis.patch.yml"
    if not prior and (bundle_package.exists() or bundle_patch.exists()):
        raise LifecycleError("Bundle 文件已存在但没有归属记录")
    bundle.mkdir(parents=True, exist_ok=True)
    old_package = _read_file(bundle_package)
    old_patch = _read_file(bundle_patch)
    patch = _patch_bytes(servers)
    owner_saved = False
    try:
        _replace(bundle_package, old_package, _package_bytes())
        _replace(bundle_patch, old_patch, patch)
        _cli(command, home, ["plugin", "--profile", profile, "add", str(bundle)])
        if not _our_link(directory, bundle):
            raise LifecycleError("DSH CLI 未把 Bundle 挂载到目标 Profile")
        if profile != "desktop":
            dump = _cli(command, home, ["--profile", profile, "--dump-config"], timeout=25)
            names = _names(dump)
            if names != {name: int(name in servers) for name in names}:
                raise LifecycleError(f"DSH 服务器配置验证失败: {names}")
            if "halcon-mcp-knowledge" not in dump:
                raise LifecycleError("知识 MCP 插件行未挂载")
            if "halcon-runtime" in servers and "halcon-mcp-runtime" not in dump:
                raise LifecycleError("Runtime MCP 插件行未挂载")

        guide = guidance_path("dsh", env={"DSH_HOME": str(home)})
        owners["clients"][key] = {
            "profile": profile, "dsh_home": str(home),
            "bundle": str(bundle), "guidance": str(guide),
            "patch_sha256": hashlib.sha256(patch).hexdigest(),
            "package_sha256": hashlib.sha256(_package_bytes()).hexdigest(),
            "strategy": "official-dsh-mcp-client-bundle",
        }
        owner_path = _owners_path(install)
        raw = _read_file(owner_path)
        _replace(owner_path, raw, (json.dumps(
            owners, ensure_ascii=False, indent=2,
        ) + "\n").encode("utf-8"))
        owner_saved = True
    except Exception as error:
        # Do not remove the source of a still-linked Bundle after a partial
        # pnpm failure. It is needed for DSH Host startup and manual recovery.
        safe_to_restore = bool(installed)
        if not owner_saved and not installed:
            try:
                if _our_link(directory, bundle):
                    with suppress(LifecycleError):
                        _cli(command, home, ["plugin", "--profile", profile, "remove", BUNDLE_NAME])
                safe_to_restore = not _our_link(directory, bundle)
            except (OSError, ValueError, KeyError):
                safe_to_restore = False
        if not owner_saved:
            if not safe_to_restore:
                raise LifecycleError(
                    "DSH 自动回滚未确认：受管 Bundle 仍被 Profile 引用；"
                    "保留安装根中的源文件以供人工恢复"
                ) from error
            for path, old in ((bundle_patch, old_patch), (bundle_package, old_package)):
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    _replace(path, _read_file(path), old)
        raise

    # Guidance is a separate phase: registration remains owned if guidance fails.
    result: dict[str, Any] = {
        "status": "configured", "profile": profile, "version": version,
        "strategy": "official-dsh-mcp-client-bundle",
        "client": client_status, "client_version": version,
        "knowledge": "configured",
        "runtime": "configured" if "halcon-runtime" in servers else "bootstrap_missing",
        "tool_probe": "desktop_restart_required" if profile == "desktop" else "host_reload_required",
        "bundle": str(bundle),
    }
    try:
        result["guidance"] = update_guidance(guide).status
    except (OSError, ValueError) as exc:
        result["status"] = "guidance_failed"
        result["guidance"] = type(exc).__name__
    return result


def remove_dsh(install: Path, *, dsh_command: str | None = None) -> dict[str, Any]:
    owners = _read_owners(install, install / "halcon-mcp.exe")
    keys = [name for name in owners["clients"] if name.startswith("dsh:")]
    if not keys:
        return {"status": "untracked"}
    command = dsh_command if dsh_command is not None else shutil.which("dsh") or _find_desktop_cli()
    if not command:
        raise LifecycleError("未找到 DSH CLI，无法清理受管 Bundle")
    results: list[dict[str, str]] = []
    for key in keys:
        owner = owners["clients"][key]
        home = Path(owner["dsh_home"])
        profile = owner["profile"]
        current_command = ((_find_desktop_cli() or command)
                           if profile == "desktop" and dsh_command is None else command)
        if not current_command or (profile == "desktop" and not _desktop_cli(current_command)):
            raise LifecycleError(f"缺少 {profile} 可用的官方 DSH CLI")
        bundle = Path(owner["bundle"])
        directory = _profile_dir(home, profile)
        linked = _our_link(directory, bundle)
        pending = owner.get("removal_pending") is True
        if not linked:
            if not pending:
                raise LifecycleError("Profile Bundle 链接已被替换，拒绝删除")
            # A retry after CLI removal is valid only if the bundle is absent.
            # A foreign replacement must not be treated as successful removal.
            manifest = _manifest(directory)
            dependency = manifest.get("dependencies", {}).get(BUNDLE_NAME)
            bundles = manifest.get("dsh", {}).get("profile", {}).get("bundles", [])
            if dependency is not None or BUNDLE_NAME in bundles:
                raise LifecycleError("DSH 卸载重试时 Bundle 被替换，拒绝清理")
        patch = _read_file(bundle / "cordis.patch.yml")
        package = _read_file(bundle / "package.json")
        if (patch is None or package is None
                or hashlib.sha256(patch).hexdigest() != owner.get("patch_sha256")
                or hashlib.sha256(package).hexdigest() != owner.get("package_sha256")):
            raise LifecycleError("受管 Bundle 已被修改，拒绝卸载")
        owner_path = _owners_path(install)
        if linked:
            # Persist the intent before the external CLI mutation. If the CLI
            # succeeds but guidance cleanup fails, retry can resume safely.
            if not pending:
                raw = _read_file(owner_path)
                owner["removal_pending"] = True
                _replace(owner_path, raw, (json.dumps(
                    owners, ensure_ascii=False, indent=2,
                ) + "\n").encode("utf-8"))
            _cli(current_command, home, ["plugin", "--profile", profile, "remove", BUNDLE_NAME])
            if _our_link(directory, bundle):
                raise LifecycleError("DSH CLI 返回成功但 Bundle 未被移除")
        # Guidance is shared across Profiles in the same DSH Home.
        still_own_home = any(
            other != key and other.startswith("dsh:") and
            value.get("dsh_home") == str(home)
            for other, value in owners["clients"].items()
        )
        guidance_status = "shared_preserved" if still_own_home else update_guidance(
            Path(owner["guidance"]), "remove"
        ).status
        del owners["clients"][key]
        raw = _read_file(owner_path)
        _replace(owner_path, raw, (json.dumps(
            owners, ensure_ascii=False, indent=2,
        ) + "\n").encode("utf-8"))
        results.append({"profile": profile, "bundle": "removed", "guidance": guidance_status})
        # Only generated files are ours; preserve any user-added Bundle content.
        for leaf in ("cordis.patch.yml", "package.json"):
            (bundle / leaf).unlink(missing_ok=True)
        with suppress(OSError):
            bundle.rmdir()
        with suppress(OSError):
            bundle.parent.rmdir()
    return {"status": "removed", "results": results}