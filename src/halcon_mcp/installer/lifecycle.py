"""Installer-owned Agent registrations and uninstall process preflight.

Every mutation is scoped to a verified executable path; CLI overrides or foreign
same-name entries are never deleted. The installer records original-user config
locations under the installation root so an elevated uninstaller can reach them.
"""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from halcon_mcp.config import load_config
from halcon_mcp.versioning import read_bootstrap_result

OWNERS_FILE = Path("config") / "installer-agent-owners.json"
NAMES = ("halcon", "halcon-runtime", "halcon-e", "halcon-runtime-e")
TABLE = re.compile(r"(?m)^[ \t]*\[([^\]\r\n]+)\][ \t]*(?:\#[^\r\n]*)?(?:\r?\n|$)")
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
SE_DACL_PROTECTED = 0x1000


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
        return {"schema": 1, "exe": str(exe), "clients": {}, "assets": {}}
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise LifecycleError("Agent 注册归属记录必须为 JSON 对象")
    if data.get("schema") != 1 or _norm(data.get("exe", "")) != _norm(exe):
        raise LifecycleError("Agent 注册归属记录与当前安装根不匹配")
    if not isinstance(data.get("clients"), dict):
        raise LifecycleError("Agent 注册归属记录格式错误")
    if not isinstance(data.setdefault("assets", {}), dict):
        raise LifecycleError("资源归属记录格式错误")
    return data


