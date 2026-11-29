"""Installer-owned Agent registrations and uninstall process preflight.

Every mutation is scoped to a verified executable path; CLI overrides or foreign
same-name entries are never deleted. The installer records original-user config
locations under the installation root so an elevated uninstaller can reach them.
"""

from __future__ import annotations

import json
import ntpath
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

OWNERS_FILE = Path("config") / "installer-agent-owners.json"
NAMES = ("halcon", "halcon-runtime", "halcon-e", "halcon-runtime-e")
TABLE = re.compile(r"(?m)^[ \t]*\[([^\]\r\n]+)\][ \t]*(?:\#[^\r\n]*)?(?:\r?\n|$)")


class LifecycleError(RuntimeError):
    """An incomplete or unsafe registration or process operation."""


def _norm(path: str | Path) -> str:
    value = str(path).strip().strip('"')
    if not ntpath.isabs(value):
        return ""
    return ntpath.normcase(ntpath.normpath(value.replace("/", "\\")))


def _args_for(name: str) -> list[str]:
    return ["runtime", "serve"] if name.startswith("halcon-runtime") else ["serve"]


def _owned(entry: object, name: str, exe: Path) -> bool:
    if not isinstance(entry, dict):
        return False
    return _norm(str(entry.get("command", ""))) == _norm(exe) and entry.get("args") == _args_for(
        name
    )


def _config_path(client: str) -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    if client == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home) / ".claude.json"
    if client == "codex":
        return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml"
    if client == "antigravity":
        return home / ".gemini" / "config" / "mcp_config.json"
    raise LifecycleError(f"不支持的客户端: {client}")


def _read_file(path: Path) -> bytes | None:
    if path.is_symlink() or path.parent.is_symlink():
        raise LifecycleError(f"拒绝修改符号链接: {path}")
    if not path.exists():
        return None
    if not path.is_file():
        raise LifecycleError(f"配置文件类型异常: {path}")
    return path.read_bytes()


def _replace(path: Path, old: bytes | None, new: bytes) -> bool:
    if old == new:
        return False
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise LifecycleError(f"配置路径为符号链接: {path}")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.halcon-mcp-", dir=path.parent)
    try:
        if old is not None:
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if _read_file(path) != old:
            raise LifecycleError(f"配置文件在操作过程中被修改: {path}")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True


def _json_config(raw: bytes | None) -> dict[str, Any]:
    data = json.loads(raw.decode("utf-8-sig")) if raw else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("mcpServers", {}), dict):
        raise LifecycleError("JSON 配置 mcpServers 结构异常")
    return data


def _json_dump(data: dict[str, Any], raw: bytes | None) -> bytes:
    # Preserve BOM/line endings when possible; JSON syntax keys and values remain intact.
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if raw and b"\r\n" in raw:
        text = text.replace("\n", "\r\n")
    prefix = b"\xef\xbb\xbf" if raw and raw.startswith(b"\xef\xbb\xbf") else b""
    return prefix + text.encode("utf-8")


def _sections(source: str) -> list[tuple[str, int, int]]:
    headings = list(TABLE.finditer(source))
    return [
        (
            m.group(1).strip(),
            m.start(),
            headings[i + 1].start() if i + 1 < len(headings) else len(source),
        )
        for i, m in enumerate(headings)
    ]


def _toml_entries(raw: bytes | None) -> tuple[str, dict[str, Any]]:
    source = raw.decode("utf-8-sig") if raw else ""
    data = tomllib.loads(source)
    servers = data.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise LifecycleError("Codex 配置 mcp_servers 结构异常")
    return source, servers


def _remove_tables(source: str, names: set[str]) -> str:
    sections = _sections(source)
    # Inline table forms are not rewritten: callers verify heading availability.
    for _, start, end in reversed(sections):
        heading = source[start:end].splitlines()[0].strip()
        key = heading.split("]", 1)[0].lstrip("[").strip()
        if any(
            key == f"mcp_servers.{name}" or key.startswith(f"mcp_servers.{name}.") for name in names
        ):
            source = source[:start] + source[end:]
    return source


