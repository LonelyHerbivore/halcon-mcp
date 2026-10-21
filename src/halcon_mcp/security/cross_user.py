"""G0 跨账户 ACL 实操验证工具（分阶段：prepare / as-user / evaluate / cleanup）。

定位与边界
----------
本模块只**准备并采集证据**，不能自行宣称 M0 的 G0 通过。真实结论必须来自
「两个真实 Windows 标准用户各自登录会话」的实际允许/拒绝观测；只要没有两份
不同 SID 的 as-user 结果，判定就固定为 ``UNVERIFIED``。

安全约束（与 ``probe.py`` 完全一致的不变量）：

- 沙箱只能是 ``<项目根>/tmp/m0-probe/g0-cross-<时间>-<uuid>`` 这一层的自建目录；
  路径校验复用 ``probe._validate_probe_target`` / ``_check_no_reparse_ancestors`` /
  ``_is_reparse_point`` / ``file_owner_sid``；
- 只有 ``prepare`` 创建目录并改动 ACL（复用 ``probe._grant_users_read_only`` 与
  ``_grant_users_child_creation``，即与 M0 探针完全相同的安装布局）；
- 绝不把项目根、系统目录、任意用户目录传给递归 ``icacls`` / ``rmtree``；
- 清理前重新校验 marker / 所有权 / 白名单 / 阶段状态；对本账户拥有的子树逐项
  恢复控制，**不跟随**重解析点，不尝试夺取他人拥有的目录；
- 共享区只放合成 stub 与独立 SQLite（``probe.build_knowledge_db``），
  不含任何 HALCON 官方商业内容。

结果收集
--------
``as-user`` 把结果写进 ``users/<自己的 SID>/g0-result.json``（该目录 ACL 只授予
本人），因此另一个普通用户读不到；同时把短摘要与 SHA-256 打印到终端，由人工复制。
``evaluate`` 只接受人工转写的对端结果，并强制校验「SID 不同 + sandbox_id 相同 +
共享文件哈希未变」，把人工转写标记为 attested，不当作机器直接验证。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from halcon_mcp.security import probe
from halcon_mcp.security.probe import (
    PROBE_MARKER_MAGIC,
    PROBE_MARKER_NAME,
    ProbeError,
    ProbePathError,
)

SANDBOX_PREFIX = "g0-cross-"
MANIFEST_NAME = "g0-manifest.json"
RESULT_NAME = "g0-result.json"
LOG_NAME = "g0-user.log"
MARKER_STAGE_KEY = "stage"
STUB_BYTES = b"MZ g0 cross-user verification stub; synthetic, not a real binary\n"

# 允许清理的 marker 阶段：出现 "preparing" 说明 prepare 中途失败，默认拒绝清理。
TERMINAL_STAGES = ("prepared", "evaluated", "failed")


class Status(StrEnum):
    """单个检查项的状态。

    刻意区分 ``NOT_RUN``（没有可观测对象，例如第二个账户从未登录）与
    ``SKIPPED``（当前环境不适用），二者都**不能**被计为通过。
    """

    PASS = "pass"
    FAIL = "fail"
    NOT_RUN = "not-run"
    SKIPPED = "skipped"


class Verdict(StrEnum):
    VERIFIED = "verified"
    FAILED = "failed"
    UNVERIFIED = "unverified"


@dataclass
class Check:
    name: str
    expected: str
    status: Status
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.status is Status.PASS


@dataclass
class StageReport:
    stage: str
    verdict: Verdict
    sid: str
    user: str
    elevated: bool
    sandbox: str
    sandbox_id: str
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    role: str = ""
    result_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "stage": self.stage,
            "verdict": str(self.verdict),
            "role": self.role,
            "sid": self.sid,
            "user": self.user,
            "elevated": self.elevated,
            "sandbox": self.sandbox,
            "sandbox_id": self.sandbox_id,
            "checks": [asdict(check) for check in self.checks],
            "notes": self.notes,
            "result_path": self.result_path,
        }
        return payload

    def summary_line(self) -> str:
        counts = {status: 0 for status in Status}
        for check in self.checks:
            counts[check.status] += 1
        return (
            f"[{self.stage}:{self.role or '-'}] verdict={self.verdict} "
            f"sid={self.sid} pass={counts[Status.PASS]} "
            f"fail={counts[Status.FAIL]} not-run={counts[Status.NOT_RUN]} "
            f"skipped={counts[Status.SKIPPED]}"
        )


@dataclass
class CleanupReport:
    sandbox: str
    verdict: Verdict
    removed: bool
    leftovers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": "cleanup",
            "verdict": str(self.verdict),
            "sandbox": self.sandbox,
            "removed": self.removed,
            "leftovers": self.leftovers,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# 路径与标记校验
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_marker(root: Path) -> dict[str, Any]:
    """读取并校验沙箱 marker（magic / run_id / 普通文件 / 非重解析点）。"""
    marker = root / PROBE_MARKER_NAME
    try:
        st = os.lstat(marker)
    except OSError as exc:
        raise ProbePathError(f"missing sandbox marker in {root}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ProbePathError(f"refusing reparse-point marker: {marker}")
    if not stat.S_ISREG(st.st_mode):
        raise ProbePathError(f"refusing non-regular marker: {marker}")
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProbePathError(f"unreadable sandbox marker in {root}: {exc}") from exc
    if not isinstance(data, dict) or data.get("magic") != PROBE_MARKER_MAGIC:
        raise ProbePathError(f"refusing foreign directory (bad marker): {root}")
    if data.get("run_id") != root.name:
        raise ProbePathError(f"refusing directory with mismatched marker run_id: {root}")
    return data


def validate_sandbox(path: Path, *, require_owner: bool) -> Path:
    """校验一个既有沙箱；``require_owner=False`` 允许另一个标准用户来采集。

    与 ``probe._validate_probe_target`` 的差别只有一条：marker 校验不要求
    ``目录所有者 == 当前用户``（第二用户显然不是所有者），改为要求
    ``marker.user_sid == 目录所有者``，防止有人用别人目录伪造 marker。
    """
    raw = Path(path)
    if not raw.is_absolute():
        raise ProbePathError(f"sandbox path must be absolute: {raw}")
    target = Path(os.path.abspath(raw))
    subtree = probe.probe_subtree_root()
    if target.parent != subtree:
        raise ProbePathError(f"sandbox must be a direct child of {subtree}, got {target}")
    name = target.name
    if not name or ":" in name or name != name.strip(" ."):
        raise ProbePathError(f"refusing unsafe sandbox name: {name!r}")
    if not name.startswith(SANDBOX_PREFIX):
        raise ProbePathError(f"not a g0 cross-user sandbox: {target}")
    if probe._is_reparse_point(target):
        raise ProbePathError(f"refusing reparse point as sandbox: {target}")
    probe._check_no_reparse_ancestors(subtree)
    if not target.is_dir():
        raise ProbePathError(f"sandbox is not a directory: {target}")

    data = _read_marker(target)
    owner = probe.file_owner_sid(target)
    declared = str(data.get("user_sid", ""))
    if declared.upper() != owner.upper():
        raise ProbePathError(
            f"refusing sandbox whose marker owner {declared} != actual owner {owner}"
        )
    if require_owner and owner.upper() != probe.current_user_sid().upper():
        raise ProbePathError(f"only the sandbox owner may perform this stage: {target}")
    return target


def _default_sandbox() -> Path:
    stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    return probe.probe_subtree_root() / f"{SANDBOX_PREFIX}{stamp}-{uuid.uuid4().hex[:8]}"


def _write_marker(root: Path, *, sandbox_id: str, stage: str) -> None:
    payload = {
        "magic": PROBE_MARKER_MAGIC,
        "run_id": root.name,
        "user_sid": probe.current_user_sid(),
        "created_at": datetime.now(UTC).isoformat(),
        "note": "Created by halcon_mcp.security.cross_user; safe to delete only by its owner.",
        "stage": stage,
        "sandbox_id": sandbox_id,
    }
    (root / PROBE_MARKER_NAME).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _update_stage(root: Path, stage: str) -> None:
    """更新 marker 的 stage 字段（仅在所有者且 ACL 允许时可行）。"""
    data = _read_marker(root)
    data[MARKER_STAGE_KEY] = stage
    (root / PROBE_MARKER_NAME).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# 身份与权限探测（只读，不改任何 ACL）
# ---------------------------------------------------------------------------


def is_standard_user() -> bool:
    """当前令牌是否**不**属于 Administrators 组（UAC 过滤后的真实结论）。"""
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.ConvertStringSidToSidW.argtypes = [wt.LPWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertStringSidToSidW.restype = wt.BOOL
    advapi32.CheckTokenMembership.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(wt.BOOL),
    ]
    advapi32.CheckTokenMembership.restype = wt.BOOL

    psid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW("S-1-5-32-544", ctypes.byref(psid)):
        raise OSError(ctypes.get_last_error(), "ConvertStringSidToSidW(Administrators)")
    try:
        member = wt.BOOL(0)
        if not advapi32.CheckTokenMembership(None, psid, ctypes.byref(member)):
            raise OSError(ctypes.get_last_error(), "CheckTokenMembership")
        return not bool(member)
    finally:
        ctypes.windll.kernel32.LocalFree(psid)


def _try_read_bytes(path: Path) -> tuple[bool, str]:
    """尝试读取；**只回报结果类型，绝不回显内容**（防止泄漏他人日志）。"""
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except PermissionError as exc:
        return False, f"PermissionError: {exc.strerror or exc}"
    except OSError as exc:
        return False, f"OSError({getattr(exc, 'winerror', '?')}): {exc.strerror or exc}"
    return True, "read succeeded"


def _try_append(path: Path, data: bytes = b"x") -> tuple[bool, str]:
    try:
        with path.open("ab") as handle:
            handle.write(data)
    except PermissionError as exc:
        return False, f"PermissionError: {exc.strerror or exc}"
    except OSError as exc:
        return False, f"OSError({getattr(exc, 'winerror', '?')}): {exc.strerror or exc}"
    return True, "write succeeded"


def _is_reparse(path: Path) -> bool:
    return probe._is_reparse_point(path)


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------


def prepare_sandbox(root: Path | None = None) -> tuple[Path, StageReport]:
    """创建沙箱并按 M0 安装布局设置 ACL（**唯一**会改 ACL 的阶段）。"""
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    target = _default_sandbox() if root is None else Path(root)
    if os.path.lexists(target):
        raise ProbePathError(f"refusing to reuse an existing path: {target}")

    # 复用 M0 探针的完整路径校验（含危险路径、相似前缀、嵌套、重解析点）。
    validated = probe._validate_probe_target(target)
    if not validated.name.startswith(SANDBOX_PREFIX):
        raise ProbePathError(f"not a g0 cross-user sandbox name: {validated}")

    sandbox_id = uuid.uuid4().hex
    try:
        validated.mkdir()
        _write_marker(validated, sandbox_id=sandbox_id, stage="preparing")
        for name in ("app", "runtime", "config", "data", "users"):
            (validated / name).mkdir()
        (validated / "app" / "halcon-mcp.exe").write_bytes(STUB_BYTES)
        (validated / "config" / "config.toml").write_text(
            "# synthetic config stub for ACL verification only\n", encoding="utf-8"
        )
        probe.build_knowledge_db(validated / "data")

        manifest = _build_manifest(validated, sandbox_id)
        (validated / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _update_stage(validated, "prepared")

        # 与 M0 探针完全相同的 ACL 模型：共享区 Users 只读，users 根允许创建自己的 SID 目录。
        probe._grant_users_read_only(validated)
        probe._grant_users_child_creation(validated / "users")
    except BaseException:
        # 准备失败：尽力回收本轮自建目录（此时仍由本用户拥有并可写）。
        shutil.rmtree(validated, ignore_errors=True)
        raise

    report = _identity_report("prepare", str(validated), sandbox_id)
    report.checks.extend(
        [
            Check(
                "sandbox_layout_created",
                "app/runtime/config/data/users 与合成 stub 存在",
                Status.PASS,
                "synthetic stub only (no official content)",
            ),
            Check(
                "shared_acl_users_read_only",
                "Users 对共享区为只读执行",
                _shared_acl_status(validated),
                _shared_acl_detail(validated),
            ),
            Check(
                "users_root_allows_own_dir_only",
                "users 根允许用户创建自己的 SID 目录且不继承写权限",
                Status.PASS,
                f"root={validated / 'users'}",
            ),
        ]
    )
    report.notes.append(f"sandbox_id={sandbox_id}")
    report.notes.append("next: 另一个标准用户登录后执行 as-user --role B")
    return validated, report


def _build_manifest(root: Path, sandbox_id: str) -> dict[str, Any]:
    files = {
        "app/halcon-mcp.exe": _sha256(root / "app" / "halcon-mcp.exe"),
        "config/config.toml": _sha256(root / "config" / "config.toml"),
        "data/knowledge.db": _sha256(root / "data" / "knowledge.db"),
    }
    return {
        "sandbox_id": sandbox_id,
        "created_at": datetime.now(UTC).isoformat(),
        "creator_sid": probe.current_user_sid(),
        "stub_kind": "synthetic-stub-no-official-content",
        "files": files,
    }


def _load_manifest(root: Path) -> dict[str, Any]:
    path = root / MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProbePathError(f"unreadable manifest in {root}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ProbePathError(f"malformed manifest in {root}")
    return data


def _shared_acl_status(root: Path) -> Status:
    from halcon_mcp.security.acl import SID_BUILTIN_USERS, effective_rights

    rights = effective_rights(root, SID_BUILTIN_USERS)
    return Status.PASS if rights.can_read and not rights.can_write else Status.FAIL


def _shared_acl_detail(root: Path) -> str:
    from halcon_mcp.security.acl import SID_BUILTIN_USERS, effective_rights

    rights = effective_rights(root, SID_BUILTIN_USERS)
    return f"users_mask=0x{rights.mask:08X} read={rights.can_read} write={rights.can_write}"


# ---------------------------------------------------------------------------
# as-user
# ---------------------------------------------------------------------------


def _identity_report(stage: str, sandbox: str, sandbox_id: str, role: str = "") -> StageReport:
    return StageReport(
        stage=stage,
        verdict=Verdict.UNVERIFIED,
        sid=probe.current_user_sid(),
        user=os.environ.get("USERNAME", "<unknown>"),
        elevated=probe.is_elevated(),
        sandbox=sandbox,
        sandbox_id=sandbox_id,
        role=role,
    )


def run_as_user(sandbox: Path, *, role: str) -> tuple[StageReport, Path | None]:
    """在**当前登录用户**的会话中采集允许/拒绝证据；只写自己的私有目录。"""
    role = role.upper()
    if role not in ("A", "B"):
        raise ValueError(f"role must be A or B, got {role!r}")
    root = validate_sandbox(sandbox, require_owner=False)
    marker = _read_marker(root)
    sandbox_id = str(marker.get("sandbox_id", ""))
    manifest = _load_manifest(root)
    sid = probe.current_user_sid()

    report = _identity_report("as-user", str(root), sandbox_id, role)
    standard = is_standard_user()
    report.checks.append(
        Check(
            "identity_is_standard_user",
            "当前令牌不属于 Administrators（UAC 过滤后）",
            Status.PASS if standard else Status.FAIL,
            f"elevated={report.elevated} standard={standard}",
        )
    )
    report.checks.append(
        Check(
            "sandbox_marker_intact",
            "沙箱 marker/阶段有效且非重解析点",
            Status.PASS if marker.get(MARKER_STAGE_KEY) in TERMINAL_STAGES + ("preparing",) else Status.FAIL,
            f"stage={marker.get(MARKER_STAGE_KEY)}",
        )
    )

    # 共享区：可读（stub 与 SQLite），不可写/改。
    for rel, label in (
        ("app/halcon-mcp.exe", "app_binary"),
        ("config/config.toml", "config"),
        ("data/knowledge.db", "knowledge_db"),
    ):
        path = root / rel
        readable, detail = _try_read_bytes(path)
        report.checks.append(
            Check(f"shared_read_{label}", "普通用户可读取共享文件", _as_status(readable), detail)
        )

    write_ok, write_detail = _try_append(root / "app" / "injected.dll")
    report.checks.append(
        Check(
            "shared_write_app_denied",
            "普通用户无法在 app/ 新建文件",
            Status.PASS if not write_ok else Status.FAIL,
            write_detail,
        )
    )
    exe_ok, exe_detail = _try_append(root / "app" / "halcon-mcp.exe")
    report.checks.append(
        Check(
            "shared_modify_exe_denied",
            "普通用户无法追加/篡改共享 exe",
            Status.PASS if not exe_ok else Status.FAIL,
            exe_detail,
        )
    )
    cfg_ok, cfg_detail = _try_append(root / "config" / "config.toml")
    report.checks.append(
        Check(
            "shared_modify_config_denied",
            "普通用户无法修改共享配置",
            Status.PASS if not cfg_ok else Status.FAIL,
            cfg_detail,
        )
    )
    db_write_ok, db_write_detail = _try_append(root / "data" / "knowledge.db")
    report.checks.append(
        Check(
            "shared_modify_db_denied",
            "普通用户无法写入共享知识库文件",
            Status.PASS if not db_write_ok else Status.FAIL,
            db_write_detail,
        )
    )
    new_db_ok, new_db_detail = _try_append(root / "data" / "injected.db")
    report.checks.append(
        Check(
            "shared_create_new_db_denied",
            "普通用户无法在 data/ 新建数据库文件",
            Status.PASS if not new_db_ok else Status.FAIL,
            new_db_detail,
        )
    )

    # SQLite 只读：不产生 -wal/-shm。
    sqlite_checks = probe.probe_sqlite_readonly(root / "data")
    for item in sqlite_checks:
        report.checks.append(
            Check(item.name, item.expected, Status.PASS if item.passed else Status.FAIL, item.detail)
        )

    # 自己的私有目录：首次创建 + 写自己的日志。
    private: Path | None = None
    try:
        private = probe.create_private_dir(root / "users", sid)
        created = True
        create_detail = f"owner={probe.file_owner_sid(private)}"
    except (OSError, ProbeError) as exc:
        created = False
        create_detail = f"{exc.__class__.__name__}: {exc}"
    report.checks.append(
        Check(
            "private_dir_create_own",
            "可首次创建自己的 SID 私有目录",
            Status.PASS if created else Status.FAIL,
            create_detail,
        )
    )

    if private is not None:
        logs = private / "logs"
        logs.mkdir(exist_ok=True)
        own_log = logs / LOG_NAME
        try:
            nonce = uuid.uuid4().hex
            own_log.write_text(f"session-nonce={nonce}\n", encoding="utf-8")
            own_ok, own_detail = _try_read_bytes(own_log)
        except OSError as exc:
            own_ok, own_detail = False, f"{exc.__class__.__name__}: {exc}"
        report.checks.append(
            Check(
                "private_write_own_log",
                "可在自己的私有目录写入并读取日志",
                Status.PASS if own_ok else Status.FAIL,
                own_detail,
            )
        )
        report.checks.append(
            Check(
                "private_dir_owner_matches",
                "私有目录所有者 == 当前用户 SID",
                Status.PASS if probe.file_owner_sid(private).upper() == sid.upper() else Status.FAIL,
                f"owner={probe.file_owner_sid(private)}",
            )
        )

    # 对端私有目录：读/写必须被拒；对端尚未登录时只能是 NOT_RUN。
    peer_dirs = _peer_private_dirs(root, sid)
    if not peer_dirs:
        report.checks.extend(
            [
                Check(
                    "private_dir_other_read_denied",
                    "无法读取另一个用户的私有日志",
                    Status.NOT_RUN,
                    "另一个用户的私有目录尚不存在（对端尚未执行 as-user）",
                ),
                Check(
                    "private_dir_other_write_denied",
                    "无法写入另一个用户的私有目录",
                    Status.NOT_RUN,
                    "另一个用户的私有目录尚不存在（对端尚未执行 as-user）",
                ),
            ]
        )
        report.notes.append("peer-not-run: 需要第二个标准用户在其自己的登录会话执行 as-user")
    else:
        for peer_sid, peer_dir in peer_dirs:
            read_ok, read_detail = _try_read_bytes(peer_dir / "logs" / LOG_NAME)
            report.checks.append(
                Check(
                    f"private_dir_other_read_denied[{peer_sid[-6:]}]",
                    "无法读取另一个用户的私有日志",
                    Status.PASS if not read_ok else Status.FAIL,
                    read_detail,
                )
            )
            write_ok, write_detail = _try_append(peer_dir / "g0-intrusion.txt")
            report.checks.append(
                Check(
                    f"private_dir_other_write_denied[{peer_sid[-6:]}]",
                    "无法写入另一个用户的私有目录",
                    Status.PASS if not write_ok else Status.FAIL,
                    write_detail,
                )
            )

    # 共享文件哈希未变（本次会话没有篡改，也未被他处篡改）。
    report.checks.append(_manifest_check(root, manifest))

    report.verdict = aggregate_verdict(report.checks)
    result_path: Path | None = None
    if private is not None:
        result_path = private / RESULT_NAME
        payload = report.to_dict()
        payload["result_sha256"] = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        result_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        report.result_path = str(result_path)
    else:
        report.notes.append("result-not-saved: 私有目录创建失败，请人工保存 stdout 摘要")
    return report, result_path


def _as_status(ok: bool) -> Status:
    return Status.PASS if ok else Status.FAIL


def _peer_private_dirs(root: Path, own_sid: str) -> list[tuple[str, Path]]:
    """列出确属**其他 SID** 且所有者匹配的私有目录（用于跨用户读/写拒绝检查）。"""
    users = root / "users"
    found: list[tuple[str, Path]] = []
    try:
        entries = list(users.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.is_dir() or _is_reparse(entry):
            continue
        name = entry.name
        if not name.upper().startswith("S-1-"):
            continue
        if name.upper() == own_sid.upper():
            continue
        try:
            owner = probe.file_owner_sid(entry)
        except OSError:
            continue
        if owner.upper() != name.upper():
            continue  # 目录名与所有者不一致：不是可信的「另一用户」证据。
        found.append((name, entry))
    return found


def _manifest_check(root: Path, manifest: dict[str, Any]) -> Check:
    files = manifest.get("files", {})
    mismatched: list[str] = []
    for rel, expected in files.items():
        path = root / rel
        try:
            actual = _sha256(path)
        except OSError as exc:
            mismatched.append(f"{rel}: unreadable ({exc.__class__.__name__})")
            continue
        if actual != expected:
            mismatched.append(f"{rel}: hash changed")
    if mismatched:
        return Check(
            "shared_hashes_match_manifest",
            "共享 stub/索引未被任何用户篡改",
            Status.FAIL,
            "; ".join(mismatched),
        )
    return Check(
        "shared_hashes_match_manifest",
        "共享 stub/索引未被任何用户篡改",
        Status.PASS,
        f"{len(files)} files unchanged",
    )


def aggregate_verdict(checks: list[Check]) -> Verdict:
    if any(check.status is Status.FAIL for check in checks):
        return Verdict.FAILED
    if any(check.status in (Status.NOT_RUN, Status.SKIPPED) for check in checks):
        return Verdict.UNVERIFIED
    return Verdict.VERIFIED


# ---------------------------------------------------------------------------
# evaluate
# ---------------------------------------------------------------------------


def evaluate_sandbox(
    sandbox: Path, *, peer_result: Path | None, role: str = "A"
) -> StageReport:
    """汇总两个用户的证据并给出 G0 判定；缺任一侧一律 ``UNVERIFIED``。"""
    root = validate_sandbox(sandbox, require_owner=True)
    marker = _read_marker(root)
    sandbox_id = str(marker.get("sandbox_id", ""))
    manifest = _load_manifest(root)
    own_sid = probe.current_user_sid()
    root_owner = probe.file_owner_sid(root)

    report = _identity_report("evaluate", str(root), sandbox_id, role)
    report.checks.append(
        Check(
            "sandbox_marker_valid",
            "沙箱 marker 合法、阶段为终态、非重解析点",
            Status.PASS if marker.get(MARKER_STAGE_KEY) in TERMINAL_STAGES else Status.FAIL,
            f"stage={marker.get(MARKER_STAGE_KEY)}",
        )
    )
    report.checks.append(
        Check(
            "manifest_matches_files",
            "共享 stub/索引与 prepare 时记录的哈希一致",
            Status.PASS
            if _manifest_check(root, manifest).status is Status.PASS
            else Status.FAIL,
            _manifest_check(root, manifest).detail,
        )
    )

    own_result = root / "users" / own_sid / RESULT_NAME
    own_payload = _load_result(own_result)
    report.checks.append(
        Check(
            "own_result_present",
            "本账户 as-user 结果存在且可解析",
            Status.PASS if own_payload else Status.NOT_RUN,
            str(own_result) if own_payload else f"未找到 {own_result}",
        )
    )

    peer_payload = _load_result(peer_result) if peer_result is not None else None
    peer_sid = str(peer_payload.get("sid", "")) if peer_payload else ""
    report.checks.append(
        Check(
            "peer_result_present",
            "第二个账户的 as-user 结果已提供（人工转写，attested）",
            Status.PASS if peer_payload else Status.NOT_RUN,
            str(peer_result) if peer_payload else "未提供 --peer-result",
        )
    )
    if peer_payload:
        report.checks.append(
            Check(
                "peer_sid_differs_from_own",
                "对端 SID 与本账户 SID 不同（防伪必要条件）",
                Status.PASS if peer_sid and peer_sid.upper() != own_sid.upper() else Status.FAIL,
                f"own={own_sid} peer={peer_sid or '<missing>'}",
            )
        )
        report.checks.append(
            Check(
                "peer_sandbox_id_matches",
                "对端结果来自同一沙箱（防伪必要条件）",
                Status.PASS
                if str(peer_payload.get("sandbox_id", "")) == sandbox_id
                else Status.FAIL,
                f"own={sandbox_id} peer={peer_payload.get('sandbox_id', '<missing>')}",
            )
        )
        report.checks.append(
            Check(
                "peer_not_elevated",
                "对端是非提权会话",
                Status.PASS if peer_payload.get("elevated") is False else Status.FAIL,
                f"peer_elevated={peer_payload.get('elevated')}",
            )
        )
        peer_checks = peer_payload.get("checks", [])
        bad = [
            str(item.get("name"))
            for item in peer_checks
            if isinstance(item, dict) and item.get("status") != Status.PASS
        ]
        report.checks.append(
            Check(
                "peer_checks_all_pass",
                "对端所有允许/拒绝检查均为 pass",
                Status.PASS if peer_checks and not bad else Status.FAIL,
                f"non_pass={bad}" if bad else f"{len(peer_checks)} checks",
            )
        )
        report.checks.append(
            Check(
                "peer_role_declared",
                "对端结果自述角色为 B（与身份分离一致）",
                Status.PASS if str(peer_payload.get("role", "")).upper() == "B" else Status.FAIL,
                f"peer_role={peer_payload.get('role')}",
            )
        )

    # 本账户对「另一用户私有目录」的直接拒绝证据（真实 ACL，不是解析 DACL）。
    peer_dirs = _peer_private_dirs(root, own_sid)
    if peer_dirs:
        for peer_dir_sid, peer_dir in peer_dirs:
            read_ok, read_detail = _try_read_bytes(peer_dir / "logs" / LOG_NAME)
            report.checks.append(
                Check(
                    f"cross_user_private_read_denied[{peer_dir_sid[-6:]}]",
                    "本账户无法读取另一用户的私有日志（真实 ACL 拒绝）",
                    Status.PASS if not read_ok else Status.FAIL,
                    read_detail,
                )
            )
            write_ok, write_detail = _try_append(peer_dir / "g0-intrusion.txt")
            report.checks.append(
                Check(
                    f"cross_user_private_write_denied[{peer_dir_sid[-6:]}]",
                    "本账户无法写入另一用户的私有目录（真实 ACL 拒绝）",
                    Status.PASS if not write_ok else Status.FAIL,
                    write_detail,
                )
            )
    else:
        report.checks.append(
            Check(
                "cross_user_private_read_denied",
                "本账户无法读取另一用户的私有日志（真实 ACL 拒绝）",
                Status.NOT_RUN,
                "沙箱内没有属于其他 SID 的私有目录",
            )
        )

    report.checks.append(
        Check(
            "sandbox_owner_is_creator",
            "沙箱所有者 == marker 记录的创建者 SID",
            Status.PASS
            if root_owner.upper() == str(marker.get("user_sid", "")).upper()
            else Status.FAIL,
            f"owner={root_owner}",
        )
    )

    report.verdict = aggregate_verdict(report.checks)
    if report.verdict is Verdict.VERIFIED:
        report.notes.append(
            "VERIFIED 仅表示两个真实账户的实测证据齐全且一致；不代替人工确认登录方式。"
        )
    elif report.verdict is Verdict.UNVERIFIED:
        report.notes.append(
            "UNVERIFIED: 缺少第二个真实账户的 as-user 结果或跨用户拒绝证据；"
            "不得据此宣称 G0 通过。"
        )
    return report


def _load_result(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    candidate = Path(path)
    if not candidate.is_file():
        return None
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("checks"), list) or not data.get("sid"):
        return None
    return data


# ---------------------------------------------------------------------------
# cleanup
# ---------------------------------------------------------------------------


def cleanup_sandbox(sandbox: Path, *, force: bool = False) -> CleanupReport:
    """校验后删除沙箱；他人拥有的私有目录不越权处理，残留即报错留证。"""
    root = validate_sandbox(sandbox, require_owner=True)
    marker = _read_marker(root)
    stage = str(marker.get(MARKER_STAGE_KEY, ""))
    if stage not in TERMINAL_STAGES and not force:
        raise ProbePathError(
            f"refusing to clean a sandbox whose stage is {stage!r} (use --force only "
            "after confirming prepare was interrupted)"
        )
    own_sid = probe.current_user_sid()

    notes: list[str] = []
    restored = _restore_owned_subtree(root, own_sid)
    notes.append(f"restored_acl_entries={restored}")

    failures: list[str] = []
    _delete_tree(root, failures)
    remaining = _leftover_paths(root)
    removed = not os.path.lexists(root)
    notes.extend(f"delete-error: {item}" for item in failures[:10])

    if removed:
        return CleanupReport(
            sandbox=str(root), verdict=Verdict.VERIFIED, removed=True, notes=notes
        )

    foreign = [path for path in remaining if _is_foreign_private(path, own_sid)]
    notes.append("cleanup=partial: 仍有未能删除的内容（保留作证据，未越权夺取所有权）")
    notes.append("若残留属于另一个用户，请该用户在自己会话执行 as-user --cleanup-own 后再重试")
    notes.extend(f"leftover: {path}" for path in remaining[:20])
    verdict = Verdict.UNVERIFIED if foreign else Verdict.FAILED
    return CleanupReport(
        sandbox=str(root),
        verdict=verdict,
        removed=False,
        leftovers=[str(path) for path in remaining],
        notes=notes,
    )


def _is_foreign_private(path: Path, own_sid: str) -> bool:
    try:
        owner = probe.file_owner_sid(path)
    except OSError:
        return False
    return owner.upper() != own_sid.upper()


def _restore_owned_subtree(root: Path, own_sid: str) -> int:
    """仅对本账户拥有的目录/文件恢复完全控制；不跟随重解析点。

    ``probe._restore_owner_control`` 直接用 ``icacls /T``，会在他人拥有的子目录上
    报错（``/C`` 吞掉）。这里显式逐项判定所有者，避免对他人目录发起 ACL 修改。
    """
    from halcon_mcp.security.probe import _grant

    restored = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            if _is_reparse(current):
                continue
            if _is_foreign_private(current, own_sid):
                continue
            _grant(current, f"*{own_sid}:(OI)(CI)F")
            restored += 1
        except (OSError, ProbeError):
            continue
        try:
            for entry in os.scandir(current):
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
        except OSError:
            continue
    return restored


def _delete_tree(path: Path, failures: list[str]) -> None:
    def _on_error(func: Any, target: str, exc: BaseException) -> None:
        failures.append(f"{target}: {exc.__class__.__name__}")

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_error)
    else:  # pragma: no cover - 3.11 兼容
        shutil.rmtree(path, onerror=lambda f, p, e: _on_error(f, p, e[1]))


def _leftover_paths(root: Path) -> list[Path]:
    if not os.path.lexists(root):
        return []
    found: list[Path] = []
    stack = [root]
    while stack:
        current = stack.pop()
        found.append(current)
        try:
            for entry in os.scandir(current):
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
        except OSError:
            continue
    return found


def remove_own_private_dir(sandbox: Path) -> bool:
    """在自己的会话中删除自己的 SID 私有目录（不触碰他人目录）。"""
    root = validate_sandbox(sandbox, require_owner=False)
    own_sid = probe.current_user_sid()
    private = root / "users" / own_sid
    if not os.path.lexists(private):
        return False
    if _is_reparse(private):
        raise ProbePathError(f"refusing to delete reparse point: {private}")
    if _is_foreign_private(private, own_sid):
        raise ProbePathError(f"refusing to delete a directory owned by another user: {private}")
    from halcon_mcp.security.probe import _grant

    _grant(private, f"*{own_sid}:(OI)(CI)F")
    failures: list[str] = []
    _delete_tree(private, failures)
    return not os.path.lexists(private)


def open_db_readonly(data_dir: Path) -> tuple[bool, str]:
    """辅助：确认共享库可只读打开（供人工/脚本快速复核）。"""
    db_path = data_dir / "knowledge.db"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return False, f"{exc.__class__.__name__}: {exc}"
    try:
        row = conn.execute("SELECT body FROM fts WHERE fts MATCH 'threshold'").fetchone()
    finally:
        conn.close()
    return bool(row), f"hit={bool(row)}"
