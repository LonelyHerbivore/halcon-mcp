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
from collections.abc import Sequence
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
RAW_LINE_MAX_CHARS = 20000
"""摘要副本里单行的显示上限。``raw-rpc-lines.jsonl`` 本身**不截断**。"""

MID_CANDIDATE_MAX_SECONDS = 20.0
"""跨总截止样本的总预算（秒）。

取值要同时满足两件事：第 1 个快候选（含 Worker 首次拉起，实测 1-3s）必须能
跑完，第 2 个长候选（等 ``LONG_HOLD_SECONDS``）必然跨过它。20s 对第 1 个候选留了
充足余量，同时远小于 120s 的真实等待，因此「候选 1 完成 + 候选 2 被中止」是
**语义确定**的，不依赖本机性能。
"""

LONG_HOLD_SECONDS = 120.0
"""长候选的**真实等待秒数**（写入隔离副本的 ``HoldSeconds``）。

候选之间靠 ``HoldSeconds`` 常量区分快/慢：``HoldSeconds=0`` 立即返回，
``HoldSeconds=LONG_HOLD_SECONDS`` 由操作系统计时，必然跨过任何短总截止。
用真实等待而非空转计数，是因为空转耗时依赖本机性能，没有实测就不能宣称必然
跨过 8 秒；真实等待的语义确定，不需要性能假设。
"""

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


def serve_command(*, python: Path, allow_roots: Sequence[Path],
                  runs_dir: Path, runtime_python: Path) -> list[str]:
    """构造 ``runtime serve`` 命令行。

    授权根可以有多个：``--allow-root`` 是 ``action="append"``。本脚本需要两个精确
    的根——官方原件目录（只读输入）与本次 workdir（隔离慢副本），少传一个就会
    让后续 sweep 被 ``_check_allowed`` 以 ``invalid_request`` 拒绝。
    """
    command = [str(python), "-m", "halcon_mcp.cli.main", "runtime", "serve"]
    for root in allow_roots:
        command.extend(["--allow-root", str(root)])
    command.extend([
        "--runs-dir", str(runs_dir),
        "--runtime-python", str(runtime_python),
    ])
    return command


