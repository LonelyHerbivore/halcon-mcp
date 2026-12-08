"""Installation-root Runtime Python provisioning for HALCON MCP.

The executable stays frozen and runs Knowledge MCP independently. Runtime Worker
uses an isolated CPython venv containing a target-installed MVTec binding.
Only CPython comes from the official NuGet distribution; proprietary HALCON
components are never included in the HALCON MCP release.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from halcon_mcp.versioning import (
    RuntimeIdentity,
    VersionPolicyError,
    read_install_version,
    wheel_version_spec,
)

PORTABLE_PYTHON_VERSION = "3.12.10"
PORTABLE_PYTHON_URL = (
    "https://api.nuget.org/v3-flatcontainer/python/"
    f"{PORTABLE_PYTHON_VERSION}/python.{PORTABLE_PYTHON_VERSION}.nupkg"
)
MAX_PACKAGE_BYTES = 100 * 1024 * 1024
MAX_EXTRACT_BYTES = 250 * 1024 * 1024


class RuntimeBootstrapError(RuntimeError):
    """A failed bootstrap must not be treated as a working Runtime server."""


@dataclass(frozen=True)
class BootstrapResult:
    python: Path
    binding: str
    source: str
    reused: bool
    identity: RuntimeIdentity | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "ok": True,
            "python": str(self.python),
            "binding": self.binding,
            "source": self.source,
            "reused": self.reused,
        }
        if self.identity is not None:
            result.update(self.identity.as_dict())
        return result


def required_binding(halcon_root: Path) -> str:
    try:
        version = read_install_version(halcon_root)
        return wheel_version_spec(str(version))
    except VersionPolicyError as exc:
        raise RuntimeBootstrapError(str(exc)) from exc


def _runtime_env(home: Path, halcon_root: Path) -> dict[str, str]:
    temp = home / "runtime" / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update(
        TEMP=str(temp),
        TMP=str(temp),
        TMPDIR=str(temp),
        PIP_NO_CACHE_DIR="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        PYTHONNOUSERSITE="1",
        PIP_NO_INPUT="1",
        HALCON_MCP_HALCON_BIN=str(halcon_root / "bin" / "x64-win64"),
    )
    env["PATH"] = str(halcon_root / "bin" / "x64-win64") + os.pathsep + env.get("PATH", "")
    return env


def _run(args: list[str], env: dict[str, str], *, timeout: int = 180) -> str:
    try:
        result = subprocess.run(
            args,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeBootstrapError(f"命令执行失败 ({Path(args[0]).name}): {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-1200:]
        raise RuntimeBootstrapError(
            f"命令失败 ({Path(args[0]).name}, exit={result.returncode}): {detail}"
        )
    return result.stdout.strip()


def _valid_base(python: Path, env: dict[str, str]) -> bool:
    if not python.is_file():
        return False
    try:
        output = _run(
            [
                str(python),
                "-c",
                "import struct,sys,venv,ensurepip;"
                "print('%d.%d-%d' % (*sys.version_info[:2],struct.calcsize('P')*8))",
            ],
            env,
            timeout=20,
        )
    except RuntimeBootstrapError:
        return False
    return output in {"3.11-64", "3.12-64"}


def _probe_identity(
    python: Path, install_version: str, env: dict[str, str]
) -> tuple[RuntimeIdentity | None, str | None]:
    if not python.is_file():
        return None, f"解释器不存在: {python}"
    script = (
        "import importlib.metadata,json,halcon;"
        "img=halcon.gen_image_const('byte',4,4);"
        "native=halcon.get_system_s('file_version');"
        "dist=None;"
        "exec('try:\\n dist=importlib.metadata.version(\\\"mvtec-halcon\\\")\\nexcept Exception: pass');"
        "print(json.dumps({'binding':str(halcon.meta.halcon_version),"
        "'native':str(native),'distribution':dist}))"
    )
    try:
        result = subprocess.run(
            [str(python), "-c", script], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=45, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"Runtime 身份探测无法启动: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-1200:]
        return None, f"import halcon 或 smoke test 失败: {detail}"
    try:
        values = json.loads(result.stdout.splitlines()[-1])
        identity = RuntimeIdentity.validate(
            install_version,
            str(values["binding"]),
            str(values["native"]),
            values.get("distribution"),
        )
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        if isinstance(exc, VersionPolicyError):
            return None, str(exc)
        return None, f"Runtime 身份回执无效: {exc}"
    return identity, None


def _download_portable_python(root: Path, env: dict[str, str]) -> Path:
    destination = root / "python"
    target = destination / "python.exe"
    if _valid_base(target, env):
        return target
    if destination.exists():
        raise RuntimeBootstrapError(
            f"现有便携 Python 目录不完整: {destination}；请先检查或备份该目录"
        )
    archive = root / ".python-nuget-download"
    stage = root / ".python-stage"
    stage.mkdir(parents=True, exist_ok=False)
    try:
        request = urllib.request.Request(
            PORTABLE_PYTHON_URL, headers={"User-Agent": "halcon-mcp-runtime-bootstrap"}
        )
        with urllib.request.urlopen(request, timeout=45) as response, archive.open("wb") as out:
            total = 0
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_PACKAGE_BYTES:
                    raise RuntimeBootstrapError("CPython 下载超过大小上限")
                out.write(chunk)
        with zipfile.ZipFile(archive) as zf:
            total = 0
            for entry in zf.infolist():
                parts = PurePosixPath(entry.filename).parts
                if not parts or parts[0] != "tools":
                    continue
                if any(part in {"..", "."} for part in parts) or entry.filename.startswith("/"):
                    raise RuntimeBootstrapError("CPython 压缩包包含非法路径")
                if len(parts) == 1:
                    continue
                total += entry.file_size
                if total > MAX_EXTRACT_BYTES:
                    raise RuntimeBootstrapError("CPython 解压大小超过上限")
                relative = Path(*parts[1:])
                output = stage / relative
                if (
                    relative.is_absolute()
                    or relative.drive
                    or not output.resolve().is_relative_to(stage.resolve())
                ):
                    raise RuntimeBootstrapError("CPython 压缩包目标路径越界")
                if entry.is_dir():
                    output.mkdir(parents=True, exist_ok=True)
                else:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(entry) as source, output.open("wb") as sink:
                        shutil.copyfileobj(source, sink)
        if not _valid_base(stage / "python.exe", env):
            raise RuntimeBootstrapError("下载的官方 Python 无法创建 Runtime 环境")
        stage.rename(destination)
        return target
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        raise RuntimeBootstrapError(f"下载/解包 CPython 失败: {exc}") from exc
    finally:
        archive.unlink(missing_ok=True)
        if stage.exists():
            shutil.rmtree(stage)


def _cleanup_stale_venvs(root: Path) -> None:
    for stale in root.glob(".venv.stale-*"):
        try:
            shutil.rmtree(stale)
        except OSError as exc:
            print(f"[halcon-mcp] Runtime bootstrap 留有旧 venv 备份 {stale}: {exc}", file=sys.stderr)


def prepare_runtime(
    home: Path,
    halcon_root: Path,
    *,
    base_python: Path | None = None,
    base_python_explicit: bool = True,
    base_python_candidates: tuple[Path, ...] = (),
    offline_wheels: Path | None = None,
    allow_download: bool = True,
) -> BootstrapResult:
    """Idempotently provision a private venv within the installation root."""
    home = home.resolve()
    halcon_root = halcon_root.resolve()
    try:
        install_version = str(read_install_version(halcon_root))
        binding_spec = wheel_version_spec(install_version)
    except VersionPolicyError as exc:
        raise RuntimeBootstrapError(str(exc)) from exc
    root = home / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    env = _runtime_env(home, halcon_root)
    venv_root = root / ".venv"
    venv_python = venv_root / "Scripts" / "python.exe"
    identity, probe_error = _probe_identity(venv_python, install_version, env)
    if identity is not None:
        _cleanup_stale_venvs(root)
        return BootstrapResult(venv_python, binding_spec, "existing", reused=True, identity=identity)

    stale_roots: list[tuple[int, Path]] = []
    for stale in root.glob(".venv.stale-*"):
        try:
            stale_roots.append((stale.stat().st_mtime_ns, stale))
        except OSError as exc:
            print(f"[halcon-mcp] Runtime bootstrap 无法检查旧 venv 备份 {stale}: {exc}", file=sys.stderr)
    for _, backup_root in sorted(stale_roots, key=lambda item: item[0], reverse=True):
        stale_python = backup_root / "Scripts" / "python.exe"
        stale_identity, _ = _probe_identity(stale_python, install_version, env)
        if stale_identity is None:
            continue
        invalid_root: Path | None = None
        if venv_root.exists():
            invalid_root = root / f".venv.stale-{time.time_ns()}"
            try:
                venv_root.rename(invalid_root)
            except OSError as exc:
                raise RuntimeBootstrapError(
                    f"无法备份无效 Runtime venv {venv_root}: {exc}"
                ) from exc
        try:
            backup_root.rename(venv_root)
        except BaseException as exc:
            if invalid_root is not None and invalid_root.exists() and not venv_root.exists():
                try:
                    invalid_root.rename(venv_root)
                except OSError as restore_error:
                    raise RuntimeBootstrapError(
                        f"恢复已验证 venv 失败（{exc}）；原无效环境保留在 {invalid_root}，"
                        f"恢复失败：{restore_error}"
                    ) from exc
            if isinstance(exc, OSError):
                raise RuntimeBootstrapError(
                    f"无法恢复已验证的 Runtime venv {backup_root}: {exc}"
                ) from exc
            raise
        print(f"[halcon-mcp] Runtime bootstrap 已恢复已验证的 venv {venv_root}", file=sys.stderr)
        _cleanup_stale_venvs(root)
        return BootstrapResult(venv_python, binding_spec, "existing", reused=True, identity=stale_identity)
    base_probe_error: str | None = None
    python_candidates = [base_python] if base_python is not None else []
    python_candidates.extend(base_python_candidates)
    unique_candidates: list[Path] = []
    seen_candidates: set[str] = set()
    for candidate in python_candidates:
        resolved = candidate.expanduser().resolve()
        key = os.path.normcase(str(resolved))
        if key not in seen_candidates:
            seen_candidates.add(key)
            unique_candidates.append(resolved)

    base_python = None
    for candidate in unique_candidates:
        if not candidate.is_file():
            if base_python_explicit:
                raise RuntimeBootstrapError(f"显式 Python 解释器不存在: {candidate}")
            continue
        identity, base_probe_error = _probe_identity(candidate, install_version, env)
        if identity is not None:
            return BootstrapResult(
                candidate, binding_spec, "preinstalled", reused=True, identity=identity,
            )
        if _valid_base(candidate, env):
            if base_python is None:
                base_python = candidate
            if base_python_explicit:
                break
        elif base_python_explicit:
            raise RuntimeBootstrapError(
                f"显式 Python 解释器不可用或版本不支持: {candidate}；"
                f"{base_probe_error or '需要 CPython 3.11/3.12 x64'}"
            )
    candidates: list[Path] = []
    if base_python is not None:
        candidates.append(base_python.resolve())
    if not getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable))
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    portable = root / "python" / "python.exe"
    candidates.append(portable)
    base = next((candidate for candidate in candidates if _valid_base(candidate, env)), None)
    source = "system" if base != portable else "portable"
    if base is None:
        if not allow_download:
            raise RuntimeBootstrapError("没有兼容的 Python 3.11/3.12 x64，且禁止自动下载")
        base = _download_portable_python(root, env)
        source = "portable-download"

    if offline_wheels is not None:
        if not offline_wheels.is_dir():
            raise RuntimeBootstrapError(f"离线 wheel 目录不存在: {offline_wheels}")
        pip_source = ["--no-index", "--find-links", str(offline_wheels.resolve())]
    else:
        pip_source = []

    stale_root: Path | None = None
    if venv_root.exists():
        stale_root = root / f".venv.stale-{time.time_ns()}"
        try:
            venv_root.rename(stale_root)
        except BaseException as exc:
            if stale_root.exists() and not venv_root.exists():
                try:
                    stale_root.rename(venv_root)
                except OSError as restore_error:
                    raise RuntimeBootstrapError(
                        f"备份 Runtime venv 时中断（{exc}）；旧环境保留在 {stale_root}，"
                        f"恢复失败：{restore_error}"
                    ) from exc
            if isinstance(exc, OSError):
                raise RuntimeBootstrapError(
                    f"无法安全备份过期 Runtime venv {venv_root}: {exc}"
                ) from exc
            raise
    try:
        if not venv_python.exists():
            _run([str(base), "-m", "venv", str(venv_root)], env, timeout=120)
        if not _valid_base(venv_python, env):
            raise RuntimeBootstrapError(f"创建 Runtime venv 失败: {venv_python}")

        identity, probe_error = _probe_identity(venv_python, install_version, env)
        if identity is None:
            try:
                _run(
                    [
                        str(venv_python), "-m", "pip", "install", "--no-input", "--no-cache-dir",
                        "--only-binary=:all:", "--retries", "1", "--timeout", "15",
                        *pip_source, f"mvtec-halcon=={binding_spec}",
                    ],
                    env,
                    timeout=240,
                )
            except RuntimeBootstrapError as exc:
                raise RuntimeBootstrapError(
                    f"无法安装官方绑定 mvtec-halcon=={binding_spec}（{probe_error or '当前绑定不可用'}）。"
                    "请安装匹配 wheel，或设置 HALCON_MCP_RUNTIME_PYTHON 指向已预装官方绑定的解释器。"
                    f"安装详情: {exc}"
                ) from exc
            identity, probe_error = _probe_identity(venv_python, install_version, env)
        if identity is None:
            raise RuntimeBootstrapError(
                f"官方 Python 绑定导入或 smoke test 失败: {probe_error or '无探测详情'}；"
                "请检查 HALCON DLL、许可，或设置 HALCON_MCP_RUNTIME_PYTHON 指向已预装绑定的解释器。"
            )
    except BaseException as exc:
        if stale_root is not None and stale_root.exists():
            try:
                if venv_root.exists():
                    shutil.rmtree(venv_root)
                stale_root.rename(venv_root)
            except OSError as restore_error:
                raise RuntimeBootstrapError(
                    f"Runtime venv 重建失败（{exc}）；旧环境保留在 {stale_root}，恢复失败：{restore_error}"
                ) from exc
            if isinstance(exc, Exception):
                raise RuntimeBootstrapError(
                    f"Runtime venv 重建失败，已恢复旧环境 {venv_root}: {exc}"
                ) from exc
            raise
        if isinstance(exc, RuntimeBootstrapError):
            raise
        if isinstance(exc, Exception):
            raise RuntimeBootstrapError(f"Runtime venv provisioning failed: {exc}") from exc
        raise
    _cleanup_stale_venvs(root)
    return BootstrapResult(venv_python, binding_spec, source, reused=False, identity=identity)