def _asset_digest(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for relative, content in sorted(files.items()):
        digest.update(relative.replace("\\", "/").encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()


def _directory_files(path: Path) -> dict[str, bytes] | None:
    from halcon_mcp.security.paths import is_reparse_point

    if not path.is_dir() or is_reparse_point(path):
        return None
    result: dict[str, bytes] = {}
    walk_failed = False

    def mark_walk_failed(_error: OSError) -> None:
        nonlocal walk_failed
        walk_failed = True

    for current, dirs, names in os.walk(path, followlinks=False, onerror=mark_walk_failed):
        parent = Path(current)
        for name in dirs + names:
            child = parent / name
            if is_reparse_point(child):
                return None
        for name in names:
            child = parent / name
            try:
                result[child.relative_to(path).as_posix()] = child.read_bytes()
            except OSError:
                return None
    return None if walk_failed else result


def _asset_path_safe(path: Path) -> None:
    from halcon_mcp.security.paths import is_reparse_point

    if not path.is_absolute():
        raise LifecycleError(f"资源目标必须是绝对路径: {path}")
    for parent in reversed((path, *path.parents)):
        if is_reparse_point(parent):
            raise LifecycleError(f"拒绝写入资源重解析路径: {parent}")


def _make_staging_dir(parent: Path, prefix: str) -> Path:
    while True:
        candidate = parent / f"{prefix}{secrets.token_hex(6)}"
        try:
            os.mkdir(candidate)
        except FileExistsError:
            continue
        _asset_path_safe(candidate)
        return candidate


def _dacl_protected(path: Path) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_security_info = advapi32.GetNamedSecurityInfoW
        get_security_info.argtypes = [
            wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        get_security_info.restype = wintypes.DWORD
        get_control = advapi32.GetSecurityDescriptorControl
        get_control.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD),
        ]
        get_control.restype = wintypes.BOOL
        descriptor = ctypes.c_void_p()
        result = get_security_info(
            str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
            None, None, None, None, ctypes.byref(descriptor),
        )
        if result != 0:
            return False
        try:
            control = wintypes.WORD()
            revision = wintypes.DWORD()
            return bool(
                get_control(descriptor, ctypes.byref(control), ctypes.byref(revision))
                and control.value & SE_DACL_PROTECTED
            )
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(descriptor)
    except Exception:
        return False


def _replace_asset_directory(
    path: Path,
    files: dict[str, bytes],
    *,
    expected_digest: str | None = None,
    expect_absent: bool = False,
) -> None:
    _asset_path_safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = _make_staging_dir(path.parent, f".{path.name}.halcon-mcp-")
    backup: Path | None = None
    try:
        for relative, content in files.items():
            target = stage.joinpath(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        exists = path.exists()
        current = _directory_files(path) if exists else None
        if expect_absent and exists:
            raise LifecycleError(f"资源目标在安装期间出现，保留现有目录: {path}")
        if expected_digest is not None and (
            current is None or _asset_digest(current) != expected_digest
        ):
            raise LifecycleError(f"资源目录在升级期间发生变化，保留现有目录: {path}")
        if exists and expected_digest is None:
            raise LifecycleError(f"拒绝覆盖未验证归属的资源目录: {path}")
        _asset_path_safe(path)
        if exists:
            backup = _make_staging_dir(path.parent, f".{path.name}.backup-")
            backup.rmdir()
            path.rename(backup)
        try:
            stage.rename(path)
        except OSError:
            if backup is not None and backup.exists() and not path.exists():
                backup.rename(path)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup)
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def _bundled_default() -> dict[str, bytes]:
    from halcon_mcp.assets import bundled_files

    files = bundled_files("style/default")
    document = files.get("HALCON_CODING_STANDARDS.md")
    if document is None:
        raise LifecycleError("内置 default 缺少主规范")
    origin = hashlib.sha256(document).hexdigest()
    metadata = json.loads(files.get("metadata.json", b"{}").decode("utf-8"))
    if not isinstance(metadata, dict) or metadata.get("schema_version") != 2:
        raise LifecycleError("内置 default metadata schema 无效")
    metadata["origin_sha256"] = origin
    metadata["files"] = {
        name: hashlib.sha256(content).hexdigest()
        for name, content in sorted(files.items()) if name != "metadata.json"
    }
    files["metadata.json"] = (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return files


def _skills_root(client: str) -> Path | None:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    if client == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "skills"
    if client == "codex":
        codex_home = os.environ.get("CODEX_HOME")
        return Path(codex_home) / "skills" if codex_home else home / ".agents" / "skills"
    if client == "antigravity":
        return home / ".gemini" / "config" / "skills"
    if client == "dsh":
        dsh_home = os.environ.get("DSH_HOME")
        return Path(dsh_home) / "skills" if dsh_home else home / ".dsh" / "skills"
    return None


def _read_skill_files(name: str) -> dict[str, bytes]:
    from halcon_mcp.assets import bundled_files

    files = bundled_files(f"skills/{name}")
    if "SKILL.md" not in files:
        raise LifecycleError(f"内置 skill 缺少 SKILL.md: {name}")
    return files


def _skill_backup_root(assets: dict[str, Any]) -> Path:
    from halcon_mcp.style import style_home

    product_home = style_home().parent.absolute()
    _asset_path_safe(product_home)
    run = os.environ.get("HALCON_MCP_SKILL_BACKUP_RUN")
    previous = assets.get("skill_backup_run")
    if run and isinstance(previous, dict) and previous.get("run") == run:
        root = Path(previous.get("path", ""))
        _asset_path_safe(root)
        if root.parent != product_home or not root.is_dir():
            raise LifecycleError(f"本次安装的 skill 备份根无效: {root}")
        return root
    product_home.mkdir(parents=True, exist_ok=True)
    name = f".bak-{time.strftime('%Y%m%d%H%M%S')}"
    root = product_home / name
    sequence = 1
    while True:
        try:
            root.mkdir()
            break
        except FileExistsError:
            root = product_home / f"{name}-{sequence}"
            sequence += 1
    if run:
        assets["skill_backup_run"] = {"run": run, "path": str(root)}
    return root


def _install_skill(
    path: Path, files: dict[str, bytes], previous: dict[str, Any] | None,
    backup_path_for: Callable[[str], Path],
) -> tuple[str, dict[str, str] | None]:
    wanted = _asset_digest(files)
    _asset_path_safe(path.parent)
    record = {"path": str(path), "sha256": wanted}
    if not os.path.lexists(path):
        _replace_asset_directory(path, files, expect_absent=True)
        return "installed", record
    previous_path = previous.get("path") if isinstance(previous, dict) else None
    previous_digest = previous.get("sha256") if isinstance(previous, dict) else None
    existing = _directory_files(path)
    if (
        _norm(previous_path or "") == _norm(path)
        and isinstance(previous_digest, str)
        and existing is not None
        and _asset_digest(existing) == previous_digest
    ):
        _replace_asset_directory(path, files, expected_digest=previous_digest)
        return "updated", record
    backup = backup_path_for(path.name)
    _asset_path_safe(backup)
    backup.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(backup):
        raise LifecycleError(f"skill 备份目标已存在，已停止更新: {backup}")
    _asset_path_safe(path.parent)
    try:
        shutil.move(str(path), str(backup))
    except OSError as exc:
        raise LifecycleError(f"skill 备份失败，已停止更新: {path} -> {backup}: {exc}") from exc
    try:
        _replace_asset_directory(path, files, expect_absent=True)
    except (OSError, LifecycleError) as exc:
        raise LifecycleError(f"skill 安装失败，原内容已备份到 {backup}: {exc}") from exc
    record["backup_path"] = str(backup)
    return "updated_with_backup", record


def _default_status(path: Path, files: dict[str, bytes], previous: object) -> tuple[str, dict[str, str] | None]:
    wanted = _asset_digest(files)
    _asset_path_safe(path)
    if not path.exists():
        _replace_asset_directory(path, files, expect_absent=True)
        return "installed", {"path": str(path), "sha256": wanted}
    current = _directory_files(path)
    if current is None:
        return "preserved_unsafe_or_unreadable", None
    metadata_raw = current.get("metadata.json")
    try:
        metadata = json.loads(metadata_raw.decode("utf-8")) if metadata_raw else None
    except (UnicodeError, json.JSONDecodeError):
        return "preserved_modified", None
    if not isinstance(metadata, dict):
        return "preserved_modified", None
    main = current.get("HALCON_CODING_STANDARDS.md")
    origin = metadata.get("origin_sha256")
    previous_record = previous if isinstance(previous, dict) else {}
    tracked = _norm(previous_record.get("path") or "") == _norm(path)
    unchanged_origin = (
        main is not None and isinstance(origin, str)
        and hashlib.sha256(main).hexdigest() == origin
    )
    prior_digest = previous_record.get("sha256") if tracked else None
    metadata_files = metadata.get("files")
    intact_files = (
        isinstance(metadata_files, dict)
        and set(current) == set(metadata_files) | {"metadata.json"}
        and all(
            isinstance(digest, str) and name in current
            and hashlib.sha256(current[name]).hexdigest() == digest
            for name, digest in metadata_files.items()
        )
    )
    if tracked and isinstance(prior_digest, str) and _asset_digest(current) != prior_digest:
        return "preserved_modified", None
    if not unchanged_origin or not intact_files:
        return "preserved_modified", None
    current_digest = _asset_digest(current)
    if current_digest == wanted:
        if not _dacl_protected(path):
            return "unchanged", {"path": str(path), "sha256": wanted}
        _replace_asset_directory(path, files, expected_digest=current_digest)
        return "updated", {"path": str(path), "sha256": wanted}
    _replace_asset_directory(path, files, expected_digest=current_digest)
    return "updated", {"path": str(path), "sha256": wanted}


def sync_assets(client: str, home: Path) -> dict[str, Any]:
    """Install verified global skills and the built-in default for the logged-in user."""
    record_path = _owners_path(home)
    prior_raw = _read_file(record_path)
    owners = _read_owners(home, home / "halcon-mcp.exe")
    assets = owners["assets"]
    skill_owners = assets.setdefault("skills", {})
    prior_client = skill_owners.get(client, {})
    results: dict[str, str] = {}
    backups: dict[str, str] = {}
    skill_receipts: dict[str, str] = {}
    skill_root = _skills_root(client)
    if skill_root is None:
        results["skills"] = "manual_install_required"
    else:
        _asset_path_safe(skill_root)
        skill_root.mkdir(parents=True, exist_ok=True)
        _asset_path_safe(skill_root)
        backup_root: Path | None = None

        def backup_path_for(name: str) -> Path:
            nonlocal backup_root, prior_raw
            if backup_root is None:
                backup_root = _skill_backup_root(assets)
                updated_raw = _json_dump(owners, prior_raw)
                _replace(record_path, prior_raw, updated_raw)
                prior_raw = updated_raw
            return backup_root / client / name

        current_client = dict(prior_client) if isinstance(prior_client, dict) else {}
        for name in ("halcon-style-author", "halcon-style-develop"):
            status, record = _install_skill(
                skill_root / name, _read_skill_files(name),
                prior_client.get(name) if isinstance(prior_client, dict) else None,
                backup_path_for,
            )
            results[name] = status
            if record is not None:
                current_client[name] = record
                if "backup_path" in record:
                    backups[name] = record["backup_path"]
            skill_receipts[name] = (
                f"已备份到 {backups[name]} 并更新" if name in backups
                else "直接更新" if status == "updated" else "已安装"
            )
            skill_owners[client] = current_client
            updated_raw = _json_dump(owners, prior_raw)
            _replace(record_path, prior_raw, updated_raw)
            prior_raw = updated_raw
    from halcon_mcp.style import style_home

    profile = style_home() / "default"
    profile_status, profile_record = _default_status(profile, _bundled_default(), assets.get("default"))
    results["default"] = profile_status
    if profile_record is not None:
        assets["default"] = profile_record
    _replace(record_path, prior_raw, _json_dump(owners, prior_raw))
    return {"client": client, "results": results, "skills_root": str(skill_root) if skill_root else None,
            "backups": backups, "skill_receipts": skill_receipts, "default_profile": str(profile)}


def _asset_verification_item(
    name: str,
    path: Path,
    record: object,
    *,
    profile: str | None = None,
    ownership_error: str | None = None,
) -> dict[str, Any]:
    failures: list[str] = []
    if ownership_error:
        failures.append(ownership_error)
    expected_digest: str | None = None
    if not isinstance(record, dict):
        failures.append("installer-agent-owners.json 缺少资源归属记录")
    else:
        recorded_path = record.get("path")
        if not isinstance(recorded_path, str) or not Path(recorded_path).is_absolute():
            failures.append("资源归属记录缺少有效绝对路径")
        elif os.path.normcase(os.path.abspath(recorded_path)) != os.path.normcase(os.path.abspath(path)):
            failures.append("资源归属路径与客户端预期路径不一致")
        digest = record.get("sha256")
        if isinstance(digest, str):
            expected_digest = digest
        else:
            failures.append("资源归属记录缺少 SHA-256")

    readable = False
    actual_digest: str | None = None
    try:
        _asset_path_safe(path)
        info = path.stat()
    except FileNotFoundError:
        failures.append("资源目录不存在")
    except PermissionError as exc:
        failures.append(f"读取资源目录权限不足: {exc}")
    except (LifecycleError, OSError) as exc:
        failures.append(f"资源目录读取失败: {exc}")
    else:
        if not stat.S_ISDIR(info.st_mode):
            failures.append("资源路径不是目录")
        else:
            files = _directory_files(path)
            if files is None:
                failures.append("资源目录不可读或包含重解析点")
            else:
                readable = True
                actual_digest = _asset_digest(files)

    sha_matches = readable and expected_digest is not None and actual_digest == expected_digest
    if readable and expected_digest is not None and not sha_matches:
        failures.append("资源 SHA-256 与 installer-agent-owners.json 不一致")
    return {
        "name": name,
        "path": str(path),
        "profile": profile,
        "sha256": actual_digest,
        "expected_sha256": expected_digest,
        "readable": readable,
        "sha256_matches": sha_matches,
        "status": "ok" if not failures else "failed",
        "failure": "; ".join(failures) or None,
    }


def verify_assets(client: str, home: Path) -> dict[str, Any]:
    """Verify that the selected client's installed assets are readable and owned."""
    skill_root = _skills_root(client)
    if skill_root is None:
        raise LifecycleError(f"不支持的客户端: {client}")
    try:
        owners = _read_owners(home, home / "halcon-mcp.exe")
        ownership_error = None
    except (LifecycleError, OSError, ValueError) as exc:
        owners = {"assets": {}}
        ownership_error = f"读取 installer-agent-owners.json 失败: {exc}"
    assets = owners.get("assets", {})
    skills = assets.get("skills", {}) if isinstance(assets, dict) else {}
    client_skills = skills.get(client, {}) if isinstance(skills, dict) else {}
    if not isinstance(client_skills, dict):
        client_skills = {}
    items = [
        _asset_verification_item(
            name, skill_root.absolute() / name, client_skills.get(name),
            ownership_error=ownership_error,
        )
        for name in ("halcon-style-author", "halcon-style-develop")
    ]
    from halcon_mcp.style import style_home

    profile_path = style_home().absolute() / "default"
    default_record = assets.get("default") if isinstance(assets, dict) else None
    items.append(_asset_verification_item(
        "default", profile_path, default_record, profile="default", ownership_error=ownership_error,
    ))
    return {"client": client, "profile": "default", "ok": all(item["status"] == "ok" for item in items),
            "items": items}


def remove_assets(home: Path) -> dict[str, Any]:
    """Remove unchanged installer-owned assets; detach ownership of modified assets."""
    record_path = _owners_path(home)
    prior_raw = _read_file(record_path)
    owners = _read_owners(home, home / "halcon-mcp.exe")
    assets = owners["assets"]
    if not assets:
        return {"results": {}}
    results: dict[str, str] = {}
    skills = assets.get("skills", {})
    if isinstance(skills, dict):
        for client, entries in list(skills.items()):
            if not isinstance(entries, dict):
                continue
            for name, record in list(entries.items()):
                if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                    results[f"{client}/{name}"] = "preserved_invalid_ownership"
                    continue
                path = Path(record["path"])
                _asset_path_safe(path)
                current = _directory_files(path)
                if current is None:
                    results[f"{client}/{name}"] = "missing_or_unsafe"
                elif _asset_digest(current) == record.get("sha256"):
                    shutil.rmtree(path)
                    results[f"{client}/{name}"] = "removed"
                else:
                    results[f"{client}/{name}"] = "preserved_modified"
            del skills[client]
    record = assets.get("default")
    if isinstance(record, dict) and isinstance(record.get("path"), str):
        path = Path(record["path"])
        _asset_path_safe(path)
        current = _directory_files(path)
        if current is not None and _asset_digest(current) == record.get("sha256"):
            shutil.rmtree(path)
            results["default"] = "removed"
        elif current is None:
            results["default"] = "missing_or_unsafe"
        else:
            results["default"] = "preserved_modified"
        assets.pop("default", None)
    _replace(record_path, prior_raw, _json_dump(owners, prior_raw))
    return {"results": results}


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
            kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 8,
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
                raise LifecycleError("Antigravity 配置并发修改，无法安全回滚归属记录") from None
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
        "$processes=Get-CimInstance Win32_Process;$parents=@{};"
        "foreach($p in $processes){$parents[[string]$p.ProcessId]=$p};"
        "$processes | Where-Object { $_.Name -in @('halcon-mcp.exe','python.exe','python3.exe','pythonw.exe') } |"
        "Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine,"
        "@{Name='ParentExecutablePath';Expression={$parents[[string]$_.ParentProcessId].ExecutablePath}} |"
        "ConvertTo-Json -Compress"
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
    private_python_paths = {
        app,
        _norm(home / "runtime" / ".venv" / "Scripts" / "python.exe"),
        _norm(home / "runtime" / "python" / "python.exe"),
    }
    preinstalled_python_paths: set[str] = set()
    halcon_root = load_config(home).halcon_root
    receipt = read_bootstrap_result(
        home / "runtime" / "bootstrap-result.json",
        current_install_root=halcon_root,
    ) if halcon_root is not None else None
    receipt_root = receipt.get("halcon_root") if receipt is not None else None
    if not isinstance(receipt_root, str) or not receipt_root.strip():
        receipt = None
    receipt_python_value = receipt.get("python") if receipt is not None else None
    if isinstance(receipt_python_value, str):
        receipt_python = _norm(receipt_python_value)
        if receipt_python:
            preinstalled_python_paths.add(receipt_python)
            try:
                runtime_python = (home / "runtime" / "runtime-python.txt").read_text(
                    encoding="utf-8-sig",
                ).strip()
            except (OSError, UnicodeError):
                runtime_python = ""
            if runtime_python and _norm(runtime_python) == receipt_python:
                preinstalled_python_paths.add(_norm(runtime_python))
    found = []
    for item in data:
        pid = int(item.get("ProcessId") or 0)
        path = item.get("ExecutablePath")
        executable = _norm(path or "")
        is_private = executable in private_python_paths
        command_line = item.get("CommandLine")
        parent_executable = _norm(item.get("ParentExecutablePath") or "")
        is_preinstalled_worker = (
            executable in preinstalled_python_paths
            and isinstance(command_line, str)
            and "halcon_mcp.runtime.worker" in command_line
            and parent_executable == app
        )
        if pid != os.getpid() and pid > 0 and (is_private or is_preinstalled_worker):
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
