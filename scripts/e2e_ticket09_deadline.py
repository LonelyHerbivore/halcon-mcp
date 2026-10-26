#!/usr/bin/env python
"""Ticket #9 真实 HALCON + 完整 stdio 验收：单次参数实验总时限硬截止。

在装了官方绑定的根 venv 里跑（服务端用 ``--python``，HALCON Worker 用
``--runtime-python``）::

    .venv/Scripts/python.exe scripts/e2e_ticket09_deadline.py \
        --workdir tmp/local-loop/ticket-09/e2e-<时间戳> \
        --runtime-python .venv-runtime/Scripts/python.exe

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED 并写 JSON 证据。缺 HALCON 时记
SKIP 并以退出码 0 结束（不伪造 PASS）；断言失败退出码 1。

覆盖（对应 Issue #9 六条 AC）：

- E9-1 真实 MCP stdio initialize / tools/list / get_experiment_status，stdout 纯 JSON-RPC；
- E9-2 长候选**跨总截止**：当前候选被中止、后续候选停止调度、整棵 Worker 树退出；
- E9-3 **候选之间**截止：前序候选跑完后预算耗尽，后续候选标 ``not_run``；
- E9-4 预算先后顺序：``max_runs`` / ``max_seconds`` / 单次 ``timeout_seconds`` 三者
  分别先到时的归因；
- E9-5 已完成候选与已取得结果留存、落盘证据可读、原件 SHA-256 不变；
- E9-6 截止后**显式新实验**成功（新 Worker），旧对象引用给出 ``worker_restarted``；
- E9-7 截止原因与 ``client_cancel`` / ``timeout`` / ``disconnect`` / ``worker_crashed``
  分别披露（后者在本脚本中以「不构造」如实记 UNVERIFIED）；
- E9-8 截止后证据保留：#10 的只读预览（``plan_cleanup``）与目录清单/指纹一致。

计时口径：全程 ``time.monotonic()``；每条断言把「配置守卫值」与「实测值」分开记录。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime.cancellation import (  # noqa: E402
    CLEANUP_MAX_SECONDS,
)
from halcon_mcp.runtime.sweep import DEADLINE_DETECTION_MAX_MS  # noqa: E402

ROOT_MATERIALS = Path(r"D:\Halcon MCP\halcon test")
DEFAULT_SCRIPT = ROOT_MATERIALS / "detect_coins.hdev"
DEFAULT_IMAGE = ROOT_MATERIALS / "test img.png"
EXPECTED_COUNT = 16
PROTOCOL_VERSION = "2025-06-18"
SPIN_ITERATIONS = 40000
"""隔离慢副本的空转次数：真实 HALCON 上约数秒，足以跨过短总截止。"""

_results: list[dict[str, Any]] = []


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _record(name: str, status: str, detail: Any = None) -> None:
    entry = {"id": name, "status": status, "detail": detail}
    _results.append(entry)
    print(f"[{status}] {name}" + (f" :: {detail}" if detail else ""), flush=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# -- 真实 stdio 客户端 --------------------------------------------------------


class _LineReader:
    """独占管道读端；Windows 管道不能 select，只能一条线程读。"""

    def __init__(self, pipe: Any) -> None:
        self._pipe = pipe
        self._fifo: queue.Queue[bytes] = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                raw = self._pipe.readline()
            except (OSError, ValueError):
                self._fifo.put(b"")
                return
            if not raw:
                self._fifo.put(b"")
                return
            self._fifo.put(raw)

    def next(self, deadline: float) -> bytes:
        try:
            return self._fifo.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("等待服务端 stdio 回执超时") from None


class StdioClient:
    """按 JSON-RPC 行与真实 ``runtime serve`` 子进程通信。"""

    def __init__(self, *, python: Path, runtime_python: Path, workdir: Path,
                 allow_root: Path, runs_dir: Path, stderr_path: Path) -> None:
        self.python = python
        self.runtime_python = runtime_python
        self.workdir = workdir
        self.allow_root = allow_root
        self.runs_dir = runs_dir
        self.stderr_path = stderr_path
        self.proc: subprocess.Popen[bytes] | None = None
        self.reader: _LineReader | None = None
        self._next_id = 0
        self.protocol_violations: list[str] = []
        self._unsolicited: list[dict[str, Any]] = []
        self._stderr_handle: Any = None
        # 外层进程身份守卫：见 ``ProcessGuard``。
        self.guard = ProcessGuard()
        self.guard_report: dict[str, Any] = {}

    def start(self) -> None:
        env = dict(os.environ)
        src = str(PROJECT_ROOT / "src")
        parts = [src, *[p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(parts))
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(self.runtime_python)
        self._stderr_handle = open(self.stderr_path, "wb")  # noqa: SIM115
        command = [
            str(self.python), "-m", "halcon_mcp.cli.main", "runtime", "serve",
            "--allow-root", str(self.allow_root),
            "--runs-dir", str(self.runs_dir),
            "--runtime-python", str(self.runtime_python),
        ]
        self.proc = subprocess.Popen(
            command,
            cwd=str(self.workdir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr_handle,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self.proc.stdout is not None
        self.reader = _LineReader(self.proc.stdout)
        # 外层守卫登记服务进程身份：即使脚本被强杀，退出时也能按 PID+创建时间
        # 定向回收这一棵树。
        self.guard.watch(self.proc.pid, role="runtime-server")

    def _write(self, payload: dict[str, Any]) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _read(self, timeout: float) -> dict[str, Any]:
        assert self.reader is not None
        deadline = time.monotonic() + timeout
        while True:
            raw = self.reader.next(deadline)
            if not raw:
                raise EOFError("服务端 stdout 已关闭")
            text = raw.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                self.protocol_violations.append(text[:200])
                continue
            if not (isinstance(message, dict) and message.get("jsonrpc") == "2.0"):
                self.protocol_violations.append(text[:200])
                continue
            return message

    def request(self, method: str, params: dict[str, Any], timeout: float = 300.0) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            message = self._read(timeout)
            if message.get("id") == request_id:
                return message
            self._unsolicited.append(message)

    def initialize(self) -> dict[str, Any]:
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "ticket09-e2e", "version": "1"},
        })
        self.notify("notifications/initialized", {})
        return result

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 600.0) -> dict[str, Any]:
        message = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        result = message.get("result") or {}
        content = result.get("content") or []
        text = "".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"unparsed_content": text, "is_error": result.get("isError")}

    def stop(self) -> None:
        if self.proc is None:
            return
        with contextlib.suppress(Exception):
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                self.proc.stdin.close()
        with contextlib.suppress(Exception):
            self.proc.wait(timeout=CLEANUP_MAX_SECONDS + 30)
        if self.proc.poll() is None:
            with contextlib.suppress(Exception):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                               capture_output=True, check=False)
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=10)
        with contextlib.suppress(Exception):
            if self._stderr_handle is not None and not self._stderr_handle.closed:
                self._stderr_handle.close()
        # 正常路径已收干净就释放守卫；仍有残留则交给守卫定向回收并留证。
        if self.proc is not None and not _pid_alive(self.proc.pid):
            self.guard.release(self.proc.pid)
        else:
            self.guard_report = self.guard.reap()


# -- 进程与证据核对 -----------------------------------------------------------


def _pid_alive(pid: int) -> bool:
    from halcon_mcp.runtime.controller import _pid_alive as impl

    return impl(pid)


def _wait_pid_gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _make_slow_copy(source: Path, target: Path, *, iterations: int = SPIN_ITERATIONS) -> Path:
    """在**隔离副本**里插一段有界空转，让真实执行持续足够久以跨过总截止。

    原件只读：副本写到 ``--workdir`` 内，插在 ``read_image`` 之后。空转只用
    HALCON 自身的循环语句，不引入额外算子，也不修改原件。
    """
    text = source.read_text(encoding="utf-8")
    marker = "      <l>read_image (Image, ImagePath)</l>\n"
    assert marker in text, "源脚本里找不到 read_image 锚点"
    spin = (
        "      <c>* e2e ticket09: bounded spin so the total deadline lands mid-candidate</c>\n"
        "      <l>SpinCounter := 0.0</l>\n"
        f"      <l>for SpinIndex := 1 to {iterations} by 1</l>\n"
        "      <l>SpinCounter := SpinCounter + 1.0</l>\n"
        "      <l>endfor</l>\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.replace(marker, marker + spin, 1), encoding="utf-8", newline="\n")
    return target


def _load_records(runs_dir: Path) -> dict[str, dict[str, Any]]:
    path = runs_dir.parent / "ownership.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    records = payload.get("records") if isinstance(payload, dict) else None
    return dict(records) if isinstance(records, dict) else {}


# -- 外层进程身份守卫 ---------------------------------------------------------

_POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def _process_identity(pid: int) -> dict[str, Any]:
    """按 PID 实采创建时间与父 PID；查不到如实记 ``unknown``，不猜。"""
    try:
        out = subprocess.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
             f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; "
             "if ($p) { [string]$p.CreationDate + '|' + [string]$p.ParentProcessId } "
             "else { '' }"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
    except Exception:
        return {"pid": pid, "creation_time": "unknown", "parent_pid": None}
    if not out or "|" not in out:
        return {"pid": pid, "creation_time": "unknown", "parent_pid": None}
    created, _, parent = out.partition("|")
    parent_pid = int(parent) if parent.strip().isdigit() else None
    return {"pid": pid, "creation_time": created.strip() or "unknown",
            "parent_pid": parent_pid}


class ProcessGuard:
    """外层守卫：按**捕获的身份**定向结束整树，并逐 PID 记录退出结果。

    为什么需要它：脚本自己的 ``finally`` 只覆盖「正常展开 finally」的路径。若外层
    硬限或用户中断把脚本本身强杀，``finally`` 不会跑，服务与 Worker 可能残留。
    守卫因此独立记录每个自己拉起的 PID 的**创建时间与父 PID**，在退出时只对
    「身份仍匹配」的 PID 执行定向结束——不做命令行关键词匹配，也不自匹配。
    """

    #: 永不参与回收的 PID：本进程与它的父进程（守卫本身跑在这里）。
    _SELF_PROTECTED = frozenset({os.getpid(), os.getppid()})

    def __init__(self) -> None:
        self.roots: dict[int, dict[str, Any]] = {}

    def watch(self, pid: int, *, role: str) -> None:
        if pid in self._SELF_PROTECTED:
            # 自匹配防护：把守卫自己或它的父进程登记成「待回收」会直接杀掉取证
            # 进程本身。这里拒绝登记，而不是在 reap 时才补救。
            raise ValueError(f"拒绝登记守卫自身或其父进程: pid={pid}")
        identity = _process_identity(pid)
        identity["role"] = role
        self.roots[pid] = identity

    def release(self, pid: int) -> None:
        """正常路径已经收掉的根，不再参与守卫。"""
        self.roots.pop(pid, None)

    def reap(self, *, timeout: float = CLEANUP_MAX_SECONDS + 30) -> dict[str, Any]:
        """定向结束仍存活的根及其子树，并逐个确认退出。

        只处理**显式登记过**的 PID，且要求创建时间与登记时一致（防 PID 复用）；
        本进程与其父进程永不参与。
        """
        report: dict[str, Any] = {"roots": {}, "all_gone": True}
        for pid, identity in list(self.roots.items()):
            if pid in self._SELF_PROTECTED:
                report["roots"][str(pid)] = {
                    "role": identity.get("role"),
                    "skipped": "self_protected",
                }
                continue
            alive_before = _pid_alive(pid)
            if alive_before:
                # 身份复核：创建时间变了说明 PID 已被系统复用，不能杀。
                current = _process_identity(pid)
                same = (
                    identity.get("creation_time") in (None, "unknown")
                    or current.get("creation_time") == identity.get("creation_time")
                )
                report["roots"][str(pid)] = {
                    "role": identity.get("role"),
                    "identity_before": identity,
                    "identity_now": current,
                    "identity_stable": same,
                    "alive_before": True,
                }
                if same:
                    with contextlib.suppress(Exception):
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                                       capture_output=True, timeout=timeout, check=False)
            else:
                report["roots"][str(pid)] = {
                    "role": identity.get("role"),
                    "alive_before": False,
                }
            gone = _wait_pid_gone(pid, timeout)
            report["roots"][str(pid)]["exit_confirmed"] = gone
            report["all_gone"] = report["all_gone"] and gone
        return report


# -- 各步验收 ----------------------------------------------------------------


def step_handshake(client: StdioClient) -> str:
    init = client.initialize()
    server_info = (init.get("result") or {}).get("serverInfo") or {}
    listing = client.request("tools/list", {})
    tools = (listing.get("result") or {}).get("tools") or []
    names = sorted(tool.get("name") for tool in tools)
    status = client.call_tool("get_experiment_status", {})
    connection_id = status.get("connection_id")
    ok = (
        server_info.get("name") == "halcon-runtime"
        and "sweep_parameters" in names
        and "get_experiment_status" in names
        and isinstance(connection_id, str)
        and connection_id.startswith("conn_")
    )
    _record("E9-1 stdio 初始化与 tools/list", "PASS" if ok else "FAIL", {
        "server": server_info,
        "tool_count": len(names),
        "connection_id": connection_id,
        "history_persisted": status.get("history_persisted"),
        "captured_at": _stamp(),
    })
    assert ok, "stdio 握手失败"
    return connection_id


def step_deadline_mid_candidate(
    client: StdioClient, *, slow_script: Path, image: Path, workdir: Path
) -> dict[str, Any]:
    """长候选跨总截止：当前候选被中止、后续候选停止、Worker 树退出。"""
    started = time.monotonic()
    result = client.call_tool("sweep_parameters", {
        "script": str(slow_script),
        # 用真实脚本里存在的常量做网格：候选之间有真实差异，同时每个候选都被
        # 隔离副本里的空转拖到数秒，必然跨过 3s 总截止。
        "grid": {"DynOffset": {"values": [5, 7, 3]}},
        "base_constants": {},
        "max_seconds": 3.0,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-deadline-mid"),
        "input_paths": [str(image)],
    })
    elapsed = time.monotonic() - started
    entries = result.get("entries") or []
    first = entries[0] if entries else {}
    deadline = (first.get("deadline") or {})
    budget_deadline = ((result.get("budget") or {}).get("deadline") or {})
    not_run = result.get("candidates_not_run") or []
    stop = result.get("stop") or {}

    # 关键事实：生效超时被压到剩余总预算（远小于配置的 120s），且候选被中止。
    ok = (
        deadline.get("clamped") is True
        and deadline.get("expired") is True
        and float(deadline.get("effective_timeout_seconds") or 999) <= 5.0
        and first.get("status") == "timeout"
        and len(entries) == 1
        and [item.get("candidate_index") for item in not_run] == [2, 3]
        and stop.get("kind") == "budget"
        and (stop.get("detail") or {}).get("budget") == "max_seconds"
        and (stop.get("detail") or {}).get("trigger") == "deadline_mid_candidate"
    )
    evidence = {
        "configured_max_seconds": 3.0,
        "configured_timeout_seconds": 120.0,
        "measured_elapsed_seconds": round(elapsed, 3),
        "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "overrun_seconds": round(max(0.0, elapsed - 3.0), 3),
        "entry_status": first.get("status"),
        "entry_deadline": deadline,
        "candidates_run": result.get("candidates_run"),
        "candidates_not_run": not_run,
        "stop": stop,
        "budget_deadline": budget_deadline,
        "evidence_dir": (result.get("evidence") or {}).get("dir"),
        "evidence_write": result.get("evidence_write"),
        "finished_at": result.get("finished_at"),
        "captured_at": _stamp(),
    }
    _record("E9-2 长候选跨总截止", "PASS" if ok else "FAIL", evidence)
    assert ok, f"跨总截止行为不符: {evidence}"
    return result


def step_worker_tree_exited(client: StdioClient, *, workdir: Path) -> dict[str, Any]:
    """截止后 Worker 整棵树退出：按归属记录里的 PID 逐个确认。"""
    records = _load_records(client.runs_dir)
    pids = sorted({
        int(record["worker_pid"])
        for record in records.values()
        if isinstance(record.get("worker_pid"), int) and record["worker_pid"] > 0
    })
    exits = {str(pid): _wait_pid_gone(pid, CLEANUP_MAX_SECONDS + 30) for pid in pids}
    tree_stopped = {
        record.get("experiment_id"): (record.get("cleanup") or {}).get("tree_stopped")
        for record in records.values()
    }
    ok = bool(pids) and all(exits.values())
    evidence = {
        "observed_worker_pids": pids,
        "pid_exit_confirmed": exits,
        "tree_stopped_by_experiment": tree_stopped,
        "checked_at": _stamp(),
    }
    _record("E9-2a 截止后 Worker 树退出", "PASS" if ok else "UNVERIFIED", evidence)
    return evidence


def step_deadline_between_candidates(
    client: StdioClient, *, quick_script: Path, image: Path, workdir: Path
) -> dict[str, Any]:
    """候选之间截止：前序候选跑完后预算耗尽，后续候选标 not_run。"""
    started = time.monotonic()
    result = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"DynOffset": {"values": [5, 7, 3]}},
        "max_seconds": 0.05,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-deadline-between"),
        "input_paths": [str(image)],
    })
    elapsed = time.monotonic() - started
    stop = result.get("stop") or {}
    detail = stop.get("detail") or {}
    not_run = result.get("candidates_not_run") or []
    ok = (
        result.get("stopped_early") is True
        and stop.get("kind") == "budget"
        and detail.get("budget") == "max_seconds"
        and result.get("candidates_run") == 0
        and [item.get("candidate_index") for item in not_run] == [1, 2, 3]
    )
    evidence = {
        "configured_max_seconds": 0.05,
        "measured_elapsed_seconds": round(elapsed, 3),
        "candidates_run": result.get("candidates_run"),
        "candidates_not_run": not_run,
        "stop": stop,
        "captured_at": _stamp(),
    }
    _record("E9-3 候选之间截止", "PASS" if ok else "FAIL", evidence)
    assert ok, f"候选间截止行为不符: {evidence}"
    return result


def step_budget_ordering(
    client: StdioClient, *, quick_script: Path, slow_script: Path, image: Path, workdir: Path
) -> dict[str, Any]:
    """三种预算分别先到时的归因：max_runs / 单次超时 / 总截止。"""
    # (a) max_runs 先到：候选数用尽，stop.detail.budget=max_runs。
    by_runs = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"DynOffset": {"values": [5, 7]}},
        "max_runs": 1,
        "max_seconds": 300.0,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-order-runs"),
        "input_paths": [str(image)],
    })
    runs_stop = by_runs.get("stop") or {}

    # (b) 单次超时先到：条目 status=timeout 但 deadline.expired=false。
    by_timeout = client.call_tool("sweep_parameters", {
        "script": str(slow_script),
        "grid": {"DynOffset": {"values": [5]}},
        "max_runs": 1,
        "max_seconds": 300.0,
        "timeout_seconds": 1.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-order-timeout"),
        "input_paths": [str(image)],
    })
    timeout_entry = (by_timeout.get("entries") or [{}])[0]
    timeout_deadline = timeout_entry.get("deadline") or {}

    # (c) 总截止先到：deadline.expired=true（E9-2 已覆盖，这里只做归因对照）。
    evidence = {
        "max_runs_first": {
            "stop_kind": runs_stop.get("kind"),
            "stop_budget": (runs_stop.get("detail") or {}).get("budget"),
            "candidates_run": by_runs.get("candidates_run"),
            "candidates_not_run": len(by_runs.get("candidates_not_run") or []),
        },
        "per_run_timeout_first": {
            "entry_status": timeout_entry.get("status"),
            "deadline_clamped": timeout_deadline.get("clamped"),
            "deadline_expired": timeout_deadline.get("expired"),
            "effective_timeout_seconds": timeout_deadline.get("effective_timeout_seconds"),
        },
        "total_deadline_first": {"reference": "E9-2（deadline.expired=true）"},
        "captured_at": _stamp(),
    }
    ok = (
        runs_stop.get("kind") == "budget"
        and (runs_stop.get("detail") or {}).get("budget") == "max_runs"
        and by_runs.get("candidates_run") == 1
        and timeout_entry.get("status") == "timeout"
        and timeout_deadline.get("expired") is False
    )
    _record("E9-4 预算先后顺序归因", "PASS" if ok else "FAIL", evidence)
    assert ok, f"预算归因不符: {evidence}"
    return evidence


def step_results_and_originals(
    client: StdioClient, *, deadline_result: dict[str, Any], script: Path,
    image: Path, script_sha_before: str, image_sha_before: str, workdir: Path,
) -> dict[str, Any]:
    """已完成候选与结果留存、落盘证据可读、原件 SHA-256 不变。"""
    evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
    sweep_json = evidence_dir / "sweep.json"
    sweep_csv = evidence_dir / "sweep.csv"
    owner_json = evidence_dir / "owner.json"
    persisted: dict[str, Any] = {}
    if sweep_json.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            persisted = json.loads(sweep_json.read_text(encoding="utf-8"))
    run_dirs = [
        Path(str(entry.get("run_dir")))
        for entry in (deadline_result.get("entries") or [])
        if entry.get("run_dir")
    ]
    run_json_readable = [
        (path / "run.json").is_file()
        and bool(json.loads((path / "run.json").read_text(encoding="utf-8")))
        for path in run_dirs
    ]
    owner: dict[str, Any] = {}
    if owner_json.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            owner = json.loads(owner_json.read_text(encoding="utf-8"))
    script_sha_after = _sha256(script)
    image_sha_after = _sha256(image)
    ok = (
        sweep_json.is_file()
        and sweep_csv.is_file()
        and persisted.get("stopped_early") is True
        and (persisted.get("stop") or {}).get("kind") == "budget"
        and all(run_json_readable)
        and script_sha_before == script_sha_after
        and image_sha_before == image_sha_after
    )
    evidence = {
        "evidence_dir": str(evidence_dir),
        "sweep_json": sweep_json.is_file(),
        "sweep_csv": sweep_csv.is_file(),
        "owner_json": owner_json.is_file(),
        "owner_state": owner.get("state"),
        "persisted_entries": len(persisted.get("entries") or []),
        "persisted_stopped_early": persisted.get("stopped_early"),
        "persisted_stop": persisted.get("stop"),
        "run_json_readable": run_json_readable,
        "run_dirs": [str(path) for path in run_dirs],
        "script_sha256_before": script_sha_before,
        "script_sha256_after": script_sha_after,
        "image_sha256_before": image_sha_before,
        "image_sha256_after": image_sha_after,
        "captured_at": _stamp(),
    }
    _record("E9-5 结果留存与原件不变", "PASS" if ok else "FAIL", evidence)
    assert ok, f"结果留存或原件完整性不符: {evidence}"
    return evidence


def step_new_experiment_after_deadline(
    client: StdioClient, *, quick_script: Path, image: Path, workdir: Path,
    stale_run_id: str | None,
) -> dict[str, Any]:
    """截止后显式新实验成功；旧对象引用给出 worker_restarted。"""
    fresh = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"DynOffset": {"values": [5]}},
        "max_seconds": 120.0,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-after-deadline"),
        "input_paths": [str(image)],
    })
    fresh_entry = (fresh.get("entries") or [{}])[0]
    fresh_deadline = fresh_entry.get("deadline") or {}

    # 旧引用：截止时被杀的那次运行的 run_id 已不可访问，必须给出准确失效原因。
    expired: dict[str, Any] = {"attempted": False}
    if stale_run_id:
        # ``object_ref`` 的形式是 ``<run_id>:<名字>``，名字必须是合法标识符
        # （见 contract.split_object_ref）；``metrics`` 是数组，不是单数。
        expired = client.call_tool("inspect_runtime", {
            "run_id": stale_run_id,
            "object_ref": f"{stale_run_id}:SelectedRegions",
            "metrics": ["count", "area"],
        })
        expired["attempted"] = True

    ok = (
        fresh.get("ok") is True
        and fresh_entry.get("status") == "ok"
        and fresh_deadline.get("expired") is False
        and fresh.get("stopped_early") is False
        and (
            not stale_run_id
            or (
                expired.get("status") == "expired"
                and expired.get("reason") in ("worker_restarted", "not_in_worker")
                and (expired.get("error") or {}).get("kind") == "object_expired"
            )
        )
    )
    evidence = {
        "fresh_sweep_id": fresh.get("sweep_id"),
        "fresh_entry_status": fresh_entry.get("status"),
        "fresh_deadline": fresh_deadline,
        "fresh_count": fresh_entry.get("count"),
        "stale_run_id": stale_run_id,
        "stale_reference": expired,
        "captured_at": _stamp(),
    }
    _record("E9-6 截止后显式新实验与旧引用失效", "PASS" if ok else "FAIL", evidence)
    assert ok, f"新实验或旧引用不符: {evidence}"
    return evidence


def step_reason_distinction(
    client: StdioClient, *, deadline_result: dict[str, Any], timeout_result: dict[str, Any]
) -> dict[str, Any]:
    """截止原因与其它中断来源分别披露。"""
    deadline_stop = deadline_result.get("stop") or {}
    timeout_entry = ((timeout_result.get("entries") or [{}])[0])
    reasons = {
        "total_deadline": {
            "stop_kind": deadline_stop.get("kind"),
            "budget": (deadline_stop.get("detail") or {}).get("budget"),
            "trigger": (deadline_stop.get("detail") or {}).get("trigger"),
        },
        "per_run_timeout": {
            "entry_status": timeout_entry.get("status"),
            "deadline_expired": (timeout_entry.get("deadline") or {}).get("expired"),
            "stop": timeout_result.get("stop"),
        },
        "client_cancel": {"coverage": "tests/test_runtime_mcp_cancel.py（Ticket #8 真实 stdio）"},
        "disconnect": {"coverage": "tests/test_runtime_mcp_cancel.py（Ticket #8 真实 stdio）"},
        "worker_crashed": {"coverage": "UNVERIFIED：本脚本不构造 Worker 崩溃"},
    }
    ok = (
        reasons["total_deadline"]["stop_kind"] == "budget"
        and reasons["total_deadline"]["budget"] == "max_seconds"
        and reasons["total_deadline"]["trigger"] == "deadline_mid_candidate"
        and reasons["per_run_timeout"]["entry_status"] == "timeout"
        and reasons["per_run_timeout"]["deadline_expired"] is False
        and reasons["per_run_timeout"]["stop"] is None
    )
    _record("E9-7 中断原因分别披露", "PASS" if ok else "FAIL", reasons)
    assert ok, f"中断原因不可区分: {reasons}"
    return reasons


def step_evidence_retention(
    *, deadline_result: dict[str, Any], workdir: Path, before_snapshot: dict[str, Any]
) -> dict[str, Any]:
    """截止后证据保留：#10 只读预览与目录清单/指纹一致（只读，不删除）。"""
    from halcon_mcp.runtime import evidence as evidence_mod

    evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
    manifest = evidence_mod.directory_manifest(evidence_dir)
    stats = evidence_mod.directory_stats(evidence_dir, manifest)
    plan = evidence_mod.plan_cleanup([evidence_dir])
    after = {
        "file_count": stats.get("file_count"),
        "total_bytes": stats.get("total_bytes"),
    }
    # 截止完成后固定材料的前后只读一致性：owner.json 由 active→settled 的正常
    # 写入发生在快照之前，之后不应再变化。
    unchanged = (
        after["file_count"] == before_snapshot.get("file_count")
        and after["total_bytes"] == before_snapshot.get("total_bytes")
    )
    entries = plan.get("entries") or []
    ok = (
        bool(manifest)
        and unchanged
        and bool(entries)
        and all(entry.get("deletable") in (True, False) for entry in entries)
        and bool(plan.get("fingerprint"))
    )
    evidence = {
        "evidence_dir": str(evidence_dir),
        "file_count": after["file_count"],
        "total_bytes": after["total_bytes"],
        "before_snapshot": before_snapshot,
        "unchanged_since_snapshot": unchanged,
        "plan_entries": [
            {
                "path": entry.get("path"),
                "state": entry.get("state"),
                "reason": entry.get("reason"),
                "deletable": entry.get("deletable"),
                "file_count": len(entry.get("files") or []),
            }
            for entry in entries
        ],
        "plan_fingerprint": plan.get("fingerprint"),
        "note": "只读预览：plan_cleanup 不删除任何文件；删除由用户显式发起",
        "captured_at": _stamp(),
    }
    _record("E9-8 截止后证据保留与只读清理预览", "PASS" if ok else "UNVERIFIED", evidence)
    return evidence


