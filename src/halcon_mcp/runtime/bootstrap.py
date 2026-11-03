"""Installation-root Runtime Python provisioning for HALCON MCP.

The executable stays frozen and runs Knowledge MCP independently. Runtime Worker
uses an isolated CPython venv containing a target-installed MVTec binding.
Only CPython comes from the official NuGet distribution; proprietary HALCON
components are never included in the HALCON MCP release.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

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

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": True,
            "python": str(self.python),
            "binding": self.binding,
            "source": self.source,
            "reused": self.reused,
        }


def required_binding(halcon_root: Path) -> str:
    version_file = halcon_root / "version.txt"
    try:
        version = version_file.read_text(encoding="utf-8-sig").strip()
    except OSError as exc:
        raise RuntimeBootstrapError(f"HALCON version.txt 无法读取: {version_file}") from exc
    match = re.fullmatch(r"24\.11\.(\d+)\.\d+", version)
    if match is None:
        raise RuntimeBootstrapError(f"仅支持 HALCON 24.11.x，实际版本: {version!r}")
    return f"2411{int(match.group(1))}.0.0"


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


def _binding_ok(python: Path, version: str, env: dict[str, str]) -> bool:
    if not python.is_file():
        return False
    script = (
        "import importlib.metadata,json,halcon;"
        "img=halcon.gen_image_const('byte',4,4);"
        "print(json.dumps({'binding':importlib.metadata.version('mvtec-halcon'),"
        "'halcon':str(halcon.meta.halcon_version)}))"
    )
    try:
        raw = _run([str(python), "-c", script], env, timeout=45)
        result = json.loads(raw.splitlines()[-1])
    except (RuntimeBootstrapError, ValueError, IndexError, KeyError):
        return False
    # HALCON's Python API may return 24.11.1 or 24.11.1.0 for the same release.
    # Compare complete numeric version components, avoiding false matches such as 24.11.10.
    revision = int(version.split(".", 1)[0][4:])
    native_match = re.fullmatch(r"24\.11\.(\d+)(?:\.\d+)?", str(result.get("halcon", "")))
    return (
        result.get("binding") == version
        and native_match is not None
        and int(native_match.group(1)) == revision
    )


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


def prepare_runtime(
    home: Path,
    halcon_root: Path,
    *,
    base_python: Path | None = None,
    offline_wheels: Path | None = None,
    allow_download: bool = True,
) -> BootstrapResult:
    """Idempotently provision a private venv within the installation root."""
    home = home.resolve()
    halcon_root = halcon_root.resolve()
    version = required_binding(halcon_root)
    root = home / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    env = _runtime_env(home, halcon_root)
    venv_python = root / ".venv" / "Scripts" / "python.exe"
    if _binding_ok(venv_python, version, env):
        return BootstrapResult(venv_python, version, "existing", reused=True)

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

    if not venv_python.exists():
        _run([str(base), "-m", "venv", str(root / ".venv")], env, timeout=120)
    if not _valid_base(venv_python, env):
        raise RuntimeBootstrapError(f"创建 Runtime venv 失败: {venv_python}")

    if offline_wheels is not None:
        if not offline_wheels.is_dir():
            raise RuntimeBootstrapError(f"离线 wheel 目录不存在: {offline_wheels}")
        pip_source = ["--no-index", "--find-links", str(offline_wheels.resolve())]
    else:
        pip_source = []
    if not _binding_ok(venv_python, version, env):
        _run(
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--no-input",
                "--no-cache-dir",
                "--only-binary=:all:",
                "--retries",
                "1",
                "--timeout",
                "15",
                *pip_source,
                f"mvtec-halcon=={version}",
            ],
            env,
            timeout=240,
        )
    if not _binding_ok(venv_python, version, env):
        raise RuntimeBootstrapError(
            f"绑定自检失败: 预期 mvtec-halcon=={version}，请核对 HALCON DLL 和许可"
        )
    return BootstrapResult(venv_python, version, source, reused=False)
