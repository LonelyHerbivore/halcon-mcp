#!/usr/bin/env python
"""Ticket #8 真实 HALCON + 完整 stdio 验收：取消、断连与恢复。

必须在装了官方绑定的根 venv 里跑（解释器由 ``HALCON_MCP_RUNTIME_PYTHON`` 指向
Runtime 环境）::

    .venv/Scripts/python.exe scripts/e2e_ticket08_cancellation.py \
        --workdir tmp/local-loop/ticket-08/<时间戳>

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED 并写 JSON 证据。缺 HALCON 时记
SKIP 并以退出码 0 结束（不伪造 PASS）；断言失败退出码 1。

覆盖（对应 Issue #8 六条 AC）：

- E8-1 真实 MCP stdio initialize / tools/list / tools/call 往返，stdout 纯 JSON-RPC；
- E8-2 候选**运行中**取消：当前执行结束、Worker 整棵树退出、已完成部分留存；
- E8-3 候选**之间**取消：后续候选不再调度（sweep）；
- E8-4 真实断连（客户端关闭 stdin 写端，**不**预发 cancel）：实验取消、整树退出、
  部分历史与中断原因落盘、服务进程有界退出且退出码可核对；
- E8-5 断连后显式发起新实验成功（新 Worker），旧引用给出 worker_restarted；
- E8-6 主动取消 / 断连 / 单次超时 原因可区分；
- E8-7 原件输入前后 SHA-256 一致（原始脚本与图像只读）。

输入端：主根 ``halcon test/detect_coins.hdev`` 与 ``test img.png`` 只读引用，
运行记录写在 ``--workdir`` 内，本脚本不修改原件。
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
    DISCONNECT_DETECTION_MAX_SECONDS,
)

ROOT_MATERIALS = Path(r"D:\Halcon MCP\halcon test")
DEFAULT_SCRIPT = ROOT_MATERIALS / "detect_coins.hdev"
DEFAULT_IMAGE = ROOT_MATERIALS / "test img.png"
PROTOCOL_VERSION = "2025-06-18"
SLOW_SPIN_ITERATIONS = 20000
"""隔离慢副本的空转次数：在真实 HALCON 上约数秒，足够把取消送到在途请求。"""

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
                 allow_root: Path | tuple[Path, ...], runs_dir: Path,
                 stderr_path: Path, extra_pythonpath: Path | None = None,
                 bootstrap_module: str | None = None,
                 worker_module: str | None = None) -> None:
        # ``python`` 跑服务端本身（需要 mcp/anyio），``runtime_python`` 只跑 HALCON Worker。
        self.python = python
        self.runtime_python = runtime_python
        # 运行时覆盖 Worker 模块用：目录进服务进程的 PYTHONPATH，``python -m X`` 可见。
        self.extra_pythonpath = extra_pythonpath
        # 测试侧服务入口模块；省略时用产品 CLI（``halcon_mcp.cli.main runtime serve``）。
        self.bootstrap_module = bootstrap_module
        # 运行时替换 Worker 模块名（E8-4a 的包装器）；只影响该服务进程的 Controller。
        self.worker_module = worker_module
        self.workdir = workdir
        self.allow_roots = (
            (allow_root,) if isinstance(allow_root, Path) else tuple(allow_root)
        )
        self.runs_dir = runs_dir
        self.stderr_path = stderr_path
        self.proc: subprocess.Popen[bytes] | None = None
        self.reader: _LineReader | None = None
        self._next_id = 0
        self.protocol_violations: list[str] = []
        # 非请求期间到达的消息（例如目标请求的错误回执）先存这里，供轮询读取。
        self._unsolicited: list[dict[str, Any]] = []

    def start(self) -> None:
        env = dict(os.environ)
        src = str(PROJECT_ROOT / "src")
        parts = [src]
        if self.extra_pythonpath is not None:
            parts.insert(0, str(self.extra_pythonpath))
        parts += [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(parts))
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(self.runtime_python)
        if self.bootstrap_module:
            # 测试侧入口不解析命令行：参数经环境变量传，避免复制 CLI 逻辑。
            env["TICKET08_ALLOW_ROOTS"] = os.pathsep.join(str(root) for root in self.allow_roots)
            env["TICKET08_RUNS_DIR"] = str(self.runs_dir)
            if self.worker_module:
                env["TICKET08_WORKER_MODULE"] = self.worker_module
        stderr_handle = open(self.stderr_path, "wb")  # noqa: SIM115 - 与子进程同生命周期
        self._stderr_handle = stderr_handle
        root_flags: list[str] = []
        for root in self.allow_roots:
            root_flags += ["--allow-root", str(root)]
        if self.bootstrap_module:
            # 测试侧入口：参数从环境变量读，再调用产品 ``serve()``，不复制 CLI 解析。
            command = [str(self.python), "-m", self.bootstrap_module]
        else:
            command = [str(self.python), "-m", "halcon_mcp.cli.main", "runtime", "serve",
                       *root_flags,
                       "--runs-dir", str(self.runs_dir),
                       "--runtime-python", str(self.runtime_python)]
        self.proc = subprocess.Popen(
            command,
            cwd=str(self.workdir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_handle,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self.proc.stdout is not None
        self.reader = _LineReader(self.proc.stdout)

    def _write(self, payload: dict[str, Any]) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def poll_messages(self, *, max_seconds: float = 0.0) -> list[dict[str, Any]]:
        """非阻塞地取走已到达的消息（含目标请求的错误回执）。

        ``max_seconds > 0`` 时最多等这么久等下一行；默认只看已到手的队列。
        """
        taken, self._unsolicited = self._unsolicited, []
        if max_seconds > 0:
            with contextlib.suppress(TimeoutError):
                taken.append(self._read(max_seconds))
        return taken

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
                # stdout 只允许 JSON-RPC：任何其它内容都是协议污染。
                self.protocol_violations.append(text[:200])
                continue
            if not (isinstance(message, dict) and message.get("jsonrpc") == "2.0"):
                self.protocol_violations.append(text[:200])
                continue
            return message

    def request(self, method: str, params: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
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
            "clientInfo": {"name": "ticket08-e2e", "version": "1"},
        })
        self.notify("notifications/initialized", {})
        return result

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 300.0) -> dict[str, Any]:
        message = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        result = message.get("result") or {}
        content = result.get("content") or []
        text = "".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # 工具回执不是 JSON（例如协议级错误文本）时原样回传，便于如实披露。
            return {"unparsed_content": text, "is_error": result.get("isError")}

    def start_tool_call(self, name: str, arguments: dict[str, Any]) -> int:
        """发 ``tools/call`` 但不等回执：取消要在它跑着的时候发生。"""
        self._next_id += 1
        request_id = self._next_id
        self._write({"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                     "params": {"name": name, "arguments": arguments}})
        return request_id

    def close_stdin(self) -> None:
        """真实断连：关闭 stdin 写端，**不发** notifications/cancelled。"""
        assert self.proc is not None and self.proc.stdin is not None
        with contextlib.suppress(Exception):
            self.proc.stdin.close()

    def stop(self) -> None:
        if self.proc is None:
            return
        with contextlib.suppress(Exception):
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                self.proc.stdin.close()
        with contextlib.suppress(Exception):
            self.proc.wait(timeout=CLEANUP_MAX_SECONDS)
        if self.proc.poll() is None:
            with contextlib.suppress(Exception):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                               capture_output=True, check=False)
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=5)
        with contextlib.suppress(Exception):
            if not self._stderr_handle.closed:
                self._stderr_handle.close()


# -- 进程与归属核对 -----------------------------------------------------------


def _pid_alive(pid: int) -> bool:
    from halcon_mcp.runtime.controller import _pid_alive as impl

    return impl(pid)


def _wait_pid_gone(pid: int, timeout: float) -> bool:
    """有界等待进程真正消失：强制结束是异步的，立刻查会读到「还在退出中」。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


