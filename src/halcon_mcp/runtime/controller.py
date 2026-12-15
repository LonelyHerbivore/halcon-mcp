"""M9 Runtime Worker 的父进程控制器：拉进程、超时、取消、重启、清理、运行记录。

为什么必须由父进程管这些事：HALCON 是原生库，一个卡在算子里的 Worker 无法
从 Python 内部被打断。**只有外部进程能杀它**，所以超时/取消的实现在这里，不在
:mod:`halcon_mcp.runtime.worker`。

五条硬约束（对应 T9-1 / T9-2 验收）：

1. **原始文件只读**：脚本先算 SHA-256，需要改常量时**只**在隔离目录里写副本
   （``<run_dir>/executed.hdev``），执行完再核对原文件哈希未变。绝不原地改写。
2. **超时必杀整棵进程树**：Windows 上 ``Popen.kill()`` 只杀直接子进程，
   HALCON 若再拉起子进程会残留。这里用 ``taskkill /F /T``（无 taskkill 时退化）。
3. **取消可区分于超时**：``cancel_event`` 被置位时状态是 ``cancelled``（130），
   超时是 ``timeout``（124）；两者都不算 HALCON 失败。
4. **Worker 被杀后下次运行自动重启**：进程只在需要时拉起，任何非正常结束都会
   把句柄丢弃，下一次运行重新拉起新进程（并记录 ``restarts``）。
5. **不留残留**：控制器退出/进程回收时统一 ``close()``；测试还会核对
   ``psutil`` 之外的方式（子进程 PID 不再存活）。

本模块不导入 ``halcon``，可以在知识 MCP 的开发虚拟环境里被单测覆盖；只有真正
执行时才用 Runtime 解释器拉起 :mod:`halcon_mcp.runtime.worker`。
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC
from pathlib import Path
from typing import Any

from halcon_mcp.runtime import contract, evidence
from halcon_mcp.runtime.contract import (
    DEFAULT_TIMEOUT_SECONDS,
    INPUT_SOURCE_DECLARED,
    INPUT_SOURCE_ICONIC,
    INPUT_SOURCE_STATIC,
    KIND_CANCELLED,
    KIND_INVALID_REQUEST,
    KIND_OBJECT_NOT_FOUND,
    KIND_TIMEOUT,
    KIND_UNKNOWN,
    MAX_DIAGNOSTIC_CHARS,
    STATUS_CANCELLED,
    STATUS_EXIT_CODES,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_REJECTED,
    STATUS_TIMEOUT,
    STATUS_WORKER_CRASHED,
    ContractError,
    InspectRequest,
    RunRecord,
    RunRequest,
    RuntimeFailure,
    ValidateRequest,
    build_display_warnings,
    discover_input_paths,
    file_sha256,
    fit_budget,
    hash_inputs,
    new_run_id,
    resolve_object_ref,
    rewrite_constants,
    snapshot_hashes,
)
from halcon_mcp.runtime.input_discovery import (
    MAX_DIR_INPUT_BYTES,
    MAX_DIR_INPUTS,
    DirectoryInputs,
    expand_input_directories,
)
from halcon_mcp.versioning import (
    RuntimeIdentity,
    VersionPolicyError,
    halcon_bin_from_path,
    read_install_version,
)
from halcon_mcp.writers.hdevelop import HDevelopWriteError

WORKER_MODULE = "halcon_mcp.runtime.worker"
# 第一次运行要加载 HALCON（1–3 s），之后每个作业 ~10 ms；这个上限只防呆。
WORKER_BOOT_TIMEOUT_SECONDS = 120.0
MAX_STDOUT_CAPTURE = 64 * 1024


class RuntimeUnavailable(RuntimeError):
    """Runtime 执行条件不满足（缺绑定 / 缺解释器 / 执行未启用）。"""


class WorkerStartError(RuntimeError):
    """Worker 进程拉不起来；``detail`` 供上层转成结构化错误。"""


def find_worker_python(
    explicit: Path | None = None, *, home: Path | None = None, halcon_bin: Path | None = None
) -> Path:
    """确定执行 Worker 的解释器：必须装了 ``halcon`` 绑定的那个。

    优先级：显式参数 → 环境变量 ``HALCON_MCP_RUNTIME_PYTHON`` →
    项目内 ``.venv-runtime`` → 当前解释器（仅当它自己装了绑定）。

    **显式指定（参数或环境变量）但不可用时直接报错，不静默回退**：用户已经说
    清楚用哪个解释器，悄悄换一个会让「为什么执行的还是旧版本」无从排查。
    """
    for source, candidate in (
        ("--runtime-python", explicit),
        ("HALCON_MCP_RUNTIME_PYTHON", _env_python()),
    ):
        if candidate is None:
            continue
        if not candidate.is_file():
            raise RuntimeUnavailable(f"{source} 指向的解释器不存在: {candidate}")
        if not _has_binding(candidate, home=home, halcon_bin=halcon_bin):
            error = _binding_error(candidate, home=home, halcon_bin=halcon_bin)
            raise RuntimeUnavailable(
                f"{source} 指向的解释器 Runtime 身份校验失败: {candidate}；"
                f"{error or '请安装官方 mvtec-halcon 绑定并配置 HALCON DLL。'}"
            )
        return candidate
    project_root = Path(__file__).resolve().parents[3]
    for suffix in ("Scripts/python.exe", "bin/python"):
        candidate = project_root / ".venv-runtime" / suffix
        if candidate.is_file() and _has_binding(candidate, home=home, halcon_bin=halcon_bin):
            return candidate
    # 安装版优先使用指定安装根中的私有 Runtime。
    from halcon_mcp.config import default_home

    runtime_home = home or default_home()
    installed = runtime_home / "runtime" / ".venv" / "Scripts" / "python.exe"
    if installed.is_file() and _has_binding(installed, home=runtime_home, halcon_bin=halcon_bin):
        return installed
    current = Path(sys.executable)
    if _has_binding(current, home=runtime_home, halcon_bin=halcon_bin):
        return current
    raise RuntimeUnavailable(
        "找不到装了官方 Python 绑定（mvtec-halcon）的解释器。"
        "M9 的执行 Worker 必须在独立 Runtime 环境里运行："
        "设置 HALCON_MCP_RUNTIME_PYTHON 指向该解释器，或创建项目内 .venv-runtime。"
        "只读知识 MCP 不需要这个环境。"
    )


def _env_python() -> Path | None:
    raw = os.environ.get("HALCON_MCP_RUNTIME_PYTHON")
    if not raw or not raw.strip():
        return None
    return Path(raw.strip())


_EXTERNAL_PYTHON_SPAWN_LOCK = threading.RLock()


@contextlib.contextmanager
def _external_python_dll_path() -> Iterator[None]:
    """Do not pass PyInstaller's embedded DLL directory to a system Python.

    PyInstaller uses SetDllDirectoryW(_MEIPASS) for its own imports. Windows
    inherits that setting on CreateProcess, so a Python 3.12 Worker can try
    loading a bundled Python 3.13 DLL when importing ctypes. Restore the exact
    previous directory after spawning the external interpreter.
    """
    if os.name != "nt" or not getattr(sys, "frozen", False):
        yield
        return

    kernel32 = ctypes.windll.kernel32
    directory = ctypes.create_unicode_buffer(32768)
    with _EXTERNAL_PYTHON_SPAWN_LOCK:
        size = kernel32.GetDllDirectoryW(len(directory), directory)
        if size >= len(directory):
            raise OSError("GetDllDirectoryW returned an oversized DLL search path")
        previous = directory.value if size else None
        if not kernel32.SetDllDirectoryW(None):
            raise OSError("Could not reset the frozen application's DLL directory")
        try:
            yield
        finally:
            kernel32.SetDllDirectoryW(previous)


def _binding_identity(
    python: Path, env: dict[str, str] | None = None, *, halcon_bin: Path | None = None
) -> RuntimeIdentity | None:
    """Import the target binding, run its smoke test and cache successful identities."""
    probe_env = dll_env(explicit_bin=halcon_bin) if env is None else env
    candidates = [path for path in _halcon_bin_candidates(probe_env) if _valid_halcon_bin(path)]
    selected_bin = candidates[0] if candidates else None
    if selected_bin is None:
        selected_bin = halcon_bin_from_path(probe_env.get("PATH", ""))
    install_version: str | None = None
    if selected_bin is not None:
        try:
            install_version = str(read_install_version(selected_bin.parent.parent))
        except (OSError, VersionPolicyError):
            if candidates:
                return None
            install_version = None
    key = (
        os.path.normcase(str(python.resolve())),
        os.path.normcase(str(selected_bin.resolve())) if selected_bin is not None else "",
        install_version or "",
        os.path.normcase(probe_env.get("PATH", "")),
        _clean_path_value(probe_env.get("HALCONROOT", "")),
        _clean_path_value(probe_env.get("HALCON_MCP_HALCON_BIN", "")),
        _clean_path_value(probe_env.get("HALCON_MCP_HOME", "")),
    )
    cached = _BINDING_CACHE.get(key)
    if cached is not None:
        return cached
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
        with _external_python_dll_path():
            proc = subprocess.run(
                [str(python), "-c", script], capture_output=True, timeout=60, text=True,
                encoding="utf-8", errors="replace", check=False, env=probe_env,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"exit={proc.returncode} stderr={proc.stderr[-800:]!r}")
        values = json.loads(proc.stdout.splitlines()[-1])
        if selected_bin is None:
            selected_bin = halcon_bin_from_path(probe_env.get("PATH", ""))
        if selected_bin is None:
            raise RuntimeError("HALCON import/smoke test passed, but PATH has no directory containing halcon.dll")
        if install_version is None:
            install_version = str(read_install_version(selected_bin.parent.parent))
            key = (
                *key[:1],
                os.path.normcase(str(selected_bin.resolve())),
                install_version,
                *key[3:],
            )
        identity = RuntimeIdentity.validate(
            install_version,
            str(values["binding"]),
            str(values["native"]),
            values.get("distribution"),
        )
    except (
        OSError, subprocess.SubprocessError, RuntimeError, ValueError, IndexError, KeyError, TypeError,
    ) as exc:
        print(
            f"[halcon-runtime] Runtime identity probe failed: exe={python} error={exc}",
            file=sys.stderr,
        )
        _BINDING_ERRORS[key] = str(exc)
        return None
    _BINDING_ERRORS.pop(key, None)
    _BINDING_CACHE[key] = identity
    return identity


def _has_binding(
    python: Path, *, home: Path | None = None, halcon_bin: Path | None = None
) -> bool:
    env = dict(os.environ)
    if home is not None:
        env["HALCON_MCP_HOME"] = str(home)
    return _binding_identity(python, dll_env(env, explicit_bin=halcon_bin)) is not None


_BINDING_CACHE: dict[tuple[str, ...], RuntimeIdentity] = {}
_BINDING_ERRORS: dict[tuple[str, ...], str] = {}


def _binding_error(
    python: Path, *, home: Path | None = None, halcon_bin: Path | None = None
) -> str | None:
    env = dict(os.environ)
    if home is not None:
        env["HALCON_MCP_HOME"] = str(home)
    if halcon_bin is not None:
        env["HALCON_MCP_HALCON_BIN"] = str(halcon_bin)
    probe_env = dll_env(env, explicit_bin=halcon_bin)
    selected = next(
        (path for path in _halcon_bin_candidates(probe_env) if _valid_halcon_bin(path)), None,
    ) or halcon_bin_from_path(probe_env.get("PATH", ""))
    install_version = ""
    if selected is not None:
        try:
            install_version = str(read_install_version(selected.parent.parent))
        except (OSError, VersionPolicyError) as exc:
            return str(exc)
    elif not probe_env.get("PATH"):
        return "未找到 HALCON DLL 目录或含 halcon.dll 的继承 PATH 项。"
    key = (
        os.path.normcase(str(python.resolve())),
        os.path.normcase(str(selected.resolve())) if selected is not None else "",
        install_version,
        os.path.normcase(probe_env.get("PATH", "")),
        _clean_path_value(probe_env.get("HALCONROOT", "")),
        _clean_path_value(probe_env.get("HALCON_MCP_HALCON_BIN", "")),
        _clean_path_value(probe_env.get("HALCON_MCP_HOME", "")),
    )
    return _BINDING_ERRORS.get(key)


def _clean_path_value(value: str) -> str:
    return value.strip().strip('"').strip()


def _valid_halcon_bin(path: Path) -> bool:
    try:
        return path.is_dir() and (path / "halcon.dll").is_file()
    except OSError:
        return False


def _halcon_bin_candidates(env: Mapping[str, str], explicit_bin: Path | None = None) -> list[Path]:
    candidates: list[Path] = []
    if explicit_bin is not None:
        candidates.append(explicit_bin.expanduser())
    raw_bin = _clean_path_value(env.get("HALCON_MCP_HALCON_BIN", ""))
    if raw_bin:
        candidates.append(Path(raw_bin))
    raw_root = _clean_path_value(env.get("HALCONROOT", ""))
    if raw_root:
        candidates.append(Path(raw_root) / "bin" / "x64-win64")
    from halcon_mcp.config import load_config

    home = Path(_clean_path_value(env["HALCON_MCP_HOME"])) if env.get("HALCON_MCP_HOME") else None
    configured = load_config(home).halcon_root
    if configured is not None:
        candidates.append(configured / "bin" / "x64-win64")
    from halcon_mcp.discovery import registry_candidates

    candidates.extend(root / "bin" / "x64-win64" for root in registry_candidates())
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(_clean_path_value(str(candidate))))
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def dll_env(
    base: dict[str, str] | None = None, *, explicit_bin: Path | None = None
) -> dict[str, str]:
    """Prepend one selected HALCON bin; preserve inherited PATH for PATH-only setups."""
    env = dict(os.environ if base is None else base)
    raw_bin = _clean_path_value(env.get("HALCON_MCP_HALCON_BIN", ""))
    if explicit_bin is not None and not _valid_halcon_bin(explicit_bin.expanduser()):
        raise RuntimeUnavailable(f"显式 HALCON bin 目录无效或缺少 halcon.dll: {explicit_bin}")
    elif raw_bin and not _valid_halcon_bin(Path(raw_bin)):
        print(
            f"[halcon-runtime] Ignoring invalid HALCON_MCP_HALCON_BIN: {raw_bin}",
            file=sys.stderr,
        )
        env.pop("HALCON_MCP_HALCON_BIN", None)
    all_candidates = _halcon_bin_candidates(env, explicit_bin)
    candidates = [path for path in all_candidates if _valid_halcon_bin(path)]
    selected = candidates[0] if candidates else None
    selected_key = os.path.normcase(os.path.abspath(selected)) if selected is not None else None
    seen = {selected_key} if selected_key is not None else set()
    parts: list[str] = []
    for raw in env.get("PATH", "").split(os.pathsep):
        part = _clean_path_value(raw)
        if not part:
            continue
        key = os.path.normcase(os.path.abspath(part))
        if key not in seen:
            seen.add(key)
            parts.append(part)
    env["PATH"] = os.pathsep.join([str(selected), *parts]) if selected else os.pathsep.join(parts)
    if selected is not None:
        env["HALCON_MCP_HALCON_BIN"] = str(selected)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUNBUFFERED", "1")
    if getattr(sys, "frozen", False):
        frozen_root = getattr(sys, "_MEIPASS", None)
        if frozen_root is None:
            raise RuntimeUnavailable("冻结进程缺少 PyInstaller _MEIPASS")
        package_root = Path(str(frozen_root)) / "worker_source"
    else:
        package_root = Path(__file__).resolve().parents[2]
    existing_pythonpath = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    if str(package_root) not in existing_pythonpath:
        existing_pythonpath.insert(0, str(package_root))
    env["PYTHONPATH"] = os.pathsep.join(existing_pythonpath)
    return env


def active_runtime_identity(
    *, python: Path | None = None, home: Path | None = None, halcon_bin: Path | None = None
) -> tuple[RuntimeIdentity, Path]:
    """Return the verified Runtime identity and its exact native installation bin."""
    env = dict(os.environ)
    if home is not None:
        env["HALCON_MCP_HOME"] = str(home)
    child_env = dll_env(env, explicit_bin=halcon_bin)
    interpreter = find_worker_python(python, home=home, halcon_bin=halcon_bin)
    identity = _binding_identity(interpreter, child_env, halcon_bin=halcon_bin)
    if identity is None:
        detail = _binding_error(interpreter, home=home, halcon_bin=halcon_bin)
        raise RuntimeUnavailable(detail or "Runtime HALCON 身份校验失败。")
    selected = next(
        (candidate for candidate in _halcon_bin_candidates(child_env) if _valid_halcon_bin(candidate)),
        None,
    ) or halcon_bin_from_path(child_env.get("PATH", ""))
    if selected is None:
        raise RuntimeUnavailable("Runtime 已通过 binding smoke，但无法从 DLL 搜索路径定位 HALCON 安装根。")
    return identity, selected


def _kill_tree(proc: subprocess.Popen[bytes], *, timeout: float = 10.0) -> dict[str, Any]:
    """强制结束进程树并返回可核对的证据。"""
    evidence: dict[str, Any] = {"pid": proc.pid, "returncode_before": proc.poll()}
    if proc.poll() is not None:
        evidence["already_exited"] = True
        return evidence
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            evidence["taskkill"] = True
    else:
        # POSIX 分支：Windows 的 typeshed 不含 killpg/getpgid，所以用 getattr 取。
        killpg = getattr(os, "killpg", None)
        getpgid = getattr(os, "getpgid", None)
        sigkill = getattr(signal, "SIGKILL", None)
        if killpg is not None and getpgid is not None and sigkill is not None:
            with contextlib.suppress(OSError):
                killpg(getpgid(proc.pid), sigkill)
                evidence["killpg"] = True
    with contextlib.suppress(OSError):
        proc.kill()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        evidence["wait_timeout"] = True
    evidence["returncode_after"] = proc.poll()
    return evidence


def _pid_alive(pid: int) -> bool | None:
    """PID 是否存活；Windows 探测失败或结果不完整时返回 ``None``。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        output = proc.stdout.strip()
        if proc.returncode != 0 or not output or proc.stderr.strip():
            return None
        lowered = output.casefold()
        if "error" in lowered or "denied" in lowered or "unavailable" in lowered:
            return None
        # 本地化提示仅作查询回执；退出须由原生同步句柄证实，冲突保持未知。
        state = evidence.pid_state(pid)
        if any(str(pid) == token for line in output.splitlines() for token in line.split()):
            return None if state == "dead" else True
        return False if state == "dead" else None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def _summarize_stdout(raw: str) -> dict[str, Any]:
    """保留 Worker stdout 的尾部，供诊断；同时标记是否出现非协议内容。"""
    lines = [line for line in raw.splitlines() if line.strip()]
    return {
        "lines": len(lines),
        "bytes": len(raw),
        "tail": raw[-MAX_STDOUT_CAPTURE:],
        "non_protocol_lines": [
            line for line in lines if not line.startswith("WORKER_DONE") and not line.startswith("WORKER_ERROR")
        ][:20],
    }


