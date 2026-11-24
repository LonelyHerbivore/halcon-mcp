"""Ticket #8：取消信号、连接/实验归属与可测时延上限。

为什么单独一层：

- 控制器只认 ``is_set()`` 的取消对象（``RuntimeController._read_line_with_timeout``
  与 ``sweep.run_sweep`` 都是这样读的），而 MCP 的取消事件是 **anyio.Event**，
  在事件循环线程置位、在 Worker 轮询线程读取。``CancellationSignal`` 把两者桥
  接起来，并记住**第一次**中断来源，供回执区分主动取消与断连。
- 「这个实验属于哪个连接」不能靠猜：Runtime MCP 一个进程只服务一个 stdio 连接，
  但同一连接内可能先后发起多次实验。``ExperimentRegistry`` 把归属、状态、中断
  原因与证据目录落盘，断连时只清理**本连接**的记录。

时延上限（本票的保守可测值，见 ``docs/runtime-mcp-interface.md`` §5.1）：

- 取消检测：Worker 轮询间隔 ``CANCEL_DETECTION_MAX_MS``；
- 断连检测：stdio 读到 EOF 后到开始清理 ``DISCONNECT_DETECTION_MAX_SECONDS``；
- 清理：``RuntimeController.close()`` 关 stdin 等待 + 强制结束进程树
  ``CLEANUP_MAX_SECONDS``。
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

# -- 可测时延上限 -----------------------------------------------------------

CANCEL_DETECTION_MAX_MS = 250
"""取消置位到控制器下一轮检查的最长间隔（``_read_line_with_timeout`` 轮询）。"""

CLEANUP_MAX_SECONDS = 15.0
"""``close()`` 先关 stdin 等 5s，再强制结束整棵进程树并等待；总上限留足余量。"""

DISCONNECT_DETECTION_MAX_SECONDS = 5.0
"""stdio EOF 到清理开始的上限：EOF 即断连，处理必须在一次调度内完成。"""

DISCONNECT_DETECT_POLL_SECONDS = 0.1
"""断连监听线程的事件循环存活轮询间隔（``DISCONNECT_DETECTION_MAX_SECONDS``
= 该间隔 + 一次清理启动，留足余量）。"""

CLEANUP_MAX_SWEEP_SECONDS = 60.0
"""正在跑的 ``sweep_parameters`` 等编排被取消后，等待其写回证据的上限。