# 断连前置门禁用：实验一旦落到这些状态，断连就无从验证（没有在途实验可回收）。
TERMINAL_STATUSES = ("ok", "error", "failed", "cancelled", "timeout", "interrupted")

# Worker 树报告里构成「树链」的最小字段集：缺任何一个都不足以判整树。
TREE_REQUIRED_FIELDS = (
    "worker_pid",
    "worker_start_time",
    "sleeper_pid",
    "sleeper_start_time",
    "sleeper_parent_pid_observed",
)


def check_tree_report(payload: dict[str, Any], *, registered_pid: int) -> dict[str, Any]:
    """核对 wrapper 报告：字段齐全 + 合法启动层链。

    合法链有两种（启动层是否存在以实测为准）：
    ``wrapper == registered``，或 ``wrapper.parent == registered``；
    两种情况下都要求 ``sleeper.parent == wrapper``。父 PID 缺失照实记为缺失，
    不当成通过。
    """
    missing = sorted(key for key in TREE_REQUIRED_FIELDS if payload.get(key) in (None, ""))
    wrapper_pid = payload.get("worker_pid")
    wrapper_parent = payload.get("worker_parent_pid_observed")
    sleeper_parent = payload.get("sleeper_parent_pid_observed")
    direct = wrapper_pid == registered_pid
    # 只有实测到父 PID 才判「经启动层衔接」；None 不参与匹配。
    via_parent = isinstance(wrapper_parent, int) and wrapper_parent == registered_pid
    sleeper_links = (
        isinstance(sleeper_parent, int) and isinstance(wrapper_pid, int)
        and sleeper_parent == wrapper_pid
    )
    return {
        "missing_fields": missing,
        "registered_pid": registered_pid,
        "wrapper_pid": wrapper_pid,
        "wrapper_parent_pid_observed": wrapper_parent,
        "sleeper_pid": payload.get("sleeper_pid"),
        "sleeper_parent_pid_observed": sleeper_parent,
        "wrapper_start_time": payload.get("worker_start_time"),
        "sleeper_start_time": payload.get("sleeper_start_time"),
        "chain_mode": "direct" if direct else "via_parent" if via_parent else "unlinked",
        "registered_pid_matches_wrapper": direct,
        "wrapper_parent_links_registered": via_parent,
        "sleeper_parent_links_wrapper": sleeper_links,
        "chain_verified": not missing and (direct or via_parent) and sleeper_links,
    }


def _wait_tree_report(path: Path | None, *, registered_pid: int, timeout: float = 30.0) -> dict[str, Any]:
    """等 wrapper 的报告「存在、可完整解析、且链合法」——它比 PID 文件晚写。

    判据是 ``check_tree_report`` 的 ``chain_verified``：带启动层时 wrapper 的
    PID 与 ownership 登记的不相等，仍算合法；只有拿登记 PID 直接比对才会白等。
    超时返回最后一次解析到的内容，缺失事实留给调用方如实记录。
    """
    if path is None:
        return {}
    deadline = time.monotonic() + timeout
    parsed: dict[str, Any] = {}
    while time.monotonic() < deadline:
        if path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                payload = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    parsed = payload
                    if check_tree_report(payload, registered_pid=registered_pid)["chain_verified"]:
                        return payload
        time.sleep(0.05)
    return parsed