@dataclass
class RuntimeWorkerConfig:
    """Runtime 控制器配置。``enabled=False`` 时所有执行工具返回结构化拒绝。"""

    enabled: bool = True
    python: Path | None = None
    runs_dir: Path | None = None
    home: Path | None = None
    halcon_bin: Path | None = None
    work_dir: Path | None = None
    default_timeout_seconds: float = 60.0
    # 授权工作目录：脚本必须位于其中之一。空表示不限制（仅供本机 CLI 使用）；
    # Runtime MCP 默认把项目/安装根作为唯一根，避免被当成任意路径执行器。
    allowed_roots: tuple[Path, ...] = ()

    def resolved_runs_dir(self) -> Path:
        """运行记录目录，**必须绝对路径**。

        实测（M9）：``HDevProgram`` 会把进程 CWD 改到脚本所在目录，若这里返回
        相对路径，Worker 的 job/result 文件就会被写进用户脚本目录（本机实测曾
        落到 ``halcon test/``）。所有传给 Worker 的路径都必须是绝对的。
        """
        base = (
            self.runs_dir
            if self.runs_dir is not None
            else (self.home or Path.cwd()) / "users" / "runtime" / "runs"
        )
        return Path(os.path.abspath(base))

    def resolved_work_dir(self) -> Path:
        if self.work_dir is not None:
            return Path(os.path.abspath(self.work_dir))
        return self.resolved_runs_dir().parent / "work"


@dataclass
class _WorkerProcess:
    proc: subprocess.Popen[bytes]
    stderr_path: Path
    epoch: str = field(default_factory=lambda: uuid.uuid4().hex)

    def alive(self) -> bool:
        return self.proc.poll() is None