取值依据：单候选超时上限 600s 不适用（取消在轮询里命中，通常 < 1s），但
候选取消后还要写 sweep.json / 收尾，实测在秒级。这里给出一个远大于正常值、
又不会让调用方永久阻塞的上限；超时则回执明确写 ``reconciled=false``。"""

# -- 中断来源 ---------------------------------------------------------------

SOURCE_CLIENT_CANCEL = "client_cancel"
SOURCE_DISCONNECT = "disconnect"


class _EventLike(Protocol):
    def is_set(self) -> bool:
        ...


class _NoPeerCtx:
    """工具在 MCP 请求之外被直接调用（CLI / 单测）时的上下文替身。"""


NO_CONTEXT: Any = _NoPeerCtx()


def peer_cancel_event_by_session(session: Any) -> _EventLike | None:
    """按 **session 对象**取「对端取消」事件。

    MCP 服务端的同步工具在线程池里执行，线程池里的 ``Context`` 没有
    ``request_context``；但同一个连接的所有请求共享同一个 session。因此
    server 在装配时经 ``Context`` 拿到 session（此时仍在请求作用域内），之后
    工具在线程池里按 session 取事件——同一个 session 上的并发请求都复用
    session 级取消事件，服务端的语义本来就是「连接级取消」。
    """
    for owner in (session, getattr(session, "_request_outbound", None)):
        candidate = getattr(owner, "cancel_requested", None)
        if candidate is not None and callable(getattr(candidate, "is_set", None)):
            return cast(_EventLike, candidate)
    return None


def remember_session(ctx: Any) -> Any:
    """在 HTTP/会话作用域内缓存 ``ctx.request_context.session``（取不到返回 None）。

    服务端在 ``MCPServer._mcp_server`` 的调用包装器里执行，那里 ``Context`` 仍
    携带请求上下文；把 session 记下来，线程池里的工具才能继续观察取消。
    """
    try:
        return getattr(ctx.request_context, "session", None)
    except (ValueError, AttributeError):
        return None


def peer_cancel_event(ctx: Any) -> _EventLike | None:
    """从 MCP 请求上下文中取出「对端取消」事件；取不到时返回 ``None``。

    SDK 把 ``notifications/cancelled`` 应用在请求级 ``DispatchContext`` 上，
    而 ``Context.request_context`` 只暴露 session 与请求元数据——事件挂在
    session 内部的请求通道上。这里做**结构化探测**（``hasattr``）而不是依赖
    具体类名：SDK 升级换了内部类型时，取不到就退化为「只响应本连接的断连与
    显式取消」，不会让整个工具调用炸掉。
    """
    try:
        request_context = getattr(ctx, "request_context", None)
    except ValueError:  # SDK 的 Context 在请求之外访问时抛错
        return None
    if request_context is None:
        return None
    return peer_cancel_event_by_session(getattr(request_context, "session", None))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _log_ownership_error(path: Path, exc: BaseException) -> None:
    """落盘失败写 stderr：stdout 是 MCP 纯协议，诊断信息只能走这里。"""
    import sys

    print(
        f"[halcon-runtime] 归属表写入失败 {path}: {type(exc).__name__}: {exc}",
        file=sys.stderr,
        flush=True,
    )


class CancellationSignal:
    """线程安全的取消信号：本进程置位 + 镜像 MCP 的对端取消事件。

    读取方（Worker 轮询线程）只调 ``is_set()``；``snapshot()`` 给回执用，
    说明**是谁**、**为什么**取消。第一次置位的来源被保留：断连清理与用户取消
    可能同时发生，回执不能因此改口。
    """

    def __init__(self, *, peer_event: _EventLike | None = None) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._peer = peer_event
        self._source: str | None = None
        self._reason: str | None = None
        # 置位时回调（例如唤醒阻塞等待）。放类里而不是每次 bind 挂属性，
        # 让信号的公开面保持「置位 + 查询」两件事。
        self._on_set: Callable[[str], None] | None = None

    def attach_peer(self, peer_event: _EventLike | None) -> None:
        """绑定 MCP 请求级的对端取消事件（``notifications/cancelled``）。"""
        self._peer = peer_event

    def on_set(self, callback: Callable[[str], None] | None) -> None:
        """注册置位回调；参数是本次来源（用于唤醒阻塞/取消网络等待）。"""
        self._on_set = callback

    def set(self, *, source: str = SOURCE_CLIENT_CANCEL, reason: str | None = None) -> None:
        """置位取消；``source`` 默认按调用方主动取消记。

        保持 ``threading.Event.set()`` 式的无参调用习惯：控制器、测试替身与
        后续 #9 的截止逻辑都可以直接 ``set()``，来源需要区分时再显式传。
        """
        with self._lock:
            first = self._source is None
            if first:
                self._source = source
                self._reason = reason
            callback = self._on_set
        self._event.set()
        if first and callback is not None:
            with contextlib.suppress(Exception):  # 回调失败不得影响取消本身
                callback(source)

    def is_set(self) -> bool:
        if self._event.is_set():
            return True
        peer = self._peer
        if peer is not None and peer.is_set():
            # 对端（MCP 客户端）取消：对外来源就是主动取消，walk 走的也是同一个
            # ``client_cancel``，对外 ``stop.kind`` 不得出现第二个取值。
            self.set(
                source=SOURCE_CLIENT_CANCEL,
                reason="MCP 客户端发送了 notifications/cancelled",
            )
            return True
        return False

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            source = self._source
            reason = self._reason
        return {"cancelled": source is not None, "source": source, "reason": reason}


class PeerCancellationWatch:
    """请求作用域 → 线程池的取消事件桥（Ticket #8）。

    实测（MCP SDK 2.3.0）：同步工具在线程池里执行时，注入的 ``Context`` 拿不到
    ``request_context``；每个请求的 session 与新请求对象都要在**线程池之外**
    才能取到。因此分两次绑：

    - ``bind(channel, session)``：SDK 在调用线程上运行工具参数的解析器，那里能
      拿到请求上下文。此刻工具体还没开始，事件先挂在 ``channel.pending``；
    - ``tracking(channel, signal)``：工具体登记本线程正在执行的实验，把
      ``pending`` 接到该实验上；之后到达的取消（宿主再次调用解析器）直接置位。

    **按线程隔离**：请求在线程池线程里串行执行，迟到的取消属于该线程上一个
    请求，不能被另一个线程上的新实验认领。
    """

    @staticmethod
    def bind(channel: WatchChannel, session: Any) -> bool:
        event = peer_cancel_event_by_session(session)
        if event is None:
            return False
        local = _slot(channel)
        with channel.lock:
            channel.session = session
            local.pending = event
            active = local.active
            if active is not None:
                local.pending = None
                active.attach_peer(event)
        return True

    @staticmethod
    @contextlib.contextmanager
    def tracking(channel: WatchChannel, signal: CancellationSignal) -> Iterator[None]:
        """登记在途实验；退出时清空（迟到取消属于已结束的请求，不再生效）。"""
        local = _slot(channel)
        with channel.lock:
            local.active = signal
            pending = local.pending
            local.pending = None
        if pending is not None:
            signal.attach_peer(pending)
        try:
            yield
        finally:
            with channel.lock:
                local.active = None
                local.pending = None


class WatchChannel:
    """每个工具包装器一个槽；线程隔离落在 ``per_thread`` 上。

    同一连接的所有请求共用一个包装器，但一个线程同时只处理一个请求——所以
    「在途实验」与「迟到事件」必须按线程分开记。
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.session: Any = None
        self.per_thread: dict[int, _ThreadSlot] = {}


