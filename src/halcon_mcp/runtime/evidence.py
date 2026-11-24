"""Ticket #10：证据保留与磁盘不足处理（ADR-0006「本地证据保留与磁盘空间」）。

本模块**不导入** ``halcon``：它只处理路径、空间、所有权与清理计划，因此可在
知识 MCP 依赖环境里做纯逻辑单测，也可被 Runtime MCP / CLI 共用。

四条边界（ADR-0006 + 票据 #10 验收）：

1. **默认保留**。实验记录、代码、结果图与原始会话留在项目目录，只有用户
   显式发起清理才删除；本模块不提供任何自动过期。
2. **空间不足拒绝新增**。检查发生在实验启动前与每个候选/大证据写入前；
   余量低于阈值时给出结构化错误，既有证据保持可读。
3. **所有权保护**。正在写入的记录由 ``owner.json`` 标记；无法证明已结束时
   一律保守拒绝清理，绝不因为「看起来旧」就删。
4. **清理只作用于显式选中的证据**。预览与确认必须绑定同一范围（指纹），
   删除前重验所有权与指纹，拒绝根目录、越界与重解析点。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

# 默认阈值：一次 sweep 的证据通常只有 MB 级（实测 M12 验收证据 < 1 MB/次），
# 256 MiB 足以容纳数十次实验，同时给 HALCON 自身的临时文件留出余量。取字节
# 而非百分比，是因为「还剩 14 GB / 107 GB」在小盘上会让百分比阈值失效。
DEFAULT_MIN_FREE_BYTES = 256 * 1024 * 1024

MIN_FREE_ENV = "HALCON_MCP_MIN_FREE_BYTES"

# 结构化错误 kind（工具层 ``code`` 与之同值）。
ERROR_DISK_SPACE = "disk_space_insufficient"
ERROR_DISK_UNKNOWN = "disk_space_unknown"

# 所有权状态：写入中（active）/ 正常收尾（settled）/ 预检终态（rejected、failed）。
# 预检终态已经保证不会再追加材料，因此当前 Runtime 进程仍存活也可回收。
OWNER_ACTIVE = "active"
OWNER_SETTLED = "settled"
OWNER_REJECTED = "rejected"
OWNER_FAILED = "failed"
OWNER_FILE = "owner.json"


@dataclass(frozen=True)
class EvidencePolicy:
    """空间阈值策略。

    ``note`` 只在配置被拒绝时出现（例如环境变量不是正整数），用于向调用方
    解释「为什么用的是默认值」——静默退回默认值会让配置错误无法被发现。
    """

    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"min_free_bytes": self.min_free_bytes}
        if self.note:
            payload["note"] = self.note
        return payload


def policy_from_env(environ: Mapping[str, str] | None = None) -> EvidencePolicy:
    """从环境变量读取阈值；非法值退回默认值并记录原因。"""
    source = os.environ if environ is None else environ
    raw = str(source.get(MIN_FREE_ENV, "")).strip()
    if not raw:
        return EvidencePolicy()
    try:
        value = int(raw)
    except ValueError:
        return EvidencePolicy(
            note=f"{MIN_FREE_ENV}={raw!r} 不是整数，已退回默认 {DEFAULT_MIN_FREE_BYTES} 字节"
        )
    if value < 0:
        return EvidencePolicy(
            note=f"{MIN_FREE_ENV}={value} 为负数，已退回默认 {DEFAULT_MIN_FREE_BYTES} 字节"
        )
    return EvidencePolicy(min_free_bytes=value)


def with_min_free_bytes(policy: EvidencePolicy, value: int | None) -> EvidencePolicy:
    """用显式参数覆盖阈值（CLI ``--min-free-bytes``）；``None`` 表示不覆盖。"""
    if value is None:
        return policy
    if value < 0:
        return replace(
            policy,
            note=f"min_free_bytes={value} 为负数，已忽略并使用 {policy.min_free_bytes} 字节",
        )
    return replace(policy, min_free_bytes=int(value))


def resolve_policy(min_free_bytes: int | None = None) -> EvidencePolicy:
    """空间策略的唯一解析入口：显式参数优先，其次环境变量，最后默认 256 MiB。

    CLI、sweep、工具层都走这里，避免三处各写一遍同样的两级覆盖。
    """
    return with_min_free_bytes(policy_from_env(), min_free_bytes)


def existing_ancestor(path: Path) -> Path:
    """最近的已存在祖先：证据目录往往尚未创建，``disk_usage`` 需要真实路径。"""
    candidate = Path(os.path.abspath(path))
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    return candidate


def check_space(path: Path, policy: EvidencePolicy) -> dict[str, Any] | None:
    """检查 ``path`` 所在卷的余量；满足阈值返回 ``None``，否则返回结构化错误。

    无法取得余量时**保守拒绝**（``disk_space_unknown``）：宁可让调用方看到
    「无法确认」并处理存储，也不在不确定的情况下继续写证据。
    """
    target = existing_ancestor(Path(path))
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        return {
            "ok": False,
            "code": ERROR_DISK_UNKNOWN,
            "kind": ERROR_DISK_UNKNOWN,
            "message": f"无法确认磁盘余量: {target}（{type(exc).__name__}: {exc}）",
            "path": str(target),
            "min_free_bytes": policy.min_free_bytes,
            "recovery": (
                "确认该路径所在卷可访问（网络盘/可移动盘可能暂时离线）；"
                "阈值同样只能按入口调整（MCP 用 HALCON_MCP_MIN_FREE_BYTES，"
                "CLI 用 runtime evidence status --min-free-bytes）"
            ),
        }
    if usage.free >= policy.min_free_bytes:
        return None
    return {
        "ok": False,
        "code": ERROR_DISK_SPACE,
        "kind": ERROR_DISK_SPACE,
        "message": (
            f"磁盘余量不足：{target} 只剩 {usage.free} 字节，"
            f"低于阈值 {policy.min_free_bytes} 字节；已拒绝新增实验"
        ),
        "path": str(target),
        "free_bytes": int(usage.free),
        "min_free_bytes": policy.min_free_bytes,
        "total_bytes": int(usage.total),
        "recovery": (
            "清理不再需要的证据（halcon-mcp runtime evidence clean，先预览再确认）；"
            "调整阈值随入口而定：MCP 实验只能设置环境变量 HALCON_MCP_MIN_FREE_BYTES "
            "并重启服务，CLI 的 --min-free-bytes 只作用于 runtime evidence status；"
            "既有证据保持可读"
        ),
    }


# ---------------------------------------------------------------------------
# 所有权记录
# ---------------------------------------------------------------------------


def pid_state(pid: int) -> str:
    """判断 PID 状态：``alive`` / ``dead`` / ``unknown``。

    不能用 ``os.kill(pid, 0)``（Windows 上 CPython 会真的结束目标进程）。
    ``OpenProcess`` 成功后再用同步句柄确认：signaled 即「已退出」，否则存活；
    ``ERROR_INVALID_PARAMETER(87)`` 是「不存在」，其余（如 ``ERROR_ACCESS_DENIED``）
    一律未知。存活与否的判据必须能证明「已退出」，否则 settles 的证据永远无法
    被用户清理。
    PID 复用无法排除，因此「存活」只用于**保守拒绝**，不用来证明结束。
    """
    if pid <= 0:
        return "unknown"
    if os.name != "nt":  # pragma: no cover - 项目仅发行 Windows
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "dead"
        except OSError:
            return "unknown"
        return "alive"
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须同时申请 SYNCHRONIZE：已退出但句柄尚未释放的进程，
        # OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) 仍会成功（典型是父进程
        # 未 wait 的子进程），只看「句柄能开」会把它误判成 alive。持有同步句柄
        # 再等 0 毫秒即可确定它已经 signaled（即已退出）。
        handle = kernel32.OpenProcess(0x1000 | 0x0010_0000, False, int(pid))
        if handle:
            try:
                return "dead" if kernel32.WaitForSingleObject(handle, 0) == 0 else "alive"
            finally:
                kernel32.CloseHandle(handle)
        return "dead" if ctypes.get_last_error() == 87 else "unknown"
    except Exception:  # pragma: no cover - ctypes 不可用
        return "unknown"


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def mark_active(
    directory: Path, *, run_id: str | None = None, worker_pid: int | None = None,
    worker_pending: bool = False,
) -> dict[str, Any]:
    """在记录目录写 ``owner.json``，声明本进程正在写入。

    ``pid`` 是记录写入者（Runtime 服务/CLI 进程），``worker_pid`` 是执行该记录的
    HALCON Worker 进程。两者都要记：写入结束后 Worker 仍可能持有对象引用，
    此时证据必须保持可读（协调者核验要求）。

    写失败**不抛出**：所有权标记是清理保护，不是运行前提；调用方拿到
    ``written=false`` 后继续执行，清理侧会因为「owner 未知」保守拒绝。
    """
    payload: dict[str, Any] = {
        "schema_version": 1,
        "state": OWNER_ACTIVE,
        "pid": os.getpid(),
        "worker_pid": worker_pid,
        "run_id": run_id,
        "host": os.environ.get("COMPUTERNAME") or "",
        "started_at": _now_iso(),
        "settled_at": None,
    }
    if worker_pending:
        payload["worker_pending"] = True
    try:
        Path(directory).mkdir(parents=True, exist_ok=True)
        _write_json_atomic(Path(directory) / OWNER_FILE, payload)
    except OSError as exc:
        return {"written": False, "error": f"{type(exc).__name__}: {exc}", "owner": payload}
    return {"written": True, "owner": payload}


def mark_settled(
    directory: Path, *, worker_pid: int | None = None, terminal: bool = False
) -> dict[str, Any]:
    """把所有权标记改为 ``settled``。

    ``terminal=True`` 用于验证证据：``run.json`` 已完整写出且后续不会追加材料，
    即使创建它的 Runtime 进程仍存活也可直接回收。默认值保持 sweep/旧调用的
    保守语义，仍由 :func:`owner_verdict` 核对写入者与 Worker 的存活证据。
    """
    changes: dict[str, Any] = {"state": OWNER_SETTLED, "settled_at": _now_iso()}
    if terminal:
        changes["terminal"] = "settled"
    return _update_owner(directory, changes, worker_pid=worker_pid)


def mark_rejected(
    directory: Path, *, failure: Mapping[str, Any] | None = None,
    worker_pid: int | None = None, worker_started: bool | None = None,
) -> dict[str, Any]:
    """记录预检失败终态，保留结构化错误并让目录可由清理侧回收。

    ``validate`` 在启动 Worker 前拒绝请求时，目录不会再追加任何材料；使用独立的
    ``rejected`` 状态避免把它伪装成正常成功，也避免留下 ``active`` 所有者阻塞清理。
    """
    changes: dict[str, Any] = {
        "state": OWNER_REJECTED,
        "settled_at": _now_iso(),
        "terminal": "rejected",
    }
    if worker_started is False:
        changes["worker_pending"] = False
    if failure is not None:
        changes["failure"] = dict(failure)
    return _update_owner(directory, changes, worker_pid=worker_pid)


def mark_failed(
    directory: Path, *, failure: Mapping[str, Any] | None = None,
    worker_pid: int | None = None,
) -> dict[str, Any]:
    """记录已知失败终态；与 ``rejected`` 一样可被清理侧识别。"""
    changes: dict[str, Any] = {
        "state": OWNER_FAILED,
        "settled_at": _now_iso(),
        "terminal": "failed",
    }
    if failure is not None:
        changes["failure"] = dict(failure)
    return _update_owner(directory, changes, worker_pid=worker_pid)


def mark_run_finished(
    directory: Path, *, worker_pid: int | None = None, worker_started: bool | None = None
) -> dict[str, Any]:
    """补记 Worker 身份并保持当前所有权状态，允许在派发前登记。

    Worker 或写入者仍可能使用证据，只有明确终态才解除保护；最终 run.json
    写失败时也保留已登记身份，更新失败则保留原有 worker_pending 未知状态。
    """
    changes = {"worker_pending": False} if worker_started is False else {}
    return _update_owner(directory, changes, worker_pid=worker_pid)


def _update_owner(
    directory: Path, changes: Mapping[str, Any], *, worker_pid: int | None
) -> dict[str, Any]:
    path = Path(directory) / OWNER_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("owner.json 不是对象")
    except (OSError, ValueError) as exc:
        # 读不到旧记录时不能假装「写成功」；但这次已知的 Worker 身份要如实回报，
        # 让调用方知道保护信息**没有**落盘（清理侧会按 owner 未知保守拒绝）。
        payload = {"written": False, "error": f"{type(exc).__name__}: {exc}"}
        if worker_pid is not None:
            payload["worker_pid"] = worker_pid
        return payload
    payload.update(changes)
    if worker_pid is not None:
        payload["worker_pid"] = worker_pid
        payload["worker_pending"] = False
    try:
        _write_json_atomic(path, payload)
    except OSError as exc:
        return {"written": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"written": True, "owner": payload}


def _pid_verdict(raw: Any, *, missing: str) -> str:
    """所有权记录里一个 PID 字段的结论：``clear`` / ``alive`` / ``unknown``。

    只有「探测到已退出」才是 ``clear``。PID 复用无法排除（活着的可能是别的
    进程），因此 ``alive`` 只用于保守拒绝；合法但越界的 PID 与探测失败都算
    ``unknown``——无法证明它已退出。
    """
    if raw is None or raw == "":
        return missing
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return "unknown"
    if pid <= 0 or pid > 0xFFFFFFFF:
        return "unknown"
    state = pid_state(pid)
    if state == "alive":
        return "alive"
    if state == "dead":
        return "clear"
    return "unknown"


def writer_verdict(owner: Mapping[str, Any]) -> str:
    """记录写入者进程是否仍持有该目录：``clear`` / ``alive`` / ``unknown``。

    与 :func:`worker_verdict` 分开：``owner.pid`` 是写入者（Runtime 服务/CLI），
    ``worker_pid`` 是执行 Worker。两者都可能还在用这份证据——写入者可能仍在
    同一次会话里追加产物，Worker 手里有对象引用。
    """
    # 没有写入者身份就无法证明它已退出（老记录/手工改动），按未知处理。
    return _pid_verdict(owner.get("pid"), missing="unknown")


def worker_verdict(owner: Mapping[str, Any]) -> str:
    """写入已结束的记录，其 Worker 是否还会阻止清理：``clear`` / ``alive`` / ``unknown``。

    Worker 进程持有对象引用（``inspect_runtime`` / 视口 / 几何抽取都读它），
    因此「写完了」不足以证明可以删。空 ``worker_pid`` 视为没有 Worker 依赖
    （例如纯落盘的 compare）；非法值与探测失败一律按 ``unknown`` 保守处理。
    """
    if owner.get("worker_pending"):
        return "unknown"
    return _pid_verdict(owner.get("worker_pid"), missing="clear")


def worker_pid_from(record: Mapping[str, Any]) -> int | None:
    """从运行结果里取真实执行过的 Worker PID（``worker.pid`` 或 ``lifetime.worker_pid``）。

    同一套取值在 controller 与 sweep 都要用：写入完成后据此核对对象引用是否
    仍存活。非法值一律当「没有 Worker」。
    """
    for holder, key in (
        (record.get("worker") or {}, "pid"),
        (record.get("lifetime") or {}, "worker_pid"),
    ):
        value = holder.get(key) if isinstance(holder, Mapping) else None
        if isinstance(value, int) and value > 0:
            return value
    return None


def read_owner(directory: Path) -> dict[str, Any] | None:
    """读 ``owner.json``；不存在或不可解析时返回 ``None``（调用方按未知处理）。"""
    path = Path(directory) / OWNER_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def owner_verdict(owner: Mapping[str, Any] | None, *, force_stale: bool) -> tuple[str, str]:
    """把所有权记录判成 ``(state, reason)``：``cleanable`` 之外一律不可删。

    判定顺序刻意保守：

    1. 无记录 / 状态不可识别 → ``owner_unknown``；
    2. ``active`` 且 Worker 仍存活 → ``owner_worker_alive``（对象引用还在；
       ``force_stale`` 不解除）；
    3. ``active`` 且写入者 PID 存活 → ``owner_active``；
    4. ``active`` 且 PID 已死 → 需显式 ``force_stale`` 才可删（``owner_stale``）；
    5. ``settled`` 且写入者仍存活 → ``owner_writer_alive``（同一次会话仍在
       追加产物/读取证据；``force_stale`` 不解除）；
    6. ``settled`` 且 Worker 仍存活 → ``owner_worker_alive``（对象引用还在，
       ``force_stale`` 也不解除：它只解已证明结束的陈旧标记）；
    7. ``settled`` 且任一 PID 状态未知 → ``owner_unknown``；
    8. ``settled`` 且写入者与 Worker 都已退出 → ``cleanable``（**不需要**
       ``force_stale``：它只用于 ``active`` 已证明死亡的残留）；验证目录额外使用
       ``terminal=settled`` 标记，run.json 写完后直接可回收；
    9. ``rejected`` / ``failed`` 已写入终态 → ``cleanable``（预检保证不会再追加材料，
       即使创建它的 Runtime 进程仍存活也不阻塞回收）。

    写入者身份缺失（老记录没有 ``pid``）按未知处理：无法证明它已退出；预检终态除外，
    因为终态本身证明后续不会再写入。
    """
    if not owner:
        return "refused", "owner_unknown"
    state = str(owner.get("state") or "")
    if state in (OWNER_REJECTED, OWNER_FAILED):
        return "cleanable", f"owner_{state}"
    if state == OWNER_SETTLED:
        # 验证证据写入已完成且验证 Worker 独占回收；terminal 标记证明后续
        # 不会再追加材料，和仍可持有对象的普通 settled 运行记录语义不同。
        if owner.get("terminal") == "settled":
            return "cleanable", "owner_settled"
        writers = writer_verdict(owner)
        if writers == "alive":
            return "refused", "owner_writer_alive"
        workers = worker_verdict(owner)
        if workers == "alive":
            return "refused", "owner_worker_alive"
        if writers == "unknown" or workers == "unknown":
            return "refused", "owner_unknown"
        return "cleanable", "owner_settled"
    if state != OWNER_ACTIVE:
        return "refused", "owner_unknown"
    # 持有者状态同样要核对 Worker：写完了但对象引用还在，就不能删。
    workers = worker_verdict(owner)
    if workers == "alive":
        return "refused", "owner_worker_alive"
    writers = writer_verdict(owner)
    if writers == "alive":
        return "refused", "owner_active"
    if writers == "unknown" or workers == "unknown":
        return "refused", "owner_unknown"
    if force_stale:
        return "cleanable", "owner_stale_forced"
    return "refused", "owner_stale"


# ---------------------------------------------------------------------------
# 清理预览与执行
# ---------------------------------------------------------------------------


def is_reparse_point(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(info.st_mode)


def _content_digest(path: Path) -> str:
    """整文件流式 sha256（``hashlib.file_digest``，不把大文件读进内存）。

    采用全文件摘要：清理是用户显式操作，宁可多读一遍，也不要因为只采样首尾
    而漏掉「大文件中段同尺寸替换」这类确认范围脱节。
    """
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return ""


def directory_manifest(path: Path) -> list[dict[str, Any]]:
    """记录目录的**文件清单**：相对路径、字节数与内容哈希（按需）。

    ``owner.json`` 不计入（理由见 :func:`directory_stats`）。内容哈希只对大文件
    之外的产物计算：同名同尺寸替换是最容易骗过「文件数 + 总字节」的变更，
    必须能让指纹察觉。
    """
    manifest: list[dict[str, Any]] = []
    base = Path(path)
    for root, dirnames, filenames in os.walk(base, followlinks=False):
        for name in list(dirnames):
            if is_reparse_point(Path(root) / name):
                dirnames.remove(name)
        for name in filenames:
            if Path(root) == base and name == OWNER_FILE:
                continue
            child = Path(root) / name
            try:
                info = child.lstat()
            except OSError:
                continue
            item: dict[str, Any] = {
                "path": child.relative_to(base).as_posix(),
                "files": 1,
                "bytes": int(info.st_size),
            }
            item["digest"] = _content_digest(child)
            manifest.append(item)
    manifest.sort(key=lambda item: item["path"])
    return manifest


def directory_stats(
    path: Path, manifest: Iterable[Mapping[str, Any]] | None = None
) -> tuple[int, int]:
    """返回 ``(文件数, 总字节)``；符号链接按链接自身计，不跟随。

    ``owner.json`` **不计入**：它描述的是所有权，不是用户看到的证据材料。
    把它算进指纹会让「重新标记 active」伪装成范围变化，掩盖真正的所有权
    校验；所有权在执行前单独重验。
    """
    items = list(manifest) if manifest is not None else directory_manifest(path)
    return len(items), sum(int(item.get("bytes", 0)) for item in items)


def fingerprint(entries: Iterable[Mapping[str, Any]]) -> str:
    """预览范围指纹：绑定「路径 + 可删判定 + 每个文件的相对路径/字节数/内容摘要」。

    只计文件数与总字节时，同尺寸替换、改名、删一个再添一个都能保持指纹，
    确认范围就会与看到的材料脱节。清单逐文件入摘要。``deletable``、拒绝原因与
    持有者身份也入摘要：新实验接管目录（状态变化或换了写入者/Worker）同样让旧
    确认失效，确认范围始终等于**将被删除的那一份**。
    """
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: str(item.get("path"))):
        owner = entry.get("owner") or {}
        digest.update(str(entry.get("path")).encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(entry.get("files", 0)).encode("ascii"))
        digest.update(b"\0")
        digest.update(str(entry.get("bytes", 0)).encode("ascii"))
        digest.update(b"\0")
        digest.update(str(bool(entry.get("deletable"))).encode("ascii"))
        digest.update(b"\0")
        digest.update(str(entry.get("reason", "")).encode("utf-8"))
        digest.update(b"\0")
        # 持有者身份也入摘要：换了一个写入者/Worker 就是另一份「将被删除」的范围。
        for key in ("state", "pid", "worker_pid"):
            digest.update(str(owner.get(key)).encode("utf-8"))
            digest.update(b"\0")
        digest.update(b"\n")
        for item in entry.get("manifest") or ():
            digest.update(str(item.get("path")).encode("utf-8"))
            digest.update(b"\0")
            digest.update(str(item.get("bytes", 0)).encode("ascii"))
            digest.update(b"\0")
            digest.update(str(item.get("digest", "")).encode("ascii"))
            digest.update(b"\n")
    return digest.hexdigest()


def _entry_for(path: Path, *, force_stale: bool) -> dict[str, Any]:
    owner = read_owner(path)
    state, reason = owner_verdict(owner, force_stale=force_stale)
    manifest = directory_manifest(path)
    files, size = directory_stats(path, manifest)
    return {
        "path": str(path),
        "name": path.name,
        "state": state,
        "reason": reason,
        "deletable": state == "cleanable",
        "files": files,
        "bytes": size,
        # 清单用于把确认绑定到具体材料；预览输出只给摘要，不把逐文件细节倾倒给用户。
        "manifest": manifest,
        "owner": {
            "state": (owner or {}).get("state"),
            "pid": (owner or {}).get("pid"),
            "writer": writer_verdict(owner) if owner else None,
            "worker_pid": (owner or {}).get("worker_pid"),
            "worker": worker_verdict(owner) if owner else None,
            "run_id": (owner or {}).get("run_id"),
            "settled_at": (owner or {}).get("settled_at"),
        },
    }


def plan_cleanup(targets: Path | Iterable[Path], *, force_stale: bool = False) -> dict[str, Any]:
    """预览清理范围：逐条给出状态、原因、体积，**不删除任何东西**。"""
    items = [targets] if isinstance(targets, Path) else list(targets)
    entries = [_entry_for(Path(item), force_stale=force_stale) for item in items]
    cleanable = [entry for entry in entries if entry["deletable"]]
    return {
        "ok": True,
        "action": "preview",
        "entries": entries,
        "cleanable_count": len(cleanable),
        "refused_count": len(entries) - len(cleanable),
        "total_files": sum(entry["files"] for entry in cleanable),
        "total_bytes": sum(entry["bytes"] for entry in cleanable),
        "fingerprint": fingerprint(entries),
        "note": "预览不删除任何文件；确认时需回传同一 fingerprint，范围变化会被拒绝",
    }


def _rejected(message: str, path: Path | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "error": {
            "code": "cleanup_target_rejected",
            "kind": "cleanup_target_rejected",
            "message": message,
        },
    }
    if path is not None:
        payload["error"]["path"] = str(path)
    return payload


def _is_within(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def _target_problem(target: Path, *, allowed_roots: Iterable[Path] | None) -> str | None:
    """删除前的路径校验：返回拒绝原因，``None`` 表示通过。

    只接受「允许根之下的记录目录」，且目标必须是允许根的直接子目录。
    没有允许根时**保守拒绝**：缺省放行等于允许删除任意裸目录，与「清理只作用
    于显式选中的证据」相悖；公开 CLI 与内部调用都必须显式给出允许根。
    """
    if not target.is_dir():
        return f"清理目标不是目录: {target}"
    resolved = Path(os.path.abspath(target))
    if resolved.parent == resolved:
        return f"拒绝把文件系统根当作清理目标: {resolved}"
    if is_reparse_point(resolved):
        return f"拒绝清理重解析点（可能重定向到别处）: {resolved}"
    roots = [Path(os.path.abspath(root)) for root in (allowed_roots or ())]
    if not roots:
        return f"缺少允许根，保守拒绝清理: {resolved}"
    for root in roots:
        if is_reparse_point(root):
            return f"拒绝清理：允许根自身是重解析点: {root}"
    for root in roots:
        if resolved == root:
            return f"拒绝把允许根目录本身当作清理目标: {resolved}"
        if _is_within(root, resolved):
            if resolved.parent != root:
                return f"拒绝清理非允许根直接子目录的记录: {resolved}"
            return None
    return f"清理目标不在允许根之内: {resolved}（允许根: {[str(r) for r in roots]}）"


def execute_cleanup(
    targets: Path | Iterable[Path],
    *,
    expected_fingerprint: str,
    allowed_roots: Iterable[Path] | None = None,
    force_stale: bool = False,
) -> dict[str, Any]:
    """按预览结果执行清理。

    执行前**重做一次**完整判定（路径 + 所有权 + 指纹）：预览与确认之间世界
    可能变了。任何一项不成立就拒绝，绝不「先删再说」。
    """
    items = [targets] if isinstance(targets, Path) else list(targets)
    if not items:
        return _rejected("未选中任何清理目标")

    for item in items:
        problem = _target_problem(Path(item), allowed_roots=allowed_roots)
        if problem is not None:
            return _rejected(problem, Path(item))

    plan = plan_cleanup(items, force_stale=force_stale)
    if expected_fingerprint != plan["fingerprint"]:
        return {
            "ok": False,
            "error": {
                "code": "cleanup_scope_changed",
                "kind": "cleanup_scope_changed",
                "message": (
                    "清理范围与预览不一致（期间有材料新增/删除/改动）；请重新预览并确认新范围"
                ),
                "expected_fingerprint": expected_fingerprint,
                "actual_fingerprint": plan["fingerprint"],
            },
            "entries": plan["entries"],
        }

    removed: list[str] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    reclaimed = 0
    for entry in plan["entries"]:
        path = Path(entry["path"])
        if not entry["deletable"]:
            skipped.append({"path": entry["path"], "reason": entry["reason"]})
            continue
        # 删除前重验：所有权可能被新实验接管，材料也可能在逐条删除期间变化。
        state, reason = owner_verdict(read_owner(path), force_stale=force_stale)
        if state != "cleanable":
            skipped.append({"path": entry["path"], "reason": reason})
            continue
        current = _entry_for(path, force_stale=force_stale)
        if fingerprint([current]) != fingerprint([entry]):
            skipped.append({"path": entry["path"], "reason": "cleanup_scope_changed"})
            continue
        try:
            shutil.rmtree(path)
        except OSError as exc:
            # 删不掉（被占用/权限）：保留并如实报告，不升级成整批失败。
            failed.append({"path": entry["path"], "reason": f"{type(exc).__name__}: {exc}"})
            continue
        removed.append(entry["path"])
        reclaimed += int(entry["bytes"])

    return {
        # 跳过受保护目录或删除失败时，清理请求尚未完成。
        "ok": not failed and not skipped,
        "action": "cleanup",
        "removed": removed,
        "skipped": skipped,
        "failed": failed,
        "removed_count": len(removed),
        "reclaimed_bytes": reclaimed,
        "fingerprint": plan["fingerprint"],
    }