class RuntimeController:
    """单会话 Runtime 控制器：一次一个 Worker 进程，串行执行作业。

    之所以串行：HDevEngine 配置是**进程级 singleton**（M8 T8-4），同一进程里的
    两个 engine 共享 procedure 路径与已加载集合，并发执行无法保证互不干扰。
    """

    def __init__(
        self,
        config: RuntimeWorkerConfig,
        *,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self._worker: _WorkerProcess | None = None
        self._worker_start_proc: subprocess.Popen[bytes] | None = None
        self._restarts = 0
        self._on_event = on_event
        self._closed = False
        # 验证使用独占控制器；归属探针需要看到它，而不是普通 run 的 Worker。
        self._validation_controller: RuntimeController | None = None
        self._validation_run_id: str | None = None
        # Ticket #8：最后一次被结束的 Worker 顶层 PID。取消/断连清理之后 ``_worker``
        # 已被丢弃，调用方仍要核对「那棵进程树确实退出」，因此把 PID 留一份。
        self.last_worker_pid: int | None = None
        # M11：view_id → 创建它的 Worker epoch。Worker 重启后 epoch 变化，
        # 凭这个映射才能把失效原因说成 worker_restarted，而不是含糊的 not_in_worker。
        self._view_epochs: dict[str, str] = {}
        # Ticket #10：最近一次 ``mark_active`` 的结果，供运行回执披露写失败。
        self._owner_write: dict[str, Any] = {"written": True}

    # -- 生命周期 ----------------------------------------------------------

    def ensure_worker(self) -> _WorkerProcess:
        if self._closed:
            raise RuntimeUnavailable("RuntimeController 已关闭")
        if self._worker_start_proc is not None:
            raise WorkerStartError("Worker 已启动，但启动状态未能登记")
        if self._worker is not None and self._worker.alive():
            return self._worker
        if self._worker is not None:
            # 上一个进程已死：记录并丢弃句柄，下次拉起新进程（T9-2 的重启路径）。
            self._restarts += 1
            self._worker = None
        try:
            python = find_worker_python(
                self.config.python, home=self.config.home, halcon_bin=self.config.halcon_bin
            )
            work_dir = self.config.resolved_work_dir()
            work_dir.mkdir(parents=True, exist_ok=True)
            stderr_path = work_dir / f"worker-{uuid.uuid4().hex[:8]}.stderr.log"
            creation: dict[str, Any] = {}
            kwargs: dict[str, Any] = {}
            if os.name == "nt":
                # 独立进程组：任务管理器/taskkill /T 能一次收掉整棵树。
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            epoch = uuid.uuid4().hex
            base_env = dict(os.environ)
            if self.config.home is not None:
                base_env["HALCON_MCP_HOME"] = str(self.config.home)
            env = dll_env(base_env, explicit_bin=self.config.halcon_bin)
            env["HALCON_MCP_WORKER_EPOCH"] = epoch
        except (RuntimeUnavailable, OSError):
            raise
        except Exception as exc:
            raise WorkerStartError(f"无法准备 Worker 进程: {exc}") from exc
        try:
            handle = stderr_path.open("wb")
        except OSError:
            raise
        except Exception as exc:
            raise WorkerStartError(f"无法准备 Worker 标准错误日志: {exc}") from exc
        try:
            with _external_python_dll_path():
                proc = subprocess.Popen(
                    [str(python), "-m", WORKER_MODULE],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=handle,
                    cwd=str(work_dir),
                    env=env,
                    **creation,
                    **kwargs,
                )
                self._worker_start_proc = proc
                self._worker = _WorkerProcess(proc=proc, stderr_path=stderr_path, epoch=epoch)
                self._worker_start_proc = None
        except Exception as exc:
            if self._worker is not None or self._worker_start_proc is not None:
                raise
            raise WorkerStartError(f"无法启动 Worker 进程: {exc}") from exc
        finally:
            with contextlib.suppress(Exception):
                handle.close()
        return self._worker

    def close(self) -> None:
        """回收 Worker：先关 stdin 让它自然退出，超时再杀整棵树。"""
        self._closed = True
        worker = self._worker
        proc = worker.proc if worker is not None else self._worker_start_proc
        self._worker = None
        self._worker_start_proc = None
        if proc is None:
            return
        self.last_worker_pid = proc.pid
        if proc.stdin is not None:
            with contextlib.suppress(OSError):
                proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
        with contextlib.suppress(OSError):
            proc.stdout.close() if proc.stdout else None

    def __enter__(self) -> RuntimeController:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- 运行 --------------------------------------------------------------

    def validate(
        self, request: ValidateRequest, *, cancel_event: Any = None
    ) -> dict[str, Any]:
        """授权明文的全部验证副本随源码工作目录回收。"""
        from halcon_mcp.readers.cleanup import (
            cleanup_source_paths,
            record_source_artifacts,
            source_workspace,
        )

        workspace = source_workspace(Path(os.path.abspath(request.script)))
        if workspace is None:
            return self._validate(request, cancel_event=cancel_event)
        from halcon_mcp.security.paths import UnsafePathError, validate_child_path

        source = Path(os.path.abspath(request.script))
        self._check_allowed(source)
        try:
            if ".." in Path(request.script).expanduser().parts:
                raise UnsafePathError("授权明文路径不得包含父目录穿越")
            roots = self.config.allowed_roots or (Path(workspace.anchor),)
            validate_child_path(roots, source)
            validate_child_path(roots, workspace / ".verification-scope", require_file=False)
        except UnsafePathError as exc:
            raise ContractError("授权明文或验证目录路径校验失败", kind="path_not_allowed") from exc
        checks = workspace / "checks" / uuid.uuid4().hex
        isolated = RuntimeController(replace(self.config, runs_dir=checks / "runs",
                                              work_dir=checks / "work"))
        self._validation_controller = isolated
        try:
            return isolated._validate(request, cancel_event=cancel_event)
        finally:
            isolated.close()
            self._validation_controller = None
            try:
                record_source_artifacts(workspace, [path for path in checks.rglob("*") if path.is_file()])
            except Exception:
                cleanup_source_paths([(checks, "tree")], {}, committed=False)
                raise

    def _validate(
        self, request: ValidateRequest, *, cancel_event: Any = None
    ) -> dict[str, Any]:
        """``validate_hdevelop``：只加载不执行。"""
        from halcon_mcp.runtime.validation import (
            changed_sources,
            format_failure_candidate,
            prepare_validation,
        )

        deadline = time.monotonic() + request.timeout_seconds
        # 先建立运行记录，再解析目标路径；这样所有预检 ContractError 都有可追溯
        # 的 run_id/run_dir，清理侧也不会看到没有终态的 active 目录。
        run_id = new_run_id()
        run_dir = self._prepare_run_dir(run_id)
        script = request.script
        source_identities: dict[Path, str] = {}
        try:
            script = _resolve_script(request.script, library=True)
            self._check_allowed(script)
            prepared = prepare_validation(
                script,
                run_dir / "sources",
                request.procedure,
                request.expected_sha256,
                request.validation_level,
                self._check_allowed,
                cancel_event,
                deadline,
                source_identities=source_identities,
            )
        except (OSError, ContractError, HDevelopWriteError) as exc:
            if isinstance(exc, OSError):
                exc = ContractError(str(exc), kind="source_unavailable")
            elif isinstance(exc, HDevelopWriteError):
                exc = ContractError(
                    str(exc),
                    kind="candidate_generation_failed",
                    details={"error_type": type(exc).__name__, "location": exc.location},
                )
            if (
                exc.kind == "program_format"
                and script.suffix.lower() == ".hdev"
                and request.validation_level != "structure"
                and request.procedure in (None, "main")
            ):
                try:
                    prepared = format_failure_candidate(
                        script, run_dir / "sources", request.validation_level,
                        request.expected_sha256,
                    )
                except (OSError, ContractError) as candidate_exc:
                    candidate_exc = self._reject_validation_exception(
                        candidate_exc, run_id=run_id, run_dir=run_dir,
                        script=script, request=request, source_sha=source_identities.get(script),
                        kind="candidate_generation_failed",
                    )
                    raise candidate_exc
                except Exception as candidate_exc:
                    self._reject_validation_exception(
                        candidate_exc, run_id=run_id, run_dir=run_dir,
                        script=script, request=request, source_sha=source_identities.get(script),
                        kind="candidate_generation_failed",
                    )
                    raise
            else:
                self._reject_validation_exception(
                    exc, run_id=run_id, run_dir=run_dir,
                    script=script, request=request, source_sha=source_identities.get(script),
                    kind="preparation_failed",
                )
                raise exc
        except Exception as original_exc:
            self._reject_validation_exception(
                original_exc, run_id=run_id, run_dir=run_dir,
                script=script, request=request, source_sha=source_identities.get(script),
                kind="preparation_failed",
            )
            raise
        try:
            script_sha = prepared["target"]["file_sha256"]
            stale = changed_sources(
                [prepared["target"], *prepared["dependencies"]], prepared["imports"]
            )
            candidate = Path(prepared["candidate"])
            job = {
                "job_id": run_id,
                "kind": "validate",
                "script": str(candidate),
                "procedure": prepared["target"]["procedure"],
                "validation": prepared,
                "location_source": {
                    "executed_file": prepared["engine_file"], "original_file": str(script),
                    "target_candidate_file": str(candidate), "isolated_copy": True,
                    "constants_rewritten": False,
                    "original_matches_executed": prepared["engine_file"] == str(candidate)
                    and prepared["target"]["candidate_sha256"] == script_sha,
                    "candidate_sources": [prepared["target"], *prepared["dependencies"]],
                    "note": "位置首先属于实际加载源码；driver 与跨文件错误归属待可确认来源后披露",
                },
            }
        except Exception as prep_exc:
            self._reject_validation_exception(
                prep_exc, run_id=run_id, run_dir=run_dir,
                script=script, request=request, source_sha=source_identities.get(script),
                kind="preparation_failed",
            )
            raise
        if stale:
            stale_exc = ContractError(
                f"验证准备期间来源变化: {stale}", kind="stale_source",
                details={"stale_sources": stale},
            )
            self._annotate_validation_error(
                stale_exc, run_id=run_id, run_dir=run_dir,
                script=script, request=request, source_sha=source_identities.get(script),
            )
            self._finish_validation_rejection(run_dir, request, script, stale_exc)
            raise stale_exc
        if request.validation_level == "structure":
            outcome: dict[str, Any] = {
                "status": STATUS_OK,
                "result": prepared,
                "duration_ms": 0,
                "worker": {"started": False},
            }
        else:
            # 验证独占新进程，归属探针与运行 Worker 的对象引用保持隔离。
            isolated = RuntimeController(self.config)
            isolated._validation_run_id = run_id
            self._validation_controller = isolated
            try:
                outcome = isolated._dispatch(
                    job, run_dir=run_dir, timeout_seconds=request.timeout_seconds,
                    cancel_event=cancel_event, deadline_at=deadline,
                )
            except OSError as exc:
                outcome = {
                    "status": STATUS_FAILED, "result": None, "duration_ms": 0,
                    "worker": {"pid": isolated._worker.proc.pid if isolated._worker else isolated.last_worker_pid},
                    "failure": RuntimeFailure(
                        kind="validation_dispatch_failed", message=str(exc),
                        details={"error_type": type(exc).__name__, "errno": exc.errno},
                    ),
                }
            finally:
                isolated.close()
                if self._validation_controller is isolated:
                    self._validation_controller = None
            pid = outcome["worker"].get("pid") or 0
            try:
                alive = _pid_alive(pid)
            except Exception as exc:
                alive = None
                outcome["worker"]["exit_probe_error"] = f"{type(exc).__name__}: {exc}"
            outcome["worker"].update(isolation="dedicated_process", recycled=alive is False,
                                     top_pid_alive_after=alive)
        payload = outcome["result"] or {}
        status = outcome["status"]
        validation_terminal = (
            request.validation_level == "structure" or outcome["worker"]["recycled"]
        )
        if not validation_terminal and status == STATUS_OK:
            status = STATUS_FAILED
            outcome["failure"] = RuntimeFailure(
                kind="worker_cleanup_failed", message="验证 Worker 退出尚未确认，证据目录继续受保护",
            )
        stale = changed_sources([prepared["target"], *prepared["dependencies"]], prepared["imports"])
        if stale:
            status = STATUS_FAILED
            outcome["failure"] = RuntimeFailure(
                kind="stale_source", message="验证期间来源变化",
                details={"stale_sources": stale},
            )
            payload["stale_sources"] = stale
        result: dict[str, Any] = {
            "run_id": run_id,
            "status": status,
            "exit_status": STATUS_EXIT_CODES.get(status, 1),
            "ok": status == STATUS_OK,
            "script": str(script),
            "script_sha256": script_sha,
            "halcon_version": payload.get("halcon_version", ""),
            "duration_ms": outcome["duration_ms"],
            "kind": payload.get("kind"),
            "procedures": payload.get("procedures", []),
            "loaded": payload.get("loaded", status == STATUS_OK and request.validation_level != "structure"),
            "worker": outcome["worker"],
            "run_dir": str(run_dir),
        }
        for key in (
            "target",
            "dependencies",
            "coverage",
            "validation_level",
            "body_verified",
            "executed",
            "imports",
        ):
            result[key] = payload.get(key, prepared[key])
        result["dependency_inventory_scope"] = prepared.get("dependency_inventory_scope", "unavailable")
        for key in (
            "environment", "stale_sources", "dependency_bindings", "snapshot_verified", "candidate_sources",
            "install_version", "binding_version", "native_version", "distribution_version",
            "compatibility", "version_warnings", "knowledge_available", "knowledge_version", "knowledge_compatibility",
            "knowledge_warnings", "source_version_warnings",
        ):
            if key in payload:
                result[key] = payload[key]
        for key in (
            "control_var_names",
            "used_procedures",
            "local_procedures",
            "entry_procedure",
            "input_control_params",
            "output_control_params",
            "cwd_restore",
        ):
            if key in payload:
                result[key] = payload[key]
        if status != STATUS_OK:
            failure = outcome.get("failure") or RuntimeFailure(
                kind=KIND_UNKNOWN, message="未取得 Worker 结果"
            )
            failure_payload = failure.as_dict()
            failure_details = dict(failure_payload.get("details") or {})
            failure_details.update(run_id=run_id, run_dir=str(run_dir))
            failure_payload["details"] = failure_details
            result["failure"] = failure_payload
        self._finish_run_record(run_dir, result, validation_terminal=validation_terminal)
        self._attach_owner_note(result)
        return result

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        """``run_hdevelop``：真实执行并采集结果。"""
        script = _resolve_script(request.script)
        self._check_allowed(script)
        run_id = new_run_id()
        run_dir = self._prepare_run_dir(run_id)
        try:
            script_sha = file_sha256(script)
            script_text = script.read_text(encoding="utf-8-sig")
            executed, rewrite = self._prepare_executed_copy(
                script, script_text, request.constants, run_dir
            )
            executed_sha = file_sha256(executed)
            directory_inputs = expand_input_directories(
                request.extra_input_dirs,
                executed.read_text(encoding="utf-8-sig") if executed != script else script_text,
                script.parent,
            )
            # Ticket #3 / P1：输入指纹必须在**执行前**采样。执行后再取哈希会把
            # 「运行期间同一路径被换成另一张图」误记成实际执行的输入（回执里的路径写
            # 的是 A，事后读到的却是 B 的内容）。执行后再采一次只用于核对稳定性。
            declared_fields = _declared_input_fields(request, directory_inputs)
            inputs_before = snapshot_hashes(
                _candidate_input_paths(request, script_text, script.parent, directory_inputs),
                declared_fields=declared_fields,
            )

            from halcon_mcp.runtime.source_location import collect_run_sources

            sources = collect_run_sources(
                script, executed, request.procedure, self._check_allowed,
                request.deadline_at or time.monotonic() + request.timeout_seconds, cancel_event,
                original_sha256=script_sha,
            )
            job = {
                "job_id": run_id,
                "kind": "run",
                "script": str(executed),
                "procedure": request.procedure,
                # Ticket #38：位置先是**实际送入 HDevEngine 的那份文件**；只有原件与副本
                # 的 body 节点结构完全一致时才声称原件 physical_line 相同（见
                # ``_location_source``），绝不让 constants 改写把行号悄悄挪位。
                "location_source": {
                    **_location_source(script, executed, constants_changed=executed != script),
                    **sources,
                },
                "parameters": dict(request.parameters),
                "iconic_inputs": {
                    name: str(Path(path).resolve())
                    for name, path in request.iconic_inputs.items()
                },
                "outputs": list(request.outputs),
                "capture_policy": request.capture_policy,
                "timeout_seconds": request.timeout_seconds,
                "iconic": [],
                "sample": request.sample.as_dict(),
                # M10：捕获清单交给 Worker，执行成功后引用留在**同一个** Worker 进程里，
                # 后续 inspect_runtime 才能按 run_id/object_ref 找到它们。
                "capture": {
                    "run_id": run_id,
                    "iconic": list(request.capture_iconic),
                    "control": list(request.capture_control),
                },
            }
        except Exception as exc:
            self._finish_pre_dispatch_rejection(run_dir, script, request, exc)
            raise
        outcome = self._dispatch(
            job,
            run_dir=run_dir,
            timeout_seconds=request.timeout_seconds,
            cancel_event=cancel_event,
            # Ticket #9：把**绝对截止**传下去，而不是只在调用方算一次剩余预算。
            # 准备阶段（脚本读取、哈希、隔离改写、ensure_worker）都在 ``_dispatch``
            # 里、在阻塞等待之前发生，只有这里重新取剩余时间才能把它们计入预算。
            deadline_at=request.deadline_at,
        )
        payload = outcome["result"] or {}
        status = outcome["status"]
        failure = outcome.get("failure")
        if failure is None and status == STATUS_OK and payload.get("variable_errors"):
            # 变量读不到不是执行失败（HALCON 已跑完），但必须如实披露。
            pass
        inputs = _hash_run_inputs(
            request, script_text, script.parent, payload, status, inputs_before, directory_inputs
        )
        record = RunRecord(
            run_id=run_id,
            status=status,
            exit_status=STATUS_EXIT_CODES.get(status, 1),
            script=str(script),
            procedure=request.procedure,
            mode="procedure" if request.targets_procedure else "program",
            halcon_version=str(payload.get("halcon_version", "")),
            started_at=str(outcome["started_at"]),
            finished_at=str(outcome["finished_at"]),
            duration_ms=float(outcome["duration_ms"]),
            script_sha256=script_sha,
            executed_script_sha256=executed_sha,
            executed_script=str(executed),
            isolated_copy=executed != script,
            constants_applied=dict(rewrite.applied),
            constants_skipped=dict(rewrite.skipped),
            inputs=inputs,
            variables=dict(payload.get("variables") or {}),
            iconic=dict(payload.get("iconic") or {}),
            failure=failure,
            worker=outcome["worker"],
            sample=request.sample.as_dict(),
            request={
                "parameters": dict(request.parameters),
                "iconic_inputs": {
                    name: str(path) for name, path in request.iconic_inputs.items()
                },
                "constants": dict(request.constants),
                "outputs": list(request.outputs),
                # Ticket #5：映射随 run.json 落盘，compare_runs 才能用同一套契约
                # 读取历史运行（而不是回头猜硬币命名）。**只在真的声明过时**写这个
                # 字段：``RunRequest.output_mapping`` 的缺省值是空 dict，原样落盘会
                # 让「没声明」在历史记录里长得像「声明了一个空映射」（非法），
                # 于是 compare_runs 把这类 run 全部判成无法读取。字段缺失才是
                # 「没声明」，由 ``output_mapping_from_dict`` 按旧语义处理。
                **(
                    {"output_mapping": dict(request.output_mapping)}
                    if request.output_mapping
                    else {}
                ),
                # 「是否显式声明」单独落盘：历史 ``{}`` 与字段缺失都要按未声明处理，
                # 而这个身份无法从映射内容倒推（见 ``is_mapping_declared``）。
                "mapping_declared": bool(request.mapping_declared),
                "capture_iconic": list(request.capture_iconic),
                "capture_control": list(request.capture_control),
                "capture_policy": request.capture_policy,
                "timeout_seconds": request.timeout_seconds,
            },
            source_unchanged=_sha_unchanged(script, script_sha),
        )
        result = record.as_dict()
        if directory_inputs.directories:
            result["input_directories"] = directory_inputs.directories
        if directory_inputs.truncated:
            result["inputs_truncated"] = True
            result["inputs_truncation_note"] = (
                f"目录输入非递归展开已截断：合计上限 {MAX_DIR_INPUTS} 个文件 / "
                f"{MAX_DIR_INPUT_BYTES} 字节。"
            )
        input_warnings = directory_inputs.untracked_warnings(inputs, request.extra_inputs)
        if input_warnings:
            result["inputs_untracked"] = True
            result["input_warnings"] = input_warnings
        for key in (
            "capture_skipped",
            "available_control_vars",
            "dev_calls",
            "dev_closed_windows",
            "declared_output_control_params",
            "applied_parameters",
            "applied_iconic_inputs",
            "variable_errors",
            "install_version",
            "binding_version",
            "native_version",
            "distribution_version",
            "compatibility",
            "version_warnings",
            "knowledge_available",
            "knowledge_version",
            "knowledge_compatibility",
            "knowledge_warnings",
            "source_version_warnings",
        ):
            if key in payload:
                result[key] = payload[key]
        # Issue #66：无头绘制被拦截记录但未渲染时追加增量 warnings[]（不改变状态语义）。
        display_warnings = build_display_warnings(payload.get("dev_calls"))
        if display_warnings:
            result["warnings"] = display_warnings
        # M10：对象引用留在 Worker 内存里，run.json 只记「有哪些引用 + 属于哪个 epoch」。
        objects = payload.get("objects")
        if isinstance(objects, dict):
            result["objects"] = objects
            result["object_refs"] = {
                "run_id": run_id,
                "worker_epoch": objects.get("epoch"),
                "scope": "worker_session",
                "iconic": list(objects.get("stored_objects") or []),
                "control": list(objects.get("stored_tuples") or []),
                "note": (
                    "对象引用只在创建它的 Worker 进程内有效；Worker 重启/逐出/释放后 "
                    "inspect_runtime 返回 object_expired，需重新运行脚本"
                ),
            }
        result["lifetime"] = {
            "run_status": status,
            "inspectable": bool(result.get("object_refs")),
            "worker_pid": (outcome.get("worker") or {}).get("pid"),
        }
        result["ok"] = status == STATUS_OK
        result["run_dir"] = str(run_dir)
        lightweight = payload.get("lightweight_capture") or {}
        sampled = result["variables"]
        if status == STATUS_OK and request.capture_policy == contract.CAPTURE_POLICY_LIGHTWEIGHT:
            result["variables"] = {**lightweight.get("variables", {}), **sampled}
            result["skipped"] = dict(lightweight.get("skipped") or {})
            result["lightweight_capture"] = dict(lightweight.get("budget") or {})
        try:
            self._finish_run_record(run_dir, result)
        finally:
            # 轻量值与 skipped 只写磁盘；compact/full 均只回传 outputs 的采样。
            result["variables"] = sampled
            result.pop("skipped", None)
            result.pop("lightweight_capture", None)
        from halcon_mcp.runtime.contract import add_variable_resume

        live_tuples = set((payload.get("objects") or {}).get("runtime_capture_tuples") or ())
        capture_skipped = dict(payload.get("capture_skipped") or {})
        for name, entry in result.get("variables", {}).items():
            if not entry.get("truncated"):
                continue
            entry.update(run_id=run_id, name=name)
            if name in live_tuples:
                add_variable_resume(entry, run_id, name, requires_live_worker=True)
            else:
                entry["capture_skipped"] = capture_skipped.get(
                    name, {"reason": "capture_unavailable"}
                )
        if capture_skipped:
            result["capture_skipped"] = capture_skipped
        self._attach_owner_note(result)
        return result

    # -- M10：对象检查 ------------------------------------------------------

    def read_variables(
        self, run_id: str, names: list[str], *, limit: int, offset: int, mode: str,
    ) -> dict[str, Any]:
        """只向原 Worker 查询已捕获元组；不会派发 run 作业。"""
        try:
            record = load_run(self.config, run_id)
        except ContractError as exc:
            return {
                "ok": False,
                "run_id": run_id,
                "available_from_record": False,
                "error": {"kind": "run_expired", "message": f"运行记录不可用：{exc}"},
                "reason": "record_expired",
            }
        expected_epoch = (record.get("object_refs") or {}).get("worker_epoch")
        worker = self._worker
        if worker is None or not worker.alive() or not expected_epoch or worker.epoch != expected_epoch:
            return {
                "ok": False,
                "run_id": run_id,
                "available_from_record": False,
                "error": {"kind": "run_expired", "message": "原 Worker 不再存活或捕获已释放；未重新执行脚本。"},
                "reason": "worker_restarted",
            }
        job_id = f"readvars_{uuid.uuid4().hex[:12]}"
        job = {
            "job_id": job_id,
            "kind": "read_variables",
            "run_id": run_id,
            "expected_epoch": expected_epoch,
            "names": names,
            "limit": limit,
            "offset": offset,
            "mode": mode,
        }
        run_dir = self._inspect_dir(run_id, job_id)
        try:
            outcome = self._dispatch(job, run_dir=run_dir, timeout_seconds=DEFAULT_TIMEOUT_SECONDS)
        except Exception as exc:
            return {
                "ok": False,
                "run_id": run_id,
                "available_from_record": False,
                "error": {"kind": "run_expired", "message": f"Worker 捕获不可读取：{exc}"},
                "reason": "worker_unavailable",
            }
        if outcome["status"] != STATUS_OK:
            failure = outcome.get("failure")
            message = failure.message if failure else "Worker 未返回捕获的运行变量"
            return {
                "ok": False,
                "run_id": run_id,
                "available_from_record": False,
                "error": {"kind": "run_expired", "message": message},
                "reason": "worker_unavailable",
            }
        return dict(outcome.get("result") or {})

    def inspect(self, request: InspectRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        """``inspect_runtime``：在**当前** Worker 进程的引用表上做检查/统计。

        引用只存在于 Worker 内存：如果 Worker 已被重启，这里会拿到
        ``object_expired(worker_restarted)``，而不是悄悄重新执行脚本。
        """
        record = load_run(self.config, request.run_id)
        object_name: str
        image_name: str | None = None
        try:
            if request.is_region_stats:
                _, object_name = resolve_object_ref(
                    request.run_id, request.region_ref or "", label="region_ref"
                )
                _, image_name = resolve_object_ref(
                    request.run_id, request.image_ref or "", label="image_ref"
                )
            else:
                _, object_name = resolve_object_ref(
                    request.run_id, request.object_ref or "", label="object_ref"
                )
        except ContractError as exc:
            # 跨 run 引用/引用格式错都是**可预期的拒绝**，用结构化结果返回，
            # 不要以异常形式抛给上层（工具层会把它变成 ok=false + error.kind）。
            return {
                "ok": False,
                "run_id": request.run_id,
                "error": {"kind": exc.kind, "message": str(exc)},
            }
        available = _known_object_names(record)
        if available and object_name not in available and not request.is_region_stats:
            return {
                "ok": False,
                "error": {
                    "kind": KIND_OBJECT_NOT_FOUND,
                    "message": f"run {request.run_id} 没有对象 {object_name!r}",
                },
                "run_id": request.run_id,
                "available": sorted(available),
                "note": (
                    "只列出执行时捕获过的引用；要给某个变量留引用，"
                    "请在 run_hdevelop 的 capture 里指定它"
                ),
            }
        if request.is_region_stats:
            for label, name in (("region_ref", object_name), ("image_ref", image_name)):
                if available and name not in available:
                    return {
                        "ok": False,
                        "error": {
                            "kind": KIND_OBJECT_NOT_FOUND,
                            "message": f"run {request.run_id} 没有对象 {name!r}（{label}）",
                        },
                        "run_id": request.run_id,
                        "available": sorted(available),
                    }
        job_id = f"inspect_{uuid.uuid4().hex[:12]}"
        job = {
            "job_id": job_id,
            "kind": "inspect",
            "run_id": request.run_id,
            "expected_epoch": (record.get("object_refs") or {}).get("worker_epoch"),
            **request.as_job(object_name=object_name, image_name=image_name),
        }
        # 检查作业落在**原 run 目录**下：重复 inspect 不会不断制造新目录。
        run_dir = self._inspect_dir(request.run_id, job_id)
        outcome = self._dispatch(
            job,
            run_dir=run_dir,
            timeout_seconds=request.timeout_seconds,
            cancel_event=cancel_event,
        )
        payload = outcome.get("result") or {}
        status = outcome["status"]
        if status != STATUS_OK:
            failure = outcome.get("failure")
            # Worker 已经给出结构化原因（例如 channel_required / object_not_found）时
            # 必须原样上抛，不能退化成一句笼统的「未能完成」。
            worker_error = payload.get("error")
            if isinstance(worker_error, Mapping):
                kind = str(worker_error.get("kind") or KIND_UNKNOWN)
                message = str(worker_error.get("message") or "")
            else:
                kind = failure.kind if failure else KIND_UNKNOWN
                message = failure.message if failure else "对象检查未能完成"
            invalid = {
                "ok": False,
                "status": status,
                "exit_status": STATUS_EXIT_CODES.get(status, 1),
                "run_id": request.run_id,
                "error": {"kind": kind, "message": message},
                "worker": outcome.get("worker"),
            }
            # 失效原因 / 可用对象名 / 可用指标是 Agent 修复下一步的关键信息，
            # 必须原样保留，不能因为「这次没成功」就丢掉。
            for extra in ("reason", "available", "allowed_metrics", "note", "count"):
                if extra in payload:
                    invalid[extra] = payload[extra]
            return invalid
        result = dict(payload)
        # Worker 内部字段不进面向 Agent 的结果（它们属于作业协议，不是检查结论）。
        for key in (
            "job_id",
            "python_version",
            "pid",
            "worker_started_at",
            "cwd_after",
        ):
            result.pop(key, None)
        result.setdefault("run_id", request.run_id)
        result["request"] = {
            "object_ref": request.object_ref,
            "object_type": request.object_type,
            "metrics": list(request.metrics),
            "region_ref": request.region_ref,
            "image_ref": request.image_ref,
            "channel": request.channel,
            "object_indices": list(request.object_indices or ()),
            "domain_policy": request.domain_policy,
            "detail": request.detail,
            "limit": request.limit,
            "offset": request.offset,
            "point_offset": request.point_offset,
        }
        result["worker"] = {
            "pid": (outcome.get("worker") or {}).get("pid"),
            "restarts": (outcome.get("worker") or {}).get("restarts"),
        }
        # 字节预算：超限时**显式**裁剪分页列表并标注，绝不静默截断。
        result = fit_budget(result, request.max_bytes)
        result["ok"] = bool(payload.get("ok", True))
        _write_json(run_dir / "inspect.json", result)
        return result

    def release_objects(self, run_id: str, *, cancel_event: Any = None) -> dict[str, Any]:
        """显式释放某个 run 的对象引用（Worker 侧持有，必须让 Worker 自己放）。"""
        job_id = f"release_{uuid.uuid4().hex[:12]}"
        job = {"job_id": job_id, "kind": "release", "run_id": run_id}
        # 释放作业不是一次「运行」，不占 runs/ 下的 run_id 命名空间。
        run_dir = self.config.resolved_work_dir() / "scratch" / job_id
        run_dir.mkdir(parents=True, exist_ok=True)
        outcome = self._dispatch(
            job,
            run_dir=run_dir,
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
            cancel_event=cancel_event,
        )
        payload = dict(outcome.get("result") or {})
        payload.setdefault("run_id", run_id)
        payload["status"] = outcome["status"]
        payload["ok"] = outcome["status"] == STATUS_OK and bool(payload.get("ok", True))
        return payload

    # -- M11：Agent Viewport -------------------------------------------------

    def view(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        image_path: Path | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        """``open_view`` / ``update_view`` / ``capture_view`` 的统一派发入口。

        视图状态保存在 Worker 内存里（与对象引用同一个进程），因此三次调用必须
        命中同一个 Worker——这正是 controller 串行执行的意义。图像文件同样受
        ``allowed_roots`` 约束：Viewport 不能被当成任意路径读取器。
        """
        job_payload = dict(payload)
        if image_path is not None:
            # Worker 的 cwd 是 work 目录，相对路径必须以调用方的 cwd 为基准绝对化，
            # 否则同一路径在 CLI 里合法、到 Worker 里就变成"文件不存在"。
            resolved_image = Path(image_path).expanduser().resolve()
            self._check_allowed(resolved_image, label="图像文件")
            job_payload["image_path"] = str(resolved_image)
        job_id = f"view_{action}_{uuid.uuid4().hex[:12]}"
        job = {"job_id": job_id, "kind": "view", "action": action, **job_payload}
        # 非 open 动作带上该 view 的创建 epoch：Worker 比对后能区分「重启」与
        # 「从未存在」（与 M10 的 expected_epoch 同一套语义）。
        view_id = str(job.get("view_id") or "")
        if action != "open" and view_id:
            expected = self._view_epochs.get(view_id)
            if expected:
                job["expected_epoch"] = expected
        # 视图作业落盘（PNG 与作业记录）在 work/views 下，不占 runs/ 命名空间。
        job_dir = self.config.resolved_work_dir() / "views" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        outcome = self._dispatch(
            job,
            run_dir=job_dir,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            result_name="view-result.json",
        )
        result = dict(outcome.get("result") or {})
        status = outcome["status"]
        result.setdefault("status", status)
        if status != STATUS_OK:
            failure = outcome.get("failure")
            result["ok"] = False
            result.setdefault(
                "error",
                {
                    "kind": (failure.kind if failure else KIND_UNKNOWN),
                    "message": (failure.message if failure else "Viewport 作业未完成"),
                },
            )
        result["job_id"] = job_id
        result["worker"] = {
            "pid": (outcome.get("worker") or {}).get("pid"),
            "restarts": (outcome.get("worker") or {}).get("restarts"),
        }
        # 记住每个 view 属于哪个 Worker epoch：Worker 重启后 epoch 变了，
        # 下一次调用才能明确回答 worker_restarted，而不是 not_in_worker。
        opened_id = str(result.get("view_id") or "")
        opened_epoch = str(result.get("worker_epoch") or "")
        if action == "open" and result.get("ok") and opened_id and opened_epoch:
            self._view_epochs[opened_id] = opened_epoch
            # 上限只做防御：正常会话远达不到；避免长期 MCP 会话无限增长。
            while len(self._view_epochs) > 64:
                self._view_epochs.pop(next(iter(self._view_epochs)), None)
        # 失效的 view 不再需要跟踪（重建时会重新登记）。
        if (
            action in ("update", "capture")
            and view_id in self._view_epochs
            and str(result.get("status")) in ("expired", "not_found")
        ):
            self._view_epochs.pop(view_id, None)
        _write_json(job_dir / "view.json", result)
        return result

    def close_views(self, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
        """关闭全部视图（不释放 run 的对象引用）。"""
        return self.view("close", {}, timeout_seconds=timeout_seconds)

    # -- M12：实验（几何抽取 / 证据叠加图） ---------------------------------

    def experiment(
        self,
        action: str,
        payload: Mapping[str, Any],
        *,
        run_id: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cancel_event: Any = None,
        deadline_at: float | None = None,
    ) -> dict[str, Any]:
        """``kind="experiment"`` 作业：在**当前** Worker 的对象引用上取几何/画图。

        与 M10 ``inspect`` 同一套生命周期语义：引用只在创建它的 Worker 进程里
        有效，Worker 重启后返回 ``object_expired``，绝不悄悄重新执行脚本。
        作业落在原 run 目录的 ``experiments/<job_id>/``，不占新的 run 命名空间。
        """
        job_id = f"experiment_{action}_{uuid.uuid4().hex[:12]}"
        record: dict[str, Any] = {}
        if run_id:
            with contextlib.suppress(ContractError):
                record = load_run(self.config, run_id)
        job = {
            "job_id": job_id,
            "kind": "experiment",
            "action": action,
            "run_id": run_id,
            "expected_epoch": (record.get("object_refs") or {}).get("worker_epoch"),
            **dict(payload),
        }
        if run_id:
            job_dir = self._inspect_dir(run_id, job_id)
        else:
            # Golden 构建不依赖任何 run（直接读图像文件），落在 work 的 scratch 下。
            job_dir = self.config.resolved_work_dir() / "scratch" / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
        outcome = self._dispatch(
            job,
            run_dir=job_dir,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            result_name="experiment-result.json",
            # Ticket #9：几何/叠加图子作业同样受**同一个**绝对截止约束。只由调用方
            # 事先压缩超时不够：``_dispatch`` 里的写 job.json 与 ``ensure_worker``
            # 也在消耗总预算，必须在阻塞等待前再压一次。
            deadline_at=deadline_at,
        )
        result = dict(outcome.get("result") or {})
        status = outcome["status"]
        result.setdefault("status", status)
        if status != STATUS_OK:
            failure = outcome.get("failure")
            result["ok"] = False
            result.setdefault(
                "error",
                {
                    "kind": (failure.kind if failure else KIND_UNKNOWN),
                    "message": (failure.message if failure else "实验作业未完成"),
                },
            )
        result["job_id"] = job_id
        result["run_id"] = run_id
        result["worker"] = {
            "pid": (outcome.get("worker") or {}).get("pid"),
            "restarts": (outcome.get("worker") or {}).get("restarts"),
        }
        _write_json(job_dir / "experiment.json", result)
        return result

    # -- 内部 --------------------------------------------------------------

    def _check_allowed(self, script: Path, *, label: str = "脚本") -> None:
        """授权工作目录边界：Runtime MCP 不得变成任意路径执行器。

        先绝对化再比较：调用方传相对路径（CLI 很常见）时，``relative_to`` 对
        绝对根永远失败，会把合法路径误判成越界。
        """
        if not self.config.allowed_roots:
            return
        script = Path(os.path.abspath(script))
        for root in self.config.allowed_roots:
            try:
                script.relative_to(root.resolve())
                return
            except ValueError:
                continue
        allowed = ", ".join(str(root) for root in self.config.allowed_roots)
        raise ContractError(
            f"{label}不在授权工作目录内: {script}；允许的根: {allowed}"
        )

    def _prepare_run_dir(self, run_id: str) -> Path:
        run_dir = self.config.resolved_runs_dir() / run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        # Ticket #10：先声明所有权再派发作业，写入中的记录不能被清理。
        # 写失败不阻断执行（所有权是清理保护、不是运行前提），但要在回执里
        # 如实披露：清理侧会按「owner 未知」保守拒绝这份记录。
        self._owner_write = evidence.mark_active(run_dir, run_id=run_id, worker_pending=True)
        return run_dir

    def _attach_owner_note(self, result: dict[str, Any]) -> None:
        """所有权标记写失败时，把披露块挂到运行回执上（成功时不写任何字段）。"""
        write = self._owner_write
        if write.get("written") or "owner" in result:
            return
        result["owner"] = {
            "written": False,
            "error": write.get("error"),
            "note": (
                "owner.json 未能写出：证据仍然保留，但清理侧无法确认所有权，"
                "会保守拒绝自动清理（需人工核对后处理）"
            ),
        }

    def _annotate_validation_error(
        self, exc: ContractError, *, run_id: str, run_dir: Path,
        script: Path, request: ValidateRequest, source_sha: str | None = None,
    ) -> None:
        """复用已授权且限额读取取得的身份，补齐本次验证的运行信息。"""
        details = dict(exc.details)
        target = details.get("target")
        target_details = dict(target) if isinstance(target, Mapping) else {}
        target_details.setdefault("source_file", str(script))
        target_details.setdefault("procedure", request.procedure)
        details["target"] = target_details
        details["run_id"] = run_id
        details["run_dir"] = str(run_dir)
        details.setdefault("validation_level", request.validation_level)
        details.setdefault("executed", False)
        if source_sha is not None:
            target_details.setdefault("file_sha256", source_sha)
        exc.details.clear()
        exc.details.update(details)

    def _reject_validation_exception(
        self,
        exc: Exception,
        *,
        run_id: str,
        run_dir: Path,
        script: Path,
        request: ValidateRequest,
        source_sha: str | None,
        kind: str,
    ) -> ContractError:
        if isinstance(exc, ContractError):
            rejection = exc
        elif isinstance(exc, OSError):
            rejection = ContractError(str(exc), kind="source_unavailable")
        else:
            rejection = ContractError(
                str(exc), kind=kind, details={"error_type": type(exc).__name__}
            )
        self._annotate_validation_error(
            rejection, run_id=run_id, run_dir=run_dir, script=script,
            request=request, source_sha=source_sha,
        )
        self._finish_validation_rejection(run_dir, request, script, rejection)
        return rejection

    def _finish_rejected_record(
        self,
        run_dir: Path,
        record: dict[str, Any],
        failure: Mapping[str, Any],
        exc: Exception,
        *,
        rejection_label: str,
    ) -> None:
        """Persist a rejected record before making its owner reclaimable."""
        try:
            _write_json(run_dir / "run.json", record)
        except (OSError, ValueError) as write_exc:
            if isinstance(exc, ContractError):
                exc.details["evidence_write_error"] = {
                    "kind": "evidence_write_failed",
                    "message": f"{rejection_label}写入失败: {type(write_exc).__name__}: {write_exc}",
                    "run_dir": str(run_dir),
                }
            return
        terminal = evidence.mark_rejected(run_dir, failure=failure, worker_started=False)
        self._owner_write = terminal
        if not terminal.get("written") and isinstance(exc, ContractError):
            exc.details["owner_write_error"] = terminal.get("error")

    def _finish_validation_rejection(
        self, run_dir: Path, request: ValidateRequest, script: Path, exc: ContractError
    ) -> None:
        """保留预检拒绝回执，并把 ``active`` 所有权转为可回收终态。

        ``prepare_validation`` 在 Worker 启动前可能因来源、保护或依赖歧义拒绝请求；
        此时仍已有运行目录和 ``owner.json``，直接抛异常会留下无法识别的 active 残留。
        先写入包含原始错误与定位信息的 ``run.json``，再写 ``rejected`` owner，确保
        清理侧能按终态回收；任一证据写失败都只附加诊断，不覆盖原始 ContractError。
        """
        failure: dict[str, Any] = {"kind": exc.kind, "message": str(exc)}
        if exc.field is not None:
            failure["field"] = exc.field
        if exc.details:
            failure["details"] = dict(exc.details)
        status = exc.kind if exc.kind in (STATUS_CANCELLED, STATUS_TIMEOUT) else STATUS_REJECTED
        record: dict[str, Any] = {
            "run_id": run_dir.name,
            "status": status,
            "exit_status": STATUS_EXIT_CODES[status],
            "ok": False,
            "script": str(script),
            "procedure": request.procedure,
            "validation_level": request.validation_level,
            "executed": False,
            "failure": failure,
            "error": failure,
            "run_dir": str(run_dir),
            "finished_at": _now(),
        }
        self._finish_rejected_record(
            run_dir, record, failure, exc, rejection_label="预检拒绝回执"
        )

    def _finish_pre_dispatch_rejection(
        self, run_dir: Path, script: Path, request: RunRequest, exc: Exception
    ) -> None:
        """Settle a rejected run when preparation failed before Worker dispatch."""
        failure: dict[str, Any] = {
            "kind": exc.kind if isinstance(exc, ContractError) else "preparation_failed",
            "message": str(exc),
        }
        if isinstance(exc, ContractError):
            if exc.field is not None:
                failure["field"] = exc.field
            if exc.details:
                failure["details"] = dict(exc.details)
        else:
            failure["details"] = {"error_type": type(exc).__name__}
        record: dict[str, Any] = {
            "run_id": run_dir.name,
            "status": STATUS_REJECTED,
            "exit_status": STATUS_EXIT_CODES[STATUS_REJECTED],
            "ok": False,
            "script": str(script),
            "procedure": request.procedure,
            "executed": False,
            "failure": failure,
            "error": failure,
            "run_dir": str(run_dir),
            "finished_at": _now(),
        }
        self._finish_rejected_record(
            run_dir, record, failure, exc, rejection_label="派发前拒绝回执"
        )

    def _finish_run_record(
        self, run_dir: Path, result: dict[str, Any], *, validation_terminal: bool = False
    ) -> None:
        """落盘 ``run.json`` 并收尾所有权；写失败不抛出，如实写进回执。

        验证使用独占 Worker，``validation_terminal`` 表示该目录已完成写入，成功
        标为 terminal settled，失败标为 failed/rejected；普通 run 仍保留 active，
        以维护对象引用和后续 inspect 的生命周期契约。
        """
        run_json = run_dir / "run.json"
        worker_pid = evidence.worker_pid_from(result)
        identity_write = evidence.mark_run_finished(
            run_dir, worker_pid=worker_pid, worker_started=result.get("worker", {}).get("started")
        )
        try:
            _write_json(run_json, result)
        except (OSError, ValueError) as exc:
            # ValueError：结果里混进 NaN/Inf 之类无法 JSON 化的值。两种失败都
            # 只影响落盘，执行结果仍完整地在回执里（Ticket #10 AC5）。
            result["ok"] = False
            result["error"] = {
                "code": "evidence_write_failed",
                "kind": "evidence_write_failed",
                "message": f"运行记录 run.json 写入失败: {type(exc).__name__}: {exc}",
                "written": [str(path) for path in _run_record_files(run_dir)],
                "missing": [str(run_json)],
                "recovery": (
                    "本次运行结果仍在本回执里；释放磁盘空间后可据 run_id 重跑，"
                    "或人工整理该 run 目录。目录所有权标记停留在 active，"
                    "清理时需显式 --force-stale 并逐条核对"
                ),
                "run_dir": str(run_dir),
            }
            if not identity_write.get("written"):
                result["owner"] = {
                    "written": False, "error": identity_write.get("error"),
                    "note": "Worker 身份更新失败；原有待登记状态继续保护证据",
                }
            return
        result["run_json"] = str(run_json)
        if validation_terminal:
            failure = result.get("failure") or result.get("error")
            if result.get("status") == STATUS_OK:
                write = evidence.mark_settled(
                    run_dir, worker_pid=worker_pid, terminal=True
                )
            elif result.get("status") == STATUS_REJECTED:
                write = evidence.mark_rejected(run_dir, failure=failure, worker_pid=worker_pid)
            else:
                write = evidence.mark_failed(run_dir, failure=failure, worker_pid=worker_pid)
        else:
            write = evidence.mark_run_finished(run_dir, worker_pid=worker_pid)
        if not write.get("written"):
            result["owner"] = {
                "written": False,
                "error": write.get("error"),
                "note": "运行已结束，但所有者/Worker 身份未能落盘；清理侧会保守拒绝",
            }

    def _inspect_dir(self, run_id: str, job_id: str) -> Path:
        """检查作业的临时目录：放在原 run 目录下，且与 run.json 不冲突。"""
        base = self.config.resolved_runs_dir() / run_id / "inspections"
        base.mkdir(parents=True, exist_ok=True)
        run_dir = base / job_id
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir

    def _prepare_executed_copy(
        self,
        script: Path,
        script_text: str,
        constants: Mapping[str, Any],
        run_dir: Path,
    ) -> tuple[Path, Any]:
        """决定实际执行的脚本：无常量改写时直接用原文件（只读打开）。"""
        rewrite = rewrite_constants(script_text, constants or {})
        if not rewrite.changed:
            return script, rewrite
        target = run_dir / script.name
        target.write_text(rewrite.text, encoding="utf-8", newline="\n")
        return target, rewrite

    def _dispatch(
        self,
        job: dict[str, Any],
        *,
        run_dir: Path,
        timeout_seconds: float,
        cancel_event: Any = None,
        result_name: str = "worker-result.json",
        deadline_at: float | None = None,
    ) -> dict[str, Any]:
        job_path = run_dir / "job.json"
        result_path = run_dir / result_name
        started_at = _now()
        started = time.perf_counter()

        def before_worker_failure(exc: Exception) -> dict[str, Any]:
            return {
                "status": STATUS_FAILED,
                "result": None,
                "failure": RuntimeFailure(
                    kind=("validation_dispatch_failed" if job["kind"] == "validate" else "dispatch_failed"),
                    message=str(exc),
                    details={"error_type": type(exc).__name__},
                ),
                "worker": {
                    "started": False,
                    "start_error": str(exc),
                    "restarts": self._restarts,
                },
                "started_at": started_at,
                "finished_at": _now(),
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }

        try:
            job_path.write_text(
                json.dumps(job, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
        except Exception as exc:
            if job.get("kind") not in ("run", "validate"):
                raise
            return before_worker_failure(exc)
        worker_info: dict[str, Any] = {}
        try:
            worker = self.ensure_worker()
        except (RuntimeUnavailable, WorkerStartError) as exc:
            if self._worker is not None or self._worker_start_proc is not None:
                raise
            # Ticket #9：拉起 Worker 失败也可能发生在准备阶段已把总预算吃穿之后。
            # 此时同样回报阻塞等待前的读数，否则上层只能看到派发前的旧值，把
            # 「总截止已到」记成普通的环境不可用。没有截止时不加这个块。
            start_worker: dict[str, Any] = {
                "started": False,
                "start_error": str(exc),
                "restarts": self._restarts,
            }
            if deadline_at is not None:
                remaining = deadline_at - time.monotonic()
                start_worker["deadline"] = {
                    "deadline_at_monotonic": round(deadline_at, 3),
                    "remaining_seconds_before_wait": round(remaining, 3),
                    "requested_timeout_seconds": round(timeout_seconds, 3),
                    "effective_timeout_seconds": round(
                        min(timeout_seconds, max(remaining, 0.0)), 3
                    ),
                }
            return {
                "status": STATUS_REJECTED,
                "result": None,
                "failure": RuntimeFailure(kind=KIND_INVALID_REQUEST, message=str(exc)),
                "worker": start_worker,
                "started_at": started_at,
                "finished_at": _now(),
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        except OSError as exc:
            if (job.get("kind") not in ("run", "validate") or self._worker is not None
                    or self._worker_start_proc is not None):
                raise
            return before_worker_failure(exc)
        worker_info["pid"] = worker.proc.pid
        worker_info["epoch"] = worker.epoch
        if job.get("kind") in ("run", "validate"):
            # 在派发前登记；更新失败时初始 worker_pending 继续保护未知 Worker。
            write = evidence.mark_run_finished(run_dir, worker_pid=worker.proc.pid)
            if not write.get("written"):
                worker_info["owner_write_error"] = write.get("error")
        stderr_offset = _stderr_size(worker.stderr_path)
        request_line = json.dumps(
            {"job_id": job["job_id"], "job_path": str(job_path), "result_path": str(result_path)},
            ensure_ascii=False,
        )
        status: str = STATUS_WORKER_CRASHED
        failure: RuntimeFailure | None = None
        # Ticket #9：真正阻塞等待前，按**绝对截止**重新算一次可用时间。准备阶段
        # （读脚本、算哈希、改写隔离副本、``ensure_worker`` 拉起 Worker）已经消耗
        # 了总预算，不能让它以「调用方先算好的那份剩余预算」重新开始计时。
        effective_timeout = timeout_seconds
        if deadline_at is not None:
            remaining = deadline_at - time.monotonic()
            worker_info["deadline"] = {
                "deadline_at_monotonic": round(deadline_at, 3),
                "remaining_seconds_before_wait": round(remaining, 3),
                "requested_timeout_seconds": round(timeout_seconds, 3),
            }
            effective_timeout = min(timeout_seconds, max(remaining, 0.0))
            worker_info["deadline"]["effective_timeout_seconds"] = round(
                effective_timeout, 3
            )
        # Ticket #9：把「真正开始等待」与「等待结束」记成**单调时刻事件**，与
        # ``deadline_at`` 同一坐标系。总耗时 ``duration_ms`` 里混着杀进程树与排空
        # stdout/stderr 的时间，用它减生效超时会把手脚算进检测时延；检测时延必须
        # 用 ``wait_ended - deadline_at`` 这一对事件来算。
        wait_started_monotonic = time.monotonic()
        try:
            assert worker.proc.stdin is not None and worker.proc.stdout is not None
            worker.proc.stdin.write(request_line.encode("utf-8") + b"\n")
            worker.proc.stdin.flush()
            done_line = _read_line_with_timeout(
                worker.proc,
                # 截止已耗尽时给一个极小正值：这里必然立刻超时，而
                # ``_read_line_with_timeout`` 不接受非正超时。
                timeout=max(effective_timeout, 1e-6),
                job_id=str(job["job_id"]),
                cancel_event=cancel_event,
            )
        except _Cancelled:
            status = STATUS_CANCELLED
            failure = RuntimeFailure(
                kind=KIND_CANCELLED, message="运行被调用方取消", process_alive=False
            )
            worker_info["cancel"] = True
        except subprocess.TimeoutExpired:
            status = STATUS_TIMEOUT
            failure = RuntimeFailure(
                kind=KIND_TIMEOUT,
                message=(
                    f"运行超过 {effective_timeout:.1f}s 未完成，已强制结束 Worker 进程树"
                ),
                process_alive=False,
            )
            worker_info["timeout"] = True
        except (BrokenPipeError, OSError) as exc:
            status = STATUS_WORKER_CRASHED
            failure = RuntimeFailure(
                kind=KIND_UNKNOWN,
                message=f"Worker 进程通信中断: {type(exc).__name__}: {exc}",
            )
        else:
            if done_line is None:
                status = STATUS_WORKER_CRASHED
                failure = RuntimeFailure(
                    kind=KIND_UNKNOWN,
                    message="Worker 未给出完成标记就结束了（可能崩溃）",
                )
            else:
                status = ""  # 由结果文件决定
        # 等待结束的单调时刻：与 ``deadline_at`` 同一坐标系，用于算**检测时延**。
        # 它必须在这里取——后面的读结果文件、杀进程树、排空输出都是收尾动作。
        wait_ended_monotonic = time.monotonic()
        wait_ended_perf = time.perf_counter()

        result: dict[str, Any] | None = None
        if result_path.is_file():
            with contextlib.suppress(json.JSONDecodeError, OSError):
                result = json.loads(result_path.read_text(encoding="utf-8"))
        if status == "":
            if result is None:
                status = STATUS_WORKER_CRASHED
                failure = RuntimeFailure(
                    kind=KIND_UNKNOWN, message="Worker 报告完成但结果文件缺失或损坏"
                )
            else:
                status = str(result.get("status") or STATUS_FAILED)
                raw_failure = result.get("failure")
                if isinstance(raw_failure, dict):
                    failure = RuntimeFailure.from_dict(raw_failure)
                    if failure.process_alive is None:
                        failure = _with_alive(failure, worker.proc.poll() is None)
        elif result is not None and failure is not None:
            # 超时/取消/崩溃时结果文件可能只写了一半；仍把 HALCON 版本等信息留下。
            worker_info["partial_result_keys"] = sorted(result.keys())

        if status in (STATUS_TIMEOUT, STATUS_CANCELLED):
            # 被杀之后本进程不可复用：立即丢弃句柄，下次运行重新拉起（T9-2）。
            kill_started_monotonic = time.monotonic()
            worker_info["kill"] = self._kill()
            worker_info["kill"]["started_at_monotonic"] = round(kill_started_monotonic, 3)
            worker_info["kill"]["ended_at_monotonic"] = round(time.monotonic(), 3)
        if status == STATUS_WORKER_CRASHED and self._worker is not None:
            worker_info["exit_code"] = self._worker.proc.poll()
            kill_started_monotonic = time.monotonic()
            worker_info["kill"] = self._kill()
            worker_info["kill"]["started_at_monotonic"] = round(kill_started_monotonic, 3)
            worker_info["kill"]["ended_at_monotonic"] = round(time.monotonic(), 3)

        if (job.get("kind") == "validate" and "kill" in worker_info
                and worker_info["kill"].get("tree_stopped") is not True):
            # 验证 Worker 杀树未确认时保留句柄，finally close 仍可再次收尾。
            self._worker = worker
        worker_info["restarts"] = self._restarts
        worker_info["stdout"] = _drain_stdout(worker)
        worker_info["stderr_log"] = str(worker.stderr_path)
        stderr_text = _stderr_since(worker.stderr_path, stderr_offset)
        if status == STATUS_OK:
            unclassified_text, cleanup_warnings = _classify_cleanup_stderr(stderr_text)
            if _has_uncaught_stderr_exception(unclassified_text):
                status = STATUS_FAILED
                failure = RuntimeFailure(
                    kind=KIND_UNKNOWN,
                    message="Worker 在本次调用的 stderr 中报告了未分类异常",
                    details={"stderr": stderr_text[-MAX_STDOUT_CAPTURE:]},
                )
            else:
                stderr_text = unclassified_text
                if cleanup_warnings:
                    worker_info["cleanup_warnings"] = cleanup_warnings
        worker_info["stderr_tail"] = stderr_text[-4000:]
        finished_at = _now()
        # Ticket #9：等待段的单调时刻事件（与 ``deadline_at`` 同坐标系）。检测时延
        # = ``wait_ended_at_monotonic - deadline_at_monotonic``；它**不含**杀进程树
        # 与排空输出的时间，那部分单列在 ``kill`` 与 ``post_wait_ms`` 里。
        worker_info["timing"] = {
            "clock": "time.monotonic",
            "wait_started_at_monotonic": round(wait_started_monotonic, 3),
            "wait_ended_at_monotonic": round(wait_ended_monotonic, 3),
            "wait_elapsed_seconds": round(wait_ended_monotonic - wait_started_monotonic, 3),
            # 等待段之后的收尾耗时（读结果、杀树、排空输出）：与检测时延分开披露。
            "post_wait_ms": round((time.perf_counter() - wait_ended_perf) * 1000, 2),
        }
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        if self._on_event is not None:
            with contextlib.suppress(Exception):
                self._on_event(
                    "run_finished",
                    {"job_id": job["job_id"], "status": status, "duration_ms": duration_ms},
                )
        return {
            "status": status,
            "result": result,
            "failure": failure,
            "worker": worker_info,
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_ms": duration_ms,
        }

    def _kill(self) -> dict[str, Any]:
        """强制结束当前 Worker 并计数——下次运行必然拉起新进程（T9-2）。"""
        worker = self._worker
        self._worker = None
        if worker is None:
            return {"pid": None}
        self.last_worker_pid = worker.proc.pid
        evidence = _kill_tree(worker.proc)
        # 取消/断连清理要能核对「整棵进程树确实退出」；探测未知时保留保护。
        state = _pid_alive(worker.proc.pid)
        evidence["tree_stopped"] = (
            None if state is None else worker.proc.poll() is not None and state is False
        )
        evidence["top_pid_alive_after"] = state
        self._restarts += 1
        return evidence


class _Cancelled(Exception):
    """内部信号：等待被 cancel_event 打断。"""


def _read_line_with_timeout(
    proc: subprocess.Popen[bytes],
    *,
    timeout: float,
    job_id: str,
    cancel_event: Any = None,
    poll_interval: float = 0.05,
) -> str | None:
    """逐行读 Worker stdout，超时抛 ``TimeoutExpired``。

    用非阻塞读 + 轮询而不是 ``readline`` 阻塞：Windows 上 ``select`` 不支持
    管道，而 ``readline`` 会无限等待——那样超时/取消逻辑就永远触发不了。
    """
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    fd = proc.stdout.fileno()
    # Windows 的 typeshed 不含 set_blocking（运行时存在）；用 getattr 取。
    set_blocking = getattr(os, "set_blocking", None)
    if set_blocking is not None:
        set_blocking(fd, False)
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise _Cancelled()
            if time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(cmd=job_id, timeout=timeout)
            chunk = proc.stdout.read(4096)
            if chunk:
                buffer.extend(chunk)
                while b"\n" in buffer:
                    raw, _, rest = buffer.partition(b"\n")
                    buffer = bytearray(rest)
                    line = raw.decode("utf-8", "replace").strip()
                    if line.startswith("WORKER_DONE"):
                        return line
                continue
            if proc.poll() is not None:
                if buffer:
                    line = bytes(buffer).decode("utf-8", "replace").strip()
                    return line if line.startswith("WORKER_DONE") else None
                return None
            time.sleep(poll_interval)
    finally:
        if set_blocking is not None:
            with contextlib.suppress(OSError):
                set_blocking(fd, True)


DRAIN_STDOUT_MAX_SECONDS = 2.0
"""进程退出后读尽 stdout 的上限。

Worker 自己退出后，它派生的孙进程可能仍持有 stdout 写端（取消时 `/T` 结束
整棵树后，残留句柄要等操作系统回收）。此时 ``read()`` 会一直等 EOF，而
stdout 只是诊断材料——等待必须有界，证据里写明是否读尽。
"""


def _drain_stdout(worker: _WorkerProcess, *, timeout: float = DRAIN_STDOUT_MAX_SECONDS) -> dict[str, Any]:
    """只有在进程**已退出**时才读到 EOF；存活进程读到底会永久阻塞。"""
    if worker.proc.poll() is None:
        return {"available": False, "note": "Worker 仍存活，stdout 未读尽"}
    assert worker.proc.stdout is not None
    fd = worker.proc.stdout.fileno()
    set_blocking = getattr(os, "set_blocking", None)
    if set_blocking is not None:
        set_blocking(fd, False)
    chunks = bytearray()
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            try:
                chunk = worker.proc.stdout.read(4096)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            chunks.extend(chunk)
    finally:
        if set_blocking is not None:
            with contextlib.suppress(OSError):
                set_blocking(fd, True)
    return _summarize_stdout(bytes(chunks).decode("utf-8", "replace"))


def _stderr_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _stderr_since(path: Path, offset: int) -> str:
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            return stream.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _classify_cleanup_stderr(text: str) -> tuple[str, list[dict[str, Any]]]:
    lines = text.splitlines(keepends=True)
    blocks: list[list[str]] = []
    prefix: list[str] = []
    current: list[str] | None = None
    for line in lines:
        if line.startswith("Exception ignored in:"):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is None:
            prefix.append(line)
        else:
            current.append(line)
            if "HALCON error #4051" in line:
                blocks.append(current)
                current = None
    if current is not None:
        blocks.append(current)
    removed = 0
    kept = list(prefix)
    messages: list[str] = []
    for block in blocks:
        message = "".join(block)
        if "HObjectBase.__del__" in message and "HALCON error #4051" in message:
            removed += 1
            messages.append(message.strip())
        else:
            kept.extend(block)
    if not removed:
        return text, []
    return "".join(kept), [
        {
            "code": 4051,
            "phase": "cleanup",
            "count": removed,
            "message": messages[0][:MAX_DIAGNOSTIC_CHARS],
        }
    ]


def _has_uncaught_stderr_exception(text: str) -> bool:
    return any(
        marker in text
        for marker in (
            "Exception ignored in:",
            "Traceback (most recent call last):",
            "HALCON error #4051",
        )
    )


def _with_alive(failure: RuntimeFailure, alive: bool) -> RuntimeFailure:
    return RuntimeFailure(
        kind=failure.kind,
        message=failure.message,
        detail=failure.detail,
        error_code=failure.error_code,
        error_type=failure.error_type,
        operator=failure.operator,
        procedure=failure.procedure,
        body_line=failure.body_line,
        physical_line=failure.physical_line,
        statement=failure.statement,
        process_alive=alive,
        errors=failure.errors,
        errors_meta=failure.errors_meta,
        details=failure.details,
        location_source=failure.location_source,
        source_file=failure.source_file,
        source_sha256=failure.source_sha256,
        resolved=failure.resolved,
        reason=failure.reason,
    )


def _resolve_script(path: Path, *, library: bool = False) -> Path:
    """把路径绝对化并做最小可用性检查（M8 D1：绝不用相对路径执行）。"""
    try:
        resolved = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ContractError(f"脚本不存在或不可访问: {path}（{type(exc).__name__}）") from exc
    if not resolved.is_file():
        raise ContractError(f"脚本不是普通文件: {resolved}")
    suffixes = (".hdev", ".hdvp", ".hdpl") if library else (".hdev", ".hdvp")
    if resolved.suffix.lower() not in suffixes:
        raise ContractError(f"只接受 {' / '.join(suffixes)}：{resolved.name}")
    return resolved


def _known_object_names(record: Mapping[str, Any]) -> set[str]:
    """运行记录里登记过的引用名（不含引用本身；记录缺失时返回空集）。"""
    refs = record.get("object_refs")
    if not isinstance(refs, Mapping):
        return set()
    names = {str(name) for name in (refs.get("iconic") or ())}
    names |= {str(name) for name in (refs.get("control") or ())}
    return names


def _body_shape(script_text: str) -> list[tuple[str | None, int]]:
    """每个 procedure 的 body 直接子节点个数；用于判断副本是否挪动了行号。"""
    return [
        (procedure, len(nodes))
        for procedure, nodes in contract.body_nodes_per_procedure(script_text)
    ]


def _location_source(
    original: Path, executed: Path, *, constants_changed: bool
) -> dict[str, Any]:
    """错误位置归属：先给**实际执行的那份文件**，再声明与原件的关系。

    Ticket #38 的硬要求：constants 改写发生在隔离副本里，报出的行号属于副本。
    只有当副本与原件包含同样的 procedure 与 body 节点个数（改写只替换字面量，
    不增删节点）时才声称 ``original_matches_executed=true``；否则明确
    ``original_matches_executed=false``，调用方不得把副本行号当原件行号使用。
    """
    payload: dict[str, Any] = {
        "executed_file": str(executed),
        "original_file": str(original),
        "isolated_copy": constants_changed,
        "constants_rewritten": constants_changed,
        "original_matches_executed": False,
        "note": (
            "错误位置首先对应实际送入 HDevEngine 的文件；"
            "original_matches_executed 为 true 时同一 physical_line 也适用于原件"
        ),
    }
    if not constants_changed:
        payload["original_matches_executed"] = True
        return payload
    try:
        executed_shape = _body_shape(executed.read_text(encoding="utf-8-sig"))
        original_shape = _body_shape(original.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        payload["note"] = f"无法读取副本/原件做结构比对: {type(exc).__name__}: {exc}"
        return payload
    payload["original_matches_executed"] = bool(executed_shape) and executed_shape == original_shape
    payload["executed_body_shape"] = executed_shape
    payload["original_body_shape"] = original_shape
    return payload


def _sha_unchanged(path: Path, expected: str) -> bool:
    try:
        return file_sha256(path) == expected
    except OSError:
        return False


def _declared_input_fields(
    request: RunRequest,
    directory_inputs: DirectoryInputs | None = None,
) -> dict[str, str]:
    """去重后仍能追溯到声明列表首次出现的位置。"""
    fields: dict[str, str] = {}
    for index, path in enumerate(request.extra_inputs):
        fields.setdefault(str(path), f"extra_inputs[{index}]")
    if directory_inputs:
        for path, metadata in directory_inputs.files.items():
            if metadata.get("source") == INPUT_SOURCE_DECLARED:
                fields.setdefault(str(path), str(metadata["declared_via"]))
    return fields


def _candidate_input_paths(
    request: RunRequest,
    script_text: str,
    base_dir: Path,
    directory_inputs: DirectoryInputs | None = None,
) -> tuple[Path, ...]:
    """执行**前**就能列出的全部候选输入路径（去重，保序）。

    三处来源：脚本 ``read_image`` 字面量、请求里的 Procedure 图标参数、调用方
    ``extra_inputs``。执行前先给它们取一次指纹，供执行后核对「同一路径内容是否
    在运行期间被换掉」。
    """
    candidates: list[Path] = []
    seen: set[str] = set()
    for path in (
        *discover_input_paths(script_text, base_dir),
        *(Path(item).expanduser().resolve() for item in request.iconic_inputs.values()),
        *request.extra_inputs,
        *((directory_inputs.files.keys()) if directory_inputs else ()),
        *((directory_inputs.static_files) if directory_inputs else ()),
    ):
        resolved = Path(path).expanduser()
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(resolved)
    return tuple(candidates)


def _hash_run_inputs(
    request: RunRequest,
    script_text: str,
    base_dir: Path,
    payload: Mapping[str, Any],
    status: str,
    inputs_before: Mapping[str, Mapping[str, Any]],
    directory_inputs: DirectoryInputs | None = None,
) -> list[dict[str, Any]]:
    """按来源分级记录本次运行的输入（Ticket #3 / P1）。

    ``iconic_input`` 只认 Worker 回执里的 ``applied_iconic_inputs``——那是它真正
    ``read_image`` 之后 ``set_input_iconic_param_by_name`` 的那一份。仅凭请求里
    写了 ``iconic_inputs`` 不足以证明已加载：main 程序路径会忽略它。

    其余两类：

    - ``static``：脚本 ``read_image`` 字面量，best_effort 候选（可能位于未执行分支，
      也可能实际执行的是变量/表达式路径），不构成执行绑定；
    - ``declared``：调用方 ``extra_inputs`` 的声明，以及**请求了但未被加载**的
      图标参数（主程序路径忽略它们，谎报成 iconic 就成了假通过）。

    **时序**：每条都带执行前指纹 ``sha256_before``。执行后磁盘内容变了就标
    ``content_changed=true`` 并把两份指纹都留下——此时「读了哪一份」无法事后断定，
    因此不计入执行绑定（详见 :func:`experiment_contract.resolve_image_identity`）。
    显式声明路径的 ``errors[]`` 合并 before/after 原因；缺少任一有效指纹记为 unverified，
    两份有效 SHA 不同时才确认 content_changed。未声明候选保持既有合并语义。
    """
    applied: Mapping[str, Any] = {}
    if status == STATUS_OK:
        candidate = payload.get("applied_iconic_inputs")
        if isinstance(candidate, Mapping):
            applied = candidate
    loaded = {
        str(Path(str(path)).expanduser().resolve())
        for path in applied.values()
        if str(path or "").strip()
    }
    discovered = (
        *discover_input_paths(script_text, base_dir),
        *(directory_inputs.static_files if directory_inputs else ()),
    )
    iconic: list[Path] = []
    requested_only: list[Path] = []
    for path in request.iconic_inputs.values():
        resolved = Path(path).expanduser().resolve()
        target = iconic if str(resolved) in loaded else requested_only
        target.append(resolved)
    declared_fields = _declared_input_fields(request, directory_inputs)
    directory_files = directory_inputs.files if directory_inputs else {}
    entries = hash_inputs(
        (
            *((path, INPUT_SOURCE_STATIC) for path in discovered),
            *((path, str(metadata["source"])) for path, metadata in directory_files.items()),
            *((path, INPUT_SOURCE_ICONIC) for path in iconic),
            *((path, INPUT_SOURCE_DECLARED) for path in (*request.extra_inputs, *requested_only)),
        ),
        declared_fields=declared_fields,
        metadata={
            str(path): {key: value for key, value in entry.items() if key != "source"}
            for path, entry in directory_files.items()
        },
    )
    for entry in entries:
        key = str(Path(entry["path"]))
        before = inputs_before.get(key)
        if key in declared_fields:
            entry["sha256_before"] = before.get("sha256") if before else None
            errors = [snapshot["error"] for snapshot in (before, entry)
                      if snapshot and snapshot.get("error")]
            if errors:
                entry["errors"] = errors
                entry["error"] = errors[-1]
            before_sha = entry["sha256_before"]
            after_sha = entry.get("sha256")
            if before_sha and after_sha:
                if before_sha != after_sha:
                    entry["content_changed"] = True
            else:
                entry["fingerprint_status"] = "unverified"
            continue
        if before is None:
            # 执行前没能采样（例如路径在执行期间才出现）：无法证明稳定性。
            entry["sha256_before"] = None
            entry["content_changed"] = True
            continue
        entry["sha256_before"] = before.get("sha256")
        after_sha = entry.get("sha256")
        before_sha = before.get("sha256")
        if before.get("exists") is False or not before_sha or before_sha != after_sha:
            entry["content_changed"] = True
    return entries


def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(".json.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)
    except OSError:
        # 写了一半的 .tmp 不是记录，留着只会让下次排查误以为有份完整副本。
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def _run_record_files(run_dir: Path) -> tuple[Path, ...]:
    """run 目录顶层已完整写成的记录文件。

    ``run.json`` 不在其中：它正是这次写入失败的目标，盘上若有一份也只是
    **上一次**的旧记录，不能冒充本次运行已写成。
    """
    names = ("job.json", "shapes.json")
    return tuple(run_dir / name for name in names if (run_dir / name).is_file())


# ---------------------------------------------------------------------------
# 运行记录读取（get_run_variables）
# ---------------------------------------------------------------------------


def load_run(config: RuntimeWorkerConfig, run_id: str) -> dict[str, Any]:
    """读取 ``<runs_dir>/<run_id>/run.json``；找不到就抛 ``ContractError``。"""
    if not run_id or not run_id.strip():
        raise ContractError("run_id 不能为空")
    safe = run_id.strip()
    if "/" in safe or "\\" in safe or ".." in safe:
        raise ContractError(f"run_id 不合法: {run_id!r}")
    path = config.resolved_runs_dir() / safe / "run.json"
    if not path.is_file():
        raise ContractError(f"未知的 run_id: {safe}（先调用 run_hdevelop）")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"运行记录损坏: {safe}（{type(exc).__name__}）") from exc
    if not isinstance(payload, dict):
        raise ContractError(f"运行记录格式不正确: {safe}")
    return payload


def select_variables(
    record: dict[str, Any],
    names: list[str] | None,
    *,
    limit: int,
    offset: int,
    mode: str,
) -> dict[str, Any]:
    """从已保存的运行记录里按需取变量（不再执行 HALCON）。

    重新采样只对**当时保存下来**的值生效：记录里默认只保存了摘要页，因此
    超出原始采样范围的请求会明确返回 ``truncated`` / ``available: false``，
    不会假装能取到未保存的尾部。
    """
    stored = record.get("variables") or {}
    skipped = record.get("skipped") or {}
    selected = list(names) if names else list(stored)
    selected_skipped = {name: skipped[name] for name in (names or skipped) if name in skipped}
    capture_skipped = record.get("capture_skipped") or {}
    selected_capture_skipped = {
        name: capture_skipped[name] for name in (names or capture_skipped) if name in capture_skipped
    }
    capture_policy = (record.get("request") or {}).get("capture_policy")
    missing = [name for name in selected if name not in stored and name not in skipped]
    payload: dict[str, Any] = {
        "run_id": record.get("run_id"),
        "status": record.get("status"),
        "exit_status": record.get("exit_status"),
        "script": record.get("script"),
        "halcon_version": record.get("halcon_version"),
        "sample": {"limit": limit, "offset": offset, "mode": mode},
        "variables": {},
        "missing": missing,
        "missing_note": (
            "这些变量不在本 run 的采集结果里：可能使用了 capture_policy=none、"
            "未在 outputs 中请求，或执行失败后无法读取。"
        )
        if missing
        else None,
        "source": "run_record",
        "note": (
            "优先读取运行记录；超出已保存范围时尝试同一 live Worker 的完整输出捕获，"
            "不可用时返回 run_expired；续读不会自动重新执行脚本。"
        ),
    }
    if selected_skipped:
        payload["skipped"] = selected_skipped
    if selected_capture_skipped:
        payload["capture_skipped"] = selected_capture_skipped
    for name in selected:
        entry = stored.get(name)
        if entry is None:
            continue
        sampled = _resample(entry, limit=limit, offset=offset, mode=mode)
        is_capture_skipped = (
            name in capture_skipped
            or name in skipped
            or capture_policy == contract.CAPTURE_POLICY_NONE
        )
        if sampled.get("available_from_record") and not is_capture_skipped:
            from halcon_mcp.runtime.contract import add_variable_resume

            next_offset = sampled.get("next_offset")
            requires_live = next_offset is not None and next_offset >= len(entry.get("items") or [])
            add_variable_resume(
                sampled, str(record.get("run_id") or ""), name,
                requires_live_worker=requires_live,
            )
        elif sampled.get("available_from_record") and is_capture_skipped:
            sampled["capture_skipped"] = capture_skipped.get(
                name,
                {"reason": "capture_disabled"}
                if capture_policy == contract.CAPTURE_POLICY_NONE
                else {"reason": "lightweight_capture_skipped"},
            )
            sampled["note"] = "该变量未托管完整元组，当前记录页仅供查看；没有可续读的 live capture。"
        payload["variables"][name] = sampled
    if record.get("failure"):
        payload["failure"] = record["failure"]
    return payload


def _resample(
    entry: dict[str, Any], *, limit: int, offset: int, mode: str
) -> dict[str, Any]:
    """在已保存的 items 上重新分页；超出已保存范围时如实披露。"""
    items = list(entry.get("items") or [])
    length = int(entry.get("length") or 0)
    page = items[offset : offset + limit] if mode == "items" else items[:limit]
    available = (
        offset <= len(items)
        and offset + len(page) <= len(items)
        and (offset < len(items) or offset >= length)
    )
    if mode == "items" and not available:
        page = []
    result = dict(entry)
    result.update(
        {
            "mode": mode,
            "offset": offset,
            "limit": limit,
            "returned": len(page),
            "items": page,
            "truncated": offset + len(page) < length,
            "next_offset": offset + len(page) if offset + len(page) < length else None,
            "available_from_record": available,
        }
    )
    if not available:
        result["note"] = (
            f"本 run 只保存了 {len(items)} 个采样值，offset={offset} 超出记录范围；"
            "将尝试读取仍存活 Worker 中的完整捕获；不可用时返回 run_expired，未自动重跑。"
        )
    return result


__all__ = [
    "RuntimeController",
    "RuntimeUnavailable",
    "RuntimeWorkerConfig",
    "WorkerStartError",
    "dll_env",
    "find_worker_python",
    "load_run",
    "select_variables",
]
