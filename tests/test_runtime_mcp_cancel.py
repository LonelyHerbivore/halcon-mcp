"""Ticket #8：真实 MCP 会话里的取消传递与连接/实验归属。

用 SDK 的内存 stdio 对（``create_client_server_memory_streams`` + 真实
``ServerRunner``）驱动 Runtime MCP：工具内运行真实的假 Worker 子进程。三条路径
分别覆盖：

- 运行中读取归属（连接、实验、Worker PID）；
- 客户端主动取消：SDK 取消在途请求时发出 ``notifications/cancelled``；
- 真实断连：**不发**取消通知，直接关闭 stdio 管道，服务端只能从连接结束感知。

真实 HALCON 的 stdio 验收见 ``scripts/e2e_ticket08_cancellation.py``。
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import anyio
import pytest

# 假 Worker 必须在真正的 fake_worker fixture 之前就位：Runtime MCP 的同步工具在
# 线程池里跑，dll_env() 会复制当时的 PYTHONPATH；因此导入期就把工作树 src 与本
# 用例目录放进 PYTHONPATH。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent

pytest.importorskip("mcp")

from halcon_mcp.runtime import controller as controller_mod  # noqa: E402
from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402
from halcon_mcp.runtime.cancellation import (  # noqa: E402
    CLEANUP_MAX_SECONDS,
    DISCONNECT_DETECT_POLL_SECONDS,
    DISCONNECT_DETECTION_MAX_SECONDS,
    ExperimentRegistry,
)
from halcon_mcp.runtime.controller import _pid_alive  # noqa: E402
from tests.test_runtime_controller import FAKE_WORKER_SOURCE  # noqa: E402

SERVICE_KENNUNG = "ticket08-cancel-test"
CONNECTION_ID = "conn_ticket08"


@pytest.fixture()
def fake_worker(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    package = workdir / "fakeworker"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "fake_worker.py").write_text(FAKE_WORKER_SOURCE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(workdir))
    monkeypatch.setattr(controller_mod, "WORKER_MODULE", "fakeworker.fake_worker")
    monkeypatch.setattr(
        controller_mod, "find_worker_python", lambda explicit=None: Path(sys.executable)
    )
    parts = [str(workdir), str(TESTS_DIR), str(PROJECT_ROOT / "src")]
    existing = [part for part in os.environ.get("PYTHONPATH", "").split(os.pathsep) if part]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(dict.fromkeys(parts + existing)))
    return workdir


def _build(workdir: Path) -> tuple[Any, ExperimentRegistry]:
    from halcon_mcp.server import runtime_mcp_server

    config = controller_mod.RuntimeWorkerConfig(
        home=workdir / "home",
        work_dir=workdir / "work",
        runs_dir=workdir / "runs",
        allowed_roots=(),
    )
    ctx = runtime_tools.RuntimeToolContext(
        controller=controller_mod.RuntimeController(config),
        runs_dir=workdir / "runs",
    )
    registry = ExperimentRegistry(path=workdir / "ownership.json")
    server = runtime_mcp_server.create_server(
        ctx,
        connection_id=CONNECTION_ID,
        registry=registry,
        service_kennung=SERVICE_KENNUNG,
    )
    return server, registry


def _text(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


async def _serve(server: Any, streams: Any) -> None:
    from mcp.server.runner import serve_dual_era_loop

    server_read, server_write = streams
    await serve_dual_era_loop(
        server._lowlevel_server,
        server_read,
        server_write,
        lifespan_state={},
        raise_exceptions=True,
    )


def _slow_script(workdir: Path, name: str) -> Path:
    path = workdir / "scripts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<hdevelop/>", encoding="utf-8")
    return path


async def _drain_server(streams: Any) -> None:
    """等服务端的取读循环结束（客户端已发 EOF）。"""
    read, _write = streams
    async for _message in read:
        pass


def _cleanup_started(registry: ExperimentRegistry) -> bool:
    return any(
        item.connection_id == CONNECTION_ID
        and item.cleanup is not None
        and item.cleanup.get("started")
        for item in registry.all()
    )


async def _wait_status(session: Any, predicate: Any, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = json.loads(_text(await session.call_tool("get_experiment_status", {})))
        if predicate(last):
            return last
        await anyio.sleep(0.1)
    return last


# -- 真实 stdio：真子进程 + 真管道（断连与恢复）-------------------------------


class _PipeLineReader:
    """独占管道的行读取线程。

    读端**唯一所有者**是这条线程（Windows 管道不能 ``select``，两处并发读会把
    行拆给对方）。关闭 ``fifo`` / 关闭管道都会让读线程退出，因此每个连接一个实例，
    工厂要按 pid 隔离它们，行永远不会「发给了别的连接」。
    """

    def __init__(self, pipe: Any) -> None:
        self._pipe = pipe
        self._fifo: queue.Queue[dict[str, Any]] = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                raw = self._pipe.readline()
            except (OSError, ValueError) as exc:
                self._fifo.put({"error": exc})
                return
            if not raw:
                self._fifo.put({"eof": True})
                return
            self._fifo.put({"raw": raw})

    def next(self, deadline: float) -> dict[str, Any]:
        try:
            item = self._fifo.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("等服务端 stdio 回执超时") from None
        if "error" in item:
            raise item["error"]
        return item

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._fifo.put_nowait({"eof": True})

    def close_join(self) -> None:
        """通知读线程退出并等它结束（此时读的是 relay 的输出端，不是服务端）。"""
        self.close()
        self._thread.join(timeout=10.0)


_RELAY_SOURCE = '''"""标准 Popen relay：把 stdin 的每一行原样转发到 stdout。