def _codex_block(name: str, exe: Path, worker: Path) -> str:
    command = json.dumps(str(exe), ensure_ascii=False)
    args = ", ".join(json.dumps(x) for x in _args_for(name))
    return (
        f"[mcp_servers.{name}]\n"
        f"command = {command}\n"
        f"args = [{args}]\n\n"
        f"[mcp_servers.{name}.env]\n"
        f"HALCON_MCP_RUNTIME_PYTHON = {json.dumps(str(worker), ensure_ascii=False)}\n"
    )


def _edit_claude(path: Path, exe: Path, worker: Path | None) -> dict[str, str]:
    old = _read_file(path)
    if old is None and worker is None:
        return {n: "missing" for n in NAMES}
    data = _json_config(old)
    servers = data["mcpServers"]
    statuses: dict[str, str] = {}
    names = NAMES[:2] if worker is not None else NAMES
    for name in names:
        existing = servers.get(name)
        if existing is not None and not _owned(existing, name, exe):
            statuses[name] = "foreign"
            continue
        if worker is None:
            if existing is not None:
                del servers[name]
                statuses[name] = "removed"
            else:
                statuses[name] = "missing"
        else:
            wanted = {
                "type": "stdio",
                "command": str(exe),
                "args": _args_for(name),
                "env": {"HALCON_MCP_RUNTIME_PYTHON": str(worker)},
            }
            if existing is not None:
                wanted["env"] = {
                    **(existing.get("env", {}) if isinstance(existing.get("env"), dict) else {}),
                    "HALCON_MCP_RUNTIME_PYTHON": str(worker),
                }
                for key, value in existing.items():
                    if key not in wanted:
                        wanted[key] = value
            statuses[name] = (
                "unchanged" if wanted == existing else ("updated" if existing else "created")
            )
            servers[name] = wanted
    if worker is not None and any(s == "foreign" for s in statuses.values()):
        raise LifecycleError(f"Claude Code 存在其他项目的同名 MCP，拒绝覆盖: {statuses}")
    if any(s in {"removed", "updated", "created"} for s in statuses.values()):
        _replace(path, old, _json_dump(data, old))
    return statuses


def _edit_codex(path: Path, exe: Path, worker: Path | None) -> dict[str, str]:
    old = _read_file(path)
    if old is None and worker is None:
        return {n: "missing" for n in NAMES}
    source, servers = _toml_entries(old)
    source = source.replace("\r\n", "\n")
    statuses: dict[str, str] = {}
    names = NAMES[:2] if worker is not None else NAMES
    for name in names:
        existing = servers.get(name)
        if existing is not None and not _owned(existing, name, exe):
            statuses[name] = "foreign"
            continue
        if existing is not None and not any(
            section[0] == f"mcp_servers.{name}" for section in _sections(source)
        ):
            raise LifecycleError(f"Codex MCP 使用无法安全改写的内联表: {name}")
        if worker is None:
            statuses[name] = "removed" if existing is not None else "missing"
        else:
            wanted = {
                "command": str(exe),
                "args": _args_for(name),
                "env": {"HALCON_MCP_RUNTIME_PYTHON": str(worker)},
            }
            statuses[name] = (
                "unchanged" if wanted == existing else ("updated" if existing else "created")
            )
    if worker is not None and any(s == "foreign" for s in statuses.values()):
        raise LifecycleError(f"Codex 存在其他项目的同名 MCP，拒绝覆盖: {statuses}")
    changed = {
        name for name, status in statuses.items() if status in ("created", "updated", "removed")
    }
    if changed:
        updated = _remove_tables(source, {name for name in changed if name in servers})
        if worker is not None:
            blocks = "\n\n".join(_codex_block(n, exe, worker) for n in names if n in changed)
            updated = updated.rstrip() + "\n\n" + blocks + "\n"
        if old and b"\r\n" in old:
            updated = updated.replace("\n", "\r\n")
        prefix = b"\xef\xbb\xbf" if old and old.startswith(b"\xef\xbb\xbf") else b""
        _replace(path, old, prefix + updated.encode("utf-8"))
        # Fail-closed if TOML parser rejects a newly rendered file.
        _toml_entries(path.read_bytes())
    return statuses


