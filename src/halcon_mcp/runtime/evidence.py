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

# 所有权状态：写入中 / 已结束。只有 ``settled`` 才允许清理。
OWNER_ACTIVE = "active"
OWNER_SETTLED = "settled"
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
                "确认该路径所在卷可访问（网络盘/可移动盘可能暂时离线），"
                "或用 --min-free-bytes / HALCON_MCP_MIN_FREE_BYTES 调整阈值后重试"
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
            "清理不再需要的证据（halcon-mcp runtime evidence clean，先预览再确认），"
            "或调整阈值（--min-free-bytes / HALCON_MCP_MIN_FREE_BYTES）后重试；"
            "既有证据保持可读"
        ),
    }


# ---------------------------------------------------------------------------
# 所有权记录
# ---------------------------------------------------------------------------


def pid_state(pid: int) -> str:
    """判断 PID 状态：``alive`` / ``dead`` / ``unknown``。

    不能用 ``os.kill(pid, 0)``（Windows 上 CPython 会真的结束目标进程）；
    这里与 ``knowledge/publish.py`` 同一口径：``OpenProcess`` 成功即存活，
    ``ERROR_INVALID_PARAMETER(87)`` 才是「不存在」，其余一律未知。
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
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if handle:
            kernel32.CloseHandle(handle)
            return "alive"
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
    directory: Path, *, run_id: str | None = None, worker_pid: int | None = None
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
    try:
        Path(directory).mkdir(parents=True, exist_ok=True)
        _write_json_atomic(Path(directory) / OWNER_FILE, payload)
    except OSError as exc:
        return {"written": False, "error": f"{type(exc).__name__}: {exc}", "owner": payload}
    return {"written": True, "owner": payload}


def mark_settled(
    directory: Path, *, worker_pid: int | None = None, run_done: bool = False
) -> dict[str, Any]:
    """把所有权标记改为 ``settled``（正常结束、失败、取消、超时、断连都走这里）。

    ``worker_pid`` 给定时覆盖写入阶段记录的值：同一次运行可能重启过 Worker，
    以**最后一次**执行它为完成的那个为准。

    ``run_done`` 表示这是一次运行已经走完（``run.json`` 已落盘）。但 Controller
    可能仍开着——同一次会话还会继续追加产物或读取证据；此时写入者本身仍视为
    持有者，状态保持不变（仍是 ``active``，``active`` 语义是「持有者进程存活」），
    等下一次标记或进程退出后由清理侧按存活证据判定。没有 ``run_done`` 的调用
    是显式收尾（例如 sweep 结束、测试夹具），直接写 ``settled``。
    """
    path = Path(directory) / OWNER_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("owner.json 不是对象")
    except (OSError, ValueError) as exc:
        return {"written": False, "error": f"{type(exc).__name__}: {exc}"}
    if not run_done:
        payload["state"] = OWNER_SETTLED
        payload["settled_at"] = _now_iso()
    if worker_pid is not None:
        payload["worker_pid"] = worker_pid
    try:
        _write_json_atomic(path, payload)
    except OSError as exc:
        return {"written": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"written": True, "owner": payload}


def writer_verdict(owner: Mapping[str, Any]) -> str:
    """记录写入者进程是否仍持有该目录：``clear`` / ``alive`` / ``unknown``。

    与 :func:`worker_verdict` 分开：``owner.pid`` 是写入者（Runtime 服务/CLI），
    ``worker_pid`` 是执行 Worker。两者都可能还在用这份证据——写入者可能仍在
    同一次会话里追加产物，Worker 手里有对象引用。
    """
    raw = owner.get("pid")
    if raw is None or raw == "":
        # 没有写入者身份就无法证明它已退出（老记录/手工改动），按未知处理。
        return "unknown"
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return "unknown"
    if pid <= 0:
        return "unknown"
    state = pid_state(pid)
    return {"alive": "alive", "dead": "clear"}.get(state, "unknown")


def worker_verdict(owner: Mapping[str, Any]) -> str:
    """写入已结束的记录，其 Worker 是否还会阻止清理：``clear`` / ``alive`` / ``unknown``。

    Worker 进程持有对象引用（``inspect_runtime`` / 视口 / 几何抽取都读它），
    因此「写完了」不足以证明可以删。空 ``worker_pid`` 视为没有 Worker 依赖
    （例如纯落盘的 compare）；PID 探测失败一律按 ``unknown`` 保守处理。
    """
    raw = owner.get("worker_pid")
    if raw is None or raw == "":
        return "clear"
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return "unknown"
    if pid <= 0:
        return "clear"
    state = pid_state(pid)
    return {"alive": "alive", "dead": "clear"}.get(state, "unknown")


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
    2. ``active`` 且 PID 存活 → ``owner_active``；
    3. ``active`` 且 PID 未知 → ``owner_unknown``（``force_stale`` 不跳未知）；
    4. ``active`` 且 PID 已死 → 需显式 ``force_stale`` 才可删（``owner_stale``）；
    5. ``settled`` 且写入者仍存活 → ``owner_writer_alive``（同一次会话仍在
       追加产物/读取证据；``force_stale`` 不解除）；
    6. ``settled`` 且 Worker 仍存活 → ``owner_worker_alive``（对象引用还在，
       ``force_stale`` 也不解除：它只解已证明结束的陈旧标记）；
    7. ``settled`` 且任一 PID 状态未知 → ``owner_unknown``；
    8. ``settled`` 且写入者与 Worker 都已退出 → ``cleanable``（**不需要**
       ``force_stale``：它只用于 ``active`` 已证明死亡的残留）。

    写入者身份缺失（老记录没有 ``pid``）按未知处理：无法证明它已退出。
    """
    if not owner:
        return "refused", "owner_unknown"
    state = str(owner.get("state") or "")
    if state == OWNER_SETTLED:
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
    try:
        pid = int(owner.get("pid") or 0)
    except (TypeError, ValueError):
        return "refused", "owner_unknown"
    alive = pid_state(pid)
    if alive == "alive":
        return "refused", "owner_active"
    if alive == "unknown":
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
    """预览范围指纹：绑定「路径 + 每个文件的相对路径/字节数/内容摘要」。

    只计文件数与总字节时，同尺寸替换、改名、删一个再添一个都能保持指纹，
    确认范围就会与看到的材料脱节。清单逐文件入摘要，任何一项变化都让
    ``--yes`` 被拒绝——这正是「确认只作用于看到的那一份范围」。
    """
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: str(item.get("path"))):
        digest.update(str(entry.get("path")).encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(entry.get("files", 0)).encode("ascii"))
        digest.update(b"\0")
        digest.update(str(entry.get("bytes", 0)).encode("ascii"))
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
    for entry in plan["entries"]:
        path = Path(entry["path"])
        if not entry["deletable"]:
            skipped.append({"path": entry["path"], "reason": entry["reason"]})
            continue
        # 删除前重验所有权：预览后可能被新实验接管。
        state, reason = owner_verdict(read_owner(path), force_stale=force_stale)
        if state != "cleanable":
            skipped.append({"path": entry["path"], "reason": reason})
            continue
        try:
            shutil.rmtree(path)
        except OSError as exc:
            # 删不掉（被占用/权限）：保留并如实报告，不升级成整批失败。
            failed.append({"path": entry["path"], "reason": f"{type(exc).__name__}: {exc}"})
            continue
        removed.append(entry["path"])

    return {
        "ok": True,
        "action": "cleanup",
        "removed": removed,
        "skipped": skipped,
        "failed": failed,
        "removed_count": len(removed),
        "reclaimed_bytes": sum(
            entry["bytes"] for entry in plan["entries"] if entry["path"] in removed
        ),
        "fingerprint": plan["fingerprint"],
    }