class StdioClient:
    """按 JSON-RPC 行与真实 ``runtime serve`` 子进程通信。"""

    def __init__(self, *, python: Path, runtime_python: Path, workdir: Path,
                 allow_roots: Sequence[Path], runs_dir: Path,
                 stderr_path: Path) -> None:
        self.python = python
        self.runtime_python = runtime_python
        self.workdir = workdir
        self.allow_roots = tuple(allow_roots)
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
        # 客户端原始 JSON-RPC 行（请求与回执各一行原文）。``evidence_write`` /
        # ``error`` 只存在于内存回执里，原文必须留下才能复现。
        self.raw_log: list[dict[str, Any]] = []

    def start(self) -> None:
        env = dict(os.environ)
        src = str(PROJECT_ROOT / "src")
        parts = [src, *[p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(parts))
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["HALCON_MCP_RUNTIME_PYTHON"] = str(self.runtime_python)
        self._stderr_handle = open(self.stderr_path, "wb")  # noqa: SIM115
        command = serve_command(
            python=self.python,
            allow_roots=self.allow_roots,
            runs_dir=self.runs_dir,
            runtime_python=self.runtime_python,
        )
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
        line = json.dumps(payload, ensure_ascii=False)
        self.proc.stdin.write(line.encode("utf-8") + b"\n")
        self.proc.stdin.flush()
        # 请求原文完整留档；截断只用于单独写出的摘要副本（``raw-rpc-summary.json``）。
        self.raw_log.append({
            "direction": "client_to_server",
            "at": _stamp(),
            "line": line,
            "chars": len(line),
        })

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
            # 回执原文完整留档：``evidence_write`` / ``error`` 只在内存回执里，
            # 解析后取字段会丢掉原文形态。raw 文件不截断，截断只用于摘要副本。
            self.raw_log.append({
                "direction": "server_to_client",
                "at": _stamp(),
                "line": text,
                "chars": len(text),
            })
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


def _make_slow_copy(source: Path, target: Path) -> Path:
    """在**隔离副本**里插入一段由常量 ``HoldSeconds`` 控制的**有界等待**。

    为什么用 ``wait_seconds`` 而不是空转计数：空转（``for`` 循环）的耗时取决于
    本机 CPU 与 HALCON 循环开销，没有实测就无法宣称「必然跨过 8 秒」。真实等待
    由操作系统计时，``HoldSeconds=0`` 时立即返回、``HoldSeconds=N`` 时必然占用
    至少 N 秒，候选的快/慢因此**按语义确定**，不靠墙钟猜同步点，也不依赖性能
    假设。``HoldSeconds := 0`` 是字面量赋值，可被 ``grid`` 改写（隔离副本规则）。

    原件只读：副本写到 ``--workdir`` 内，插在 ``read_image`` 之后；用户原始
    ``.hdev`` 字节不变。
    """
    text = source.read_text(encoding="utf-8")
    marker = "      <l>read_image (Image, ImagePath)</l>\n"
    assert marker in text, "源脚本里找不到 read_image 锚点"
    hold = (
        "      <c>* e2e ticket09: bounded real wait driven by HoldSeconds (0 = no wait)</c>\n"
        "      <l>HoldSeconds := 0</l>\n"
        "      <l>if (HoldSeconds &gt; 0)</l>\n"
        "      <l>wait_seconds (HoldSeconds)</l>\n"
        "      <l>endif</l>\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.replace(marker, marker + hold, 1), encoding="utf-8", newline="\n")
    return target


def _is_under(path: Path, roots: Sequence[Path]) -> bool:
    """与 ``controller._check_allowed`` 同口径：绝对化后按 ``relative_to`` 判定。"""
    resolved = Path(os.path.abspath(path))
    for root in roots:
        try:
            resolved.relative_to(Path(root).resolve())
            return True
        except ValueError:
            continue
    return False


def assert_inputs_authorized(*, allow_roots: Sequence[Path],
                             scripts: Sequence[Path],
                             images: Sequence[Path]) -> None:
    """启动前一次性核对：所有脚本与图像都落在传给服务的授权根内。

    真实槽很贵，路径越界只能在**静态核对**阶段暴露，不能靠跑起来逐项试错。
    这里的判定与 ``controller._check_allowed`` 完全同口径（绝对化 + relative_to），
    且只做本地路径比较，不启动任何进程。
    """
    missing: list[str] = []
    for label, items in (("脚本", scripts), ("图像", images)):
        for item in items:
            if not Path(item).is_file():
                missing.append(f"{label}不存在: {item}")
                continue
            if not _is_under(item, allow_roots):
                allowed = ", ".join(str(root) for root in allow_roots)
                missing.append(f"{label}不在授权根内: {item}（允许的根: {allowed}）")
    assert not missing, "授权根静态核对失败:\n" + "\n".join(missing)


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


def _child_pids(parent_pid: int) -> list[int]:
    """按 ``ParentProcessId`` 查直接子进程；查询失败返回空列表（不猜）。"""
    try:
        out = subprocess.run(
            [_POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
             f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={parent_pid}' "
             "| ForEach-Object { [string]$_.ProcessId }"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:
        return []
    return [int(line.strip()) for line in out.splitlines() if line.strip().isdigit()]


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

    Ticket #9 补充：守卫不只看根 PID。它按 ``ParentProcessId`` 快照后代（服务 →
    Worker → Worker 的子进程），逐 PID 记下创建时间与父子关系，并在回收后逐 PID
    复核最终状态。只核对 Worker 根 PID 无法证明「整棵树」退出。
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

    def snapshot_tree(self, *, roles: dict[int, str] | None = None) -> dict[int, dict[str, Any]]:
        """按 ``ParentProcessId`` 快照所有已登记根的整棵后代树。

        只记**当时仍存活**的 PID（含创建时间与父 PID）；已退出且从未被观测到的
        进程无法事后补记，如实缺席，不编造。
        """
        roles = roles or {}
        seen: dict[int, dict[str, Any]] = {}
        frontier = [pid for pid in self.roots if _pid_alive(pid)]
        while frontier:
            nxt: list[int] = []
            for pid in frontier:
                identity = dict(self.roots.get(pid) or _process_identity(pid))
                if pid in roles:
                    identity["role"] = roles[pid]
                seen[pid] = identity
                for child in _child_pids(pid):
                    if child in seen or child in self._SELF_PROTECTED:
                        continue
                    nxt.append(child)
            frontier = nxt
        return seen

    def reap(self, *, timeout: float = CLEANUP_MAX_SECONDS + 30) -> dict[str, Any]:
        """定向结束仍存活的根及其子树，并逐个确认退出。

        只处理**显式登记过**的根及其按父子关系快照到的后代，且要求创建时间与登记
        时一致（防 PID 复用）；本进程与其父进程永不参与。
        """
        tree = self.snapshot_tree()
        report: dict[str, Any] = {"roots": {}, "tree": {}, "all_gone": True}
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
        # 逐 PID 复核整棵树：每个快照到的后代都要能证明「已退出」。
        for pid, identity in tree.items():
            gone = _wait_pid_gone(pid, timeout)
            current = None if gone else _process_identity(pid)
            reused = bool(
                current
                and identity.get("creation_time") not in (None, "unknown")
                and current.get("creation_time") != identity.get("creation_time")
            )
            report["tree"][str(pid)] = {
                "role": identity.get("role"),
                "parent_pid": identity.get("parent_pid"),
                "creation_time": identity.get("creation_time"),
                "exit_confirmed": gone,
                "pid_reused_original_exited": reused,
                "self_protected": pid in self._SELF_PROTECTED,
            }
            if not gone and not reused:
                report["all_gone"] = False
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
    """第 1 候选完成、第 2 候选跨总截止：已完成结果留存 + 后续候选停止。

    候选由 ``HoldSeconds`` 常量确定性区分：``[0, LONG_HOLD_SECONDS, 0]`` 中第 1 个快速
    跑完（必须完整留存），第 2 个必然跨过总截止被中止，第 3 个不再调度。
    同步点因此来自**脚本语义**，不靠墙钟猜。
    """
    started = time.monotonic()
    result = client.call_tool("sweep_parameters", {
        "script": str(slow_script),
        "grid": {"HoldSeconds": {"values": [0, LONG_HOLD_SECONDS, 0]}},
        "base_constants": {},
        # 预算只够跑完第 1 个快候选，不够第 2 个长候选。
        "max_seconds": MID_CANDIDATE_MAX_SECONDS,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-deadline-mid"),
        "input_paths": [str(image)],
    })
    elapsed = time.monotonic() - started
    entries = result.get("entries") or []
    done = entries[0] if entries else {}
    cut = entries[1] if len(entries) > 1 else {}
    deadline = (cut.get("deadline") or {})
    budget_deadline = ((result.get("budget") or {}).get("deadline") or {})
    not_run = result.get("candidates_not_run") or []
    stop = result.get("stop") or {}

    ok = (
        # 第 1 个候选：真实跑完并留存。
        done.get("status") == "ok"
        and done.get("candidate_index") == 1
        and bool(done.get("run_id"))
        # 第 2 个候选：被总截止中止，生效超时被压到剩余预算。
        and cut.get("status") == "timeout"
        and cut.get("candidate_index") == 2
        and deadline.get("expired") is True
        and deadline.get("phase") == "candidate_run"
        and deadline.get("clamped") is True
        and float(deadline.get("effective_timeout_seconds") or 999)
        <= MID_CANDIDATE_MAX_SECONDS
        and len(entries) == 2
        # 第 3 个候选：不再调度，且未跑原因可读。
        and [item.get("candidate_index") for item in not_run] == [3]
        and all(item.get("status") == "not_run" for item in not_run)
        and all(bool(item.get("reason")) for item in not_run)
        and stop.get("kind") == "budget"
        and (stop.get("detail") or {}).get("budget") == "max_seconds"
        and (stop.get("detail") or {}).get("trigger") == "deadline_mid_candidate"
    )
    evidence = {
        "grid": {"HoldSeconds": [0, LONG_HOLD_SECONDS, 0]},
        "configured_max_seconds": MID_CANDIDATE_MAX_SECONDS,
        "configured_timeout_seconds": 120.0,
        "measured_elapsed_seconds": round(elapsed, 3),
        "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "overrun_seconds": round(max(0.0, elapsed - MID_CANDIDATE_MAX_SECONDS), 3),
        "completed_candidate": {
            "candidate_index": done.get("candidate_index"),
            "status": done.get("status"),
            "run_id": done.get("run_id"),
            "parameters": done.get("parameters"),
            "count": done.get("count"),
        },
        "cut_candidate": {
            "candidate_index": cut.get("candidate_index"),
            "status": cut.get("status"),
            "run_id": cut.get("run_id"),
            "parameters": cut.get("parameters"),
            "deadline": deadline,
        },
        "candidates_run": result.get("candidates_run"),
        "candidates_not_run": not_run,
        "stop": stop,
        "stop_reason": result.get("stop_reason"),
        "budget_deadline": budget_deadline,
        "evidence_dir": (result.get("evidence") or {}).get("dir"),
        "evidence_write": result.get("evidence_write"),
        "finished_at": result.get("finished_at"),
        "captured_at": _stamp(),
    }
    _record("E9-2 已完成候选留存 + 下一候选跨总截止", "PASS" if ok else "FAIL", evidence)
    assert ok, f"跨总截止行为不符: {evidence}"
    return result


def step_worker_tree_exited(
    client: StdioClient,
    *,
    workdir: Path,
    live_tree: dict[int, dict[str, Any]],
    outer_guard_dir: Path | None = None,
) -> dict[str, Any]:
    """截止后 Worker 整棵树退出：归属 PID + 父子关系快照逐 PID 确认。

    只核对归属记录里的 Worker 根 PID 不足以证明「整棵树退出」。这里把三份证据
    配对：

    1. **归属记录**（``ownership.json``）里的 ``worker_pid`` 与 ``cleanup.tree_stopped``；
    2. **守卫在运行期按 ParentProcessId 快照到的树**（服务 → Worker → 子进程），
       逐个 PID 复核已退出；
    3. **外层 harness** 的 ``pid-exit.json``（若提供）：同一批 PID 的最终状态。

    ``tree_stopped`` 来自产品侧 ``taskkill /F /T``，``False`` 不能记 PASS。
    """
    records = _load_records(client.runs_dir)
    target_dir = str(workdir / "e9-deadline-mid")
    own = [
        record for record in records.values()
        if str(record.get("evidence_dir") or "") == target_dir
    ]
    pids = sorted({
        int(record["worker_pid"])
        for record in own
        if isinstance(record.get("worker_pid"), int) and record["worker_pid"] > 0
    })
    exits = {str(pid): _wait_pid_gone(pid, CLEANUP_MAX_SECONDS + 30) for pid in pids}
    tree_stopped = {
        record.get("experiment_id"): (record.get("cleanup") or {}).get("tree_stopped")
        for record in own
    }
    # 守卫快照：逐 PID 复核最终状态（已退出，或 PID 被复用说明原进程已退出）。
    tree_final = {}
    for pid, identity in live_tree.items():
        gone = _pid_alive(pid) is False
        current = None if gone else _process_identity(pid)
        reused = bool(
            current
            and identity.get("creation_time") not in (None, "unknown")
            and current.get("creation_time") != identity.get("creation_time")
        )
        tree_final[str(pid)] = {
            "role": identity.get("role"),
            "parent_pid": identity.get("parent_pid"),
            "creation_time": identity.get("creation_time"),
            "exited": gone,
            "pid_reused_original_exited": reused,
        }
    tree_ok = bool(live_tree) and all(
        item["exited"] or item["pid_reused_original_exited"] for item in tree_final.values()
    )
    # 归属记录里的 Worker PID 必须出现在守卫快照里：两份证据指向同一棵树。
    worker_pids_in_tree = [pid for pid in pids if pid in live_tree]
    ownership_matches_tree = len(worker_pids_in_tree) == len(pids) and bool(pids)
    outer = _load_outer_guard_evidence(outer_guard_dir or workdir)
    outer_pids = outer.get("pids") or {}
    outer_matches = all(
        str(pid) in outer_pids
        and outer_pids[str(pid)].get("final_state") in ("exited", "pid_reused_original_exited")
        for pid in live_tree
    ) if outer_pids else None
    ok = (
        bool(pids)
        and all(exits.values())
        and bool(tree_stopped)
        and all(value is True for value in tree_stopped.values())
        and tree_ok
        and ownership_matches_tree
        and (outer_matches is not False)
    )
    evidence = {
        "evidence_dir_filter": target_dir,
        "matched_experiments": [record.get("experiment_id") for record in own],
        "observed_worker_pids": pids,
        "pid_exit_confirmed": exits,
        "tree_stopped_by_experiment": tree_stopped,
        "guard_tree_snapshot_size": len(live_tree),
        "guard_tree_final_state": tree_final,
        "guard_tree_all_exited": tree_ok,
        "worker_pids_present_in_guard_tree": worker_pids_in_tree,
        "ownership_matches_guard_tree": ownership_matches_tree,
        "outer_guard_source": outer.get("source"),
        "outer_guard_pids": outer_pids,
        "outer_guard_matches_guard_tree": outer_matches,
        "outer_guard_note": (
            None
            if outer_pids
            else "未提供外层 harness 证据（--outer-guard-dir）：本项只由脚本内守卫核对"
        ),
        "checked_at": _stamp(),
    }
    _record("E9-2a 截止后 Worker 树退出", "PASS" if ok else "FAIL", evidence)
    assert ok, f"Worker 树未确认退出或 tree_stopped 非真: {evidence}"
    return evidence


def pair_with_outer(workdir: Path, outer_dir: Path) -> dict[str, Any]:
    """把脚本内守卫快照与外层 harness 的 ``pid-exit.json`` 逐 PID 配对。

    外层证据只有在被测脚本退出之后才写出来，所以这一步**不能**在脚本主流程里做：
    它由 harness 结束后单独调用（``--pair-outer <outer_dir>``），只读两份 JSON。
    """
    guard_path = workdir / "guard-tree.json"
    outer_path = outer_dir / "pid-exit.json"
    guard = json.loads(guard_path.read_text(encoding="utf-8")) if guard_path.is_file() else {}
    outer = (
        json.loads(outer_path.read_text(encoding="utf-8-sig"))
        if outer_path.is_file()
        else {}
    )
    guard_pids = guard.get("pids") or {}
    outer_states = {
        str(item.get("pid")): item
        for item in (outer.get("final_states") or [])
        if isinstance(item, dict) and item.get("pid") is not None
    }
    pairs = {}
    for pid, info in guard_pids.items():
        outer_item = outer_states.get(pid) or {}
        pairs[pid] = {
            "guard_role": info.get("role"),
            "guard_parent_pid": info.get("parent_pid"),
            "outer_final_state": outer_item.get("final_state"),
            "outer_recorded_start_utc": outer_item.get("recorded_start_utc"),
            "consistent": outer_item.get("final_state")
            in ("exited", "pid_reused_original_exited"),
        }
    ok = (
        bool(guard_pids)
        and bool(outer_states)
        and all(item["consistent"] for item in pairs.values())
        and outer.get("evidence_insufficient") is False
        and outer.get("timed_out") is False
    )
    payload = {
        "guard_tree": str(guard_path),
        "outer_pid_exit": str(outer_path),
        "guard_pids": len(guard_pids),
        "outer_pids": len(outer_states),
        "pairs": pairs,
        "outer_timed_out": outer.get("timed_out"),
        "outer_evidence_insufficient": outer.get("evidence_insufficient"),
        "ok": ok,
        "paired_at": _stamp(),
    }
    (workdir / "outer-pairing.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return payload


def _write_guard_tree(workdir: Path, live_tree: dict[int, dict[str, Any]]) -> None:
    """把运行期守卫快照落盘，供外层 harness 退出后做配对（脚本自己看不到那份）。"""
    payload = {
        "captured_at": _stamp(),
        "source": "ProcessGuard.snapshot_tree（ParentProcessId 遍历，运行期采集）",
        "pids": {
            str(pid): {
                "role": identity.get("role"),
                "parent_pid": identity.get("parent_pid"),
                "creation_time": identity.get("creation_time"),
            }
            for pid, identity in live_tree.items()
        },
    }
    with contextlib.suppress(OSError):
        (workdir / "guard-tree.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )


def _load_outer_guard_evidence(workdir: Path) -> dict[str, Any]:
    """读外层 harness 的 ``pid-exit.json``；不存在时返回空证据（不猜）。"""
    for candidate in (
        workdir / "pid-exit.json",
        workdir.parent / "pid-exit.json",
    ):
        if not candidate.is_file():
            continue
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        pids = {
            str(item.get("pid")): {
                "final_state": item.get("final_state"),
                "recorded_start_utc": item.get("recorded_start_utc"),
            }
            for item in (payload.get("final_states") or [])
            if isinstance(item, dict) and item.get("pid") is not None
        }
        return {
            "source": str(candidate),
            "timed_out": payload.get("timed_out"),
            "evidence_insufficient": payload.get("evidence_insufficient"),
            "pids": pids,
        }
    return {"source": None, "pids": {}}


def step_deadline_timing(
    *, deadline_result: dict[str, Any], measured_elapsed: float, configured: float
) -> dict[str, Any]:
    """检测时延与回收时延的配对实测断言（都用**事件**算，不用总耗时反推）。

    三个量必须分开，且各自有独立的计时事件：

    - **检测时延** = ``wait_ended_at_monotonic − deadline_at_monotonic``，两者同属
      ``time.monotonic`` 坐标系。上限 ``DEADLINE_DETECTION_MAX_MS``。
    - **回收时延** = ``kill.ended_at_monotonic − kill.started_at_monotonic``。上限
      ``CLEANUP_MAX_SECONDS``。
    - **整批超调** = 客户端从请求发出到回执返回的总时长 − 配置总预算。它包含检测
      + 回收 + 证据落盘，只作上界披露。

    为什么不能用 ``duration_ms − effective_timeout``：``duration_ms`` 覆盖整个派发
    过程（等待 + 读结果 + 杀进程树 + 排空 stdout/stderr），减出来的值会把收尾动作
    算成检测延迟，从而把「250ms 内检测到」误报成超标。
    """
    entries = deadline_result.get("entries") or []
    cut = next(
        (entry for entry in entries if (entry.get("deadline") or {}).get("expired")),
        {},
    )
    deadline = cut.get("deadline") or {}
    effective = deadline.get("effective_timeout_seconds")
    duration_ms = cut.get("duration_ms")
    detection_block = deadline.get("detection") or {}
    detection_ms = detection_block.get("detection_latency_ms")
    post_wait_ms = detection_block.get("post_wait_ms")

    # 落盘核对：run.json 里的等待事件必须与回执一致（公开响应与持久化读一致）。
    run_dir = Path(str(cut.get("run_dir") or ""))
    persisted_worker: dict[str, Any] = {}
    if run_dir.is_dir() and (run_dir / "run.json").is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            persisted_worker = (
                json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("worker")
                or {}
            )
    persisted_timing = persisted_worker.get("timing") or {}
    persisted_kill = persisted_worker.get("kill") or {}
    persisted_wait_ended = persisted_timing.get("wait_ended_at_monotonic")
    response_wait_ended = detection_block.get("wait_ended_at_monotonic")
    response_matches_persisted = (
        isinstance(persisted_wait_ended, (int, float))
        and isinstance(response_wait_ended, (int, float))
        and abs(float(persisted_wait_ended) - float(response_wait_ended)) <= 1e-3
    )

    cleanup_ms = None
    kill_started = persisted_kill.get("started_at_monotonic")
    kill_ended = persisted_kill.get("ended_at_monotonic")
    if isinstance(kill_started, (int, float)) and isinstance(kill_ended, (int, float)):
        cleanup_ms = round((float(kill_ended) - float(kill_started)) * 1000.0, 3)

    overrun = round(max(0.0, measured_elapsed - configured), 3)
    # 用总耗时反推会得到的（错误）值：只作对照披露，绝不参与判定。
    naive_ms = None
    if isinstance(effective, (int, float)) and isinstance(duration_ms, (int, float)):
        naive_ms = round(float(duration_ms) - float(effective) * 1000.0, 3)

    ok = (
        isinstance(detection_ms, (int, float))
        and 0 <= float(detection_ms) <= DEADLINE_DETECTION_MAX_MS
        and response_matches_persisted
        and isinstance(cleanup_ms, (int, float))
        and 0 <= float(cleanup_ms) <= CLEANUP_MAX_SECONDS * 1000.0
        and overrun < CLEANUP_MAX_SECONDS
    )
    evidence = {
        "configured_max_seconds": configured,
        "measured_elapsed_seconds": round(measured_elapsed, 3),
        "whole_batch_overrun_seconds": overrun,
        "whole_batch_overrun_note": "含检测 + 进程树回收 + 证据落盘，只作上界披露",
        "cut_candidate_duration_ms": duration_ms,
        "cut_candidate_effective_timeout_seconds": effective,
        "detection_latency_ms": detection_ms,
        "detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "detection_clock": detection_block.get("clock"),
        "deadline_at_monotonic": detection_block.get("deadline_at_monotonic"),
        "wait_ended_at_monotonic": response_wait_ended,
        "wait_elapsed_seconds": detection_block.get("wait_elapsed_seconds"),
        "post_wait_ms": post_wait_ms,
        "cleanup_latency_ms": cleanup_ms,
        "cleanup_max_seconds": CLEANUP_MAX_SECONDS,
        "kill_started_at_monotonic": kill_started,
        "kill_ended_at_monotonic": kill_ended,
        "persisted_run_json": str(run_dir / "run.json") if run_dir.is_dir() else None,
        "persisted_wait_ended_at_monotonic": persisted_wait_ended,
        "response_matches_persisted_events": response_matches_persisted,
        "naive_duration_minus_effective_ms": naive_ms,
        "naive_note": (
            "duration_ms 含杀树与排空输出，减生效超时得到的值只作对照，"
            "不参与判定（这正是本项要避免的口径）"
        ),
        "clock": "time.monotonic（服务端等待事件）",
        "captured_at": _stamp(),
    }
    _record("E9-2c 检测时延与回收时延配对实测", "PASS" if ok else "FAIL", evidence)
    assert ok, f"检测或回收时延超出上限，或回执与落盘事件不一致: {evidence}"
    return evidence


def step_completed_candidate_artifacts(
    *, deadline_result: dict[str, Any], image: Path
) -> dict[str, Any]:
    """已完成候选的 run 全套材料仍在、可解析、指纹一致。"""
    evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
    persisted: dict[str, Any] = {}
    if (evidence_dir / "sweep.json").is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            persisted = json.loads((evidence_dir / "sweep.json").read_text(encoding="utf-8"))
    persisted_entries = persisted.get("entries") or []
    done_entry = persisted_entries[0] if persisted_entries else {}
    run_dir = Path(str(done_entry.get("run_dir") or ""))
    run_json = run_dir / "run.json"
    record: dict[str, Any] = {}
    if run_json.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            record = json.loads(run_json.read_text(encoding="utf-8"))
    shapes_path = run_dir / "shapes.json"
    shapes_payload: dict[str, Any] = {}
    if shapes_path.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            shapes_payload = json.loads(shapes_path.read_text(encoding="utf-8"))
    # 原件指纹：``run.json`` 记的是**执行脚本**与输入图的 SHA-256。
    inputs = record.get("inputs") or []
    input_shas = [
        item.get("sha256") for item in inputs if isinstance(item, dict) and item.get("sha256")
    ]
    image_sha_now = _sha256(image)
    ok = (
        bool(done_entry)
        and done_entry.get("status") == "ok"
        and run_json.is_file()
        and bool(record)
        and record.get("status") == "ok"
        and bool(record.get("run_id"))
        and shapes_path.is_file()
        and bool(shapes_payload.get("shapes") or shapes_payload.get("count") is not None)
        and bool(record.get("script_sha256"))
        and image_sha_now in input_shas
        and bool(record.get("source_unchanged"))
    )
    evidence = {
        "run_dir": str(run_dir),
        "run_json": run_json.is_file(),
        "run_status": record.get("status"),
        "run_id": record.get("run_id"),
        "script_sha256": record.get("script_sha256"),
        "source_unchanged": record.get("source_unchanged"),
        "shapes_json": shapes_path.is_file(),
        "shapes_count": shapes_payload.get("count"),
        "input_sha256_recorded": input_shas,
        "image_sha256_now": image_sha_now,
        "image_sha_matches_record": image_sha_now in input_shas,
        "captured_at": _stamp(),
    }
    _record("E9-2b 已完成候选 run 全套留存", "PASS" if ok else "FAIL", evidence)
    assert ok, f"已完成候选材料不完整: {evidence}"
    return evidence


def step_deadline_between_candidates(
    client: StdioClient, *, quick_script: Path, image: Path, workdir: Path
) -> dict[str, Any]:
    """候选之间截止：前序候选跑完后预算耗尽，后续候选标 not_run。

    预算给到「第 1 个快候选跑得完、第 2 个来不及开始」的窗口：``HoldSeconds=0``
    的第 1 候选完成后，总截止已过，第 2/3 候选必须标 ``not_run`` 且带原因。
    """
    started = time.monotonic()
    result = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"HoldSeconds": {"values": [0, 0, 0]}},
        # 请求 0.5s，工具层把总预算下限抬到 1.0s（``max(1.0, ...)``），所以真正
        # 生效的是 1.0s——这里按**生效值**判定，不按请求值假装。
        # 真实 HALCON 上一个快候选（含 Worker 启动）约 1-3s，因此合法结果有两种：
        # 「第 1 个跑完后停止」或「第 1 个跑一半被截」，两者都必须归因到
        # ``max_seconds`` 且后续候选带 not_run 原因。判定只依赖后者。
        "max_seconds": 0.5,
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
    ran = int(result.get("candidates_run") or 0)
    # 归因细分：``trigger=deadline_mid_candidate`` 说明截止在候选**内部**到达；
    # 没有 trigger 说明是在候选**之间**到达（循环顶部检查）。两者都要如实记录，
    # 不把「候选内截断」冒充成「候选间截止」。
    observed_trigger = detail.get("trigger")
    sample_kind = "mid_candidate" if observed_trigger == "deadline_mid_candidate" else (
        "between_candidates" if stop.get("kind") == "budget" else "none"
    )
    ok = (
        result.get("stopped_early") is True
        and stop.get("kind") == "budget"
        and detail.get("budget") == "max_seconds"
        # 生效总预算来自回执，不来自请求值：工具层会抬高下限。
        and float((result.get("budget") or {}).get("max_seconds") or 0) >= 1.0
        and 0 <= ran <= 1
        and [item.get("candidate_index") for item in not_run] == list(range(ran + 1, 4))
        and all(item.get("status") == "not_run" for item in not_run)
        and all(bool(item.get("reason")) for item in not_run)
    )
    evidence = {
        "requested_max_seconds": 0.5,
        "effective_max_seconds": (result.get("budget") or {}).get("max_seconds"),
        "measured_elapsed_seconds": round(elapsed, 3),
        "candidates_run": ran,
        "candidates_not_run": not_run,
        "stop": stop,
        "stop_reason": result.get("stop_reason"),
        "observed_trigger": observed_trigger,
        "sample_kind": sample_kind,
        "note": (
            "本项断言的是「总预算耗尽后不再调度后续候选、且每个未跑候选带原因」；"
            "sample_kind 如实记录截止是在候选内部还是候选之间到达。严格 between "
            "样本在真实 HALCON 上不可确定性构造（见报告已知风险）。"
        ),
        "captured_at": _stamp(),
    }
    _record("E9-3 预算耗尽后停止调度后续候选", "PASS" if ok else "FAIL", evidence)
    assert ok, f"预算耗尽后停止调度行为不符: {evidence}"
    return result


def step_budget_ordering(
    client: StdioClient, *, quick_script: Path, slow_script: Path, image: Path, workdir: Path
) -> dict[str, Any]:
    """三种预算分别先到时的归因：max_runs / 单次超时 / 总截止。"""
    # (a) max_runs 先到：候选数用尽，stop.detail.budget=max_runs。
    by_runs = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"HoldSeconds": {"values": [0, 0]}},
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
        # 长候选 + 1s 单次超时：单次超时必然先到（总预算 300s 远未耗尽）。
        "grid": {"HoldSeconds": {"values": [LONG_HOLD_SECONDS]}},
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
    # ``evidence_write`` 只在内存回执里（不落盘）：写入是否完整必须从**客户端
    # 收到的原始回执**判断，不能只看磁盘上的 sweep.json。
    evidence_write = deadline_result.get("evidence_write") or {}
    written = list(evidence_write.get("written") or [])
    artifacts = (deadline_result.get("evidence") or {}).get("artifacts_status") or {}
    # 源脚本指纹：sweep 记的是**执行脚本**（慢副本）与输入图，原件与副本都要核。
    source_integrity = persisted.get("source_integrity") or {}
    ok = (
        sweep_json.is_file()
        and sweep_csv.is_file()
        and persisted.get("stopped_early") is True
        and (persisted.get("stop") or {}).get("kind") == "budget"
        and all(run_json_readable)
        and script_sha_before == script_sha_after
        and image_sha_before == image_sha_after
        # 写入完整性：两文件都在 written 里，且 artifacts_status 无缺失。
        and evidence_write.get("complete") is True
        and any("sweep.json" in str(item) for item in written)
        and any("sweep.csv" in str(item) for item in written)
        and artifacts.get("complete") is True
        # 所有权：截止后 owner.json 必须落到 settled（不是残留 active）。
        and owner_json.is_file()
        and owner.get("state") == "settled"
        # 原件指纹在 sweep 自己的核对里也成立。
        and source_integrity.get("unchanged") is True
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
        "persisted_stop_reason": persisted.get("stop_reason"),
        "evidence_write": evidence_write,
        "artifacts_status": artifacts,
        "source_integrity": source_integrity,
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


def step_capture_live_reference(
    client: StdioClient, *, script: Path, image: Path
) -> dict[str, Any]:
    """截止**之前**取得一个真实有效的对象引用，并当场验证它可读。

    这一步是 E9-6 的前提：只有先证明「引用在截止前确实有效」，截止后它的失效
    原因才有鉴别力。用 ``run_hdevelop`` + ``capture_iconic`` 留下
    ``SelectedRegions``，再 ``inspect_runtime`` 读一次。
    """
    run = client.call_tool("run_hdevelop", {
        "path": str(script),
        "input_paths": [str(image)],
        "capture_iconic": ["SelectedRegions", "Image"],
        "capture_control": ["CoinCount"],
        "outputs": ["CoinCount", "Area", "Row", "Column"],
    })
    run_id = str(run.get("run_id") or "")
    inspected: dict[str, Any] = {"attempted": False}
    if run_id:
        inspected = client.call_tool("inspect_runtime", {
            "run_id": run_id,
            "object_ref": f"{run_id}:SelectedRegions",
            "metrics": ["count", "area"],
        })
        inspected["attempted"] = True
    ok = (
        run.get("status") == "ok"
        and bool(run_id)
        and inspected.get("ok") is True
        and (inspected.get("object_type") or "region") in ("region", "Region", None)
    )
    evidence = {
        "run_id": run_id,
        "run_status": run.get("status"),
        "worker_pid": (run.get("worker") or {}).get("pid"),
        "inspect_ok": inspected.get("ok"),
        "inspect_status": inspected.get("status"),
        "inspect_count": inspected.get("count"),
        "captured_at": _stamp(),
    }
    _record("E9-6a 截止前取得有效对象引用", "PASS" if ok else "FAIL", evidence)
    assert ok, f"未能取得有效的截止前引用: {evidence}"
    return evidence


def step_new_experiment_after_deadline(
    client: StdioClient, *, quick_script: Path, image: Path, workdir: Path,
    live_reference: dict[str, Any],
) -> dict[str, Any]:
    """截止后显式新实验成功；截止前有效引用必须报 ``worker_restarted``。"""
    fresh = client.call_tool("sweep_parameters", {
        "script": str(quick_script),
        "grid": {"HoldSeconds": {"values": [0]}},
        "max_seconds": 120.0,
        "timeout_seconds": 120.0,
        "stop_on_pass": False,
        "include_overlay": False,
        "evidence_dir": str(workdir / "e9-after-deadline"),
        "input_paths": [str(image)],
    })
    fresh_entry = (fresh.get("entries") or [{}])[0]
    fresh_deadline = fresh_entry.get("deadline") or {}

    # 截止前有效的那条引用：Worker 已被截止清理杀过，必须准确报 worker_restarted。
    stale_run_id = str(live_reference.get("run_id") or "")
    expired: dict[str, Any] = {"attempted": False}
    if stale_run_id:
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
        and expired.get("status") == "expired"
        # 只接受 worker_restarted：not_in_worker 说明引用从未真正落在 Worker 里，
        # 那样就证明不了「截止前有效、截止后因重启失效」这条生命周期。
        and expired.get("reason") == "worker_restarted"
        and (expired.get("error") or {}).get("kind") == "object_expired"
    )
    evidence = {
        "fresh_sweep_id": fresh.get("sweep_id"),
        "fresh_entry_status": fresh_entry.get("status"),
        "fresh_deadline": fresh_deadline,
        "fresh_count": fresh_entry.get("count"),
        "reference_valid_before_deadline": live_reference,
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


def step_history_readback(
    client: StdioClient, *, connection_id: str, deadline_result: dict[str, Any]
) -> dict[str, Any]:
    """历史读取与客户端原始回执对照：终态、中断原因、未跑候选一致。"""
    status = client.call_tool("get_experiment_status", {"include_history": True})
    experiments = status.get("experiments") or []
    deadline_dir = str((deadline_result.get("evidence") or {}).get("dir") or "")
    own = [
        item for item in experiments
        if str((item.get("result") or {}).get("evidence_dir") or "") == deadline_dir
    ]
    record = own[0] if own else {}
    summary = record.get("result") or {}
    persisted_not_run = summary.get("candidates_not_run") or []
    response_not_run = deadline_result.get("candidates_not_run") or []
    # 逐条比对：候选序号、状态、原因三者必须与客户端原始回执一致。
    pairs = [
        (
            (a.get("candidate_index"), a.get("status"), a.get("reason")),
            (b.get("candidate_index"), b.get("status"), b.get("reason")),
        )
        for a, b in zip(response_not_run, persisted_not_run, strict=False)
    ]
    ok = (
        status.get("ok") is True
        and status.get("history_persisted") is True
        and bool(record)
        and record.get("status") not in (None, "running", "cleaning")
        and (summary.get("stop") or {}).get("kind") == "budget"
        and (summary.get("stop") or {}).get("detail", {}).get("budget") == "max_seconds"
        and summary.get("stopped_early") is True
        and len(persisted_not_run) == len(response_not_run)
        and all(left == right for left, right in pairs)
    )
    evidence = {
        "connection_id": connection_id,
        "history_persisted": status.get("history_persisted"),
        "history_path": status.get("history_path"),
        "matched_experiments": [item.get("experiment_id") for item in own],
        "record_status": record.get("status"),
        "record_stop": record.get("stop"),
        "record_result_stop": summary.get("stop"),
        "record_stopped_early": summary.get("stopped_early"),
        "response_not_run": response_not_run,
        "persisted_not_run": persisted_not_run,
        "not_run_pairs_match": all(left == right for left, right in pairs),
        "raw_rpc_lines": len(client.raw_log),
        "captured_at": _stamp(),
    }
    _record("E9-9b 历史读取与原始回执一致", "PASS" if ok else "FAIL", evidence)
    assert ok, f"历史读取与回执不一致: {evidence}"
    return evidence


def _dir_fingerprint(evidence_mod: Any, path: Path) -> dict[str, Any]:
    """单个目录的逐文件清单 + 字节数 + 范围指纹（只读）。

    ``directory_stats`` 返回 ``(文件数, 总字节)`` 元组，不是字典。
    """
    manifest = evidence_mod.directory_manifest(path)
    file_count, total_bytes = evidence_mod.directory_stats(path, manifest)
    entries = evidence_mod.plan_cleanup([path]).get("entries") or []
    return {
        "path": str(path),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "manifest_files": len(manifest),
        "fingerprint": evidence_mod.fingerprint(entries) if entries else None,
        "plan_state": (entries[0].get("state") if entries else None),
        "plan_reason": (entries[0].get("reason") if entries else None),
        "plan_deletable": (entries[0].get("deletable") if entries else None),
    }


def step_evidence_retention(
    *, deadline_result: dict[str, Any], workdir: Path, before_snapshot: dict[str, Any]
) -> dict[str, Any]:
    """截止后证据保留：#10 只读预览覆盖 sweep 与已完成 run 目录，前后一致。

    ``plan_cleanup`` 的范围**必须包含**截止前已完成候选的 run 目录——只预览
    sweep 目录无法证明「截止没有让 run 目录消失」。指纹用
    ``evidence.fingerprint`` 对**实际条目**重算，并与预览返回的指纹比对。
    """
    from halcon_mcp.runtime import evidence as evidence_mod

    evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
    run_dirs = [
        Path(str(entry.get("run_dir")))
        for entry in (deadline_result.get("entries") or [])
        if entry.get("run_dir") and Path(str(entry["run_dir"])).is_dir()
    ]
    targets = [evidence_dir, *run_dirs]
    plan = evidence_mod.plan_cleanup(targets)
    entries = plan.get("entries") or []
    # 用同一批条目重算指纹：与预览返回值比对，而不是只检查「非空」。
    recomputed = evidence_mod.fingerprint(entries)
    after = {
        "targets": [_dir_fingerprint(evidence_mod, path) for path in targets],
    }
    before_targets = {
        item.get("path"): item for item in (before_snapshot.get("targets") or [])
    }
    per_target_unchanged = {}
    for item in after["targets"]:
        prior = before_targets.get(item.get("path"))
        per_target_unchanged[str(item.get("path"))] = bool(prior) and (
            prior.get("file_count") == item.get("file_count")
            and prior.get("total_bytes") == item.get("total_bytes")
        )
    covered = {
        str(item.get("path")): {
            "state": item.get("state"),
            "reason": item.get("reason"),
            "deletable": item.get("deletable"),
            "file_count": len(item.get("files") or []),
        }
        for item in entries
    }
    ok = (
        # 预览覆盖 sweep 目录与每一个已完成 run 目录。
        len(entries) == len(targets)
        and all(str(item.get("path")) in covered for item in after["targets"])
        # 指纹重算与预览返回值一致（有鉴别力，不是「非空即通过」）。
        and bool(recomputed)
        and recomputed == plan.get("fingerprint")
        # 截止完成后固定材料前后一致（不是毫秒级快照，而是整批材料）。
        and all(per_target_unchanged.values())
        # 预览只读：每个条目都必须带可判定的 state。
        and all(item.get("state") for item in entries)
    )
    evidence = {
        "evidence_dir": str(evidence_dir),
        "run_dirs": [str(path) for path in run_dirs],
        "targets": [str(path) for path in targets],
        "per_target": after["targets"],
        "per_target_unchanged": per_target_unchanged,
        "covered_by_preview": covered,
        "plan_fingerprint": plan.get("fingerprint"),
        "recomputed_fingerprint": recomputed,
        "fingerprint_matches": recomputed == plan.get("fingerprint"),
        "note": "只读预览：plan_cleanup 不删除任何文件；删除由用户显式发起",
        "captured_at": _stamp(),
    }
    _record("E9-8 截止后证据保留与只读清理预览", "PASS" if ok else "FAIL", evidence)
    assert ok, f"证据保留或预览不符: {evidence}"
    return evidence


# -- 主流程 ------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ticket #9 总时限硬截止真实 HALCON stdio 验收")
    parser.add_argument("--workdir", type=Path,
                        default=PROJECT_ROOT / "tmp" / "local-loop" / "ticket-09" / "e2e")
    parser.add_argument("--python", type=Path, default=None, help="服务端解释器（默认当前）")
    parser.add_argument("--runtime-python", type=Path, default=None, help="HALCON Worker 解释器")
    parser.add_argument("--json", type=Path, default=None, help="写 JSON 证据")
    parser.add_argument(
        "--pair-outer", type=Path, default=None,
        help="只做配对：把 --workdir/guard-tree.json 与外层 harness 的 pid-exit.json 对照",
    )
    # 中文帮助/回执在非 UTF-8 控制台上会触发 UnicodeEncodeError：先切流再解析。
    _force_utf8_stdio()
    args = parser.parse_args(argv)

    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = args.json or (workdir / "evidence.json")
    server_python = args.python or Path(sys.executable)
    runtime_python = args.runtime_python or (PROJECT_ROOT / ".venv-runtime" / "Scripts" / "python.exe")

    if args.pair_outer is not None:
        # 配对模式：外层证据在脚本退出后才写，因此单独跑一次。
        pairing = pair_with_outer(workdir, args.pair_outer.resolve())
        print(
            json.dumps(pairing, ensure_ascii=False, indent=2),
            flush=True,
        )
        return 0 if pairing["ok"] else 1

    if not runtime_python.is_file():
        _record("E9-0 Runtime 解释器", "SKIP", f"未找到 {runtime_python}")
        _write(json_path, workdir)
        return 0

    # E9-0 的异常分类必须**精确**：只有「环境里确实没有绑定」才记 SKIP 并以 0 退出；
    # 脚本自身的编程错误（类型不对、属性不存在）必须记 FAIL 并非零退出，否则一次
    # 真实的失败会伪装成「环境缺失，跳过」。
    from halcon_mcp.runtime.controller import RuntimeUnavailable, find_worker_python

    try:
        # 契约是 ``Path | None``：传 str 会在内部 ``candidate.is_file()`` 处抛
        # AttributeError，而那属于**本脚本的缺陷**，不是环境缺失。
        found = find_worker_python(runtime_python)
        _record("E9-0 Runtime 解释器", "PASS", f"已找到装了绑定的解释器: {found}")
    except RuntimeUnavailable as exc:
        _record("E9-0 Runtime 解释器", "SKIP", str(exc))
        _write(json_path, workdir)
        return 0
    except Exception as exc:
        _record(
            "E9-0 Runtime 解释器",
            "FAIL",
            f"前置检查自身出错（非环境缺失）: {type(exc).__name__}: {exc}",
        )
        _write(json_path, workdir)
        return 1

    script_sha_before = _sha256(DEFAULT_SCRIPT)
    image_sha_before = _sha256(DEFAULT_IMAGE)
    slow_script = _make_slow_copy(DEFAULT_SCRIPT, workdir / "detect_coins_slow.hdev")
    runs_dir = workdir / "runs"
    # 两个精确授权根：官方原件（只读输入）+ 本次 workdir（隔离慢副本）。
    # 场景里用到的每个脚本/图像都必须落在其中之一，见 ``assert_inputs_authorized``。
    allow_roots = (ROOT_MATERIALS, workdir)
    assert_inputs_authorized(
        allow_roots=allow_roots,
        scripts=(DEFAULT_SCRIPT, slow_script),
        images=(DEFAULT_IMAGE,),
    )
    client = StdioClient(
        python=server_python,
        runtime_python=runtime_python,
        workdir=workdir,
        allow_roots=allow_roots,
        runs_dir=runs_dir,
        stderr_path=workdir / "server.stderr.log",
    )
    exit_code = 0
    try:
        client.start()
        connection_id = step_handshake(client)

        # 先取得一个**截止前有效**的对象引用：E9-6 的失效原因才有鉴别力。
        live_reference = step_capture_live_reference(
            client, script=DEFAULT_SCRIPT, image=DEFAULT_IMAGE
        )

        deadline_result = step_deadline_mid_candidate(
            client, slow_script=slow_script, image=DEFAULT_IMAGE, workdir=workdir
        )
        # 截止发生前后，守卫按 ParentProcessId 快照整棵树（服务 → Worker → 子进程）。
        # 归属记录只有 Worker 根 PID，单靠它证明不了「整棵树」。
        live_tree = client.guard.snapshot_tree(
            roles={client.proc.pid: "runtime-server"} if client.proc else {}
        )
        step_worker_tree_exited(
            client, workdir=workdir, live_tree=live_tree,
        )
        # 守卫快照落盘：外层 harness 的 pid-exit.json 在脚本退出后才写，因此两者
        # 的配对由 ``--pair-outer`` 在运行结束后单独做（见 ``pair_with_outer``）。
        _write_guard_tree(workdir, live_tree)
        step_deadline_timing(
            deadline_result=deadline_result,
            measured_elapsed=float(
                (deadline_result.get("budget") or {}).get("elapsed_seconds") or 0.0
            ),
            configured=MID_CANDIDATE_MAX_SECONDS,
        )
        step_completed_candidate_artifacts(
            deadline_result=deadline_result, image=DEFAULT_IMAGE
        )
        step_deadline_between_candidates(
            client, quick_script=slow_script, image=DEFAULT_IMAGE, workdir=workdir
        )
        ordering = step_budget_ordering(
            client, quick_script=slow_script, slow_script=slow_script,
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
        step_new_experiment_after_deadline(
            client, quick_script=slow_script, image=DEFAULT_IMAGE,
            workdir=workdir, live_reference=live_reference,
        )
        step_reason_distinction(
            client, deadline_result=deadline_result, timeout_result=timeout_result
        )
        step_history_readback(
            client, connection_id=connection_id, deadline_result=deadline_result
        )

        # 证据保留：先对**sweep 目录 + 已完成 run 目录**做一次快照，再核对只读
        # 预览前后一致（只预览 sweep 目录证明不了 run 目录还在）。
        from halcon_mcp.runtime import evidence as evidence_mod

        evidence_dir = Path(str((deadline_result.get("evidence") or {}).get("dir") or ""))
        run_dirs = [
            Path(str(entry.get("run_dir")))
            for entry in (deadline_result.get("entries") or [])
            if entry.get("run_dir") and Path(str(entry["run_dir"])).is_dir()
        ]
        before_snapshot = {
            "targets": [
                _dir_fingerprint(evidence_mod, path) for path in [evidence_dir, *run_dirs]
            ],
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
        # 原始 JSON-RPC 行单独落盘：``evidence_write`` / ``error`` 只在内存回执
        # 里，解析后取字段会丢掉原文形态。
        #
        # ``raw-rpc-lines.jsonl`` **不截断**：它是复现用的原始证据。
        # ``raw-rpc-summary.json`` 是便于人读的摘要副本，超长行在那里才截尾。
        raw_path = workdir / "raw-rpc-lines.jsonl"
        with contextlib.suppress(OSError):
            raw_path.write_text(
                "".join(
                    json.dumps(item, ensure_ascii=False) + "\n" for item in client.raw_log
                ),
                encoding="utf-8",
                newline="\n",
            )
        summary_path = workdir / "raw-rpc-summary.json"
        with contextlib.suppress(OSError):
            summary_path.write_text(
                json.dumps(
                    {
                        "lines": len(client.raw_log),
                        "max_chars": RAW_LINE_MAX_CHARS,
                        "items": [
                            {
                                **{k: v for k, v in item.items() if k != "line"},
                                "line": item["line"]
                                if len(item["line"]) <= RAW_LINE_MAX_CHARS
                                else item["line"][:RAW_LINE_MAX_CHARS] + "...",
                                "truncated_in_summary": len(item["line"]) > RAW_LINE_MAX_CHARS,
                            }
                            for item in client.raw_log
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
        # 外层守卫的回收结果一并入证：正常路径下这里是空报告（已 release），
        # 出现内容即说明有残留被定向回收。
        if client.guard_report:
            _record(
                "E9-9a 外层进程守卫回收",
                "PASS" if client.guard_report.get("all_gone") else "FAIL",
                client.guard_report,
            )
        _write(
            json_path,
            workdir,
            raw_lines=len(client.raw_log),
            raw_path=raw_path,
            summary_path=summary_path,
        )

    failures = [entry for entry in _results if entry["status"] == "FAIL"]
    return 1 if failures else exit_code


def _write(
    path: Path,
    workdir: Path,
    *,
    raw_lines: int | None = None,
    raw_path: Path | None = None,
    summary_path: Path | None = None,
) -> None:
    payload = {
        "ticket": "09",
        "generated_at": _stamp(),
        "clock": "time.monotonic for elapsed; wall clock only for stamps",
        "deadline_detection_max_ms": DEADLINE_DETECTION_MAX_MS,
        "workdir": str(workdir),
        "script_sha256": _sha256(DEFAULT_SCRIPT) if DEFAULT_SCRIPT.is_file() else None,
        "image_sha256": _sha256(DEFAULT_IMAGE) if DEFAULT_IMAGE.is_file() else None,
        "raw_rpc_lines": raw_lines,
        "raw_rpc_path": str(raw_path) if raw_path is not None else None,
        "raw_rpc_summary_path": str(summary_path) if summary_path is not None else None,
        "raw_rpc_truncation_policy": (
            "raw-rpc-lines.jsonl 完整不截断；raw-rpc-summary.json 是摘要副本，"
            f"单行超过 {RAW_LINE_MAX_CHARS} 字符才截尾"
        ),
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