def _owners_path(home: Path) -> Path:
    return home / OWNERS_FILE


def _read_owners(home: Path, exe: Path) -> dict[str, Any]:
    raw = _read_file(_owners_path(home))
    if raw is None:
        return {"schema": 1, "exe": str(exe), "clients": {}}
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise LifecycleError("Agent 注册归属记录必须为 JSON 对象")
    if data.get("schema") != 1 or _norm(data.get("exe", "")) != _norm(exe):
        raise LifecycleError("Agent 注册归属记录与当前安装根不匹配")
    if not isinstance(data.get("clients"), dict):
        raise LifecycleError("Agent 注册归属记录格式错误")
    return data


def _antigravity_edit(
    path: Path, exe: Path, worker: Path | None, *, remove: bool = False
) -> tuple[dict[str, str], bytes | None, bytes | None]:
    """Plan only; the caller owns the CAS update and rollback."""
    old = _read_file(path)
    data = _json_config(old)
    servers = data["mcpServers"]
    statuses: dict[str, str] = {}
    for name in NAMES[:2]:
        present = name in servers
        existing = servers.get(name)
        if present and not _owned(existing, name, exe):
            statuses[name] = "foreign"
            continue
        if remove:
            statuses[name] = "removed" if present else "missing"
            if present:
                del servers[name]
            continue
        if name == "halcon-runtime" and worker is None:
            statuses[name] = "preserved" if present else "runtime_unavailable"
            continue
        wanted = dict(existing) if present else {}
        wanted.update(command=str(exe), args=_args_for(name))
        if name == "halcon-runtime":
            env = wanted.get("env", {})
            if not isinstance(env, dict):
                raise LifecycleError(f"Antigravity MCP env 结构异常: {name}")
            wanted["env"] = {**env, "HALCON_MCP_RUNTIME_PYTHON": str(worker)}
        statuses[name] = (
            "unchanged" if wanted == existing else ("updated" if present else "created")
        )
        servers[name] = wanted
    if not remove and "foreign" in statuses.values():
        raise LifecycleError(f"Antigravity 存在其他项目的同名 MCP，拒绝覆盖: {statuses}")
    changed = any(s in {"removed", "updated", "created"} for s in statuses.values())
    return statuses, old, _json_dump(data, old) if changed else old