def _make_slow_copy(source: Path, target: Path, *, iterations: int) -> Path:
    """在**隔离副本**里插一段有界空转，让真实执行持续足够久以便在途取消。

    原件只读：副本写到 ``--workdir`` 内，插在 ``read_image`` 之后（此时图像
    已读入、后续算法尚未开始），取消命中时当前执行必然还在运行。空转只用
    HALCON 自身的循环语句，不引入任何额外算子，也不修改原件。
    """
    text = source.read_text(encoding="utf-8")
    marker = "      <l>read_image (Image, ImagePath)</l>\n"
    assert marker in text, "源脚本里找不到 read_image 锚点"
    spin = (
        "      <c>* e2e ticket08: bounded spin so cancellation lands mid-run</c>\n"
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


def _wait_settled(runs_dir: Path, connection_id: str, timeout: float) -> dict[str, dict[str, Any]]:
    deadline = time.monotonic() + timeout
    latest: dict[str, dict[str, Any]] = {}
    while time.monotonic() < deadline:
        latest = {
            key: value
            for key, value in _load_records(runs_dir).items()
            if value.get("connection_id") == connection_id
        }
        if latest and all(
            value.get("status") not in ("running", "cleaning")
            and (value.get("cleanup") or {}).get("finished") is True
            for value in latest.values()
        ):
            return latest
        time.sleep(0.1)
    return latest


# -- 各步验收 ----------------------------------------------------------------


def step_handshake(client: StdioClient) -> str | None:
    init = client.initialize()
    server_info = (init.get("result") or {}).get("serverInfo") or {}
    listing = client.request("tools/list", {})
    tools = (listing.get("result") or {}).get("tools") or []
    names = sorted(tool.get("name") for tool in tools)
    assert server_info.get("name") == "halcon-runtime", server_info
    assert "get_experiment_status" in names, names
    status = client.call_tool("get_experiment_status", {})
    connection_id = status.get("connection_id")
    assert isinstance(connection_id, str) and connection_id.startswith("conn_"), status
    _record("E8-1 stdio 初始化与 tools/list", "PASS", {
        "server": server_info, "tool_count": len(names),
        "has_get_experiment_status": True, "connection_id": connection_id,
        "history_persisted": status.get("history_persisted"),
    })
    return connection_id


def step_cancel_during_run(client: StdioClient, *, script: Path, image: Path,
                           runs_dir: Path, connection_id: str) -> dict[str, Any]:
    """候选运行中取消：**确认在途**再发通知，终态必须是 cancelled。

    严格性（协调要求）：不能只看「Worker PID 存活」就当运行中——空闲 Worker
    也有 PID。这里要求同时满足：

    - ``get_experiment_status`` 里有一条本连接、``status == "running"`` 的实验；
    - ``active_experiment`` 非空（服务端自己承认有一次调用在跑）。

    满足后才发 ``notifications/cancelled``，并记录 requestID / experimentID /
    发送时刻 / 终态；终态断言为 ``cancelled``，``ok``/``failed`` 一律算失败。
    """
    request_id = client.start_tool_call("run_hdevelop", {
        "path": str(script),
        "input_paths": [str(image)],
        "timeout_seconds": 600,
    })
    evidence: dict[str, Any] = {"request_id": request_id, "script": str(script)}

    in_flight = None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        status = client.call_tool("get_experiment_status", {})
        pid = status.get("worker_pid")
        running = [
            item for item in status.get("experiments", [])
            if item.get("status") == "running"
        ]
        if isinstance(pid, int) and pid > 0 and running and status.get("active_experiment"):
            in_flight = {"pid": pid, "experiment": running[-1], "status": status}
            break
        time.sleep(0.1)
    assert in_flight is not None, f"未观察到在途实验，无法验证运行中取消: {evidence}"

    experiment = in_flight["experiment"]
    evidence.update({
        "worker_pid": in_flight["pid"],
        "experiment_id": experiment["experiment_id"],
        "experiment_status_before_cancel": experiment["status"],
        "active_experiment_before_cancel": in_flight["status"].get("active_experiment"),
        "cancel_sent_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    })
    client.notify(
        "notifications/cancelled",
        {"requestId": request_id, "reason": "e2e ticket08 run-in-progress cancel"},
    )
    cancelled_at = time.monotonic()

    records = _wait_settled(
        runs_dir, connection_id,
        DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS + 60,
    )
    elapsed = time.monotonic() - cancelled_at
    record = records.get(experiment["experiment_id"])
    assert record is not None, f"找不到被取消实验的记录: {experiment['experiment_id']}"
    assert record["status"] == "cancelled", record
    assert (record.get("stop") or {}).get("kind") == "client_cancel", record
    assert (record.get("cleanup") or {}).get("tree_stopped") is True, record
    assert _wait_pid_gone(in_flight["pid"], CLEANUP_MAX_SECONDS), (
        f"取消后 Worker {in_flight['pid']} 必须退出"
    )
    evidence.update({
        "final_status": record["status"],
        "stop": record.get("stop"),
        "tree_stopped": (record.get("cleanup") or {}).get("tree_stopped"),
        "settled_after_seconds": round(elapsed, 3),
        "has_result": record.get("result") is not None,
        "original_sha256": _sha256(script),
    })
    _record("E8-2 候选运行中取消", "PASS", evidence)
    return record.get("result") or {}


SLEEPER_WRAPPER_MODULE = "ticket08_sleeper_wrapper"

SLEEPER_WRAPPER_SOURCE = '''"""Ticket #8 e2e：受监督 Worker 侧的程序树见证包装。

为什么在 Worker 进程内做：Controller 用 ``python -m <WORKER_MODULE>`` 拉起 Worker，
经 ``taskkill /T`` 回收的是**这棵进程树**。把 sleeper 作为 Worker 的子进程拉起，
才能证明「整棵树退出」；在测试侧另起进程只能证明「宿主进程退出」。

协议保持原样：先拉起 sleeper 写 PID/ParentPID/StartTime，再 ``runpy`` 真正的
Worker 模块——它的 stdin/stdout 就是本进程的，不引入任何转发层或额外服务器。
"""
import json
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path

PID_FILE = Path(r"%(pid_file)s")
REPORT_FILE = Path(r"%(report_file)s")


_POWERSHELL = r"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"


def _start_time(pid):
    """创建时间（带时区）；查不到如实记 unknown，不猜。"""
    try:
        import subprocess as sp
        out = sp.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
             "$p = Get-Process -Id %%d -ErrorAction SilentlyContinue; "
             "if ($p) { $p.StartTime.ToString('o') } else { '' }" %% pid],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _query_parent(pid):
    """OS 实采父进程 PID：Get-Process 没有可靠的 Parent 属性，改用 CIM。"""
    try:
        import subprocess as sp
        out = sp.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
             "$c = Get-CimInstance Win32_Process -Filter 'ProcessId=%%d'; "
             "if ($c) { [string]$c.ParentProcessId } else { '' }" %% pid],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        return int(out) if out.isdigit() else None
    except Exception:
        return None


def main():
    # 先把自己（= Worker）的身份记下来，再拉 sleeper，便于事后核对树链。
    worker_pid = os.getpid()
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    pid_file = PID_FILE
    for _ in range(200):
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            pid_file.write_text(str(sleeper.pid), encoding="utf-8")
            break
        except OSError:
            time.sleep(0.05)
    # 父 PID 由 OS 实采：中间层是否介入以实测为准，不预设 sleeper 的直接父就是 Worker。
    REPORT_FILE.write_text(json.dumps({
        "worker_pid": worker_pid,
        "worker_start_time": _start_time(worker_pid),
        # 同一次线程内采样 wrapper 的父 PID：ownership 登记 PID → wrapper 实际 PID
        # 之间是否还有启动层，以实测为准，不预设相等。
        "worker_parent_pid_observed": _query_parent(worker_pid),
        "sleeper_pid": sleeper.pid,
        "sleeper_parent_pid_observed": _query_parent(sleeper.pid),
        "sleeper_start_time": _start_time(sleeper.pid),
        "captured_at": time.strftime("%%Y-%%m-%%dT%%H:%%M:%%S%%z"),
    }, ensure_ascii=False), encoding="utf-8")
    runpy.run_module("%(real_module)s", run_name="__main__")


if __name__ == "__main__":
    main()
'''


def _write_sleeper_wrapper(workdir: Path, *, real_module: str, pid_file: Path,
                           report_file: Path) -> Path:
    """把 Worker 包装器写进 ``--workdir``，供运行时覆盖 Worker 模块。

    传的是 ``runtime-python`` 的 ``sys.path`` 可解析位置：调用方把 ``workdir``
    放进子进程的 ``PYTHONPATH``，于是 ``python -m ticket08_sleeper_wrapper`` 生效。
    包装器自身不碰协议，只负责「先拉 sleeper、再 runpy 原 Worker 模块」。
    """
    wrapper = workdir / f"{SLEEPER_WRAPPER_MODULE}.py"
    wrapper.write_text(
        SLEEPER_WRAPPER_SOURCE % {
            "pid_file": str(pid_file),
            "report_file": str(report_file),
            "real_module": real_module,
        },
        encoding="utf-8",
        newline="\n",
    )
    return wrapper


SERVER_BOOTSTRAP_MODULE = "ticket08_sync_server"

SERVER_BOOTSTRAP_SOURCE = '''"""Ticket #8 e2e：测试侧服务入口（等价于 ``halcon_mcp.cli.main runtime serve``）。

只替换服务进程入口，产品代码不动。按 ``TICKET08_WORKER_MODULE`` 选 Worker
模块后起服务；受控同步点与模块选择无关，统一由本文件开头的
``wrap_controller_run``（测试侧实现，生成时原样附在 ``main`` 之前）负责安装。
"""
import os
import sys
from pathlib import Path


def _as_path(value):
    """环境变量值转 Path；空值保持 None（RuntimeWorkerConfig 用 None 表示默认）。"""
    text = (value or "").strip()
    return Path(text) if text else None


def main():
    from halcon_mcp.runtime import controller as controller_mod
    from halcon_mcp.server import runtime_mcp_server

    allow_roots = tuple(
        Path(item) for item in os.environ.get("TICKET08_ALLOW_ROOTS", "").split(os.pathsep) if item
    )
    config = controller_mod.RuntimeWorkerConfig(
        python=_as_path(os.environ.get("HALCON_MCP_RUNTIME_PYTHON")),
        runs_dir=_as_path(os.environ.get("TICKET08_RUNS_DIR")),
        allowed_roots=allow_roots,
    )
    # E8-4a：把 Worker 模块换成受监督包装器（Controller 原样 ``python -m X`` 拉起它，
    # 它在同一进程内先起 sleeper 再 runpy 原 Worker）。只改运行时模块名，不改产品。
    worker_module = os.environ.get("TICKET08_WORKER_MODULE")
    if worker_module:
        controller_mod.WORKER_MODULE = worker_module

    wrap_controller_run(controller_mod.RuntimeController)
    sys.exit(runtime_mcp_server.serve(config, allow_roots=allow_roots))


if __name__ == "__main__":
    main()
'''


def _read_sync_log(path: Path) -> list[dict[str, Any]]:
    """读 bootstrap 落的同步日志（每行一个 JSON 事件）；文件不存在时返回空表。"""
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        with contextlib.suppress(json.JSONDecodeError):
            payload = json.loads(line)
            if isinstance(payload, dict):
                events.append(payload)
    return events


SERVER_BOOTSTRAP_SYNC = '''# ---- 以下为受控同步点（测试侧实现，附在生成物末尾）----
# bootstrap 只负责选模块并起服务；包装函数写在这里，``run`` 所需常量作为默认
# 参数绑定，不依赖模板全局名，因此生成物可独立运行。
import json
import time
from pathlib import Path

SYNC_MAX_WAIT_SECONDS = %(max_wait)s
SYNC_POLL_SECONDS = 0.1


def _sync_log(log_file, payload):
    with open(log_file, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + chr(10))


def _stamp():
    return time.strftime("%%Y-%%m-%%dT%%H:%%M:%%S%%z")


def wrap_controller_run(controller_cls, ready_file=Path(r"%(ready_file)s"),
                        log_file=Path(r"%(log_file)s"),
                        sync_tool="%(sync_tool)s", sync_index=%(sync_index)d,
                        max_wait=SYNC_MAX_WAIT_SECONDS):
    """给 ``controller_cls.run`` 加受控同步点，返回原实现。

    1. 原 ``run`` 真实跑完（第一候选已执行完、尚未返回调度方）；
    2. 写 ready 并记录进入序号（独立计数）；
    3. 轮询调用方传进来的**同一个** cancel_event，置位即停（或上限到期）；
    4. 立刻记 ``released`` 并原样返回，让 sweep 去看 cancel_event 停后续候选。
    """
    original_run = controller_cls.__dict__["run"]
    controller_cls.run = original_run  # 取属性取得的是包装后的，须先绑回原实现
    state = {"entered": 0, "synced": False}

    def run_with_sync(self, request, **kwargs):
        state["entered"] += 1
        seq = state["entered"]
        constants = dict(getattr(request, "constants", {}) or {})
        _sync_log(log_file, {"event": "candidate_enter", "seq": seq,
                             "tool": sync_tool, "constants": constants,
                             "at": _stamp()})
        result = original_run(self, request, **kwargs)
        if state["synced"] or seq != sync_index:
            return result
        state["synced"] = True
        cancel_event = kwargs.get("cancel_event")
        Path(ready_file).write_text(
            json.dumps({"seq": seq, "constants": constants, "at": _stamp()}),
            encoding="utf-8",
        )
        _sync_log(log_file, {"event": "candidate_ready", "seq": seq,
                             "tool": sync_tool, "constants": constants})
        # 轮询同一个 cancel_event：服务端收到 notifications/cancelled 会桥接到它上面。
        deadline = time.monotonic() + max_wait
        observed = False
        while time.monotonic() < deadline:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                observed = True
                break
            time.sleep(SYNC_POLL_SECONDS)
        # 观察与放行是同一次因果：置位就立即返回，不等外部放行文件。
        _sync_log(log_file, {"event": "released", "seq": seq, "tool": sync_tool,
                             "observed": observed,
                             "released_by": "cancel_event" if observed else "timeout",
                             "at": _stamp()})
        return result

    controller_cls.run = run_with_sync
    return original_run
'''


def _write_server_bootstrap(workdir: Path, *, ready_file: Path,
                            log_file: Path, sync_tool: str,
                            max_wait: float = 60.0, sync_index: int = 1) -> Path:
    """生成测试侧服务入口；服务以 ``python -m ticket08_sync_server`` 启动。

    ``sync_index == 0`` 表示同步禁用（断连等实验不需要停点）。
    """
    bootstrap = workdir / f"{SERVER_BOOTSTRAP_MODULE}.py"
    sync_params = {
        "ready_file": str(ready_file),
        "log_file": str(log_file),
        "max_wait": max_wait,
        "sync_tool": sync_tool,
        "sync_index": sync_index,
    }
    bootstrap.write_text(
        # 同步点实现必须排在 ``main`` 之前：``main`` 只在运行时调用，
        # 但保持「定义在前、调用在后」的阅读顺序。
        SERVER_BOOTSTRAP_SYNC % sync_params
        + "\n\n"
        + SERVER_BOOTSTRAP_SOURCE % sync_params,
        encoding="utf-8",
        newline="\n",
    )
    return bootstrap


def step_disconnect(client: StdioClient, *, script: Path, image: Path,
                    runs_dir: Path, connection_id: str,
                    sleeper_pid_file: Path | None = None,
                    worker_tree_report: Path | None = None) -> dict[str, Any]:
    """真实断连：关 stdin 写端（不发 cancel），核对清理、历史与服务退出。

    断连时机必须是「实验**仍在 running**」：shutdown 只回收在途实验，实验已经
    正常结束再断连，本连接就没有 disconnect 记录，也就证明不了断连路径。
    """
    request_id = client.start_tool_call("run_hdevelop", {
        "path": str(script),
        "input_paths": [str(image)],
        "timeout_seconds": 600,
    })
    pid = None
    experiment_id = None
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = client.call_tool("get_experiment_status", {})
        pid = status.get("worker_pid")
        if isinstance(pid, int) and pid > 0:
            running = [i for i in status.get("experiments", []) if i.get("status") == "running"]
            if running:
                experiment_id = running[-1].get("experiment_id")
                break
        # 请求已结束（成功或失败）就别再白等：没有在途实验，断连路径无从验证。
        if pid is not None:
            error = _pending_rpc_error(client, request_id)
            assert error is None, error
            finished = [
                i for i in status.get("experiments", [])
                if i.get("status") in TERMINAL_STATUSES
            ]
            assert not finished, f"断连前实验已结束，无法验证断连路径: {finished}"
        time.sleep(0.1)
    assert isinstance(pid, int) and pid > 0, "断连前没有登记 Worker PID"
    assert experiment_id is not None, "断连前实验未进入 running（已结束或失败）"

    # 真实 Worker 树下的孙进程：等受监督 Worker 的包装器写下 sleeper 身份。
    # 这里只记快照——断连前「还活着」本身不构成验收，PASS 要等退出验证后再记。
    sleeper: dict[str, Any] = {"pid": None, "source": "none"}
    if sleeper_pid_file is not None:
        wait_deadline = time.monotonic() + 120
        while time.monotonic() < wait_deadline and not sleeper_pid_file.is_file():
            time.sleep(0.1)
        assert sleeper_pid_file.is_file(), "受监督 Worker 未拉起 sleeper 孙进程"
        sleeper_pid = int(sleeper_pid_file.read_text(encoding="utf-8").strip())
        # 报告在 PID 文件之后才写（wrapper 先落 PID 再做 OS 查询），要等到链合法
        # 才能断连；判据见 check_tree_report（带启动层时 wrapper PID ≠ 登记 PID）。
        tree = _wait_tree_report(worker_tree_report, registered_pid=pid)
        chain = check_tree_report(tree, registered_pid=pid)
        sleeper.update(
            pid=sleeper_pid,
            alive_before=_pid_alive(sleeper_pid),
            captured_at=tree.get("captured_at"),
            source="受监督 Worker 包装器拉起（runpy 原 Worker 模块）",
            **chain,
        )
        assert sleeper["alive_before"], f"孙进程 {sleeper_pid} 断连前必须存活"
        # 断连前快照：链合法才算就绪；缺字段/父链缺失如实保留，不补默认值。
        _record("E8-4a 断连前树链快照",
                "PASS" if sleeper["chain_verified"] else "UNVERIFIED", sleeper)

    # 在途前置门禁：同一连接、同一实验仍 running 且是活动实验，才关 stdin。
    status = client.call_tool("get_experiment_status", {})
    still_running = [
        i for i in status.get("experiments", [])
        if i.get("experiment_id") == experiment_id and i.get("status") == "running"
    ]
    gate = {
        "request_id": request_id,
        "experiment_id": experiment_id,
        "active_experiment": status.get("active_experiment"),
        "status_now": still_running[0].get("status") if still_running else None,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    assert still_running, f"断连前实验已结束，无法验证断连路径: {gate}"
    assert status.get("active_experiment") == experiment_id, gate
    client.close_stdin()
    eof_at = time.monotonic()

    records = _wait_settled(runs_dir, connection_id, DISCONNECT_DETECTION_MAX_SECONDS
                            + CLEANUP_MAX_SECONDS + 60)
    settled_after = time.monotonic() - eof_at
    own = list(records.values())
    assert own, "断连后必须留下本连接的实验记录"
    assert all(r["status"] not in ("running", "cleaning") for r in own), own
    assert all((r.get("stop") or {}).get("kind") in ("disconnect", "client_cancel") for r in own), own
    assert all((r.get("cleanup") or {}).get("finished") is True for r in own), own
    if sleeper.get("pid"):
        # 逐一验证报告里观测到的**唯一** PID 全部退出（登记 PID、wrapper PID、
        # sleeper PID），不只看其中两个。
        observed = {
            name: value
            for name, value in (
                ("registered_pid", pid),
                ("wrapper_pid", sleeper.get("wrapper_pid")),
                ("sleeper_pid", sleeper["pid"]),
            )
            if isinstance(value, int) and value > 0
        }
        exits = {
            name: _wait_pid_gone(value, CLEANUP_MAX_SECONDS) for name, value in observed.items()
        }
        all_gone = all(exits.values())
        sleeper.update(
            observed_pids=observed,
            exit_confirmed=exits,
            worker_alive_after=_pid_alive(pid),
            checked_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        )
        assert all_gone, f"断连后仍有树内进程存活: {exits}"
        # PID 全部退出只是必要条件：链本身没核实，就记 UNVERIFIED，不记 PASS。
        _record("E8-4a 真实 Worker 树下孙进程",
                "PASS" if sleeper["chain_verified"] else "UNVERIFIED", sleeper)

    assert client.proc is not None
    client.proc.wait(timeout=DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS + 30)
    exit_code = client.proc.returncode
    assert exit_code == 0, f"服务进程退出码 {exit_code}"

    stopped = {r["experiment_id"]: (r.get("cleanup") or {}).get("tree_stopped") for r in own}
    _record("E8-4 真实断连清理", "PASS", {
        "worker_pid": pid,
        "disconnect_gate": gate,
        "settled_after_seconds": round(settled_after, 3),
        "server_exit_code": exit_code,
        "experiments": [
            {"id": r["experiment_id"], "status": r["status"], "stop": r.get("stop"),
             "worker_pid": r.get("worker_pid"), "result": r.get("result"),
             "cleanup_tree_stopped": (r.get("cleanup") or {}).get("tree_stopped"),
             "cleanup_started": (r.get("cleanup") or {}).get("started")}
            for r in own
        ],
        "tree_stopped_by_experiment": stopped,
    })
    run_ids = [
        (r.get("result") or {}).get("run_id") for r in own
        if isinstance((r.get("result") or {}).get("run_id"), str)
    ]
    return {"records": own, "worker_pid": pid, "run_id": run_ids[0] if run_ids else None,
            "sleeper": sleeper}


def step_sweep_cancel_between_candidates(
    *, python: Path, workdir: Path, allow_root: Path, runs_dir: Path,
    script: Path, image: Path,
) -> None:
    """候选**之间**取消：后续候选停止调度（Issue #8 AC2 的后半）。

    做法：跑一次多候选 ``sweep_parameters``（每候选都是慢副本），等第一条候选
    落定、下一条还没开始时发 ``notifications/cancelled``。断言：

    - 终态是 ``cancelled`` 且 ``stop.kind`` 是本票的中断来源；
    - ``candidates_not_run`` 里确实有候选被标记为未执行；
    - 已完成候选的结果仍在（历史保留）。

    这里只用候选 Golden（``verified=false``）做**生命周期**验收；空间精度是独立
    项，仍为 UNVERIFIED，不因本项通过而升级。

    **受控同步（协调裁决 msg_daa688cc29e3）**：不在 HALCON 脚本里等待——那仍属于
    当前候选执行，取消会先杀 Worker，证明不了「第一候选完成后的调度间隙」。改为在
    测试侧服务 bootstrap 里包装 ``Controller.run``：第一条候选**真实跑完**后写
    ready 并阻塞；客户端发 ``notifications/cancelled`` 后，bootstrap 观察到同一个
    ``cancel_event.is_set()`` 才放行；候选进入次数由 bootstrap 独立计数落日志。
    """
    sync_ready = workdir / "sweep-sync.ready"
    sync_log = workdir / "sweep-sync.log"
    for stale in (sync_ready, sync_log, workdir / "sweep-sync.go"):
        with contextlib.suppress(FileNotFoundError):
            stale.unlink()
    _write_server_bootstrap(workdir, ready_file=sync_ready,
                            log_file=sync_log, sync_tool="sweep_candidate",
                            sync_index=1)

    stderr_path = workdir / "server-sweep.stderr.log"
    client = StdioClient(python=sys.executable, runtime_python=python, workdir=workdir,
                         allow_root=allow_root, runs_dir=runs_dir, stderr_path=stderr_path,
                         bootstrap_module=SERVER_BOOTSTRAP_MODULE)
    client.start()
    try:
        connection_id = step_handshake(client)
        golden = client.call_tool("build_golden", {
            "image_path": str(image),
        }, timeout=900)
        assert golden.get("ok") is True, f"候选 Golden 构建失败: {golden}"
        assert golden.get("verified") is False, golden
        assert golden.get("count") == 16, golden
        golden_payload = golden.get("golden")
        assert golden_payload, golden

        arguments = {
            # 按真实 schema：必填是 script / grid，不是 path。
            "script": str(script),
            "image_path": str(image),
            "grid": {"DynOffset": {"values": [10, 12, 14, 16, 18, 20]}},
            "golden": golden_payload,
            # 显式指定证据目录：候选是逐个落盘的，验收要靠 sweep.json 判断时机。
            "evidence_dir": str(workdir / "sweep-evidence"),
            "timeout_seconds": 600,
        }
        request_id = client.start_tool_call("sweep_parameters", arguments)

        # 先确认请求真的被受理并进入运行态；入口参数错误会立刻回错误回执，
        # 此时继续等只会白等到超时（协调要求 fail-fast）。
        experiment_id = None
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            error = _pending_rpc_error(client, request_id)
            assert error is None, f"sweep 请求已失败（入口参数被拒？）: {error}"
            status = client.call_tool("get_experiment_status", {})
            running = [
                i for i in status.get("experiments", []) if i.get("status") == "running"
            ]
            if running and status.get("active_experiment"):
                experiment_id = running[-1]["experiment_id"]
                break
            time.sleep(0.1)
        assert experiment_id is not None, "sweep 未进入运行态（可能入口参数被拒）"

        # 受控同步点（bootstrap 包装 Controller.run）：第一条候选**真实跑完**后写
        # ready 并停住，此时第二条还没开始。ready 出现即「第一候选完成」。
        ready_deadline = time.monotonic() + 900
        while time.monotonic() < ready_deadline and not sync_ready.is_file():
            error = _pending_rpc_error(client, request_id)
            assert error is None, f"sweep 请求中途失败: {error}"
            time.sleep(0.1)
        assert sync_ready.is_file(), "第一条候选没有到达受控同步点（Controller 返回边界）"
        ready_at = time.monotonic()

        client.notify("notifications/cancelled",
                      {"requestId": request_id, "reason": "e2e ticket08 sweep cancel"})
        cancelled_at = time.monotonic()
        # 等 bootstrap 观察到服务端的同一个 cancel_event 已置位并写下 released 事件，
        # 才认定「取消已令 cancel_event 生效」；不靠 cleanup.started 代替。
        released_at = None
        release_deadline = time.monotonic() + 120
        while time.monotonic() < release_deadline:
            for event in _read_sync_log(sync_log):
                if event.get("event") == "released":
                    released_at = time.monotonic()
                    sync_release = event
                    break
            if released_at is not None:
                break
            time.sleep(0.1)
        assert released_at is not None, "bootstrap 未记录 released（服务未返回边界或未观察到取消）"
        assert sync_release.get("observed") is True, sync_release

        records = _wait_settled(
            runs_dir, connection_id,
            DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS + 300,
        )
        record = records.get(experiment_id)
        assert record is not None, experiment_id
        assert record["status"] == "cancelled", record
        result = record.get("result") or {}
        assert (record.get("stop") or {}).get("kind") == "client_cancel", record
        # 归属记录只带轻量摘要（不含整份 entries）；候选留存以 sweep 落盘证据为准。
        evidence_dir = result.get("evidence_dir") or (record.get("evidence_dir"))
        assert evidence_dir, f"归属记录未披露证据目录: {result}"
        sweep_json = json.loads(
            (Path(evidence_dir) / "sweep.json").read_text(encoding="utf-8")
        )
        entries = list(sweep_json.get("entries") or [])
        not_run = list(result.get("candidates_not_run") or [])
        assert not_run, f"归属记录必须披露未执行候选: {result}"
        assert entries, f"取消前已完成的候选必须留存: {sweep_json.get('candidates_run')}"
        assert all(item.get("run_id") for item in entries), f"留存候选缺 run_id: {entries}"
        assert not_run, f"取消后后续候选必须标记未执行: {result}"
        assert all(item.get("status") == "not_run" for item in not_run), not_run
        # 独立计数（bootstrap 日志）：只有第一条候选进入过 Controller.run。
        events = _read_sync_log(sync_log)
        enters = [e for e in events if e.get("event") == "candidate_enter"]
        assert len(enters) == 1, f"取消后仍有候选进入执行: {enters}"
        assert enters[0].get("seq") == 1, enters
        _record("E8-3 sweep 候选间取消", "PASS", {
            "sync": {
                "ready_at": round(ready_at, 3),
                "cancelled_at": round(cancelled_at, 3),
                "released_at": round(released_at, 3),
                "cancel_after_ready_ms": round((cancelled_at - ready_at) * 1000, 1),
                "release_after_cancel_ms": round((released_at - cancelled_at) * 1000, 1),
                # 与 bootstrap 事件字段同名，证据里不再出现 null。
                "cancel_observed": sync_release.get("observed"),
                "released_by": sync_release.get("released_by"),
                "candidates_entered": len(enters),
                "sync_log": str(sync_log),
            },
            "experiment_id": experiment_id,
            "request_id": request_id,
            "golden_verified": golden.get("verified"),
            "final_status": record["status"],
            "stop": record.get("stop"),
            "settled_after_seconds": round(time.monotonic() - cancelled_at, 3),
            "candidates_total": result.get("candidates_total"),
            "entries_completed": len(entries),
            "entries_run_ids": [item.get("run_id") for item in entries],
            "candidates_not_run": [item.get("candidate_index") for item in not_run],
            "sweep_json": str(Path(evidence_dir) / "sweep.json"),
            "result_status": result.get("status"),
            "spatial_precision": "UNVERIFIED（候选 Golden，未人工审核）",
        })
    finally:
        client.stop()


def _pending_rpc_error(client: StdioClient, request_id: int) -> str | None:
    """在轮询期间检查目标请求是否已经回了错误（fail-fast，不白等 600s）。

    ``start_tool_call`` 只发包不等回执；若入口参数被拒，服务端会立刻回一条
    ``error``。这里用已缓存的行做**非阻塞**检查，命中即返回错误文本。
    """
    for message in client.poll_messages(max_seconds=0.01):
        if message.get("id") != request_id:
            continue
        if "error" in message:
            return json.dumps(message["error"], ensure_ascii=False)[:500]
        return None
    return None


def _candidate_runs_count(runs_dir: Path, since: float) -> int:
    """sweep 已完成的候选数：统计 ``runs_dir`` 里本次之后新建、且已有结论的 run 目录。

    为什么不用 sweep.json：产品只在**整个 sweep 结束时**才写一次 sweep.json
    （``entries.append`` 与 ``_write_evidence`` 都在结尾），用它判断「第一条候选
    已完成」会一直等到 sweep 跑完，候选之间就无法取消。而每个候选的真实执行都会
    独立落一个 ``run_*/run.json``，这才是唯一的可观察进度。
    """
    count = 0
    for run_json in runs_dir.glob("run_*/run.json"):
        try:
            if run_json.stat().st_mtime < since:
                continue
            payload = json.loads(run_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if payload.get("status") in ("ok", "failed", "cancelled", "timeout"):
            count += 1
    return count


def _expiry_reason(payload: dict[str, Any]) -> str | None:
    """从 ``inspect_runtime`` 回执里取引用失效原因（按实际契约取多个字段）。"""
    for container in (payload, payload.get("failure") or {}, payload.get("detail") or {}):
        if not isinstance(container, dict):
            continue
        for key in ("reason", "kind", "code", "expiry_reason"):
            value = container.get(key)
            if isinstance(value, str) and value:
                return value
    return None


def step_reference_survives_capture(*, python: Path, workdir: Path, allow_root: Path,
                                    runs_dir: Path, script: Path, image: Path) -> dict[str, Any]:
    """先建立**有效**引用基线：capture 成功，且同服务 inspect 成功。

    为什么单独做：取消/断连时中断的 run 可能根本没产出引用，拿它的 run_id 去
    证明 ``worker_restarted`` 站不住。这里先跑一次完整成功运行、显式捕获对象，
    再在同一服务里 inspect 同一个引用并确认成功——这条基线才算「曾经有效」。
    """
    stderr_path = workdir / "server-baseline.stderr.log"
    client = StdioClient(python=sys.executable, runtime_python=python, workdir=workdir,
                         allow_root=allow_root, runs_dir=runs_dir, stderr_path=stderr_path)
    client.start()
    try:
        connection_id = step_handshake(client)
        result = client.call_tool("run_hdevelop", {
            "path": str(script),
            "input_paths": [str(image)],
            "capture_iconic": ["Image", "SelectedRegions"],
            "capture_control": ["CoinCount"],
            "timeout_seconds": 600,
        }, timeout=900)
        assert result.get("status") == "ok", result
        run_id = result.get("run_id")
        assert isinstance(run_id, str) and run_id, result
        # 按 M10 契约：真正的引用在 object_refs{}，iconic{} 只是采样摘要。
        refs = result.get("object_refs") or {}
        captured_iconic = list(refs.get("iconic") or [])
        assert captured_iconic, f"capture_iconic 没有产出任何引用: {refs}"
        object_ref = sorted(captured_iconic)[0]
        worker_pid = (result.get("worker") or {}).get("pid")
        status = client.call_tool("get_experiment_status", {})
        epoch = status.get("worker_epoch")

        inspected = client.call_tool("inspect_runtime", {
            "run_id": run_id, "object_ref": object_ref,
        }, timeout=600)
        assert _expiry_reason(inspected) is None, f"基线 inspect 不应该失效: {inspected}"
        assert not inspected.get("unparsed_content"), inspected

        baseline = {
            "connection_id": connection_id,
            "run_id": run_id,
            "object_ref": object_ref,
            "iconic_names": sorted(captured_iconic),
            "object_refs_epoch": refs.get("worker_epoch"),
            "worker_pid": worker_pid,
            "worker_epoch": epoch,
            "inspect_ok": True,
            "inspect_keys": sorted(inspected)[:12],
        }
        _record("E8-5a 有效引用基线（capture + inspect 成功）", "PASS", baseline)
        return baseline
    finally:
        client.stop()


def step_recover(*, python: Path, workdir: Path, allow_root: Path, runs_dir: Path,
                 before: dict[str, Any], baseline: dict[str, Any] | None,
                 script: Path, image: Path) -> None:
    """断连后显式发起新实验：新 Worker 可启动，旧引用给出 worker_restarted。"""
    stderr_path = workdir / "server-recover.stderr.log"
    client = StdioClient(python=sys.executable, runtime_python=python, workdir=workdir,
                         allow_root=allow_root, runs_dir=runs_dir, stderr_path=stderr_path)
    client.start()
    try:
        connection_id = step_handshake(client)
        status = client.call_tool("get_experiment_status", {"include_history": True})
        history_ids = {
            item["experiment_id"] for item in status.get("history", [])
        } | {item["experiment_id"] for item in status.get("experiments", [])}
        old_ids = {r["experiment_id"] for r in before["records"]}
        assert old_ids & history_ids, "新连接必须能读到旧实验历史"

        result = client.call_tool("run_hdevelop", {
            "path": str(script), "input_paths": [str(image)],
            "timeout_seconds": 600,
        }, timeout=900)
        assert result.get("status") == "ok", result
        new_pid = (result.get("worker") or {}).get("pid")
        assert new_pid, result
        assert new_pid != before["worker_pid"], (new_pid, before["worker_pid"])

        # 同一引用在重启后必须失效，原因必须明确为 worker_restarted。
        assert baseline, "缺少有效引用基线，无法断言 worker_restarted"
        assert baseline["worker_pid"] != new_pid, (baseline, new_pid)
        expired = client.call_tool("inspect_runtime", {
            "run_id": baseline["run_id"], "object_ref": baseline["object_ref"],
        }, timeout=600)
        reason = _expiry_reason(expired)
        assert reason == "worker_restarted", f"失效原因应为 worker_restarted，实际 {reason}: {expired}"
        _record("E8-5b 断连后新实验与旧引用失效原因", "PASS", {
            "new_connection": connection_id,
            "new_worker_pid": new_pid,
            "old_worker_pid": before["worker_pid"],
            "history_visible": sorted(old_ids & history_ids),
            "baseline_run_id": baseline["run_id"],
            "baseline_object_ref": baseline["object_ref"],
            "baseline_worker_pid": baseline["worker_pid"],
            "expired_reason": reason,
            "expired_payload_keys": sorted(expired),
            "stdout_protocol_violations": client.protocol_violations,
        })
    finally:
        client.stop()


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="Ticket #8 真实 HALCON 取消/断连验收")
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--script", type=Path, default=DEFAULT_SCRIPT)
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE)
    parser.add_argument("--runtime-python", type=Path, default=None)
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    script = args.script.resolve()
    image = args.image.resolve()
    if not script.is_file() or not image.is_file():
        _record("E8-0 真实输入材料", "SKIP", {"script": str(script), "image": str(image)})
        _write_evidence(workdir, args)
        return 0

    before = {"script": _sha256(script), "image": _sha256(image)}
    python = args.runtime_python or Path(os.environ.get("HALCON_MCP_RUNTIME_PYTHON", ""))
    if not python or not python.is_file():
        _record("E8-0 Runtime 解释器", "SKIP", {"python": str(python)})
        _write_evidence(workdir, args, before)
        return 0

    runs_dir = workdir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    # 授权根必须同时覆盖：只读原件目录（原脚本 + 原图）与隔离工作目录（慢副本）。
    allow_root = (workdir, script.parent)
    slow_script = _make_slow_copy(
        script, workdir / "inputs" / "detect_coins_slow.hdev", iterations=SLOW_SPIN_ITERATIONS
    )
    # E8-4a：让**受 Controller 监督的 Worker** 自己拉起一个 sleeper 孙进程。
    # Controller 拉 Worker 用的就是 ``python -m <WORKER_MODULE>``，这里把模块换成
    # 包装器：它先起 sleeper 并写下 PID/ParentPID/StartTime，再 runpy 原 Worker
    # 模块（stdin/stdout 原样继承）。因此 ``taskkill /T`` 回收的对象同时包含真实
    # HALCON 执行进程与 sleeper。运行时覆盖 Worker 模块，不改产品配置。
    sleeper_report = workdir / "worker-tree.json"
    sleeper_pid_file = workdir / "halcon_grandchild.pid"
    for stale in (sleeper_report, sleeper_pid_file):
        with contextlib.suppress(FileNotFoundError):
            stale.unlink()
    _write_sleeper_wrapper(workdir, real_module="halcon_mcp.runtime.worker",
                           pid_file=sleeper_pid_file, report_file=sleeper_report)
    before_run: dict[str, Any] | None = None
    baseline: dict[str, Any] | None = None

    # E8-5a：先建立「曾经有效」的引用基线（同服务 capture + inspect 成功）。
    try:
        baseline = step_reference_survives_capture(
            python=python, workdir=workdir, allow_root=allow_root, runs_dir=runs_dir,
            script=script, image=image,
        )
    except AssertionError as exc:
        _record("E8-5a 有效引用基线（capture + inspect 成功）", "FAIL", str(exc))
    except Exception as exc:
        _record("E8-5a 有效引用基线（capture + inspect 成功）", "FAIL",
                f"{type(exc).__name__}: {exc}")

    client = StdioClient(python=sys.executable, runtime_python=python, workdir=workdir,
                         allow_root=allow_root, runs_dir=runs_dir,
                         stderr_path=workdir / "server.stderr.log")
    client.start()
    try:
        connection_id = step_handshake(client)
        assert connection_id is not None
        status = client.call_tool("get_experiment_status", {})
        if not status.get("worker_pid") and status.get("history_persisted") is None:
            _record("E8-0 执行能力", "SKIP", status)
            return 0
        try:
            step_cancel_during_run(
                client=client, script=slow_script, image=image,
                runs_dir=runs_dir, connection_id=connection_id)
        except AssertionError as exc:
            _record("E8-2 候选运行中取消", "FAIL", str(exc))
        # 断连用一条**新连接**做，避免上一步的取消状态干扰。
        before_run = None
    finally:
        client.stop()

    # 断连客户端同样走 bootstrap 入口：此刻就要生成（sync_index=0 禁用同步点），
    # 不能等更晚的 step_sweep——那会把它要用的模块覆盖成带同步点的版本，且新
    # 空 workdir 在此之前根本没有模块可 ``-m``。
    _write_server_bootstrap(workdir, ready_file=workdir / "disconnect-sync.ready",
                            log_file=workdir / "disconnect-sync.log",
                            sync_tool="run_hdevelop", sync_index=0)
    disconnect_client = StdioClient(
        python=sys.executable, runtime_python=python, workdir=workdir,
        allow_root=allow_root, runs_dir=runs_dir,
        stderr_path=workdir / "server-disconnect.stderr.log",
        extra_pythonpath=workdir,
        bootstrap_module=SERVER_BOOTSTRAP_MODULE,
        worker_module=SLEEPER_WRAPPER_MODULE,
    )
    disconnect_client.start()
    try:
        connection_id = step_handshake(disconnect_client)
        assert connection_id is not None
        before_run = step_disconnect(disconnect_client, script=slow_script, image=image,
                                     runs_dir=runs_dir, connection_id=connection_id,
                                     sleeper_pid_file=sleeper_pid_file,
                                     worker_tree_report=sleeper_report)
    except AssertionError as exc:
        _record("E8-4 真实断连清理", "FAIL", str(exc))
    finally:
        disconnect_client.stop()

    if before_run is not None:
        try:
            step_recover(python=python, workdir=workdir, allow_root=allow_root,
                         runs_dir=runs_dir, before=before_run, baseline=baseline,
                         script=script, image=image)
        except AssertionError as exc:
            _record("E8-5b 断连后新实验与旧引用失效原因", "FAIL", str(exc))
        except Exception as exc:  # 恢复路径失败要如实记录，不吞
            _record("E8-5b 断连后新实验与旧引用失效原因", "FAIL",
                    f"{type(exc).__name__}: {exc}")

    after = {"script": _sha256(script), "image": _sha256(image)}
    _record("E8-7 原件指纹不变", "PASS" if before == after else "FAIL", {
        "before": before, "after": after,
    })

    violations = client.protocol_violations + (
        disconnect_client.protocol_violations if disconnect_client else []
    )
    _record("E8-6 stdout 纯协议", "PASS" if not violations else "FAIL",
            {"violations": violations[:5], "count": len(violations)})

    try:
        step_sweep_cancel_between_candidates(
            python=python, workdir=workdir, allow_root=allow_root, runs_dir=runs_dir,
            script=slow_script, image=image,
        )
    except AssertionError as exc:
        _record("E8-3 sweep 候选间取消", "FAIL", str(exc))
    except Exception as exc:
        _record("E8-3 sweep 候选间取消", "FAIL", f"{type(exc).__name__}: {exc}")

    _write_evidence(workdir, args, before, after)
    failed = [item for item in _results if item["status"] == "FAIL"]
    return 1 if failed else 0


def _write_evidence(workdir: Path, args: argparse.Namespace,
                    before: Any = None, after: Any = None) -> None:
    payload = {
        "ticket": 8,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "workdir": str(workdir),
        "script": str(args.script),
        "image": str(args.image),
        "runtime_python": str(args.runtime_python or ""),
        "results": _results,
        "input_sha256": {"before": before, "after": after},
    }
    (workdir / "evidence.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    raise SystemExit(main())