class _ThreadSlot:
    def __init__(self) -> None:
        self.active: CancellationSignal | None = None
        self.pending: Any = None


def _slot(channel: WatchChannel) -> _ThreadSlot:
    key = threading.get_ident()
    slot = channel.per_thread.get(key)
    if slot is None:
        slot = channel.per_thread[key] = _ThreadSlot()
    return slot


def new_connection_id() -> str:
    return f"conn_{uuid.uuid4().hex[:12]}"


def new_service_kennung() -> str:
    """本进程内 Runtime MCP 服务的身份（每个 server 实例一个）。

    同一台机器上可能有多个 Runtime MCP 服务实例；归属表里带上它，才能分辨
    「哪个服务、哪个连接」发起的实验，以及清理时应看哪棵 Worker 进程树。
    """
    return f"svc_{uuid.uuid4().hex[:12]}"


@dataclass
class ExperimentRecord:
    """一个实验（sweep / compare / 单次运行）的归属与终态。"""

    connection_id: str
    experiment_id: str
    kind: str
    label: str = ""
    evidence_dir: str | None = None
    status: str = "running"
    started_at: str = field(default_factory=_now)
    finished_at: str | None = None
    stop: dict[str, Any] | None = None
    # 运行期可观测字段：Worker PID 让调用方核对「整棵进程树确实退出」；
    # cleanup 记录清理是否开始、是否确认进程树停止。
    worker_pid: int | None = None
    worker_epoch: str | None = None
    run_id: str | None = None
    cleanup: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    """执行终态摘要（run_id / status / 证据目录）：中断后仍能回指已取得的结果。"""
    failure: dict[str, Any] | None = None
    """失败明细（可选）。来源是真实异常的类型与消息，或工具回执里已有的结构化
    ``failure``；取消/断连与异常同时发生时，``stop`` 记中断来源、这里记异常来源。"""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExperimentRegistry:
    """连接 → 实验的归属表；可选落盘，供断连后复查清理范围。

    写入用「临时文件 + ``os.replace``」：断连清理可能发生在进程即将退出时，
    半截 JSON 会让下次启动读不回来。读取失败按空表处理（归属信息是诊断材料，
    不是执行前置条件）。
    """

    def __init__(self, *, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = Path(path) if path is not None else None
        self._records: dict[str, ExperimentRecord] = {}
        # 最近一次落盘失败（``None`` 表示成功）。调用方据此判断「历史是否真的
        # 保存在磁盘上」，而不是只看回执里的终态。
        self.last_write_error: str | None = None
        self._load()

    # -- 读取 --------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """归属表落盘位置；``None`` 表示只存内存（不落盘）。

        断连后复查历史要读的就是这个文件，调用方需要拿到它才能离线核对。
        """
        return self._path

    def active(self, connection_id: str) -> list[ExperimentRecord]:
        with self._lock:
            return [
                record
                for record in self._records.values()
                if record.connection_id == connection_id and record.status == "running"
            ]

    def get(self, experiment_id: str) -> ExperimentRecord | None:
        with self._lock:
            return self._records.get(experiment_id)

    def all(self) -> list[ExperimentRecord]:
        with self._lock:
            return list(self._records.values())

    # -- 写入 --------------------------------------------------------------

    def begin(
        self,
        *,
        connection_id: str,
        experiment_id: str,
        kind: str,
        label: str = "",
        evidence_dir: str | None = None,
    ) -> ExperimentRecord:
        record = ExperimentRecord(
            connection_id=connection_id,
            experiment_id=experiment_id,
            kind=kind,
            label=label,
            evidence_dir=evidence_dir,
        )
        with self._lock:
            self._records[experiment_id] = record
        self._flush()
        return record

    def finish(
        self,
        experiment_id: str,
        *,
        status: str,
        stop: dict[str, Any] | None = None,
    ) -> ExperimentRecord | None:
        with self._lock:
            record = self._records.get(experiment_id)
            if record is None:
                return None
            record.status = status
            record.stop = stop
            record.finished_at = _now()
        self._flush()
        return record

    def update(self, experiment_id: str, **fields: Any) -> ExperimentRecord | None:
        """就地更新运行期字段（Worker PID / run_id / cleanup）。

        只接受 ``ExperimentRecord`` 已有的字段名：这些字段是给调用方核对用的，
        写错名字说明代码有 bug，应当立刻炸出来而不是被静默吞掉。
        """
        known = set(ExperimentRecord.__dataclass_fields__)
        unknown = sorted(set(fields) - known)
        if unknown:
            raise KeyError(f"未知的实验记录字段: {unknown}")
        with self._lock:
            record = self._records.get(experiment_id)
            if record is None:
                return None
            for name, value in fields.items():
                setattr(record, name, value)
        self._flush()
        return record

    def merge_cleanup(self, experiment_id: str, **fields: Any) -> ExperimentRecord | None:
        """合并写 ``cleanup`` 块。

        ``started`` 一旦为真就不再被后续合并覆盖掉：``begin`` 阶段可能只写了
        ``started``，而结束时只写 ``finished`` —— 两份证据都是真的，必须都在。
        """
        with self._lock:
            record = self._records.get(experiment_id)
            if record is None:
                return None
            merged = dict(record.cleanup or {})
            merged.update(fields)
            if merged.get("started_at") is None and fields.get("finished"):
                merged.setdefault("started", True)
            record.cleanup = merged
        self._flush()
        return record

    def mark_disconnected(self, connection_id: str) -> list[ExperimentRecord]:
        """把本连接仍在运行的实验标为 disconnected，并返回被标记的记录。

        只动 ``connection_id`` 匹配的记录：别的连接的实验必须原样保留
        （Issue #8 AC3「核对资源归属及清理范围」）。``cleaning`` 态说明取消已经
        发起、清理正在进行，它的终态由取消线程写回，这里不覆盖。
        """
        marked: list[ExperimentRecord] = []
        with self._lock:
            for record in self._records.values():
                if record.connection_id != connection_id or record.status != "running":
                    continue
                record.status = "disconnected"
                record.stop = {
                    "kind": "disconnect",
                    "reason": "MCP 客户端连接已断开",
                }
                record.finished_at = _now()
                marked.append(record)
        if marked:
            self._flush()
        return marked

    # -- 持久化 ------------------------------------------------------------

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        records = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(records, dict):
            return
        for key, raw in records.items():
            if not isinstance(raw, dict):
                continue
            try:
                self._records[str(key)] = ExperimentRecord(
                    connection_id=str(raw.get("connection_id") or ""),
                    experiment_id=str(raw.get("experiment_id") or key),
                    kind=str(raw.get("kind") or ""),
                    label=str(raw.get("label") or ""),
                    evidence_dir=raw.get("evidence_dir"),
                    status=str(raw.get("status") or "running"),
                    started_at=str(raw.get("started_at") or _now()),
                    finished_at=raw.get("finished_at"),
                    stop=raw.get("stop") if isinstance(raw.get("stop"), dict) else None,
                    worker_pid=raw.get("worker_pid") if isinstance(raw.get("worker_pid"), int) else None,
                    worker_epoch=raw.get("worker_epoch") if isinstance(raw.get("worker_epoch"), str) else None,
                    run_id=raw.get("run_id") if isinstance(raw.get("run_id"), str) else None,
                    cleanup=raw.get("cleanup") if isinstance(raw.get("cleanup"), dict) else None,
                    result=raw.get("result") if isinstance(raw.get("result"), dict) else None,
                    # 旧归属文件没有这个键：缺失按 None 读回，其余字段不受影响。
                    failure=raw.get("failure") if isinstance(raw.get("failure"), dict) else None,
                )
            except Exception:  # 单条坏记录不拖垮整表
                continue

    def _flush(self) -> None:
        """把本实例的记录**合并**写回文件。

        同一份归属表可能被多个进程/实例同时持有（父进程预置记录、服务端登记
        实验）。整表覆盖会让后写者抹掉先写者的记录，所以写前先读回磁盘上不属于
        本实例的记忆条目并原样保留；本实例认识的 key 以内存为准。
        """
        if self._path is None:
            return
        # snapshot → merge → replace → last_write_error 必须是**一个**临界区：
        # 中途放锁会让线程 A 拿着旧快照，在线程 B 写入新终态后又把旧值 replace
        # 回去，终态被静默回退。落盘量很小（每条记录是一个 dict），持锁完成可以
        # 接受；跨进程竞争不在此锁范围内，也不在本票的正式需求里。
        with self._lock:
            path = self._path
            mine = {key: record.as_dict() for key, record in self._records.items()}
            merged = dict(mine)
            try:
                if path.is_file():
                    on_disk = json.loads(path.read_text(encoding="utf-8"))
                    stored = on_disk.get("records") if isinstance(on_disk, dict) else None
                    if isinstance(stored, dict):
                        for key, raw in stored.items():
                            merged.setdefault(str(key), raw)
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "schema_version": 1,
                    "updated_at": _now(),
                    "records": merged,
                }
                # 每个写手用自己的临时文件：取消线程与请求线程可能同时落盘，共用
                # 一个 ``.tmp`` 会让一方读到另一方正在写的半截内容。
                temp = path.with_suffix(
                    path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp"
                )
                try:
                    temp.write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                        newline="\n",
                    )
                    os.replace(temp, path)
                finally:
                    with contextlib.suppress(OSError):
                        if temp.exists():
                            temp.unlink()
                self.last_write_error = None
            except (OSError, json.JSONDecodeError) as exc:
                # 归属表是诊断材料：写不进去不影响已经完成的执行与证据，但**必须
                # 可观察**——回执不能声称「已保存历史」而磁盘上其实没写成功。
                self.last_write_error = f"{type(exc).__name__}: {exc}"
                _log_ownership_error(path, exc)


__all__ = [
    "CANCEL_DETECTION_MAX_MS",
    "CLEANUP_MAX_SECONDS",
    "DISCONNECT_DETECTION_MAX_SECONDS",
    "SOURCE_CLIENT_CANCEL",
    "SOURCE_DISCONNECT",
    "CancellationSignal",
    "ExperimentRecord",
    "ExperimentRegistry",
    "NO_CONTEXT",
    "PeerCancellationWatch",
    "WatchChannel",
    "new_connection_id",
    "peer_cancel_event_by_session",
    "remember_session",
    "peer_cancel_event",
]