def inspect_antigravity() -> dict[str, Any]:
    """Detect native App or CLI without launching a host or editing a profile."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    gemini = home / ".gemini"
    shared = gemini / "config" / "mcp_config.json"
    legacy = gemini / "antigravity" / "mcp_config.json"
    migrated = gemini / "config" / ".migrated"
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    cli = shutil.which("agy.exe") or shutil.which("agy")
    if not cli:
        candidate = local / "agy" / "bin" / "agy.exe"
        if candidate.is_file():
            cli = str(candidate)
    app_paths = [
        local / "Programs" / "Antigravity" / "Antigravity.exe",
        local / "Programs" / "Google Antigravity" / "Antigravity.exe",
        local / "Antigravity" / "Antigravity.exe",
    ]
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(key):
            app_paths.extend(
                Path(os.environ[key]) / name / "Antigravity.exe"
                for name in ("Antigravity", "Google Antigravity")
            )
    app = any(p.is_file() for p in app_paths)
    if os.name == "nt":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(
                        hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                        0, winreg.KEY_READ | view,
                    ) as root:
                        for i in range(winreg.QueryInfoKey(root)[0]):
                            try:
                                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as sub:
                                    name = str(winreg.QueryValueEx(sub, "DisplayName")[0]).lower()
                                    if "antigravity" in name and "cli" not in name:
                                        app = True
                            except OSError:
                                continue
                except OSError:
                    continue
    version = ""
    cli_mcp = False
    if cli:
        try:
            kwargs = {"capture_output": True, "text": True, "timeout": 8,
                      "encoding": "utf-8", "errors": "replace"}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            v = subprocess.run([cli, "--version"], **kwargs)
            h = subprocess.run([cli, "mcp", "--help"], **kwargs)
            version = (v.stdout or v.stderr).strip()[:200]
            help_text = h.stdout + h.stderr
            cli_mcp = v.returncode == 0 and h.returncode == 0 and all(
                re.search(r"\b" + name + r"\b", help_text)
                for name in ("add", "remove", "list")
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    ambiguous = legacy.is_file() and not shared.is_file() and not migrated.is_file()
    supported = (app or cli_mcp) and not ambiguous
    reason = (
        "存在旧版独立配置，无法确认新版共享配置生效；请按客户端实际配置手动接入"
        if ambiguous else
        "未检测到 Antigravity 桌面端或支持原生 MCP 的 CLI"
        if not supported else ""
    )
    return {
        "app": app, "cli": bool(cli), "cli_version": version, "cli_mcp": cli_mcp,
        "supported": supported, "reason": reason, "config": str(shared),
        "legacy_config": legacy.is_file(),
    }


def _sync_antigravity(home: Path, worker: Path | None) -> dict[str, Any]:
    from halcon_mcp.guidance import guidance_path

    probe = inspect_antigravity()
    if not probe["supported"]:
        raise LifecycleError(str(probe["reason"]))
    exe = home / "halcon-mcp.exe"
    path = _config_path("antigravity").absolute()
    owners = _read_owners(home, exe)
    prior = owners["clients"].get("antigravity")
    if prior and _norm(prior.get("config", "")) != _norm(path):
        raise LifecycleError("既有 Antigravity 注册属于另一用户配置目录")
    if worker is not None and not worker.is_file():
        raise LifecycleError(f"Runtime Python 未就绪: {worker}")
    owners["clients"]["antigravity"] = {
        "config": str(path), "guidance": str(guidance_path("antigravity")),
    }
    record_path = _owners_path(home)
    prior_raw = _read_file(record_path)
    statuses, old, new = _antigravity_edit(path, exe, worker)
    if new is not None and new != old:
        _replace(path, old, new)
    try:
        _replace(record_path, prior_raw, _json_dump(owners, prior_raw))
    except (OSError, LifecycleError):
        if new != old:
            if _read_file(path) != new:
                raise LifecycleError("Antigravity 配置并发修改，无法安全回滚归属记录")
            if old is None:
                path.unlink()
            else:
                _replace(path, new, old)
        raise
    return {"client": "antigravity", "config": str(path), "results": statuses,
            "runtime": "ready" if worker is not None else "unavailable"}


def antigravity_tracked(home: Path) -> bool:
    return "antigravity" in _read_owners(home, home / "halcon-mcp.exe")["clients"]


def sync_client(client: str, home: Path, worker: Path | None) -> dict[str, Any]:
    if client == "antigravity":
        return _sync_antigravity(home, worker)
    if worker is None:
        raise LifecycleError("Runtime Python 未就绪")
    exe = home / "halcon-mcp.exe"
    path = _config_path(client).absolute()
    owners = _read_owners(home, exe)
    prior = owners["clients"].get(client)
    if prior and _norm(prior.get("config", "")) != _norm(path):
        raise LifecycleError(f"既有注册属于另一用户配置目录: {prior}")
    if not worker.is_file():
        raise LifecycleError(f"Runtime Python 未就绪: {worker}")
    from halcon_mcp.guidance import guidance_path

    owners["clients"][client] = {"config": str(path), "guidance": str(guidance_path(client))}
    record_path = _owners_path(home)
    prior_raw = _read_file(record_path)
    previous_config = _read_file(path)
    statuses = (_edit_claude if client == "claude" else _edit_codex)(path, exe, worker)
    try:
        # Record the original-user config location for elevated uninstall.
        _replace(record_path, prior_raw, _json_dump(owners, prior_raw))
    except (OSError, LifecycleError):
        # Atomic, CAS-guarded rollback if the installation-root manifest is unwritable.
        current = _read_file(path)
        if previous_config is None:
            if current is not None:
                path.unlink()
        elif current != previous_config:
            _replace(path, current, previous_config)
        raise
    return {"client": client, "config": str(path), "results": statuses}


def remove_client(client: str, home: Path) -> dict[str, Any]:
    exe = home / "halcon-mcp.exe"
    owners = _read_owners(home, exe)
    tracked = owners["clients"].get(client)
    if not tracked:
        return {"client": client, "status": "untracked"}
    path = Path(tracked["config"])
    if not path.is_absolute():
        raise LifecycleError(f"归属配置路径不是绝对路径: {path}")
    if client == "antigravity":
        results, old, new = _antigravity_edit(path, exe, None, remove=True)
        if new is not None and new != old:
            _replace(path, old, new)
        if "foreign" in results.values():
            return {"client": client, "config": str(path), "results": results,
                    "guidance": "preserved_foreign"}
    else:
        results = (_edit_claude if client == "claude" else _edit_codex)(path, exe, None)
    # Remove only the managed guidance block in the recorded original-user profile.
    from halcon_mcp.guidance import update_guidance

    guidance = Path(tracked["guidance"])
    guidance_result = update_guidance(guidance, "remove")
    return {
        "client": client,
        "config": str(path),
        "results": results,
        "guidance": guidance_result.status,
    }


def active_processes(home: Path) -> list[dict[str, Any]]:
    """Enumerate by exact executable path, excluding the short-lived check process."""
    if os.name != "nt":
        return []
    script = (
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new();"
        "Get-CimInstance Win32_Process |"
        "Where-Object { $_.Name -in @('halcon-mcp.exe','python.exe') } |"
        "Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress"
    )
    system_dir = Path(os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows")
    trusted_ps = system_dir / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps = str(trusted_ps) if trusted_ps.is_file() else shutil.which("powershell.exe")
    if not ps:
        raise LifecycleError("缺少 Windows PowerShell，无法验证残留进程")
    try:
        out = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise LifecycleError(f"进程枚举失败: {exc}") from exc
    if not out or out == "null":
        return []
    data = json.loads(out)
    if isinstance(data, dict):
        data = [data]
    app = _norm(home / "halcon-mcp.exe")
    worker = _norm(home / "runtime" / ".venv" / "Scripts" / "python.exe")
    portable = _norm(home / "runtime" / "python" / "python.exe")
    found = []
    for item in data:
        pid = int(item.get("ProcessId") or 0)
        path = item.get("ExecutablePath")
        if pid != os.getpid() and pid > 0 and _norm(path or "") in {app, worker, portable}:
            found.append({"pid": pid, "exe": str(path)})
    return found


def stop_processes(home: Path) -> dict[str, Any]:
    found = active_processes(home)
    stopped = []
    system_dir = Path(os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows")
    trusted_taskkill = system_dir / "System32" / "taskkill.exe"
    taskkill = str(trusted_taskkill) if trusted_taskkill.is_file() else "taskkill.exe"
    for item in found:
        pid = item["pid"]
        # Recheck executable identity immediately before taskkill to reduce PID reuse risk.
        if not any(
            p["pid"] == pid and _norm(p["exe"]) == _norm(item["exe"])
            for p in active_processes(home)
        ):
            continue
        result = subprocess.run(
            [taskkill, "/T", "/F", "/PID", str(pid)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        stopped.append({"pid": pid, "exit": result.returncode})
    remaining = active_processes(home)
    for _ in range(15):
        if not remaining:
            break
        time.sleep(0.2)
        remaining = active_processes(home)
    return {"stopped": stopped, "remaining": remaining, "ok": not remaining}