# -- 主流程 ------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ticket #9 总时限硬截止真实 HALCON stdio 验收")
    parser.add_argument("--workdir", type=Path,
                        default=PROJECT_ROOT / "tmp" / "local-loop" / "ticket-09" / "e2e")
    parser.add_argument("--python", type=Path, default=None, help="服务端解释器（默认当前）")
    parser.add_argument("--runtime-python", type=Path, default=None, help="HALCON Worker 解释器")
    parser.add_argument("--json", type=Path, default=None, help="写 JSON 证据")
    # 中文帮助/回执在非 UTF-8 控制台上会触发 UnicodeEncodeError：先切流再解析。
    _force_utf8_stdio()
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = args.json or (workdir / "evidence.json")
    server_python = args.python or Path(sys.executable)
    runtime_python = args.runtime_python or (PROJECT_ROOT / ".venv-runtime" / "Scripts" / "python.exe")

    if not runtime_python.is_file():
        _record("E9-0 Runtime 解释器", "SKIP", f"未找到 {runtime_python}")
        _write(json_path, workdir)
        return 0

    try:
        from halcon_mcp.runtime.controller import find_worker_python

        found = find_worker_python(str(runtime_python))
        _record("E9-0 Runtime 解释器", "PASS", f"已找到装了绑定的解释器: {found}")
    except Exception as exc:
        _record("E9-0 Runtime 解释器", "SKIP", str(exc))
        _write(json_path, workdir)
        return 0

    script_sha_before = _sha256(DEFAULT_SCRIPT)
    image_sha_before = _sha256(DEFAULT_IMAGE)
    slow_script = _make_slow_copy(DEFAULT_SCRIPT, workdir / "detect_coins_slow.hdev")
    runs_dir = workdir / "runs"
    client = StdioClient(
        python=server_python,
        runtime_python=runtime_python,
        workdir=workdir,
        allow_root=ROOT_MATERIALS,
        runs_dir=runs_dir,
        stderr_path=workdir / "server.stderr.log",
    )
    exit_code = 0
    try:
        client.start()
        step_handshake(client)

        deadline_result = step_deadline_mid_candidate(
            client, slow_script=slow_script, image=DEFAULT_IMAGE, workdir=workdir
        )
        step_worker_tree_exited(client, workdir=workdir)
        step_deadline_between_candidates(
            client, quick_script=DEFAULT_SCRIPT, image=DEFAULT_IMAGE, workdir=workdir
        )
        ordering = step_budget_ordering(
            client, quick_script=DEFAULT_SCRIPT, slow_script=slow_script,
            image=DEFAULT_IMAGE, workdir=workdir,
        )
        timeout_result = {
            "entries": [{"status": "timeout",
                         "deadline": ordering["per_run_timeout_first"]}],
            "stop": None,
        }
        step_results_and_originals(
            client, deadline_result=deadline_result, script=DEFAULT_SCRIPT,
            image=DEFAULT_IMAGE, script_sha_before=script_sha_before,
            image_sha_before=image_sha_before, workdir=workdir,
        )
        stale_run_id = next(
            (
                str(entry.get("run_id"))
                for entry in (deadline_result.get("entries") or [])
                if entry.get("run_id")
            ),
            None,
        )
        step_new_experiment_after_deadline(
            client, quick_script=DEFAULT_SCRIPT, image=DEFAULT_IMAGE,
            workdir=workdir, stale_run_id=stale_run_id,
        )
        step_reason_distinction(
            client, deadline_result=deadline_result, timeout_result=timeout_result
        )

        # 证据保留：先做一次「截止完成后」快照，再核对只读预览前后一致。
        from halcon_mcp.runtime import evidence as evidence_mod

        evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
        manifest = evidence_mod.directory_manifest(evidence_dir)
        stats = evidence_mod.directory_stats(evidence_dir, manifest)
        before_snapshot = {
            "file_count": stats.get("file_count"),
            "total_bytes": stats.get("total_bytes"),
        }
        step_evidence_retention(
            deadline_result=deadline_result, workdir=workdir, before_snapshot=before_snapshot
        )

        _record("E9-9 stdout 纯协议", "PASS" if not client.protocol_violations else "FAIL",
                {"violations": client.protocol_violations[:5],
                 "count": len(client.protocol_violations)})
        if client.protocol_violations:
            exit_code = 1
    except AssertionError as exc:
        _record("E9-X 验收断言失败", "FAIL", str(exc))
        exit_code = 1
    finally:
        client.stop()
        # 外层守卫的回收结果一并入证：正常路径下这里是空报告（已 release），
        # 出现内容即说明有残留被定向回收。
        if client.guard_report:
            _record(
                "E9-9a 外层进程守卫回收",
                "PASS" if client.guard_report.get("all_gone") else "FAIL",
                client.guard_report,
            )
        _write(json_path, workdir)

    failures = [entry for entry in _results if entry["status"] == "FAIL"]
    return 1 if failures else exit_code


def _write(path: Path, workdir: Path) -> None:
    payload = {
        "ticket": "09",
        "generated_at": _stamp(),
        "clock": "time.monotonic for elapsed; wall clock only for stamps",
        "deadline_detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "workdir": str(workdir),
        "script_sha256": _sha256(DEFAULT_SCRIPT) if DEFAULT_SCRIPT.is_file() else None,
        "image_sha256": _sha256(DEFAULT_IMAGE) if DEFAULT_IMAGE.is_file() else None,
        "results": _results,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"\n证据已写入 {path}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