由 ``subprocess`` 负责标准句柄继承/复制：relay 的 stdin 直接接服务端 stdout，
父进程随后正常关闭自己那份；之后整条服务端输出管道只有 relay 一个读端持有者。
relay 结束时（detach），最后一个读端随之关闭，服务端再写回执就是真实
BrokenPipe。不经手 Win32 HANDLE 或 CRT fd 转换。
"""
import sys

for line in sys.stdin.buffer:
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
'''


class _ReaderProcess:
    """唯一读端持有者的生命周期（Ticket #8 断连夹具，标准 Popen relay）。

    为什么不用本进程的读线程：进程里每一份打开的内核句柄都算读端持有者，只要
    Python 文件对象/CRT 还持有一份，服务端写就不会失败。把读端交给 relay
    子进程并在父进程正常关闭自己那份后，才算真正「客户端不再读输出」。
    """

    def __init__(self, pipe: Any, workdir: Path) -> None:
        self._pipe = pipe
        self.source = workdir / "reader_relay.py"
        self.source.write_text(_RELAY_SOURCE, encoding="utf-8")
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        assert self.proc is None
        stderr_path = self.source.with_suffix(".stderr.log")
        # relay 的 stdin 直接接服务端 stdout；subprocess 负责句柄复制与继承。
        with open(stderr_path, "wb") as stderr_handle:
            self.proc = subprocess.Popen(
                [sys.executable, "-u", str(self.source)],
                stdin=self._pipe,
                stdout=subprocess.PIPE,
                stderr=stderr_handle,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        # 父进程正常关闭自己那份读端：此后服务端输出只有 relay 可读。
        with contextlib.suppress(Exception):
            self._pipe.close()

    def stop(self, timeout: float = 10.0) -> int | None:
        """detach：结束 relay 并核对其退出码（退出即最后一个读端消失）。"""
        if self.proc is None:
            return None
        with contextlib.suppress(Exception):
            self.proc.terminate()
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(Exception):
                self.proc.kill()
            return self.proc.wait(timeout=5)


class StdioRuntime:
    """以真实 stdio 启动 ``runtime serve``，按 JSON-RPC 行收发。

    为什么不用 SDK 客户端：本类要能**单独关闭 stdout 读端**，模拟客户端死亡
    （只有一根管道断），这是内存流与 SDK 客户端都做不到的——它们的收尾会把
    整个连接（含 stdin）一起关掉。
    """

    PROTOCOL_VERSION = "2025-06-18"

    def __init__(self, config: dict[str, Any], env: dict[str, str]) -> None:
        self.config = config
        self.env = env
        self.proc: subprocess.Popen[bytes] | None = None
        self.reader: _PipeLineReader | None = None
        # Ticket #8：服务端 stdout 由 relay 子进程唯一持有，父进程只读 relay 输出。
        self.relay: _ReaderProcess | None = None
        self._next_id = 0
        self.stderr_path = Path(config.get("stderr_log") or "server.stderr.log")
        self._stderr: Any = None

    def start(self) -> None:
        command = [sys.executable, self.config["script"], *self.config["argv"]]
        self._stderr = open(self.stderr_path, "wb")  # noqa: SIM115 - 生命周期与子进程一致
        self.proc = subprocess.Popen(
            command,
            cwd=self.config["cwd"],
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self.proc.stdout is not None
        # 在父进程启动任何读线程之前把读端交给 relay：relay 的 stdin 直接接
        # 服务端 stdout，父进程随后正常关闭自己那份。此后父进程读的是 relay
        # 的输出端，rep 结束时服务端才真正失去全部读端。
        workdir = Path(self.config["cwd"])
        self.relay = _ReaderProcess(self.proc.stdout, workdir)
        self.relay.start()
        assert self.relay.proc is not None and self.relay.proc.stdout is not None
        self.reader = _PipeLineReader(self.relay.proc.stdout)
        # 启动回执要等服务端真起来：发 initialize 收到 result 才算 ready。
        self.request(
            "initialize",
            {
                "protocolVersion": self.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "ticket08-test", "version": "1"},
            },
        )
        self.notify("notifications/initialized", {})

    def _write(self, payload: dict[str, Any]) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def request(
        self, method: str, params: dict[str, Any], *, timeout: float = 20.0
    ) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            message = self._read_message(timeout=timeout, only_id=request_id)
            if message.get("id") == request_id:
                return message

    def _read_message(self, *, timeout: float, only_id: int | None = None) -> dict[str, Any]:
        """读一条消息：**stdout 只允许 JSON-RPC**，任何非 JSON 行都是协议污染。

        ``only_id`` 给定时，其它 id 的回执原样返回给调用方丢弃（本类只用于单请求
        串行场景，不会出现真实并发）。
        """
        assert self.reader is not None
        deadline = time.monotonic() + timeout
        while True:
            item = self.reader.next(deadline)
            if item.get("eof"):
                raise EOFError("服务端 stdout 已关闭")
            text = item["raw"].decode("utf-8").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:  # stdout 掺杂日志 = 协议污染
                raise AssertionError(f"stdout 出现非 JSON 内容: {text[:200]!r}") from exc
            if not (isinstance(message, dict) and message.get("jsonrpc") == "2.0"):
                raise AssertionError(f"stdout 出现非 JSON-RPC 消息: {text[:200]!r}")
            return message

    def start_experiment(self, script: Path) -> dict[str, Any]:
        """发 ``tools/call`` 后**不等回执**：慢运行不会在断连前返回。"""
        self._next_id += 1
        request_id = self._next_id
        self._write(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "tools/call",
                "params": {
                    "name": "run_hdevelop",
                    "arguments": {"path": str(script), "timeout_seconds": 120},
                },
            }
        )
        return {"id": request_id}

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        message = self.request("tools/call", {"name": name, "arguments": arguments})
        result = message.get("result") or {}
        content = result.get("content") or []
        text = "".join(str(block.get("text", "")) for block in content if isinstance(block, dict))
        return json.loads(text) if text else {}

    def close_stdin(self) -> None:
        """客户端消失：关闭 stdin 写端，服务端读到 EOF（**不发**取消通知）。

        这是服务端唯一能可靠观察到的断连信号。与 :meth:`detach` 的区别在于
        关的是哪一端：``detach`` 让客户端的读端失效，服务端侧没有可观测事件。
        """
        assert self.proc is not None and self.proc.stdin is not None
        with contextlib.suppress(Exception):
            self.proc.stdin.close()

    def detach(self) -> int | None:
        """客户端输出读端消失：只结束 relay，**不**关 stdin。

        这是「客户端不再读输出、但连接写方向仍打开」的形态：relay 退出即最后
        一个读端消失，服务端在**下次写回执**时才拿到真实的 BrokenPipe；之前
        没有任何可观测事件。返回 relay 退出码供断言核对。
        """
        assert self.relay is not None
        code = self.relay.stop()
        if self.reader is not None:
            self.reader.close_join()
        return code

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
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                    capture_output=True,
                    check=False,
                )
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=5)
        if (
            self.relay is not None
            and self.relay.proc is not None
            and self.relay.proc.poll() is None
        ):
            with contextlib.suppress(Exception):
                self.relay.proc.kill()
            with contextlib.suppress(Exception):
                self.relay.proc.wait(timeout=5)
        if self.reader is not None:
            self.reader.close_join()
        with contextlib.suppress(Exception):
            if self._stderr is not None and not self._stderr.closed:
                self._stderr.close()


_STDIO_CLIENT: StdioRuntime | None = None


def _stdio_env(workdir: Path, service: Path, mark: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PYTHONPATH": os.pathsep.join(
                [str(service), str(workdir), str(TESTS_DIR), str(PROJECT_ROOT / "src")]
            ),
            "PYTHONIOENCODING": "utf-8",
            "HALCON_MCP_RUNTIME_PYTHON": sys.executable,
            "HALCON_MCP_HOME": str(workdir / "home"),
        }
    )
    if mark is not None:
        env["FAKE_WORKER_SPAWN_MARK"] = str(mark)
        env["FAKE_WORKER_SPAWN_DELAY"] = "1.0"
    return env


def _write_stdio_server(workdir: Path, *, registry_mode: str) -> ExperimentRegistry:
    """在工作树内建一个最小 Runtime MCP 入口（``halcon-mcp runtime serve`` 的替身）。

    ``registry_mode``：

    - ``"running"``：父进程把实验预登记成 running（真正由服务端登记的能力
      是本次纵向切片的产出）；
    - ``"server"``：服务端登记归属，父进程只读落盘的归属表（切片 2 的断言）。
    """
    fake = workdir / "fakeworker"
    fake.mkdir(parents=True, exist_ok=True)
    (fake / "__init__.py").write_text("", encoding="utf-8")
    (fake / "fake_worker.py").write_text(FAKE_WORKER_SOURCE, encoding="utf-8")
    script_path = workdir / "slow_disconnect.hdev"
    script_path.write_text("<hdevelop/>", encoding="utf-8")

    if registry_mode == "running":
        registry = ExperimentRegistry(path=workdir / "users" / "runtime" / "ownership.json")
        registry.begin(
            connection_id="conn_ticket08", experiment_id="exp_ticket08", kind="run",
            label=str(script_path),
        )
        script = """
import sys
from halcon_mcp.runtime import controller as controller_mod

controller_mod.WORKER_MODULE = "fakeworker.fake_worker"
controller_mod.find_worker_python = lambda explicit=None: __import__("pathlib").Path(sys.executable)
from halcon_mcp.server.runtime_mcp_server import main

sys.exit(main())
"""
    else:
        registry = ExperimentRegistry(path=workdir / "users" / "runtime" / "ownership.json")
        script = """
import sys
from halcon_mcp.runtime import controller as controller_mod

controller_mod.WORKER_MODULE = "fakeworker.fake_worker"
controller_mod.find_worker_python = lambda explicit=None: __import__("pathlib").Path(sys.executable)
from halcon_mcp.server.runtime_mcp_server import main

sys.exit(main())
"""
    (workdir / "stdio_server.py").write_text(script, encoding="utf-8")
    return registry


def _start_stdio_experiment(workdir: Path) -> int:
    """启动真服务、发一次慢运行，等 Worker 与孙进程都起来；返回 Worker PID。

    Worker PID 走公开接口 ``get_experiment_status`` 读取（禁用取消通知之后，
    归属记录才会在运行中就登记好；断连清理由服务端登记，测试只读表）。
    """
    global _STDIO_CLIENT
    script_path = workdir / "slow_disconnect.hdev"
    config = {
        "script": str(workdir / "stdio_server.py"),
        "argv": [],
        "cwd": str(workdir),
        "stderr_log": str(workdir / "server.stderr.log"),
    }
    client = StdioRuntime(config, _stdio_env(workdir, workdir))
    client.start()
    _STDIO_CLIENT = client
    client.start_experiment(script_path)

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if client.proc is not None and client.proc.poll() is not None:
            raise AssertionError(
                "服务端在派发前退出："
                + Path(workdir / "server.stderr.log").read_text(
                    encoding="utf-8", errors="replace"
                )[-3000:]
            )
        status = client.call_tool("get_experiment_status", {})
        pid = status.get("worker_pid")
        if isinstance(pid, int) and pid > 0:
            return pid
        time.sleep(0.1)
    raise AssertionError("服务端没有在时限内派发运行作业或登记 Worker PID")


def _call_after_detach(client: StdioRuntime) -> float:
    """读端失效后经**仍打开的 stdin** 发一条 ``tools/call``；返回发送时刻。

    回执写向的管道已无读端，服务端处理这条请求时必然写出失败——这就是「首次
    可观测写失败」。返回的是**发送时刻**（上界起点），真实写异常由服务端侧观察。
    """
    assert client.proc is not None and client.proc.stdin is not None
    client._next_id += 1
    request_id = client._next_id
    sent_at = time.monotonic()
    client._write(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": "get_experiment_status", "arguments": {}},
        }
    )
    return sent_at


_EVIDENCE_DIR = (
    PROJECT_ROOT
    / "tmp"
    / "local-loop"
    / "ticket-08"
    / "wave-03"
    / "write-failure-evidence"
)


def _proc_times(pid: int, *, role: str = "") -> dict[str, Any]:
    """进程创建时间（带时区）与当前是否存活，供持久证据比对退出时序。"""
    if pid <= 0:
        return {"pid": pid, "role": role, "alive": False, "created": "unknown"}
    try:
        # 绝对路径：PATH 里的 powershell 可能被解析到别处的同名程序。
        out = subprocess.run(
            [
                r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
                "if ($p -and $p.StartTime) { $p.StartTime.ToString('o') } else { 'gone' }",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        ).stdout.strip()
    except Exception as exc:  # noqa: BLE001 - 证据采样失败也要写进证据
        return {"pid": pid, "role": role, "alive": _pid_alive(pid), "created": "unknown", "error": str(exc)}
    if out in ("gone", ""):
        # 进程已退出：创建时间不可再查，如实记 unknown。
        return {"pid": pid, "role": role, "alive": False, "created": "unknown"}
    # 身份只认 PID + StartTime；StartTime 取不到时同样如实记 unknown。
    return {"pid": pid, "role": role, "alive": True, "created": out.strip()}


def _preserve_evidence(
    stage: str,
    *,
    workdir: Path,
    registry: ExperimentRegistry,
    client: Any,
    worker_pid: int,
    child_pid: int,
    marks: dict[str, Any],
) -> dict[str, Any]:
    """把服务端 stderr、归属表、进程创建/存活时序复制到**工作树内持久目录**。

    用例的 ``workdir`` 在 pytest basetemp 下，会话结束会被 ``conftest`` 清理；
    写失败的关键见证必须在 ``finally`` 之前落到仓库证据目录，否则只能复述结论、
    无法出示原件。每次调用写一个 ``<时序>-<stage>.json`` 快照。
    """
    _EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{len(list(_EVIDENCE_DIR.glob('*.json'))):02d}"
    stderr_path = workdir / "server.stderr.log"
    stderr_text = (
        stderr_path.read_text(encoding="utf-8", errors="replace")
        if stderr_path.exists()
        else ""
    )
    relay_pid = (
        client.relay.proc.pid
        if client is not None and getattr(client, "relay", None) is not None
        and client.relay.proc is not None
        else 0
    )
    server_pid = client.proc.pid if client is not None and client.proc is not None else 0
    snapshot = {
        "stage": stage,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "monotonic": time.monotonic(),
        "marks": marks,
        "processes": {
            "server": _proc_times(server_pid, role="server"),
            "relay": _proc_times(relay_pid, role="relay"),
            "worker": _proc_times(worker_pid, role="worker"),
            "worker_child": _proc_times(child_pid, role="worker_child"),
        },
        "stdin_open": bool(
            client is not None
            and client.proc is not None
            and client.proc.stdin is not None
            and not client.proc.stdin.closed
        ),
        "ownership_path": str(registry.path),
        "ownership": (
            json.loads(registry.path.read_text(encoding="utf-8"))
            if registry.path is not None and registry.path.is_file()
            else None
        ),
        "server_stderr_tail": stderr_text[-8000:],
    }
    (_EVIDENCE_DIR / f"{stamp}-{stage}.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return snapshot


def _cleanup_tracked_client() -> None:
    """用例收尾：关服务端；已 detach 的 stdout 不会被重复读取。"""
    global _STDIO_CLIENT
    client = _STDIO_CLIENT
    _STDIO_CLIENT = None
    if client is not None:
        client.stop()


def _wait_worker_job_files(workdir: Path) -> int:
    """等假 Worker 起来并落下孙进程 PID 文件（在工作树内全目录查找）。

    运行目录是服务端按 ``HALCON_MCP_HOME`` 解析出来的，位置可能随平台预设变化；
    用递归查找比对写死的相对路径更稳，也避免断言依赖内部目录布局。
    """
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        matches = sorted(workdir.rglob("*.child"))
        if matches:
            return int(matches[-1].read_text(encoding="utf-8").strip())
        time.sleep(0.1)
    raise AssertionError("假 Worker 未在时限内启动")


def _wait_own_experiments_settled(registry: ExperimentRegistry) -> list[Any]:
    """等本连接（服务端连接）的实验全部离开运行态。

    连接标识由服务端在启动时生成，测试不去猜它：先排除父进程预置的
    ``conn_other`` 占位，剩下的就是真实服务端登记的记录。
    """
    deadline = time.monotonic() + DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS + 30

    def own() -> list[Any]:
        # 必须读磁盘：父进程的 registry 只登记了 ``conn_other``，它的任何写操作
        # 都会整表覆盖，服务端写入的记录只能从落盘文件里读回来。
        return [item for item in _reload(registry) if item.connection_id != "conn_other"]

    while time.monotonic() < deadline:
        current = own()
        # 终态与清理证据分两次落盘：「状态已不是 running」不等于「清理已完成」。
        # 等两件事都到位再返回，否则会读到半截证据。
        if current and all(
            item.status not in ("running", "cleaning")
            and (item.cleanup or {}).get("finished") is True
            for item in current
        ):
            return current
        time.sleep(DISCONNECT_DETECT_POLL_SECONDS)
    return own()


def _reload(registry: ExperimentRegistry) -> list[Any]:
    """从归属表文件重新读一份（**只读**，不回写）。

    父进程侧的 ``ExperimentRegistry`` 只登记了它自己预置的记录；对那个实例
    调用任何写方法都会整表覆盖，把服务端写下的记录抹掉。观察服务端状态必须
    新建实例从磁盘读，才看得到真实归属。
    """
    assert registry.path is not None
    if not registry.path.is_file():
        return []
    return ExperimentRegistry(path=registry.path).all()


def _read_later(path: Path | None) -> dict[str, dict[str, Any]]:
    """断连后从磁盘重读归属表：证明历史被留存，而不是只活在内存里。"""
    assert path is not None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return dict(payload.get("records") or {})


def test_running_call_reports_ownership_and_worker_pid(fake_worker: Path, workdir: Path) -> None:
    """运行中可以查到归属（连接、实验、Worker PID），用户可据此发起取消。"""
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    server, registry = _build(fake_worker)
    slow = _slow_script(workdir, "slow_status.hdev")

    async def scenario() -> dict[str, Any]:
        captured: dict[str, Any] = {}
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def client() -> None:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    started = anyio.Event()

                    async def invoke() -> None:
                        started.set()
                        try:
                            await session.call_tool(
                                "run_hdevelop", {"path": str(slow), "timeout_seconds": 120}
                            )
                        except Exception as exc:  # 取消后的响应丢失属于协议允许
                            captured["call_error"] = type(exc).__name__

                    # 发起 invoke 的任务组**不**取消：请求经会话自身的请求通道
                    # 发出，取消该任务组并不会给服务端发 notifications/cancelled，
                    # 客户端会一直等一个永不返回的回执。
                    async with anyio.create_task_group() as caller:
                        caller.start_soon(invoke)
                        await started.wait()
                        await anyio.sleep(0.5)
                        captured["status"] = json.loads(
                            _text(await session.call_tool("get_experiment_status", {}))
                        )
                        captured["pid"] = captured["status"]["worker_pid"]
                        # 正常收尾：取消在途调用（SDK 发 notifications/cancelled），
                        # 由服务端完成清理并写回终态。
                        caller.cancel_scope.cancel()
                    await _wait_status(
                        session,
                        lambda payload: any(
                            item["status"] not in ("running", "cleaning")
                            for item in payload["experiments"]
                        ),
                    )

            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve, server, server_streams)
                await client()
                captured["records"] = [item.as_dict() for item in registry.all()]
                tg.cancel_scope.cancel()
        return captured

    captured = anyio.run(scenario)
    status = captured["status"]
    assert status["connection_id"] == CONNECTION_ID
    assert status["service_kennung"] == SERVICE_KENNUNG
    assert status["latency_bounds"]["cancel_detection_max_ms"] > 0
    run_items = [item for item in status["experiments"] if item["kind"] == "run"]
    assert len(run_items) == 1
    assert run_items[0]["status"] == "running"
    assert status["worker_pid"], "运行中必须能读到 Worker PID"


def test_client_cancel_stops_worker_tree_and_records_reason(
    fake_worker: Path, workdir: Path
) -> None:
    """主动取消（notifications/cancelled）：终态 cancelled，记录中断来源。"""
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    server, registry = _build(fake_worker)
    slow = _slow_script(workdir, "slow_cancel.hdev")

    async def scenario() -> dict[str, Any]:
        captured: dict[str, Any] = {}
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def client() -> None:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    async with anyio.create_task_group() as tg:

                        async def invoke() -> None:
                            try:
                                captured["result"] = _text(
                                    await session.call_tool(
                                        "run_hdevelop", {"path": str(slow), "timeout_seconds": 120}
                                    )
                                )
                            except Exception as exc:
                                captured["call_error"] = type(exc).__name__

                        async with anyio.create_task_group() as inner:
                            inner.start_soon(invoke)
                            await anyio.sleep(0.5)
                            running = json.loads(
                                _text(await session.call_tool("get_experiment_status", {}))
                            )
                            captured["pid"] = running["worker_pid"]
                            captured["running"] = running
                            # 客户端取消在途请求 → SDK 发 notifications/cancelled。
                            inner.cancel_scope.cancel()
                        captured["final"] = await _wait_status(
                            session,
                            lambda payload: any(
                                item["status"] not in ("running", "cleaning")
                                for item in payload["experiments"]
                            ),
                        )
                        tg.cancel_scope.cancel()

            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve, server, server_streams)
                await client()
                captured["records"] = [item.as_dict() for item in registry.all()]
                tg.cancel_scope.cancel()
        return captured

    captured = anyio.run(scenario)
    record = captured["final"]["experiments"][0]
    assert record["status"] == "cancelled", captured
    assert record["stop"]["kind"] == "client_cancel"
    assert record["connection_id"] == CONNECTION_ID
    assert captured["running"]["worker_pid"] == captured["pid"]
    assert record["cleanup"]["started"] is True
    assert "tree_stopped" in record["cleanup"]


def test_stdin_eof_disconnect_stops_own_experiment_and_server_exits(tmp_path: Path) -> None:
    """真实断连（主要场景）：客户端**直接关闭 stdin 写端**，不发 cancel 通知。

    为什么这是主要场景：服务端唯一能可靠观察到的连接结束信号是 **stdin 读到
    EOF**（``mcp/server/stdio.py`` 的 ``stdin_reader`` 退出并关闭接收流）。只关
    客户端 stdout 读端时，服务端 stdin 仍可读、写端仍可写，服务端侧没有任何
    可观测事件——那条路径单独作为补充场景记录，不代替本场景。

    验收的是外部可观测行为：

    - 断连后本连接的实验被取消并留存（部分结果 / 中断原因）；
    - 所属 Worker 整棵进程树退出；
    - 服务进程在有限时间内自行退出，且退出码可核对。
    """
    workdir = tmp_path / "stdin_eof"
    workdir.mkdir()
    registry = _write_stdio_server(workdir, registry_mode="server")
    registry.begin(connection_id="conn_other", experiment_id="exp_other", kind="sweep")
    issued_pid = _start_stdio_experiment(workdir)
    child_pid = _wait_worker_job_files(workdir)

    client = _STDIO_CLIENT
    assert client is not None
    # 真实断连：客户端进程消失 = stdin 写端关闭（不发 notifications/cancelled）。
    client.close_stdin()
    eof_at = time.monotonic()

    own = _wait_own_experiments_settled(registry)
    settled_after = time.monotonic() - eof_at

    assert own, "断连后必须留下本连接的实验记录"
    assert all(item.status not in ("running", "cleaning") for item in own), own
    assert all((item.stop or {}).get("kind") == "disconnect" for item in own), own
    assert all((item.cleanup or {}).get("started") for item in own), own
    assert all((item.cleanup or {}).get("finished") for item in own), own
    assert all((item.cleanup or {}).get("tree_stopped") is True for item in own), [
        json.dumps(item.cleanup, ensure_ascii=False) for item in own
    ]
    assert issued_pid and not _pid_alive(issued_pid), f"Worker {issued_pid} 必须退出"
    assert not _pid_alive(child_pid), "Worker 的孙进程必须一并回收（整棵进程树）"
    assert settled_after <= DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS, (
        settled_after
    )

    other = {item.experiment_id: item for item in _reload(registry)}.get("exp_other")
    assert other is not None
    assert other.status == "running", "别的连接的实验必须原样保留"
    assert other.cleanup is None

    # 服务进程有界退出：清理完成后不再空等 stdin。
    assert client.proc is not None
    client.proc.wait(timeout=DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS)
    assert client.proc.returncode == 0, client.proc.returncode

    # 断连后离线读本地历史：中断原因与 Worker PID 都留存。
    history = _read_later(registry.path)
    record = history[own[0].experiment_id]
    assert record["stop"]["kind"] == "disconnect"
    assert record["worker_pid"] == issued_pid
    _cleanup_tracked_client()


def test_client_disconnect_cleans_only_own_experiments(tmp_path: Path) -> None:
    """真实断连（seam）：stdout EOF 即连接结束，服务端停止本连接实验、回收进程树。

    为什么不用内存流：内存流在客户端上下文退出时**整体关闭**，服务端方向同样
    读到 EOF，那条路径混了「宿主退出」与「连接断开」。真实 stdio 下客户端死亡
    只有 stdout 管道断，stdin 仍可写——本用例用真子进程与真管道覆盖这条路径。

    **补充场景**（不替代 stdin EOF 主场景）：只关闭客户端**输出读端**、服务端
    尚未写任何东西时，服务端侧没有任何可观测事件；本用例核对的是「无可观测
    阶段不误判断连」——实验照常运行、不被清理。**静默半关闭阶段的检测属
    UNVERIFIED**：服务端没有可观测信号，本票不设该阶段检测上限。

    真实可观测的断连有两条已验证路径：stdin EOF（主场景，见
    ``test_stdin_eof_disconnect_stops_own_experiment_and_server_exits``），以及
    关读端后服务端首次写回执失败（见
    ``test_stdout_write_failure_after_detach_stops_own_experiment``）。
    """
    workdir = tmp_path / "disconnect"
    workdir.mkdir()
    registry = _write_stdio_server(workdir, registry_mode="server")
    registry.begin(connection_id="conn_other", experiment_id="exp_other", kind="sweep")
    issued_pid = _start_stdio_experiment(workdir)
    child_pid = _wait_worker_job_files(workdir)

    # 只让客户端输出读端消失（relay 退出）：服务端侧没有 EOF，也无法（也不应）
    # 据此清理；父进程的 stdin 始终打开。
    client = _STDIO_CLIENT
    assert client is not None
    relay_code = client.detach()
    detach_at = time.monotonic()
    assert relay_code is not None, "relay 必须已启动并被结束"
    assert client.proc is not None and client.proc.stdin is not None
    assert not client.proc.stdin.closed, "no-write 场景必须保持 stdin 可写"

    # 等一段明显超过断连检测上限的时间，确认服务端没有误触断连清理。
    time.sleep(DISCONNECT_DETECTION_MAX_SECONDS + 2.0)
    own = [item for item in _reload(registry) if item.connection_id != "conn_other"]

    assert own, "运行中必须留下本连接的实验记录"
    assert all(item.status == "running" for item in own), own
    assert all(item.stop is None for item in own), own
    assert all(item.cleanup is None for item in own), own
    assert _pid_alive(issued_pid), f"Worker {issued_pid} 不应因输出读端关闭而被结束"
    assert _pid_alive(child_pid), "Worker 孙进程同样不受影响"
    elapsed = time.monotonic() - detach_at
    assert elapsed >= DISCONNECT_DETECTION_MAX_SECONDS, "观察窗口必须覆盖检测上限"

    # 真实 grandchild 见证：断连前孙进程仍在，且身份（PID + StartTime）可查；
    # 断连清理后必须从存活变为不存在。进程退出后创建时间不可再查，因此创建
    # 时间只从断连前快照取得，退出后记 unknown，不据此推断。
    marks: dict[str, Any] = {}
    _preserve_evidence(
        "10-before-close",
        workdir=workdir,
        registry=registry,
        client=client,
        worker_pid=issued_pid,
        child_pid=child_pid,
        marks={},
    )
    marks["close_at"] = time.monotonic()
    # 收尾：关闭 stdin 触发真实断连清理，避免残留 Worker。收尾后的终态由
    # 主场景覆盖，这里只确认清理确实发生。
    client.close_stdin()
    try:
        settled = _wait_own_experiments_settled(registry)
        marks["settled_at"] = time.monotonic()
        assert settled and all(
            item.status not in ("running", "cleaning") for item in settled
        ), settled
    finally:
        marks["worker_alive"] = _pid_alive(issued_pid)
        marks["child_alive"] = _pid_alive(child_pid)
        _preserve_evidence(
            "11-after-close",
            workdir=workdir,
            registry=registry,
            client=client,
            worker_pid=issued_pid,
            child_pid=child_pid,
            marks=dict(marks),
        )
        _cleanup_tracked_client()
    assert marks["worker_alive"] is False, "断连清理后 Worker 必须退出"
    assert marks["child_alive"] is False, "断连清理后 Worker 孙进程必须退出"


def test_stdout_write_failure_after_detach_stops_own_experiment(tmp_path: Path) -> None:
    """写失败即断连：只关读端后服务端首次写回执失败，必须停止本连接实验。

    两个时点必须分开（协调裁决 msg_9378f8d26695）：

    - **无可观测阶段**：只关客户端读端、服务端还没写任何东西时，服务端侧没有
      事件，实验照常运行（由上一个用例断言）；静默半关闭的检测属 UNVERIFIED。
    - **写失败阶段**：客户端经仍打开的 stdin 发一个正常请求，服务端必然真实写回
      回执而失败（BrokenPipe / OSError / 写流已关闭）。此时连接已不可用，服务端
      必须按断连清理本连接实验、结束 Worker 进程树并留存历史与归属。

    延迟上限从**首次可观测写失败**计时。
    """
    workdir = tmp_path / "write_failure"
    workdir.mkdir()
    registry = _write_stdio_server(workdir, registry_mode="server")
    registry.begin(connection_id="conn_other", experiment_id="exp_other", kind="sweep")
    issued_pid = _start_stdio_experiment(workdir)
    child_pid = _wait_worker_job_files(workdir)

    client = _STDIO_CLIENT
    assert client is not None
    marks: dict[str, Any] = {}
    try:
        _preserve_evidence(
            "01-before-detach",
            workdir=workdir,
            registry=registry,
            client=client,
            worker_pid=issued_pid,
            child_pid=child_pid,
            marks=marks,
        )
        assert client.detach() is not None
        assert client.proc is not None and client.proc.stdin is not None
        assert not client.proc.stdin.closed, "写失败场景必须经父进程仍打开的 stdin 发送"
        marks["detached_at"] = time.monotonic()
        # 读端已消失、stdin 仍打开：发一条正常请求，服务端写回执时拿到真实 BrokenPipe。
        marks["sent_at"] = _call_after_detach(client)
        # 发送后立刻采样一次：记录服务端看到请求时的 Worker/孙进程存活与创建时间，
        # 作为「写失败先于进程退出」的原件；反应快慢如实留存，不做断言。
        _preserve_evidence(
            "02-after-send",
            workdir=workdir,
            registry=registry,
            client=client,
            worker_pid=issued_pid,
            child_pid=child_pid,
            marks=dict(marks),
        )

        own = _wait_own_experiments_settled(registry)
        marks["settled_at"] = time.monotonic()
        settled_after = marks["settled_at"] - marks["sent_at"]
        _preserve_evidence(
            "03-settled",
            workdir=workdir,
            registry=registry,
            client=client,
            worker_pid=issued_pid,
            child_pid=child_pid,
            marks=dict(marks),
        )

        assert own, "写失败后必须留下本连接的实验记录"
        assert all(item.status not in ("running", "cleaning") for item in own), own
        # 写失败发生在实验**执行中**：取消信号先于终态写入生效，终态按取消路径落成
        # ``cancelled``、中断来源是断连；若写失败发生在执行之后，则直接标 disconnected。
        assert all(item.status in ("cancelled", "disconnected") for item in own), own
        for item in own:
            # 来源必须准确披露为断连：写失败由连接失效触发，不接受 client_cancel 兜底。
            # 内外层若映射不同，按**原始回执**分别断言（外层 stop.kind，内层
            # cleanup.detail 里的 worker 根与树结论）。
            assert (item.stop or {}).get("kind") == "disconnect", item.stop
            detail = (item.cleanup or {}).get("detail") or {}
            assert detail.get("worker_pid") in (None, item.worker_pid), detail
        assert all((item.cleanup or {}).get("finished") for item in own), own
        assert not _pid_alive(issued_pid), f"写失败后 Worker {issued_pid} 必须退出"
        assert not _pid_alive(child_pid), "写失败后 Worker 孙进程同样必须回收"
        assert settled_after <= DISCONNECT_DETECTION_MAX_SECONDS + CLEANUP_MAX_SECONDS, (
            settled_after
        )

        other = {item.experiment_id: item for item in _reload(registry)}.get("exp_other")
        assert other is not None
        assert other.status == "running", "别的连接的实验必须原样保留"
        assert other.cleanup is None

        history = _read_later(registry.path)
        record = history[own[0].experiment_id]
        assert record["stop"]["kind"] == "disconnect"
        assert record["worker_pid"] == issued_pid
    finally:
        # 无论断言成败都留存最后一次见证：写失败时刻、进程退出与落盘归属。
        _preserve_evidence(
            "99-finally",
            workdir=workdir,
            registry=registry,
            client=client,
            worker_pid=issued_pid,
            child_pid=child_pid,
            marks=dict(marks, worker_alive=_pid_alive(issued_pid),
                       child_alive=_pid_alive(child_pid)),
        )
        _cleanup_tracked_client()


def test_interrupt_kinds_are_distinguishable_in_result_and_history(
    fake_worker: Path, workdir: Path
) -> None:
    """AC4：超时 / Worker 异常 / 取消 / 断连四类中断必须各自可辨（纯测试）。

    只断言**既有公开字段**的组合，不改源码：

    - 单次超时：工具回执 ``status="timeout"`` + ``failure.kind="timeout"`` +
      ``exit_status=124``，归属历史里 ``stop`` 为 None（不是取消路径）；
    - Worker 异常：回执 ``status="worker_crashed"`` 且带 ``failure``；
    - 主动取消与断连共享 ``cancelled`` 终态，区别只在归属历史的 ``stop.kind``
      （``client_cancel`` 与 ``disconnect``）——这正是「分别披露」要保证的。
    """
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    server, registry = _build(fake_worker)

    async def run_once(name: str, **arguments: Any) -> dict[str, Any]:
        script = _slow_script(workdir, name)
        captured: dict[str, Any] = {}

        async def scenario() -> None:
            async with create_client_server_memory_streams() as (client_streams, server_streams):
                client_read, client_write = client_streams

                async def client() -> None:
                    async with ClientSession(client_read, client_write) as session:
                        await session.initialize()
                        captured["result"] = json.loads(
                            _text(
                                await session.call_tool(
                                    "run_hdevelop", {"path": str(script), **arguments}
                                )
                            )
                        )

                async with anyio.create_task_group() as tg:
                    tg.start_soon(_serve, server, server_streams)
                    tg.start_soon(client)

        await scenario()
        return captured["result"]

    # 1) 单次超时：慢脚本 + 1 秒上限，必然走 TimeoutExpired 分支。
    timed_out = _run_once_blocking(run_once, "slow_timeout_kind.hdev", timeout_seconds=1.0)
    assert timed_out["status"] == "timeout", timed_out
    assert (timed_out.get("failure") or {}).get("kind") == "timeout", timed_out
    assert timed_out["exit_status"] == 124, timed_out
    timeout_record = _record_by_run_id(registry, timed_out.get("run_id"))
    assert timeout_record is not None, ("超时终态必须落归属历史", timed_out)
    assert timeout_record.stop is None, "超时不是取消路径，不得写 stop"

    # 2) Worker 异常：crash 脚本让 Worker 直接退出。
    crashed = _run_once_blocking(run_once, "crash_kind.hdev", timeout_seconds=60)
    assert crashed["status"] == "worker_crashed", crashed
    assert crashed.get("failure"), crashed
    crashed_record = _record_by_run_id(registry, crashed.get("run_id"))
    assert crashed_record is not None, crashed
    assert crashed_record.stop is None, "Worker 异常不是取消路径"

    # 3) 主动取消：真实内存 stdio 会话里取消在途请求。
    cancel_record = _cancel_record_in_session(server, registry, workdir)
    assert (cancel_record.stop or {}).get("kind") == "client_cancel", cancel_record
    assert cancel_record.status == "cancelled", cancel_record

    # 4) 断连：另一条连接直接关闭 stdin（不发取消通知）。
    disconnect_record = _disconnect_record_in_session(workdir)
    assert (disconnect_record.stop or {}).get("kind") == "disconnect", disconnect_record
    assert disconnect_record.status in ("cancelled", "disconnected"), disconnect_record
    # 四类必须真正可分：取消与断连终态相同，唯一区别就是 stop.kind。
    assert cancel_record.stop["kind"] != disconnect_record.stop["kind"]


def _run_once_blocking(run_once: Any, *args: Any, **kwargs: Any) -> Any:
    """``anyio.run`` 不接受关键字；协程工厂的参数用闭包带进去。"""
    return anyio.run(lambda: run_once(*args, **kwargs))


def _cancel_record_in_session(
    server: Any, registry: ExperimentRegistry, workdir: Path
) -> Any:
    """真实内存 stdio：取消在途 run_hdevelop，返回该实验的归属记录。"""
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    slow = _slow_script(workdir, "slow_cancel_kind.hdev")

    async def scenario() -> None:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def client() -> None:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    async with anyio.create_task_group() as tg:

                        async def invoke() -> None:
                            with contextlib.suppress(Exception):
                                await session.call_tool(
                                    "run_hdevelop",
                                    {"path": str(slow), "timeout_seconds": 120},
                                )

                        async with anyio.create_task_group() as inner:
                            inner.start_soon(invoke)
                            await anyio.sleep(0.5)
                            inner.cancel_scope.cancel()
                        await _wait_status(
                            session,
                            lambda payload: any(
                                item["status"] not in ("running", "cleaning")
                                for item in payload["experiments"]
                            ),
                        )
                        tg.cancel_scope.cancel()

            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve, server, server_streams)
                tg.start_soon(client)

    anyio.run(scenario)
    records = [item for item in registry.all() if item.stop is not None]
    assert records, "取消后必须留下带中断来源的记录"
    return records[-1]


def _disconnect_record_in_session(workdir: Path) -> Any:
    """真实 stdio 子进程：关 stdin 触发断连，返回该实验的归属记录。"""
    registry = _write_stdio_server(workdir, registry_mode="server")
    _start_stdio_experiment(workdir)
    client = _STDIO_CLIENT
    assert client is not None
    client.close_stdin()
    own = _wait_own_experiments_settled(registry)
    assert own, "断连后必须留下本连接的实验记录"
    _cleanup_tracked_client()
    return own[-1]


def _record_by_run_id(registry: ExperimentRegistry, run_id: Any) -> Any:
    """按 run_id 找归属记录：终态摘要里的 ``result.run_id`` 或独立字段均可。"""
    if not isinstance(run_id, str):
        return None
    for item in registry.all():
        recorded = (item.result or {}).get("run_id") or item.run_id
        if recorded == run_id:
            return item
    return None


def test_packaged_tools_accept_forwarded_arguments(fake_worker: Path, workdir: Path) -> None:
    """被 ownership 包装的工具，公开调用不得因参数转发报 TypeError。

    回归背景：``inspect_runtime`` 曾被包装后多传 ``cancel_event``，真实调用直接
    ``TypeError: unexpected keyword argument``——内部单测看不到，只有公开调用链
    才炸。这里经真实 MCP 会话逐个调用被包装的工具：不要求业务成功（结构化错误、
    拒绝都是可接受结果），只要求不出现参数转发类 TypeError。
    """
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    server, _ = _build(fake_worker)
    script = _slow_script(workdir, "quick_args.hdev")
    calls: dict[str, dict[str, Any]] = {
        "inspect_runtime": {"run_id": "run_missing", "object_ref": "Image"},
        "validate_hdevelop": {"path": str(script)},
        "run_hdevelop": {"path": str(script), "timeout_seconds": 5},
        "release_runtime_objects": {},
        "sweep_parameters": {
            "script": str(script),
            "grid": {"DynOffset": {"values": [12]}},
            "max_runs": 1,
        },
    }
    # 实际经 ``ownership.execute`` 包装的工具（= 会转发 cancel_event 的入口）。
    # 这条清单与 ``calls`` 必须**相等**：少一个就是漏测，多一个就是多测了不转发
    # 的入口。_WATCH_TOOLS 里的 compare_runs / build_golden 不在此包装范围内，
    # 因此不能拿它当「覆盖全部」的依据。
    assert set(calls) == {
        "inspect_runtime",
        "validate_hdevelop",
        "run_hdevelop",
        "release_runtime_objects",
        "sweep_parameters",
    }, "调用清单必须与实际 ownership 包装集合一致"

    async def scenario() -> dict[str, str]:
        observed: dict[str, str] = {}
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def client() -> None:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    for name, arguments in calls.items():
                        try:
                            result = await session.call_tool(name, arguments)
                            observed[name] = _text(result)
                        except Exception as exc:  # 业务失败可接受，参数转发失败不可接受
                            observed[name] = f"{type(exc).__name__}: {exc}"

            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve, server, server_streams)
                await client()
                tg.cancel_scope.cancel()
        return observed

    observed = anyio.run(scenario)
    for name, text in observed.items():
        # SDK 会把工具内部的异常包装成不带细节的 "Error executing tool <name>"，
        # 因此这里同时拒绝「参数转发」原文与这个通用失败标记；业务层的结构化
        # 错误（JSON 里的 ok=false / code）不在拒绝范围。
        assert "unexpected keyword argument" not in text, f"{name} 参数转发错误: {text[:300]}"
        assert text.strip() != f"Error executing tool {name}", (
            f"{name} 公开调用抛了未处理异常（很可能是参数转发错误）: {text[:300]}"
        )


def test_sweep_cancel_between_candidates_keeps_partial_history(
    fake_worker: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """候选**之间**取消：已完成的候选留存，后续候选标记 not_run。

    受控同步点（仅测试夹具，不改产品逻辑）：在真实 ``_run_candidate`` 返回处
    包一层，第一条候选完成后写进度标记并暂停，测试线程读到标记后发送真实
    ``notifications/cancelled``，信号到达后再放行。这样「候选之间」这个时机是
    **确定的**，不依赖毫秒级自然窗口，也不需要为测试扩展产品持久化。
    """
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from halcon_mcp.runtime import sweep as sweep_mod

    server, registry = _build(fake_worker)
    script = _slow_script(workdir, "quick_candidate.hdev")

    real_run_candidate = sweep_mod._run_candidate
    first_done = threading.Event()
    release = threading.Event()
    seen: list[dict[str, Any]] = []

    def gated_run_candidate(*args: Any, **kwargs: Any) -> dict[str, Any]:
        entry = real_run_candidate(*args, **kwargs)
        if not seen:
            seen.append(entry)
            first_done.set()
            # 停在这里 = 第一候选已结束、下一候选尚未开始（候选之间）。
            assert release.wait(30), "测试未在时限内放行同步点"
        return entry

    monkeypatch.setattr(sweep_mod, "_run_candidate", gated_run_candidate)

    async def scenario() -> dict[str, Any]:
        captured: dict[str, Any] = {}
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams

            async def client() -> None:
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    async with anyio.create_task_group() as caller:
                        async def call_sweep() -> None:
                            try:
                                out = await session.call_tool(
                                    "sweep_parameters",
                                    {
                                        "script": str(script),
                                        "grid": {"DynOffset": {"values": [10, 12, 14, 16]}},
                                        "max_runs": 4,
                                    },
                                )
                                captured["sweep_out"] = _text(out)[:600]
                            except Exception as exc:
                                captured["sweep_out"] = f"{type(exc).__name__}: {exc}"

                        caller.start_soon(call_sweep)
                        # 等到「第一候选完成且停在同步点」，再发真实取消。
                        await anyio.to_thread.run_sync(first_done.wait, 30)
                        captured["status"] = json.loads(
                            _text(await session.call_tool("get_experiment_status", {}))
                        )
                        caller.cancel_scope.cancel()
                    release.set()
                    captured["final"] = await _wait_status(
                        session,
                        lambda payload: any(
                            item["status"] not in ("running", "cleaning")
                            for item in payload["experiments"]
                        ),
                    )

            async with anyio.create_task_group() as tg:
                tg.start_soon(_serve, server, server_streams)
                await client()
                captured["records"] = [item.as_dict() for item in registry.all()]
                tg.cancel_scope.cancel()
        return captured

    captured = anyio.run(scenario)
    assert seen, f"候选同步点没有被触发: {captured.get('sweep_out')!r}"
    assert captured["status"]["active_experiment"], "取消发出时应有一次实验在跑"
    record = captured["final"]["experiments"][0]
    assert record["status"] == "cancelled", record
    assert record["stop"]["kind"] == "client_cancel", record

    result = record.get("result") or {}
    not_run = result.get("candidates_not_run") or []
    assert not_run, f"候选间取消后，后续候选必须标记未执行: {result}"
    assert all(item.get("status") == "not_run" for item in not_run), not_run
    assert record["cleanup"]["started"] is True


# ---------------------------------------------------------------------------
# Ticket #9 双轴审查 F6：历史摘要必须能读到被截候选与总截止证据
# ---------------------------------------------------------------------------


def test_result_summary_keeps_deadline_evidence_for_history_readback() -> None:
    """归属记录摘要要带 ``entries[].deadline`` 与 ``budget.deadline``。

    只存 ``not_run`` 与 ``stop`` 时，历史读取看不到「哪条候选被截、到达在哪个
    阶段、检测时延多少」——这三样只存在于条目级 ``deadline``。
    """
    from halcon_mcp.server.runtime_mcp_server import _result_summary

    result = {
        "sweep_id": "sweep_x",
        "stopped_early": True,
        "stop": {"kind": "budget", "detail": {"budget": "max_seconds"}},
        "evidence": {"dir": "D:/x/e9"},
        "budget": {
            "max_runs": 12,
            "max_seconds": 20.0,
            "timeout_seconds_per_run": 120.0,
            "elapsed_seconds": 20.266,
            "runs_completed": 2,
            "deadline": {
                "clock": "time.monotonic",
                "started_at_monotonic": 60138.3,
                "deadline_at_monotonic": 60158.3,
                "max_seconds": 20.0,
                "deadline_reached": True,
                "candidates_cut_by_deadline": [2],
            },
        },
        "entries": [
            {"candidate_index": 1, "status": "ok", "run_id": "run_1",
             "deadline": {"kind": "total_budget", "expired": False}},
            {"candidate_index": 2, "status": "timeout", "run_id": "run_2",
             "deadline": {
                 "kind": "total_budget", "clamped": True, "expired": True,
                 "phase": "candidate_run",
                 "configured_timeout_seconds": 120.0,
                 "effective_timeout_seconds": 19.875,
                 "remaining_seconds_at_start": 19.875,
                 "detection": {"clock": "time.monotonic",
                               "detection_latency_ms": 16.0},
             }},
        ],
    }

    summary = _result_summary(result)

    entries = summary.get("entries")
    assert entries, f"历史摘要缺少 entries: {summary}"
    cut = entries[1]
    assert cut["candidate_index"] == 2
    assert cut["status"] == "timeout"
    assert cut["deadline"]["expired"] is True
    assert cut["deadline"]["phase"] == "candidate_run"
    assert cut["deadline"]["detection"]["detection_latency_ms"] == 16.0
    budget = summary.get("budget") or {}
    assert budget.get("max_seconds") == 20.0
    assert budget.get("elapsed_seconds") == 20.266
    assert budget["deadline"]["deadline_reached"] is True
