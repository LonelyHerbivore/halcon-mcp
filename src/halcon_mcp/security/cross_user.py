"""G0 跨账户 ACL 实操验证工具（分阶段：prepare / as-user / evaluate / cleanup）。

定位与边界（**先读这一段**）
---------------------------
本模块只**准备并采集证据**，不能自行宣称 M0 的 G0 通过。判定规则：

- 单个 ``as-user`` 会话的结论上限是 ``UNVERIFIED``——它只能证明「本账户当前的
  允许/拒绝行为」，缺少第二个真实账户的证据，永远不会输出 ``VERIFIED``；
- 只有 ``evaluate``（在沙箱所有者会话中）在同时具备**本账户结果**与**对端结果**、
  且两侧全部检查通过时，才可能给出 ``VERIFIED``；
- 任一 ``FAIL`` 一律 ``FAILED``；缺任何证据一律 ``UNVERIFIED``。

**能力边界（不可省略）**：``prepare`` 由当前普通用户创建并拥有沙箱根。Windows 的
对象**所有者保留 WRITE_DAC**，因此该用户随时可以自授权限再篡改 ``app/``、
``data/`` 等共享区（本仓库审查中已实测复现）。所以本工具的 ``shared_*_denied``
只证明「**不主动改 DACL 时**的普通 IO 被拒」，**不等于**最终 Per-Machine 安装模型
（安装根由管理员拥有、普通用户仅 RX）下的威胁模型。二者必须分开陈述；后者需要
管理员准备沙箱（``prepare --admin-owned``，默认拒绝执行），见
``docs/g0-cross-user-verification.md``。

跨用户检查如何在不放宽 ACL 的前提下真实执行
------------------------------------------
``users/`` 根只授予 ``Users:(WD,AD,X)``，**没有 ListDirectory**。因此本工具
**不依赖枚举**发现对端目录，而是使用「对方自己产出的 SID」：

- B 侧：``g0-manifest.json`` 的 ``creator_sid``（A 在 prepare 时写入）；
- A 侧（evaluate）：对端结果里的 ``sid``（B 在自己会话里写入）。

据此直接打开 ``users/<peer_sid>/logs/g0-user.log`` 与 ``users/<peer_sid>/`` 做
读/写尝试。父目录的 ``TRAVERSE`` 足以解析路径，子目录 ACL 只授予其所有者，
因此得到的是**真实 AccessDenied**。为避免把「文件不存在」「路径写错」误判为
「权限拒绝」，只有 ``ERROR_ACCESS_DENIED`` 才算拒绝；``FileNotFoundError`` 记为
``NOT_RUN``（对端尚未完成 as-user）或 ``FAIL``（目录在、日志不在）。

**目录名不是身份**：``users/`` 根允许任何用户创建任意名字的子目录，所以
「名叫 ``S-1-5-21-...``」什么都不能证明。对端目录必须同时满足
「不是重解析点」＋「实际所有者 SID == 声称的对端 SID」＋「该 SID 在本机解析为
用户账户」，否则状态为 ``owner-mismatch``/``undetermined``，本工具**不做任何
读/写尝试**（fail closed）。这是单账户伪造「第二用户」的唯一堵口：Windows 上
把一个目录的所有者改成另一个账户需要 ``SeRestorePrivilege``/管理员权限，普通
用户做不到（本仓库已实测 ``icacls /setowner *S-1-5-32-545`` 返回 1307）。

跨用户探针**完全不写盘**：读写两侧都用 ``CreateFileW`` 申请访问权
（``FILE_READ_DATA`` / ``FILE_ADD_FILE``），由内核按真实令牌与 DACL 判定允许/拒绝，
并用 ``FILE_FLAG_OPEN_REPARSE_POINT`` + ``FileAttributeTagInfo`` 保证打开的是 link
本身而非其目标。因此不存在：

- 「沿 junction 写穿」（第八轮 P1 新-1）；
- 「TOCTOU 窗口内写穿到任意路径」（第九轮 P2 新-5）——根本没有写操作；
- 「打开既有文件时跟随文件重解析点」——读探针也走同一 API 且不读内容。

探测前后各做一次目录状态与所有者复核，期间被替换则结果作废（TOCTOU）。

身份判定：四种身份必须分开
---------------------------
Windows 会为管理员账户发放**过滤令牌**（该令牌里 Administrators 组是 deny-only），
只看 ``CheckTokenMembership`` 会把「管理员账号未提权」误判成标准用户。
**同样不能用 ``TokenLinkedToken`` 的有无来推断**：只有 UAC 拆分令牌才有链接令牌，
而真实标准用户账户根本没有拆分令牌 —— 用「无链接令牌」判定会把标准用户永久
判成非标准用户，使整条 G0 验证链不可达（第九轮 P0 新-3）。

本模块改用三个互相独立的 OS 事实组合判定（见 :class:`IdentityInfo`）：

1. ``TokenElevationType``：``Default(1)`` 非拆分 / ``Full(2)`` 提权 / ``Limited(3)`` 过滤；
2. 令牌 ``TokenGroups`` 里 Administrators 的形态：``enabled`` / ``deny-only`` / ``absent``；
3. ``NetLocalGroupGetMembers``（直接成员）+ ``NetUserGetLocalGroups``（含间接组）
   得到的「当前用户 SID 是否属于本机 Administrators」。

由此区分：真实标准用户、UAC 未提权的管理员账号、提权管理员、UAC 关闭的管理员账号，
以及**无法可靠判定**（任一查询失败/两事实冲突）——后者一律 fail closed，
不假定为标准用户。另加 ``SeRestore``/``SeTakeOwnership``/``SeBackup``/``SeSecurity``
特权的旁路检测：持有这些特权的会话可以伪造所有者或绕过 DACL，同样不算标准用户。

用管理员账号演练时必须在 ``prepare`` 显式传 ``allow_admin_account=True``，
沙箱会被写入 ``non_evidential_reason``，整条链路（含 ``evaluate``）永不 ``VERIFIED``。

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

结果收集与信任边界
------------------
``as-user`` 把结果写进 ``users/<自己的 SID>/g0-result.json``（该目录 ACL 只授予
本人），因此另一个普通用户读不到；终端只打印不含内容与路径的短摘要供人工转写。
``evaluate`` 接受的是**人工转写的对端结果**（输出里标注
``evidence_provenance="operator-transcribed"``），会重算 ``result_sha256`` 并校验
SID / sandbox_id / 角色 / 提权 / 必需检查项覆盖，但**无法**在密码学上证明转写
未被编辑——这是本工具公开的信任边界。

``result_sha256`` 与 manifest 摘要都是**自洽性校验，不是认证**：能写该文件的
主体（本账户自己，或沙箱所有者）可以改写内容再重算摘要，静态哈希在「攻击者
拥有写权限」时无法抵抗篡改。因此判定**不依赖任何可被所有者改写的字段**：
``evaluate`` 每次都重新执行 ``identity_info()``（本会话账号级身份）、重新读取
沙箱与共享区对象的**实时所有者**，并把两者计入检查项；manifest 里的
``non_evidential_reason`` 只作为「更严格」的补充标记（写了就必然 NOT_RUN），
不会因它被清空而放宽结论。

同样的道理适用于 ``--admin-owned`` 与默认模式：**未经管理员准备、且没有两个
真实标准账户各自会话的证据，任何结果都不能签 G0 完整 PASS**；本机单账户演练
（含 UAC 未提权的管理员组账户）永远只是流程演练。
"""

from __future__ import annotations

import contextlib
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
_ADMINS_SID = "S-1-5-32-544"  # BUILTIN\Administrators（admin-owned 模式的根所有者）
MANIFEST_NAME = "g0-manifest.json"
RESULT_NAME = "g0-result.json"
LOG_NAME = "g0-user.log"
MARKER_STAGE_KEY = "stage"
STUB_BYTES = b"MZ g0 cross-user verification stub; synthetic, not a real binary\n"

# 允许清理的 marker 阶段：出现 "preparing" 说明 prepare 中途失败，默认拒绝清理。
TERMINAL_STAGES = ("prepared", "evaluated", "failed")

# Win32 错误码：只有真正的「拒绝访问」才算权限拒绝证据。
ERROR_ACCESS_DENIED = 5
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_INVALID_NAME = 123

# 每个 as-user 会话**必须**产出的检查项。evaluate 会据此校验对端结果的覆盖度，
# 防止一份「只含 1 条 pass」的手写 JSON 通过校验。
REQUIRED_USER_CHECKS = (
    "identity_is_standard_user",
    "sandbox_marker_intact",
    "shared_read_app_binary",
    "shared_read_config",
    "shared_read_knowledge_db",
    "shared_write_app_denied",
    "shared_modify_exe_denied",
    "shared_modify_config_denied",
    "shared_modify_db_denied",
    "shared_create_new_db_denied",
    "sqlite_fts5_readonly_query",
    "sqlite_readonly_no_sidecar_write",
    "private_dir_create_own",
    "private_write_own_log",
    "private_dir_owner_matches",
    "shared_hashes_match_manifest",
)
# 前缀匹配：至少要有 1 条「对端读/写被拒」的真实证据。
REQUIRED_PEER_CHECK_PREFIXES = (
    "private_dir_other_read_denied",
    "private_dir_other_write_denied",
)
PROVENANCE_LOCAL = "machine-local-session"
PROVENANCE_TRANSCRIBED = "operator-transcribed"

# 跨用户写探针不再创建文件：改为对目录做一次**非破坏性**的写权限访问检查
# （CreateFileW 请求 ``FILE_ADD_FILE``，``FILE_FLAG_OPEN_REPARSE_POINT`` 不跟随），
# 因此不存在「沿 junction 写穿」或「TOCTOU 窗口内写入任意路径」的可能。
PROBE_WRITE_PREFIX = "g0-probe-"  # 仅保留给旧结果文件的识别/清理逻辑
# LookupAccountSidW 的 SID_NAME_USE 取值。
_SID_TYPE_USER = 1
_SID_TYPE_ALIAS = 4  # 本机组（BUILTIN\Administrators 属此类）
_SID_TYPE_WELL_KNOWN_GROUP = 5

# 共享区在 prepare 时必须被记录的三个文件（缺一即视为 manifest 被改写/残缺）。
REQUIRED_SHARED_FILES = (
    "app/halcon-mcp.exe",
    "config/config.toml",
    "data/knowledge.db",
)

# TokenElevationType（GetTokenInformation 类 18）取值。
TOKEN_ELEVATION_DEFAULT = 1  # 非 UAC 拆分令牌（真实标准用户 / UAC 关闭的管理员）
TOKEN_ELEVATION_FULL = 2  # UAC 拆分，已提权
TOKEN_ELEVATION_LIMITED = 3  # UAC 拆分，未提权（过滤令牌）
# TokenGroups 中 SID_AND_ATTRIBUTES.Attributes 的位。
_SE_GROUP_ENABLED = 0x00000004
_SE_GROUP_USE_FOR_DENY_ONLY = 0x00000010

# 身份分类（可读字符串，直接写进检查 detail，便于人工复核）。
IDENTITY_STANDARD_USER = "standard-user"
IDENTITY_UAC_FILTERED_ADMIN = "uac-filtered-admin"
IDENTITY_ELEVATED_ADMIN = "elevated-admin"
IDENTITY_ADMIN_ACCOUNT = "admin-account"
IDENTITY_UNKNOWN = "unknown"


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
    # 证据来源：本会话实测（machine-local-session）还是操作者转写（operator-transcribed）。
    evidence_provenance: str = ""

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
            "evidence_provenance": self.evidence_provenance,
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


def _result_digest(payload: dict[str, Any]) -> str:
    """结果文件的规范化摘要（排除 ``result_sha256`` 自身）。

    这是一个**完整性/自洽性**校验：能发现手改后忘记重算、或复制时的截断，
    但**不能**证明内容真实——对端结果仍是操作者转写的 attested 证据。
    """
    core = {k: v for k, v in payload.items() if k != "result_sha256"}
    return hashlib.sha256(
        json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _manifest_digest(manifest: dict[str, Any]) -> str:
    """manifest 的规范化摘要（排除 ``manifest_sha256`` 自身）。

    与 ``_result_digest`` 同样只是**自洽性**校验：沙箱所有者保留
    ``WRITE_DAC``/写权限，能改文件并重算摘要。它只能发现「改了没重算」，
    **不能**证明 manifest 未被篡改；真正的证据门禁是 ``evaluate_sandbox``
    里的实时身份与实时所有者校验。
    """
    core = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    return hashlib.sha256(
        json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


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
    if st.st_nlink != 1:
        # 硬链接可让「校验的 marker」与「后续写入的 marker」不是同一份内容。
        raise ProbePathError(f"refusing marker with {st.st_nlink} hard links: {marker}")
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
    if require_owner and not _may_act_as_owner(owner):
        raise ProbePathError(f"only the sandbox owner may perform this stage: {target}")
    return target


def _may_act_as_owner(owner_sid: str) -> bool:
    """判断当前会话能否以「所有者」身份执行所有权校验类阶段。

    ``admin-owned`` 沙箱的根属于 `BUILTIN\\Administrators`：此时只有**提权**会话
    才能代表所有者执行 evaluate / cleanup；未提权的普通用户（哪怕账号在管理员组）
    一律拒绝。
    """
    if owner_sid.upper() == probe.current_user_sid().upper():
        return True
    return owner_sid.upper() == _ADMINS_SID and probe.is_elevated()


def _default_sandbox() -> Path:
    stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    return probe.probe_subtree_root() / f"{SANDBOX_PREFIX}{stamp}-{uuid.uuid4().hex[:8]}"


def _write_marker(
    root: Path, *, sandbox_id: str, stage: str, owner_sid: str | None = None
) -> None:
    """写 marker。

    ``owner_sid`` 是**目录最终所有者**：默认是当前用户；``admin_owned`` 模式下
    根会被移交给 Administrators，此时必须记录 ``S-1-5-32-544``，否则后续阶段的
    所有者校验会把合法沙箱判成伪造。
    """
    payload = {
        "magic": PROBE_MARKER_MAGIC,
        "run_id": root.name,
        "user_sid": owner_sid or probe.current_user_sid(),
        "created_at": datetime.now(UTC).isoformat(),
        "note": "Created by halcon_mcp.security.cross_user; safe to delete only by its owner.",
        "stage": stage,
        "sandbox_id": sandbox_id,
    }
    (root / PROBE_MARKER_NAME).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _update_stage(root: Path, stage: str, *, owner_sid: str | None = None) -> None:
    """更新 marker 的 stage 字段（仅在所有者且 ACL 允许时可行）。"""
    data = _read_marker(root)
    data[MARKER_STAGE_KEY] = stage
    if owner_sid:
        data["user_sid"] = owner_sid
    (root / PROBE_MARKER_NAME).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _finalize_stage(root: Path, stage: str, *, owner_sid: str | None = None) -> None:
    """在 ACL 收紧**之后**写终态阶段。

    ``probe._grant_users_read_only`` 会把根 ACL 重置为「SYSTEM/Administrators F +
    Users RX」，准备者因此失去写权限。这里只对 **marker 这一个控制文件**恢复
    系统/管理员与准备者的完全控制，**不放宽任何共享业务路径**；marker 本来就是
    准备者自己的状态文件（准备者保留 WRITE_DAC，放宽它不增加能力）。
    """
    from halcon_mcp.security.probe import _ADMINS_SID, _SYSTEM_SID

    marker = root / PROBE_MARKER_NAME
    writer_sid = probe.file_owner_sid(marker)
    probe._grant(
        marker,
        f"*{_SYSTEM_SID}:F",
        f"*{_ADMINS_SID}:F",
        f"*{writer_sid}:F",
    )
    _update_stage(root, stage, owner_sid=owner_sid)


# ---------------------------------------------------------------------------
# 身份与权限探测（只读，不改任何 ACL）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IdentityInfo:
    """身份判定结果：把「本会话是什么身份」拆成四个可验证的 OS 事实。

    判定**不使用** ``TokenLinkedToken`` 的有无（第九轮 P0 新-3 的根因）：
    只有 UAC 拆分令牌才有链接令牌，而**真实标准用户账户根本没有拆分令牌**，
    用「没有链接令牌」推断身份会把标准用户永久判成非标准用户，使整条 G0
    验证链不可达。

    这里改用三个互相独立的事实：

    1. ``elevated``：``shell32.IsUserAnAdmin()``（令牌是否处于提权状态）；
    2. ``elevation_type``：``TokenElevationType``（1=Default 非拆分，
       2=Full 提权，3=Limited 过滤）；
    3. ``admin_membership``：当前用户 SID 在**本机 Administrators 组**里的
       形态（``enabled`` / ``deny-only``（UAC 过滤令牌）/ ``absent`` / ``unknown``）。

    ``elevation_type == Default`` 且 ``admin_membership == absent`` → 真实标准用户。
    其余组合（含任何 ``unknown``）都不算标准用户。
    """

    elevated: bool
    token_in_administrators: bool
    account_in_administrators: bool | None
    account_probe: str
    # 令牌中可用于「绕过所有者/ACL」的特权（SeRestore/SeTakeOwnership/SeBackup/
    # SeSecurity）。非空表示本会话无法用「所有者不匹配」排除伪造。
    bypass_privileges: tuple[str, ...] = ()
    # TokenElevationType 原始值；``None`` 表示查询失败。
    elevation_type: int | None = None
    # Administrators 组成员形态：``enabled`` / ``deny-only`` / ``absent`` / ``unknown``。
    admin_membership: str = "unknown"
    # 便于人工复核的 SID。
    user_sid: str = ""

    @property
    def is_standard_user(self) -> bool:
        """只有「非拆分令牌 + 确认不在本机管理员组 + 无绕过特权」才算标准用户。

        属性**自身**也要 fail closed：即使调用方传入了自相矛盾的输入
        （``elevated=True`` 或 ``token_in_administrators=True``，却声称
        ``admin_membership="absent"``），也绝不能返回 True。真实 API 下这两者不会
        同时出现，但属性不能依赖「上游一定自洽」这种默契（第十轮复验 P3-A）。
        """
        if self.bypass_privileges:
            return False
        if self.elevated or self.token_in_administrators:
            # 提权令牌 / 令牌里持有启用的 Administrators：无论其它字段怎么写都不是标准用户。
            return False
        if self.account_in_administrators is True:
            return False
        if self.admin_membership != "absent":
            # enabled = 管理员账号；deny-only = UAC 过滤的管理员账号；
            # unknown = 判定不了 → fail closed。
            return False
        if self.elevation_type is None:
            return False
        # 只有 Default（非拆分）令牌 + 不在管理员组，才是真实标准用户账户。
        return self.elevation_type == TOKEN_ELEVATION_DEFAULT

    @property
    def classification(self) -> str:
        """返回可读身份分类（写进检查 detail，便于人工核对）。"""
        if self.elevation_type == TOKEN_ELEVATION_FULL or self.elevated:
            return IDENTITY_ELEVATED_ADMIN
        if self.elevation_type == TOKEN_ELEVATION_LIMITED:
            return IDENTITY_UAC_FILTERED_ADMIN
        if self.elevation_type == TOKEN_ELEVATION_DEFAULT:
            if self.admin_membership == "absent":
                return IDENTITY_STANDARD_USER
            if self.admin_membership == "enabled":
                # UAC 关闭时管理员账号只有一个（非拆分）令牌。
                return IDENTITY_ADMIN_ACCOUNT
            return IDENTITY_UNKNOWN
        return IDENTITY_UNKNOWN

    def detail(self) -> str:
        text = (
            f"elevated={self.elevated} "
            f"token_admin={self.token_in_administrators} "
            f"account_admin={self.account_in_administrators} "
            f"probe={self.account_probe} "
            f"elevation_type={self.elevation_type} "
            f"admin_membership={self.admin_membership} "
            f"class={self.classification}"
        )
        if self.user_sid:
            text += f" sid={self.user_sid}"
        if self.bypass_privileges:
            text += f" bypass_privileges={','.join(self.bypass_privileges)}"
        return text


def lookup_account_sid(sid: str) -> tuple[bool, str]:
    """把 SID 解析为本机账户（``SidTypeUser``）；解析不出即视为「非真实账户」。

    ``users/`` 根允许任何登录用户创建任意名字的子目录，所以「目录名叫
    ``S-1-5-21-...``」什么也不能证明。真正的对端账户 SID 一定能在本机
    ``LookupAccountSidW`` 下解析成 ``SidTypeUser``；伪造的随机 SID 解析失败
    （本仓库实测错误码 1332）。
    """
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.ConvertStringSidToSidW.argtypes = [wt.LPWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertStringSidToSidW.restype = wt.BOOL
    advapi32.LookupAccountSidW.argtypes = [
        wt.LPWSTR,
        ctypes.c_void_p,
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.LookupAccountSidW.restype = wt.BOOL

    psid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
        return False, f"invalid SID ({sid})"
    name = ctypes.create_unicode_buffer(256)
    domain = ctypes.create_unicode_buffer(256)
    size = wt.DWORD(256)
    domain_size = wt.DWORD(256)
    use = wt.DWORD(0)
    ok = advapi32.LookupAccountSidW(
        None, psid, name, ctypes.byref(size), domain, ctypes.byref(domain_size), ctypes.byref(use)
    )
    if not ok:
        return False, f"LookupAccountSid failed (err={ctypes.get_last_error()})"
    if int(use.value) != _SID_TYPE_USER:
        return False, f"not a user account (SID_NAME_USE={use.value})"
    return True, f"{domain.value}\\{name.value}"


def _account_name_for_sid(sid: str) -> tuple[bool, str, str, int]:
    """``LookupAccountSidW`` 的原始结果：``(ok, domain, name, sid_name_use)``。

    失败时 ``ok=False``，调用方必须视为不可判定（不能退回英文硬编码名）。
    """
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.ConvertStringSidToSidW.argtypes = [wt.LPWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertStringSidToSidW.restype = wt.BOOL
    advapi32.LookupAccountSidW.argtypes = [
        wt.LPWSTR,
        ctypes.c_void_p,
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.LookupAccountSidW.restype = wt.BOOL
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    psid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
        return False, "", "", -1
    try:
        name = ctypes.create_unicode_buffer(256)
        domain = ctypes.create_unicode_buffer(256)
        size = wt.DWORD(256)
        domain_size = wt.DWORD(256)
        use = wt.DWORD(0)
        ok = advapi32.LookupAccountSidW(
            None,
            psid,
            name,
            ctypes.byref(size),
            domain,
            ctypes.byref(domain_size),
            ctypes.byref(use),
        )
        if not ok:
            return False, "", "", -1
        return True, domain.value, name.value, int(use.value)
    finally:
        kernel32.LocalFree(psid)


def _sid_for_account_name(account: str) -> tuple[bool, str]:
    """``LookupAccountNameW``：账户名 → SID 字符串；失败返回 ``(False, "")``。"""
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.LookupAccountNameW.argtypes = [
        wt.LPCWSTR,
        wt.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wt.DWORD),
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.LookupAccountNameW.restype = wt.BOOL
    sid_buffer = ctypes.create_string_buffer(68)
    sid_size = wt.DWORD(68)
    domain = ctypes.create_unicode_buffer(256)
    domain_size = wt.DWORD(256)
    use = wt.DWORD(0)
    ok = advapi32.LookupAccountNameW(
        None,
        account,
        sid_buffer,
        ctypes.byref(sid_size),
        domain,
        ctypes.byref(domain_size),
        ctypes.byref(use),
    )
    if not ok:
        return False, ""
    from halcon_mcp.security.acl import sid_to_string

    return True, sid_to_string(ctypes.cast(sid_buffer, ctypes.c_void_p))


def _net_local_group_members(group_name: str) -> tuple[int, list[str]]:
    """``NetLocalGroupGetMembers``：返回 ``(rc, 成员 SID 列表)``。

    单独抽出来是为了让「组名从哪来」可以在单测里被断言/替换（不依赖真实本机组）。
    """
    import ctypes

    netapi32 = ctypes.WinDLL("netapi32", use_last_error=True)

    class _Members(ctypes.Structure):
        _fields_ = [("sid", ctypes.c_void_p)]

    netapi32.NetLocalGroupGetMembers.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_byte)),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    netapi32.NetLocalGroupGetMembers.restype = ctypes.c_long
    netapi32.NetApiBufferFree.argtypes = [ctypes.c_void_p]

    buf = ctypes.POINTER(ctypes.c_byte)()
    read = ctypes.c_uint32(0)
    total = ctypes.c_uint32(0)
    rc = netapi32.NetLocalGroupGetMembers(
        None,
        group_name,
        0,
        ctypes.byref(buf),
        0xFFFFFFFF,
        ctypes.byref(read),
        ctypes.byref(total),
        None,
    )
    if rc != 0:
        return int(rc), []
    from halcon_mcp.security.acl import sid_to_string

    try:
        entries = ctypes.cast(buf, ctypes.POINTER(_Members))
        return 0, [sid_to_string(entries[index].sid) for index in range(read.value)]
    finally:
        netapi32.NetApiBufferFree(buf)


def _local_administrators() -> list[str] | None:
    """枚举本机 Administrators 组成员 SID；失败返回 ``None``（由调用方 fail closed）。

    **不硬编码英文组名**：``NetLocalGroupGetMembers`` 按**本机本地化**组名查找，
    在德/法/中文等界面上 ``"Administrators"`` 并不存在（本仓库实测中文系统上传
    ``"管理员"`` 返回 2220）。因此先用 well-known SID ``S-1-5-32-544`` 经
    ``LookupAccountSidW`` 取**本机当前组名**再查询；解析失败或 SID_NAME_USE 不是
    ``SidTypeAlias(4)``/``SidTypeWellKnownGroup(5)`` 时返回 ``None``，绝不退回英文名
    ——宁可显式不可判定，也不要因本地化错误去「信任」一个查错的组。
    """
    ok, _domain, group_name, use = _account_name_for_sid(_ADMINS_SID)
    if not ok or not group_name or use not in (_SID_TYPE_ALIAS, _SID_TYPE_WELL_KNOWN_GROUP):
        # 拿不到本地化的 Administrators 组名 → 不可判定（不猜、不回退英文）。
        return None
    rc, members = _net_local_group_members(group_name)
    if rc != 0:
        return None
    return members


def _risky_privileges() -> list[str]:
    """返回当前**进程令牌**中存在的「可绕过所有者/ACL」特权名（只读查询）。

    ``SeRestorePrivilege`` 允许把任意对象的所有者写成任意账户，
    ``SeTakeOwnershipPrivilege`` 允许夺取所有权，``SeBackupPrivilege`` 允许绕过
    DACL 读取。持有其中任何一项的会话，都无法用「目录所有者 != 被冒充的 SID」
    来排除伪造（本工具判断跨用户隔离的核心依据）。因此这类会话必须
    fail closed：结论上限 UNVERIFIED，且跨用户拒绝证据不予采信。
    """
    import ctypes
    import ctypes.wintypes as wt

    wanted = (
        "SeRestorePrivilege",
        "SeTakeOwnershipPrivilege",
        "SeBackupPrivilege",
        "SeSecurityPrivilege",
    )
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Luid(ctypes.Structure):
        _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

    class _LuidAndAttributes(ctypes.Structure):
        # TOKEN_PRIVILEGES 在内存中是**紧凑**排布（12 字节/项），必须显式 pack，
        # 否则 ctypes 会按 LUID 的 8 字节对齐补到 16 字节，读越界。
        _pack_ = 4
        _fields_ = [("Luid", _Luid), ("Attributes", wt.DWORD)]

    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL
    advapi32.LookupPrivilegeValueW.argtypes = [wt.LPWSTR, wt.LPWSTR, ctypes.POINTER(_Luid)]
    advapi32.LookupPrivilegeValueW.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return list(wanted)  # 查不到就按「可能有」处理（fail closed）
    try:
        size = wt.DWORD(0)
        advapi32.GetTokenInformation(token, 3, None, 0, ctypes.byref(size))  # TokenPrivileges
        if not size.value:
            return list(wanted)
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token, 3, buf, size.value, ctypes.byref(size)
        ):
            return list(wanted)
        count = ctypes.cast(buf, ctypes.POINTER(wt.DWORD)).contents.value
        # TOKEN_PRIVILEGES = { DWORD PrivilegeCount; LUID_AND_ATTRIBUTES[count] }，
        # 条目从偏移 4 开始、每项 12 字节（_pack_=4）。
        header = ctypes.sizeof(wt.DWORD)
        stride = ctypes.sizeof(_LuidAndAttributes)
        if header + count * stride > len(buf.raw):
            return list(wanted)  # 结构尺寸不符：fail closed
        entries = [
            _LuidAndAttributes.from_buffer(buf, header + index * stride)
            for index in range(count)
        ]
        present: list[str] = []
        for name in wanted:
            luid = _Luid()
            if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                continue
            if any(
                entry.Luid.LowPart == luid.LowPart and entry.Luid.HighPart == luid.HighPart
                for entry in entries
            ):
                present.append(name)
        return present
    finally:
        kernel32.CloseHandle(token)


def _token_in_administrators() -> bool:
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
        return bool(member)
    finally:
        ctypes.windll.kernel32.LocalFree(psid)


def _elevation_type() -> int | None:
    """读取 ``TokenElevationType``（类 18）；失败返回 ``None``（调用方 fail closed）。"""
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)  # TOKEN_QUERY
    ):
        return None
    try:
        value = wt.DWORD(0)
        returned = wt.DWORD(0)
        ok = advapi32.GetTokenInformation(
            token, 18, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(returned)
        )
        if not ok:
            return None
        return int(value.value)
    finally:
        kernel32.CloseHandle(token)


def _admin_group_in_token() -> str | None:
    """看当前**令牌**的 ``TokenGroups`` 里 Administrators 的形态。

    返回 ``"enabled"``（提权令牌/非拆分管理员令牌）、``"deny-only"``
    （UAC 过滤令牌，组仅用于拒绝）、``"absent"``（令牌里根本没有该组）、
    查询失败返回 ``None``。
    """
    import ctypes
    import ctypes.wintypes as wt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]

    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    from halcon_mcp.security.acl import sid_to_string

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return None
    try:
        size = wt.DWORD(0)
        advapi32.GetTokenInformation(token, 2, None, 0, ctypes.byref(size))  # TokenGroups
        if not size.value:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 2, buf, size.value, ctypes.byref(size)):
            return None
        count = ctypes.cast(buf, ctypes.POINTER(wt.DWORD)).contents.value
        # TOKEN_GROUPS = { DWORD GroupCount; SID_AND_ATTRIBUTES Groups[] }，
        # 数组按指针对齐（x64 上从偏移 8 开始）。
        header = ctypes.sizeof(ctypes.c_void_p)
        stride = ctypes.sizeof(_SidAndAttributes)
        if header + count * stride > len(buf.raw):
            return None
        entries = ctypes.cast(
            ctypes.addressof(buf) + header, ctypes.POINTER(_SidAndAttributes)
        )
        found: str | None = None
        for index in range(count):
            entry = entries[index]
            if not entry.Sid:
                continue
            if sid_to_string(entry.Sid).upper() != _ADMINS_SID.upper():
                continue
            attrs = entry.Attributes
            if attrs & _SE_GROUP_ENABLED:
                found = "enabled"
            elif attrs & _SE_GROUP_USE_FOR_DENY_ONLY:
                found = "deny-only"
        return found or "absent"
    finally:
        kernel32.CloseHandle(token)


def _current_user_account_name() -> tuple[bool, str]:
    """用**令牌 SID** 解析当前帐户名（``DOMAIN\\user``），绝不读 ``USERNAME``。

    环境变量可以被任意设置（``USERNAME=no-such-user`` 或 ``USERNAME=其他标准用户``），
    用它去查本机组会把「我是谁」这个问题交给调用环境。这里改为
    ``GetTokenInformation(TokenUser)`` 的 SID → ``LookupAccountSidW``，得到的是
    **内核认定的账户身份**，与进程环境无关。

    域账户同样适用：解析结果形如 ``CONTOSO\\alice``，可直接传给
    ``NetUserGetLocalGroups``；若域不可达导致查询失败，调用方按「不可判定」处理。
    """
    sid = probe.current_user_sid()
    ok, domain, name, use = _account_name_for_sid(sid)
    if not ok or not name or use not in (_SID_TYPE_USER,):
        return False, f"cannot resolve current token SID {sid}"
    if domain:
        return True, f"{domain}\\{name}"
    return True, name


def _net_user_get_local_groups(account: str) -> tuple[int, list[str]]:
    """``NetUserGetLocalGroups(LG_INCLUDE_INDIRECT)``：返回 ``(rc, 本机组名列表)``。"""
    import ctypes
    import ctypes.wintypes as wt

    netapi32 = ctypes.WinDLL("netapi32", use_last_error=True)

    class _LocalGroupInfo(ctypes.Structure):
        _fields_ = [("name", wt.LPWSTR)]

    netapi32.NetUserGetLocalGroups.argtypes = [
        wt.LPCWSTR,
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_byte)),
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD),
    ]
    netapi32.NetUserGetLocalGroups.restype = ctypes.c_long
    netapi32.NetApiBufferFree.argtypes = [ctypes.c_void_p]

    buf_ptr = ctypes.POINTER(ctypes.c_byte)()
    read = wt.DWORD(0)
    total = wt.DWORD(0)
    rc = netapi32.NetUserGetLocalGroups(
        None,
        account,
        0,
        0x0001,  # LG_INCLUDE_INDIRECT
        ctypes.byref(buf_ptr),
        0xFFFFFFFF,
        ctypes.byref(read),
        ctypes.byref(total),
    )
    if rc != 0:
        return int(rc), []
    try:
        entries = ctypes.cast(buf_ptr, ctypes.POINTER(_LocalGroupInfo))
        return 0, [entries[index].name for index in range(read.value)]
    finally:
        netapi32.NetApiBufferFree(buf_ptr)


def _local_groups_of_current_user() -> list[str] | None:
    """用 ``NetUserGetLocalGroups(LG_INCLUDE_INDIRECT)`` 取当前用户的本机组 SID。

    ``NetLocalGroupGetMembers(Administrators 组名)`` 只返回**直接**成员。若用户是
    「本机组的成员组」的成员（例如域组被加入了 Administrators），直接成员列表
    里看不到本人。这里用反向查询（用户 → 本机组，含间接）补上这一层，
    把组名解析成 SID 后与 `S-1-5-32-544` 比对。

    身份来源是**令牌 SID**（见 :func:`_current_user_account_name`），不是
    ``USERNAME`` 环境变量；因此把 ``USERNAME`` 改成别的标准用户也不会让管理员
    被洗白。

    任一环节失败返回 ``None``（调用方 fail closed → 显式 UNVERIFIED）。
    """
    resolved, user = _current_user_account_name()
    if not resolved:
        return None

    rc, names = _net_user_get_local_groups(user)
    if rc != 0 and "\\" in user:
        # 某些环境（本地账户名带计算机前缀 / 域不可达）只接受裸账户名。
        # 裸名是**有歧义**的（同名本地账户 ≠ 域账户），因此回退前必须先证明
        # 「裸名解析回同一个 SID」；否则宁可不判定。
        bare = user.split("\\", 1)[1]
        resolved_bare, bare_sid = _sid_for_account_name(bare)
        if not resolved_bare or bare_sid.upper() != probe.current_user_sid().upper():
            return None
        rc, names = _net_user_get_local_groups(bare)
    if rc != 0:
        return None

    sids: list[str] = []
    for name in names:
        ok, sid = _sid_for_account_name(name)
        if not ok or not sid:
            return None  # 组名解析不出 SID → 无法排除间接管理员
        sids.append(sid)
    return sids


def _account_in_administrators() -> tuple[bool | None, str]:
    """判定**账号**是否属于本机 Administrators（不依赖 ``TokenLinkedToken``）。

    组合两个互相独立的 OS 事实，避免第九轮 P0 新-3 的「标准用户永远不可达」：

    1. 令牌里 Administrators 的形态（``TokenGroups``）：``enabled`` → 账号是
       管理员且当前令牌就有权限；``deny-only`` → UAC 过滤的管理员账号；
       ``absent`` → 当前令牌不含该组。
    2. ``NetLocalGroupGetMembers("Administrators")`` 的成员 SID 列表：当前用户
       SID 在其中即说明**账号**属于管理员组（这是账号级事实，与令牌拆分无关）。

    两者都成功时才给出确定结论；任一失败返回 ``None``（fail closed）。
    """
    sid = probe.current_user_sid()
    members = _local_administrators()
    token_form = _admin_group_in_token()
    indirect = _local_groups_of_current_user()
    if members is None or token_form is None or indirect is None:
        return None, (
            "membership-unknown("
            f"token_groups={token_form}, local_group={'ok' if members else 'unavailable'}, "
            f"user_groups={'ok' if indirect else 'unavailable'})"
        )
    in_group = sid.upper() in {item.upper() for item in members} or (
        _ADMINS_SID.upper() in {item.upper() for item in indirect}
    )
    if in_group:
        # 账号在组里：区分「令牌里启用」与「仅用于拒绝（UAC 过滤）」。
        form = "deny-only" if token_form == "deny-only" else "enabled"
        return True, f"local-group:{form}"
    if token_form != "absent":
        # 组成员列表说不在、令牌里却有该组 —— 两个事实冲突，不能猜。
        return None, f"membership-conflict(token_groups={token_form}, local_group=absent)"
    return False, "local-group:absent"


def identity_info() -> IdentityInfo:
    """实时身份探测（每次调用都重新读取 OS 事实，不缓存、不信 manifest）。"""
    elevated = probe.is_elevated()
    bypass = tuple(_risky_privileges())
    token_admin = _token_in_administrators()
    elevation_type = _elevation_type()
    user_sid = probe.current_user_sid()
    account_admin, reason = _account_in_administrators()
    membership = "unknown"
    if account_admin is True:
        membership = "deny-only" if "deny-only" in reason else "enabled"
    elif account_admin is False:
        membership = "absent"
    if token_admin and membership == "unknown":
        # 令牌明确持有启用的 Administrators，即使组枚举失败也可确定是管理员。
        membership = "enabled"
        account_admin = True
        reason = "token-membership"
    return IdentityInfo(
        elevated=elevated,
        token_in_administrators=token_admin,
        account_in_administrators=account_admin,
        account_probe=reason,
        bypass_privileges=bypass,
        elevation_type=elevation_type,
        admin_membership=membership,
        user_sid=user_sid,
    )


def is_standard_user() -> bool:
    """账号级标准用户判定（见 ``IdentityInfo`` 的说明）。

    当前实现要求：**非 UAC 拆分令牌 + 不在本机 Administrators 组 + 无绕过特权**。
    真实标准用户账户正是这个形状；管理员账号（无论是否提权）都不满足。
    """
    return identity_info().is_standard_user


@dataclass(frozen=True)
class AccessAttempt:
    """一次真实文件访问尝试的结果（只记录错误类型，不记录文件内容）。"""

    ok: bool
    winerror: int | None
    detail: str

    @property
    def denied(self) -> bool:
        """只认真正的 ``ERROR_ACCESS_DENIED``。"""
        return not self.ok and self.winerror == ERROR_ACCESS_DENIED

    @property
    def missing(self) -> bool:
        return not self.ok and self.winerror in (
            ERROR_FILE_NOT_FOUND,
            ERROR_PATH_NOT_FOUND,
            ERROR_INVALID_NAME,
        )

    @property
    def undetermined(self) -> bool:
        """既不是拒绝也不是缺失（例如共享冲突、设备错误）：不算任何一侧的证据。"""
        return not self.ok and not self.denied and not self.missing


def _winerror_of(exc: OSError) -> int | None:
    """取 Win32 错误码。

    Python 3.12 上 ``pathlib``/``open`` 抛出的 ``OSError`` 常常只有 ``errno``，
    ``winerror`` 为 ``None``；直接读 ``getattr(exc, "winerror", "?")`` 会把
    「文件不存在」误记成 `None`（真实审查报告 P1 追加-2）。这里按 errno 回退，
    并对未识别的 errno 返回 ``None``（调用方按「不可判定」处理，绝不当成拒绝）。
    """
    winerror = getattr(exc, "winerror", None)
    if isinstance(winerror, int):
        return winerror
    return _ERRNO_TO_WINERROR.get(getattr(exc, "errno", None) or 0)


_ERRNO_TO_WINERROR = {
    2: ERROR_FILE_NOT_FOUND,  # ENOENT
    13: ERROR_ACCESS_DENIED,  # EACCES
    22: ERROR_INVALID_NAME,  # EINVAL（非法名字）
}


def _attempt(path: Path, mode: str, data: bytes = b"") -> AccessAttempt:
    try:
        if mode == "r":
            with path.open("rb") as handle:
                handle.read(1)
        else:
            with path.open("ab") as handle:
                handle.write(data or b"x")
    except OSError as exc:
        winerror = _winerror_of(exc)
        return AccessAttempt(False, winerror, f"{exc.__class__.__name__}({winerror}): {exc.strerror}")
    return AccessAttempt(True, None, "succeeded")


def _try_read_bytes(path: Path) -> AccessAttempt:
    """尝试读取；**只回报结果类型，绝不回显内容**（防止泄漏他人日志）。"""
    return _attempt(path, "r")


def _try_append(path: Path, data: bytes = b"x") -> AccessAttempt:
    return _attempt(path, "w", data)


def _try_create_exclusive(path: Path, data: bytes = b"x") -> AccessAttempt:
    """独占创建新文件（``O_EXCL``）：绝不打开既有文件，因此不跟随文件重解析点。

    保留给「共享区布局自检」等**沙箱内**用途。跨用户探针已改用
    :func:`_access_check`（完全不写盘），见其文档。
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except OSError as exc:
        winerror = _winerror_of(exc)
        return AccessAttempt(False, winerror, f"{exc.__class__.__name__}({winerror}): {exc.strerror}")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except OSError as exc:
        winerror = _winerror_of(exc)
        return AccessAttempt(False, winerror, f"{exc.__class__.__name__}({winerror}): {exc.strerror}")
    return AccessAttempt(True, None, "succeeded")


# CreateFileW 常量（winnt.h）
_FILE_READ_DATA = 0x0001
_FILE_ADD_FILE = 0x0002  # 目录上等价于 FILE_WRITE_DATA
_READ_CONTROL = 0x00020000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_SHARE_ALL = 0x00000007
_OPEN_EXISTING = 3
_INVALID_HANDLE = 0xFFFFFFFFFFFFFFFF
_FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400


def _access_check(path: Path, access: int, *, directory: bool) -> AccessAttempt:
    """用 ``CreateFileW`` 申请访问权，让**内核按真实令牌+DACL** 判定允许/拒绝。

    这替代了早先「实际写一个探针文件 / 实际读 1 字节」的做法，带来两个硬性改进：

    - **完全不写盘**：不再沿 junction 写穿（第八轮 P1 新-1），也不再存在
      「TOCTOU 窗口内写穿到任意路径」（第九轮 P2 新-5）。
    - **不跟随重解析点**：``FILE_FLAG_OPEN_REPARSE_POINT`` 打开的是 link 本身，
      随后用 ``FileAttributeTagInfo`` 复核 ``ReparseTag``；一旦发现是重解析点
      就判为不可采信（不走 target）。

    仍然只回报错误类型，绝不读取或回显任何文件内容。
    """
    import ctypes
    import ctypes.wintypes as wt

    class _TagInfo(ctypes.Structure):
        _fields_ = [("FileAttributes", wt.DWORD), ("ReparseTag", wt.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
        wt.DWORD,
        wt.HANDLE,
    ]
    kernel32.CreateFileW.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.GetFileInformationByHandleEx.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
    ]
    kernel32.GetFileInformationByHandleEx.restype = wt.BOOL

    flags = _FILE_FLAG_OPEN_REPARSE_POINT | (
        _FILE_FLAG_BACKUP_SEMANTICS if directory else 0
    )
    handle = kernel32.CreateFileW(
        str(path), access, _FILE_SHARE_ALL, None, _OPEN_EXISTING, flags, None
    )
    error = ctypes.get_last_error()
    if not handle or handle == _INVALID_HANDLE:
        return AccessAttempt(False, error, f"CreateFileW(err={error})")
    try:
        info = _TagInfo()
        ok = kernel32.GetFileInformationByHandleEx(
            handle,
            _FILE_ATTRIBUTE_TAG_INFO_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        verdict = _tag_query_verdict(bool(ok), int(info.FileAttributes), int(info.ReparseTag))
        if verdict is not None:
            return verdict
    finally:
        kernel32.CloseHandle(handle)
    return AccessAttempt(True, None, "access granted")


def _tag_query_verdict(
    ok: bool, file_attributes: int, reparse_tag: int
) -> AccessAttempt | None:
    """把 ``FileAttributeTagInfo`` 的查询结果翻译成结论；``None`` 表示「确认是普通对象」。

    抽成纯函数是为了让「查询失败」「是重解析点」两条分支都能被单测直接覆盖
    （真实 Win32 调用不可注入失败）。语义（第十轮 P3-B）：

    - ``ok=False``（连属性都读不到）→ **不可判定**，无错误码 → ``undetermined``
      → 下游映射为 ``NOT_RUN``，绝不 ``PASS``，也不再被误报成「隔离失效 FAIL」。
    - 命中重解析点 → 拒绝采信（不跟随 target）。
    - 其余 → ``None``，由调用方按「访问成功」继续。
    """
    if not ok:
        return AccessAttempt(
            False, None, "不可判定: 无法读取文件属性（GetFileInformationByHandleEx 失败）"
        )
    if file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT or reparse_tag:
        return AccessAttempt(
            False, None, f"拒绝采信: 目标是重解析点（tag={reparse_tag:#x}，拒绝跟随）"
        )
    return None


def _is_reparse(path: Path) -> bool:
    return probe._is_reparse_point(path)


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------


def prepare_sandbox(
    root: Path | None = None,
    *,
    admin_owned: bool = False,
    allow_admin_account: bool = False,
) -> tuple[Path, StageReport]:
    """创建沙箱并按 M0 安装布局设置 ACL（**唯一**会改 ACL 的阶段）。

    ``admin_owned=False``（默认，普通用户模式）：沙箱根由当前普通用户拥有，
    因此该用户保留 ``WRITE_DAC``，可在任意时刻自授权限后篡改共享区。该模式只能
    验证「不主动改 DACL 时的普通 IO 隔离」，**不等价于** Per-Machine 安装模型。

    ``admin_owned=True``（管理员准备模式）：要求当前会话已提权；建成后把沙箱根与
    共享区的所有者改为 Administrators 组并只给普通用户 RX，从而模拟真实安装根。
    该模式会修改**本项目沙箱内**的 ACL（不碰系统目录），属于需要用户明确授权的
    操作，因此默认关闭，且必须在提权会话中显式请求。

    **该模式的结论永久封顶为 UNVERIFIED**：`evaluate`/`cleanup` 必须由提权会话
    代表 Administrators 执行，而提权会话恒非标准用户，所以它**不能**充当
    「两个标准用户」的证据来源。它证明的是 ACL 形态（管理员拥有的根下普通用户仅 RX），
    不是 G0 的跨账户隔离；真正的 G0 证据只能来自默认模式 + 两个真实标准用户。
    """
    identity = identity_info()
    non_evidential_reason = ""
    if admin_owned:
        if not identity.elevated:
            raise ProbePathError(
                "admin_owned prepare requires an elevated session; "
                "run it only after the user explicitly authorizes it"
            )
        # P1（第九轮新-4）：admin-owned 沙箱由 Administrators 拥有，`evaluate` 必须以
        # 提权会话代表所有者执行，而提权会话**恒非标准用户**。把「谁执行 evaluate」
        # 与「谁是标准用户证据来源」混为一谈会让该路径永远 VERIFIED 不了，
        # 也容易诱使有人用管理员会话冒充普通用户。
        #
        # 本工具的选择（明确、保守、不夸大）：admin-owned 只作为**Per-Machine ACL
        # 形态演练**，其结论永久封顶为 UNVERIFIED——它证明「管理员拥有的安装根下
        # 普通用户只有 RX」这一 ACL 事实，但**不构成** G0 的跨账户证据。真正的
        # G0 证据仍必须来自默认模式下两个真实标准用户各自的 as-user 会话。
        non_evidential_reason = (
            "admin-owned-sandbox: per-machine ACL drill only "
            f"({identity.detail()})"
        )
    elif not identity.is_standard_user:
        if not allow_admin_account:
            raise ProbePathError(
                "prepare must run as a standard user account "
                f"(class={identity.classification}); {identity.detail()}. "
                "标准用户 = 非 UAC 拆分令牌 + 不在本机 Administrators 组 + 无绕过特权。"
                "管理员账户（含 UAC 未提权）无法提供普通用户证据；如仅为本机演练，"
                "显式传入 allow_admin_account=True（该沙箱会被标记为非证据，永不能 VERIFIED）。"
            )
        # 显式降级：允许在只有管理员账户的开发机上演练，但整条链路的结论
        # 被永久限制为 UNVERIFIED，绝不冒充「标准用户证据」。
        non_evidential_reason = f"administrator-account: {identity.detail()}"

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
    acl_applied = False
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

        manifest = _build_manifest(
            validated,
            sandbox_id,
            admin_owned=admin_owned,
            non_evidential_reason=non_evidential_reason,
        )
        (validated / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # 与 M0 探针完全相同的 ACL 模型：共享区 Users 只读，users 根允许创建自己的 SID 目录。
        probe._grant_users_read_only(validated)
        probe._grant_users_child_creation(validated / "users")
        acl_applied = True
        if admin_owned:
            _hand_over_to_administrators(validated)
        # 阶段必须**在 ACL 成功之后**才写终态：否则 ACL 中途失败会留下「自称
        # prepared」的残骸，cleanup 不加 --force 就能删，阶段状态机失去意义。
        # admin-owned 时根的所有者已变成 Administrators，marker 必须同步记录，
        # 否则 validate_sandbox 的「marker.user_sid == 实际所有者」校验会失败。
        _finalize_stage(
            validated, "prepared", owner_sid=_ADMINS_SID if admin_owned else None
        )
    except BaseException:
        # 准备失败：先恢复所有者控制（ACL 可能已收紧），再回收本轮自建目录。
        if acl_applied:
            with contextlib.suppress(OSError, ProbeError):
                probe._restore_owner_control(validated)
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
    report.checks.append(
        Check(
            "sandbox_evidence_eligible",
            "沙箱由标准用户账号准备（可作为 G0 证据）",
            Status.NOT_RUN if non_evidential_reason else Status.PASS,
            non_evidential_reason or f"standard-account confirmed ({identity.account_probe})",
        )
    )
    report.notes.append(f"sandbox_id={sandbox_id}")
    report.notes.append(f"ownership_model={'admin-owned (per-machine simulation)' if admin_owned else 'standard-user-owned (io-only simulation)'}")
    if non_evidential_reason:
        report.notes.append(
            f"non-evidential: {non_evidential_reason}；该沙箱只能用于本机流程演练，"
            "任何阶段都不会给出 VERIFIED。"
        )
    if not admin_owned:
        report.notes.append(
            "capability-boundary: 沙箱由普通用户拥有，owner 保留 WRITE_DAC，"
            "因此本结果只证明『未主动改 DACL 时的普通 IO 隔离』，"
            "不代表 Per-Machine 安装根（管理员拥有）的威胁模型。"
        )
    report.notes.append("next: 另一个标准用户登录后执行 as-user --role B")
    return validated, report


def _hand_over_to_administrators(root: Path) -> None:
    """把沙箱根与共享区的所有者/ACL 交给 Administrators（仅 admin_owned 模式）。

    只作用于调用者显式请求的本项目沙箱。使用 ``icacls /setowner`` + ``/grant:r``，
    **不使用** ``/T``（不为整棵树递归改 ACL，避免波及子目录中的用户数据）。
    """
    from halcon_mcp.security.acl import SID_BUILTIN_USERS
    from halcon_mcp.security.probe import _ADMINS_SID, _SYSTEM_SID, _grant, _run_icacls

    shared = [root, root / "app", root / "runtime", root / "config", root / "data"]
    for path in shared:
        _run_icacls(str(path), "/setowner", f"*{_ADMINS_SID}")
        _grant(
            path,
            f"*{_SYSTEM_SID}:(OI)(CI)F",
            f"*{_ADMINS_SID}:(OI)(CI)F",
            f"*{SID_BUILTIN_USERS}:(OI)(CI)RX",
        )


def _build_manifest(
    root: Path,
    sandbox_id: str,
    *,
    admin_owned: bool = False,
    non_evidential_reason: str = "",
) -> dict[str, Any]:
    files = {
        "app/halcon-mcp.exe": _sha256(root / "app" / "halcon-mcp.exe"),
        "config/config.toml": _sha256(root / "config" / "config.toml"),
        "data/knowledge.db": _sha256(root / "data" / "knowledge.db"),
    }
    manifest: dict[str, Any] = {
        "sandbox_id": sandbox_id,
        "created_at": datetime.now(UTC).isoformat(),
        "creator_sid": probe.current_user_sid(),
        "ownership_model": "admin-owned" if admin_owned else "standard-user-owned",
        "stub_kind": "synthetic-stub-no-official-content",
        # 非空表示该沙箱来自「管理员账户」等无法作为标准用户证据的会话；
        # evaluate 见到它就把结论封顶为 UNVERIFIED（见 manifest 相关检查）。
        "non_evidential_reason": non_evidential_reason,
        "files": files,
    }
    # 自洽性摘要（不是认证）：见 ``_manifest_digest``。
    manifest["manifest_sha256"] = _manifest_digest(manifest)
    return manifest


def _load_manifest(root: Path) -> tuple[dict[str, Any], bool]:
    """读取 manifest，并返回 ``(data, digest_ok)``。

    ``digest_ok=False`` 表示摘要缺失或不自洽（被改过但没重算、或由旧版本写入）；
    调用方必须把它降级为非证据，**不能**因为「字段看起来没问题」就采信。
    """
    path = root / MANIFEST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProbePathError(f"unreadable manifest in {root}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ProbePathError(f"malformed manifest in {root}")
    declared = data.get("manifest_sha256")
    digest_ok = isinstance(declared, str) and bool(declared) and declared == _manifest_digest(data)
    return data, digest_ok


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
    """在**当前登录用户**的会话中采集允许/拒绝证据；只写自己的私有目录。

    结论上限恒为 ``UNVERIFIED``：单个会话无法证明「另一个用户拿不到我的数据」，
    真正的 ``VERIFIED`` 只能由 ``evaluate_sandbox`` 在两侧证据齐全时产出。
    """
    role = role.upper()
    if role not in ("A", "B"):
        raise ValueError(f"role must be A or B, got {role!r}")
    root = validate_sandbox(sandbox, require_owner=False)
    marker = _read_marker(root)
    sandbox_id = str(marker.get("sandbox_id", ""))
    manifest, manifest_digest_ok = _load_manifest(root)
    sid = probe.current_user_sid()

    report = _identity_report("as-user", str(root), sandbox_id, role)
    identity = identity_info()
    report.checks.append(
        Check(
            "identity_is_standard_user",
            "真实标准用户（非拆分令牌 + 不在本机 Administrators + 无绕过特权）",
            Status.PASS if identity.is_standard_user else Status.FAIL,
            identity.detail(),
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
    non_evidential = str(manifest.get("non_evidential_reason", ""))
    ineligible_reason = non_evidential or (
        "" if manifest_digest_ok else "manifest 摘要缺失或不自洽（可能被所有者改写）"
    )
    report.checks.append(
        Check(
            "sandbox_evidence_eligible",
            "沙箱由标准用户账号准备（可作为 G0 证据）",
            Status.NOT_RUN if ineligible_reason else Status.PASS,
            ineligible_reason or "manifest declares standard-user preparation",
        )
    )
    if not manifest_digest_ok:
        report.notes.append(
            "manifest-integrity: manifest_sha256 缺失或不自洽；该沙箱只能作流程演练，"
            "不构成 G0 证据（摘要本身仍不是防篡改认证）。"
        )
    # P3（第九轮新-6）：能力边界披露必须由**实时所有者**决定，不能读 manifest
    # 的 ownership_model（所有者可改写该字段来静默掉这条披露）。
    live_owner = probe.file_owner_sid(root)
    live_admin_owned = live_owner.upper() == _ADMINS_SID
    declared_model = str(manifest.get("ownership_model", "standard-user-owned"))
    report.notes.append(
        f"ownership_model={declared_model} (live_owner={live_owner})"
    )
    if declared_model != ("admin-owned" if live_admin_owned else "standard-user-owned"):
        report.notes.append(
            "manifest-ownership-model: manifest 的 ownership_model 与实时所有者不一致；"
            "以下能力边界与判定一律以实时所有者为准。"
        )
    if not live_admin_owned:
        report.notes.append(
            "capability-boundary: 本沙箱由普通用户拥有（owner 保留 WRITE_DAC），"
            "以下 shared_*_denied 只证明『未主动改 DACL 时的普通 IO 隔离』，"
            "不代表 Per-Machine 安装根（管理员拥有）的威胁模型。"
        )
    else:
        report.notes.append(
            "capability-boundary: 本沙箱根由 Administrators 拥有（Per-Machine ACL 形态）。"
            "该形态只证明 ACL 布局，本工具的结论对它永久封顶为 UNVERIFIED；"
            "G0 跨账户证据必须来自两个真实标准用户各自的 as-user 会话。"
        )

    # 共享区：可读（stub 与 SQLite），不可写/改。
    for rel, label in (
        ("app/halcon-mcp.exe", "app_binary"),
        ("config/config.toml", "config"),
        ("data/knowledge.db", "knowledge_db"),
    ):
        attempt = _try_read_bytes(root / rel)
        report.checks.append(
            Check(
                f"shared_read_{label}",
                "普通用户可读取共享文件",
                Status.PASS if attempt.ok else Status.FAIL,
                attempt.detail,
            )
        )

    for name, description, path in (
        ("shared_write_app_denied", "普通用户无法在 app/ 新建文件", root / "app" / "injected.dll"),
        ("shared_modify_exe_denied", "普通用户无法追加/篡改共享 exe", root / "app" / "halcon-mcp.exe"),
        ("shared_modify_config_denied", "普通用户无法修改共享配置", root / "config" / "config.toml"),
        ("shared_modify_db_denied", "普通用户无法写入共享知识库文件", root / "data" / "knowledge.db"),
        ("shared_create_new_db_denied", "普通用户无法在 data/ 新建数据库文件", root / "data" / "injected.db"),
    ):
        attempt = _try_append(path)
        report.checks.append(Check(name, description, _denied_status(attempt), attempt.detail))

    # SQLite 只读：不产生 -wal/-shm。
    sqlite_checks = probe.probe_sqlite_readonly(root / "data")
    for item in sqlite_checks:
        report.checks.append(
            Check(item.name, item.expected, Status.PASS if item.passed else Status.FAIL, item.detail)
        )

    # 自己的私有目录：首次创建 + 写自己的日志。
    private: Path | None = None
    try:
        private = _create_private_dir(root / "users", sid)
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
            own_attempt = _try_read_bytes(own_log)
            own_ok, own_detail = own_attempt.ok, own_attempt.detail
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

    # 对端私有目录：用**已知的对端 SID** 做精确路径访问，不依赖枚举
    # （users 根只有 WD/AD/X，没有 ListDirectory）。
    peer_sids, peer_source = _known_peer_sids(
        [("manifest.creator_sid", manifest.get("creator_sid", ""))], sid
    )
    report.notes.append(f"peer_sid_source={peer_source}")
    if not peer_sids:
        report.checks.extend(_peer_checks_not_run("尚未知道对端 SID（对端未执行 as-user）"))
        report.notes.append("peer-not-run: 需要第二个标准用户在其自己的登录会话执行 as-user")
    else:
        for peer_sid in peer_sids:
            report.checks.extend(_peer_access_checks(root, peer_sid))

    # 共享文件哈希未变（本次会话没有篡改，也未被他处篡改）。
    report.checks.append(_manifest_check(root, manifest))

    report.verdict = _cap_single_session_verdict(aggregate_verdict(report.checks), report.notes)
    report.evidence_provenance = PROVENANCE_LOCAL
    result_path: Path | None = None
    if private is not None:
        result_path = private / RESULT_NAME
        payload = report.to_dict()
        payload["result_sha256"] = _result_digest(payload)
        result_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        report.result_path = str(result_path)
    else:
        report.notes.append("result-not-saved: 私有目录创建失败，请人工保存 stdout 摘要")
    return report, result_path


def _denied_status(attempt: AccessAttempt) -> Status:
    """把一次访问尝试映射为「拒绝类」检查的状态。

    只有**真实的 ERROR_ACCESS_DENIED** 才算通过；成功=FAIL（隔离失效）；
    文件不存在/路径错误=FAIL（不是权限证据）；其它错误=NOT_RUN（不可判定）。
    """
    if attempt.ok:
        return Status.FAIL
    if attempt.denied:
        return Status.PASS
    if attempt.missing:
        return Status.FAIL
    return Status.NOT_RUN


def _cap_single_session_verdict(verdict: Verdict, notes: list[str]) -> Verdict:
    """as-user 单会话的结论上限为 UNVERIFIED。"""
    if verdict is Verdict.VERIFIED:
        notes.append(
            "single-session: 单账户会话最高只能到 UNVERIFIED；"
            "VERIFIED 必须由 evaluate 汇总两侧真实证据后产出。"
        )
        return Verdict.UNVERIFIED
    return verdict


def _create_private_dir(users_root: Path, sid: str) -> Path:
    """创建/复用 ``users/<sid>``，并核验「目录名 == 实际所有者 == 当前会话 SID」。

    ``probe.create_private_dir`` 已拒绝「已存在但所有者不同」的抢占，但不会检查
    「所有者是自己、名字却是别人的 SID」——那正是单账户伪造第二用户的入口
    （第八轮审查 P0 新-2 建议 4）。这里在**写任何结果文件之前**把三条绑死。
    """
    from halcon_mcp.security.acl import SID_BUILTIN_USERS

    target = probe.create_private_dir(users_root, sid)
    if target.name.upper() != sid.upper():
        raise ProbePathError(
            f"private dir name {target.name} != current session SID {sid}"
        )
    # 先核验「真实所有者 == 当前会话」，再改任何 ACL（否则可能替别人授权）。
    owner = probe.file_owner_sid(target)
    if owner.upper() != sid.upper():
        raise ProbePathError(
            f"private dir {target} owned by {owner}, expected current session SID {sid}"
        )
    if _is_reparse(target):
        raise ProbePathError(f"refusing reparse point as private dir: {target}")
    # 只加 **READ_CONTROL**（读安全描述符），不加 OI/CI、不给任何数据读写：
    # 对端做跨用户检查时必须能读到「目录真实所有者」才能判断「目录名不是谎话」，
    # 否则 owner 查询会被 DACL 拒绝，整条跨用户证据链永远不可达。
    # READ_CONTROL 只暴露所有者/DACL（目录名本来就写着 SID），不暴露任何内容。
    probe._grant(target, f"*{sid}:(OI)(CI)F", f"*{SID_BUILTIN_USERS}:(RC)")
    owner = probe.file_owner_sid(target)
    if owner.upper() != sid.upper():
        raise ProbePathError(
            f"private dir {target} owned by {owner}, expected current session SID {sid}"
        )
    return target


def _known_peer_sids(
    hints: list[tuple[str, Any]], own_sid: str
) -> tuple[list[str], str]:
    """从**对方自己产出的值**里取可信对端 SID（不做目录枚举）。

    可用来源只有两类，都是「对方已经公开给自己的标识」，不是扫描他人账户：
    ``manifest.creator_sid``（prepare 时写入，仅沙箱所有者可写）与对端
    ``as-user`` 结果里的 ``sid``。
    """
    sids: list[str] = []
    sources: list[str] = []
    for label, hint in hints:
        sid = str(hint or "").strip()
        if not sid or not sid.upper().startswith("S-1-"):
            continue
        if sid.upper() == own_sid.upper():
            continue
        if sid not in sids:
            sids.append(sid)
            sources.append(label)
    return sids, ",".join(sources) if sources else "none"


def _peer_checks_not_run(reason: str) -> list[Check]:
    return [
        Check("private_dir_other_read_denied", "无法读取另一个用户的私有日志", Status.NOT_RUN, reason),
        Check("private_dir_other_write_denied", "无法写入另一个用户的私有目录", Status.NOT_RUN, reason),
    ]


def _peer_dir_state(peer_dir: Path, peer_sid: str) -> tuple[str, str]:
    """判断已知 SID 的私有目录是否可作为**对端证据**，并核验其真实身份。

    ``users`` 根只授予 ``(WD,AD,X)``，**没有 ListDirectory**：因此绝不能靠枚举
    发现对端。对已知 SID 直接 ``lstat`` 一条路径只需要 ``X``（TRAVERSE），
    正好是 ACL 允许的；而子目录本身只授予其所有者，别人 ``lstat`` 会被拒绝。

    **目录名不是身份**（第八轮审查 P0 新-2 的根因）：``users`` 根允许任何用户
    创建任意名字的子目录，所以必须同时核验

    1. 不是重解析点（junction/symlink 一律拒绝跟随）；
    2. ``lstat`` 成功、是目录；
    3. 实际所有者 SID == 声称的对端 SID（恢复第六轮误删的校验）；
    4. 该 SID 能在本机 ``LookupAccountSid`` 解析成 ``SidTypeUser``。

    3/4 任一不满足都返回**不可采信**状态（``owner-mismatch`` /
    ``not-a-real-account``）：普通用户无法把目录所有者改成另一个账户
    （需要 ``SeRestorePrivilege``/管理员），因此这恰好把「单账户伪造第二用户」
    挡在 I/O 之前。
    """
    try:
        st = os.lstat(peer_dir)
    except OSError as exc:
        winerror = _winerror_of(exc)
        name = exc.__class__.__name__
        if winerror in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, ERROR_INVALID_NAME):
            return "absent", f"不存在（{name}({winerror})）"
        if winerror == ERROR_ACCESS_DENIED:
            return "denied", f"连目录本身都无法查询（{name}({winerror})）"
        return "undetermined", f"无法判定（{name}({winerror}): {exc.strerror}）"
    if stat.S_ISLNK(st.st_mode) or getattr(
        st, "st_file_attributes", 0
    ) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "undetermined", "对端目录是重解析点（拒绝跟随）"
    if not stat.S_ISDIR(st.st_mode):
        return "undetermined", "同名路径不是目录"
    try:
        owner = probe.file_owner_sid(peer_dir)
    except OSError as exc:
        return "undetermined", f"无法读取对端目录所有者（{exc.__class__.__name__}）"
    if owner.upper() != peer_sid.upper():
        return (
            "owner-mismatch",
            f"目录所有者 {owner} != 声称的对端 SID {peer_sid}"
            "（目录名不构成身份，拒绝采信）",
        )
    resolved, resolve_detail = lookup_account_sid(peer_sid)
    if not resolved:
        return "not-a-real-account", f"{peer_sid} 不是本机真实用户账户（{resolve_detail}）"
    return "present", f"所有者={owner}（{resolve_detail}）"


# 状态 → 结论。``None`` 表示可以做真实 I/O 尝试。
_PEER_BLOCKED_STATES: dict[str, Status] = {
    "absent": Status.NOT_RUN,
    "denied": Status.NOT_RUN,
    "undetermined": Status.NOT_RUN,
    # 伪造/不可采信：这是「拒绝采信」而不是「还没做」，明确判 FAIL。
    "owner-mismatch": Status.FAIL,
    "not-a-real-account": Status.FAIL,
}


def _peer_attempt_status(attempt: AccessAttempt) -> Status:
    """跨用户拒绝检查的状态映射：只有真实 ``AccessDenied`` 才算 PASS。"""
    if attempt.ok:
        return Status.FAIL
    if attempt.denied:
        return Status.PASS
    if attempt.missing:
        return Status.NOT_RUN  # 缺文件/路径错误不是权限证据
    return Status.NOT_RUN


def _peer_blocked_checks(
    prefix: str, tag: str, status: Status, state: str, state_detail: str
) -> list[Check]:
    label = "不是权限证据" if status is Status.NOT_RUN else "拒绝采信"
    reason = f"{label}: 对端目录状态={state}: {state_detail}"
    return [
        Check(f"{prefix}_read_denied{tag}", "无法读取另一个用户的私有日志", status, reason),
        Check(f"{prefix}_write_denied{tag}", "无法写入另一个用户的私有目录", status, reason),
    ]


def _peer_access_checks(
    root: Path, peer_sid: str, *, prefix: str = "private_dir_other"
) -> list[Check]:
    """对 ``users/<peer_sid>`` 做精确路径的读/写尝试（不枚举、不读内容）。

    **只有状态为 ``present`` 才发生任何 I/O**（第八轮 P1 新-1：旧实现在
    ``undetermined`` 时仍继续读写，实测沿 junction 写穿到目标目录）。写探针使用
    随机文件名 + ``O_EXCL``，不可能沿着预先放置的文件重解析点写穿；探测前后
    各复核一次目录状态，期间被替换则结果作废（TOCTOU）。
    """
    peer_dir = root / "users" / peer_sid
    tag = f"[{peer_sid[-6:]}]"
    state, state_detail = _peer_dir_state(peer_dir, peer_sid)
    blocked = _PEER_BLOCKED_STATES.get(state)
    if blocked is not None:
        if state == "absent":
            state_detail = f"{state_detail}（对端尚未执行 as-user）"
        return _peer_blocked_checks(prefix, tag, blocked, state, state_detail)

    read_check = _peer_read_check(peer_dir, prefix, tag, state, state_detail)
    write_check = _peer_write_check(peer_dir, prefix, tag, state, state_detail)

    after_state, after_detail = _peer_dir_state(peer_dir, peer_sid)
    if after_state != "present":
        # 探测期间目录被替换/移除：两条结论都不能作为证据。
        return _peer_blocked_checks(
            prefix,
            tag,
            Status.FAIL,
            f"toctou:{after_state}",
            f"探测期间对端目录状态变化（{after_detail}；原状态={state}: {state_detail}）",
        )
    return [read_check, write_check]


def _peer_read_check(
    peer_dir: Path, prefix: str, tag: str, state: str, state_detail: str
) -> Check:
    """读探针：向日志文件申请 ``FILE_READ_DATA``（内核按真实 DACL 判定，不读内容）。"""
    log_path = peer_dir / "logs" / LOG_NAME
    name = f"{prefix}_read_denied{tag}"
    reason = _reparse_blocker(peer_dir / "logs") or _plain_file_blocker(log_path)
    if reason:
        return Check(name, "无法读取另一个用户的私有日志（真实 AccessDenied）", Status.NOT_RUN, reason)
    attempt = _access_check(log_path, _FILE_READ_DATA, directory=False)
    return Check(
        name,
        "无法读取另一个用户的私有日志（真实 AccessDenied）",
        _peer_attempt_status(attempt),
        _peer_attempt_detail(attempt, "读取", state, state_detail),
    )


def _peer_write_check(
    peer_dir: Path, prefix: str, tag: str, state: str, state_detail: str
) -> Check:
    """写探针：向对端目录申请 ``FILE_ADD_FILE``（**不创建任何文件**）。

    旧实现会真的建一个探针文件再删掉，即便在 TOCTOU 窗口内也可能写到任意路径
    （第九轮 P2 新-5）。改为访问检查后，本工具对他人目录**永不产生写盘操作**。
    """
    attempt = _access_check(peer_dir, _FILE_ADD_FILE, directory=True)
    return Check(
        f"{prefix}_write_denied{tag}",
        "无法写入另一个用户的私有目录（真实 AccessDenied）",
        _peer_attempt_status(attempt),
        _peer_attempt_detail(attempt, "写入", state, state_detail),
    )


def _reparse_blocker(path: Path) -> str:
    """路径本身是重解析点（或不是目录）时返回原因；不存在/不可读返回空串。"""
    try:
        st = os.lstat(path)
    except OSError:
        return ""
    if stat.S_ISLNK(st.st_mode) or getattr(
        st, "st_file_attributes", 0
    ) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "拒绝采信: 路径是重解析点（拒绝跟随，不做任何 I/O）"
    if not stat.S_ISDIR(st.st_mode):
        return "拒绝采信: 路径不是目录（不做任何 I/O）"
    return ""


def _plain_file_blocker(path: Path) -> str:
    """路径本身是不可信的（重解析点 / 非普通文件）时返回拒绝原因，否则空串。

    读探针现在走 ``_access_check``（``FILE_FLAG_OPEN_REPARSE_POINT`` + tag 复核），
    这一步只是**额外**的前置判断，便于给出更明确的 detail。
    """
    try:
        st = os.lstat(path)
    except OSError:
        # 缺文件/不可读：交给真实访问尝试去区分 AccessDenied 与不存在。
        return ""
    if stat.S_ISLNK(st.st_mode) or getattr(
        st, "st_file_attributes", 0
    ) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "拒绝采信: 目标路径是重解析点（拒绝跟随，不做任何 I/O）"
    if not stat.S_ISREG(st.st_mode):
        return "拒绝采信: 目标路径不是普通文件（不做任何 I/O）"
    return ""


def _peer_attempt_detail(
    attempt: AccessAttempt, action: str, state: str, state_detail: str
) -> str:
    if attempt.ok:
        return f"隔离失效: {action}成功（{attempt.detail}）"
    if attempt.denied:
        return f"{action}被拒: {attempt.detail}"
    if attempt.missing:
        return f"不是权限证据: 路径/文件不存在（{attempt.detail}；目录状态={state}: {state_detail}）"
    return f"不可判定: {attempt.detail}（目录状态={state}: {state_detail}）"


def _manifest_check(root: Path, manifest: dict[str, Any]) -> Check:
    files = manifest.get("files", {})
    # P3（第九轮新-7）：``files`` 被清空时旧实现报「0 files unchanged」= PASS，
    # 这是空真。必须要求三个必需的共享文件全部在册且逐个比对。
    missing_keys = [rel for rel in REQUIRED_SHARED_FILES if rel not in files]
    if missing_keys:
        return Check(
            "shared_hashes_match_manifest",
            "共享 stub/索引与 prepare 时记录的哈希一致",
            Status.FAIL,
            f"manifest 缺少必需的共享文件条目: {missing_keys}",
        )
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
    """汇总两个用户的证据并给出 G0 判定；缺任一侧一律 ``UNVERIFIED``。

    本阶段**不信任任何输入**：本账户自己的 ``as-user`` 结果也要通过
    「摘要自洽 + 字段一致 + 检查项无 FAIL」校验，对端结果额外要求覆盖
    :data:`REQUIRED_USER_CHECKS` 与 :data:`REQUIRED_PEER_CHECK_PREFIXES`，
    防止一份手写的、只含 1 条 pass 的 JSON 把判定骗成 ``VERIFIED``。
    对端结果无论校验多么充分，都只能算 **operator-transcribed（操作者转写）**
    证据，属于本工具公开的信任边界。
    """
    root = validate_sandbox(sandbox, require_owner=True)
    marker = _read_marker(root)
    sandbox_id = str(marker.get("sandbox_id", ""))
    manifest, manifest_digest_ok = _load_manifest(root)
    own_sid = probe.current_user_sid()
    root_owner = probe.file_owner_sid(root)
    role = role.upper()
    identity = identity_info()

    report = _identity_report("evaluate", str(root), sandbox_id, role)
    report.checks.append(
        Check(
            "sandbox_marker_valid",
            "沙箱 marker 合法、阶段为终态、非重解析点",
            Status.PASS if marker.get(MARKER_STAGE_KEY) in TERMINAL_STAGES else Status.FAIL,
            f"stage={marker.get(MARKER_STAGE_KEY)}",
        )
    )
    # 实时身份：**不读 manifest 里的任何自述**。管理员账号（含 UAC 未提权）
    # 不能提供标准用户证据 → 本会话的证据不成立，结论上限 UNVERIFIED。
    report.checks.append(
        Check(
            "evaluate_identity_is_standard_user",
            "evaluate 所在会话是真实标准用户（实时三事实探测，不信任 manifest）",
            Status.PASS if identity.is_standard_user else Status.NOT_RUN,
            identity.detail()
            if identity.is_standard_user
            else f"非标准用户/无法判定，本会话证据不成立: {identity.detail()}",
        )
    )
    manifest_check = _manifest_check(root, manifest)
    report.checks.append(
        Check(
            "manifest_matches_files",
            "共享 stub/索引与 prepare 时记录的哈希一致",
            Status.PASS if manifest_check.status is Status.PASS else Status.FAIL,
            manifest_check.detail,
        )
    )
    # manifest 摘要缺失/不自洽 = 已被改写（或由更早版本写入）；不是可信输入。
    report.checks.append(
        Check(
            "manifest_integrity",
            "manifest 摘要自洽（manifest_sha256 重算一致）",
            Status.PASS if manifest_digest_ok else Status.FAIL,
            "sha256-ok"
            if manifest_digest_ok
            else "manifest_sha256 缺失或不自洽：manifest 可能被沙箱所有者改写",
        )
    )
    # manifest.creator_sid 必须与**实时**目录所有者一致，否则它只是一个自由文本。
    # admin-owned 沙箱的所有者按设计是 Administrators，此时记录的是准备者账号。
    creator_sid = str(manifest.get("creator_sid", ""))
    creator_matches_owner = bool(creator_sid) and (
        creator_sid.upper() == root_owner.upper() or root_owner.upper() == _ADMINS_SID
    )
    report.checks.append(
        Check(
            "manifest_creator_matches_owner",
            "manifest.creator_sid == 沙箱目录的实时所有者（admin-owned 时为 Administrators）",
            Status.PASS if creator_matches_owner else Status.FAIL,
            f"creator={creator_sid or '<missing>'} owner={root_owner}",
        )
    )
    # 用**本机组成员关系**（OS 事实）判断沙箱所有者是否为管理员账号，而不是相信
    # manifest 里的 non_evidential_reason 字段（所有者可改写它，第八轮审查已实测）。
    admins = _local_administrators()
    if root_owner.upper() == _ADMINS_SID:
        creator_admin_status = Status.PASS
        creator_admin_detail = (
            "admin-owned（Per-Machine 模拟）：所有者为 Administrators；"
            "仍必须有 A/B 两个真实标准用户各自的证据"
        )
    elif admins is None:
        creator_admin_status = Status.NOT_RUN
        creator_admin_detail = "无法枚举本机 Administrators 组成员，按不可采信处理（fail closed）"
    elif root_owner.upper() in {sid.upper() for sid in admins}:
        creator_admin_status = Status.NOT_RUN
        creator_admin_detail = (
            f"沙箱所有者 {root_owner} 属于本机 Administrators：该沙箱不构成普通用户证据"
        )
    else:
        creator_admin_status = Status.PASS
        creator_admin_detail = f"沙箱所有者 {root_owner} 不在本机 Administrators 组"
    report.checks.append(
        Check(
            "sandbox_creator_not_administrator",
            "沙箱所有者不是本机管理员组成员（OS 级别的实时核验）",
            creator_admin_status,
            creator_admin_detail,
        )
    )

    non_evidential = str(manifest.get("non_evidential_reason", ""))
    # 该检查**不能只读 manifest 字段**：所有者可以把它清空并重算摘要。
    # 因此把「实时身份」与「实时所有者是否管理员」一并计入，任一不成立即 NOT_RUN。
    eligibility_reason = non_evidential
    if not eligibility_reason and not manifest_digest_ok:
        eligibility_reason = "manifest 摘要缺失或不自洽"
    if not eligibility_reason and creator_admin_status is not Status.PASS:
        eligibility_reason = creator_admin_detail
    if not eligibility_reason and not identity.is_standard_user:
        eligibility_reason = f"evaluate 会话不是标准用户: {identity.detail()}"
    report.checks.append(
        Check(
            "sandbox_evidence_eligible",
            "沙箱由标准用户账号准备（可作为 G0 证据）",
            Status.NOT_RUN if eligibility_reason else Status.PASS,
            eligibility_reason or "manifest declares standard-user preparation",
        )
    )
    if non_evidential:
        report.notes.append(f"non-evidential: {non_evidential}；本沙箱不构成 G0 证据。")
    if not manifest_digest_ok:
        report.notes.append(
            "manifest-integrity: manifest_sha256 缺失或不自洽；即使字段看起来合规也不得采信"
            "（静态摘要不能抵抗拥有写权限的所有者）。"
        )

    # ---- 本账户结果：必须存在、自洽、无 FAIL，且未声称任何未验证的通过 ----
    own_result = root / "users" / own_sid / RESULT_NAME
    own_payload = _load_result(own_result)
    own_exists = os.path.lexists(own_result)
    report.checks.append(
        Check(
            "own_result_present",
            "本账户 as-user 结果存在且结构可解析",
            Status.PASS
            if own_payload
            else (Status.FAIL if own_exists else Status.NOT_RUN),
            str(own_result)
            if own_payload
            else (f"存在但结构不完整/不可解析: {own_result}" if own_exists else f"未找到 {own_result}"),
        )
    )
    if own_payload:
        report.checks.extend(_own_payload_checks(own_payload, sandbox_id=sandbox_id,
                                                 own_sid=own_sid, role=role))

    # ---- 对端结果（人工转写，attested） ----
    peer_payload = _load_result(peer_result) if peer_result is not None else None
    peer_sid = str(peer_payload.get("sid", "")) if peer_payload else ""
    if peer_payload:
        peer_status = Status.PASS
        peer_detail = str(peer_result)
    elif peer_result is None:
        peer_status = Status.NOT_RUN
        peer_detail = "未提供 --peer-result"
    else:
        # 提供了文件却读不出必需字段：这是**坏输入**（残缺/手改/截断），
        # 不能当成「还没做」而退回 UNVERIFIED。
        peer_status = Status.FAIL
        peer_detail = f"已提供但结构不完整/不可解析（缺 sid/role/sandbox_id/result_sha256）: {peer_result}"
    report.checks.append(
        Check("peer_result_present", "第二个账户的 as-user 结果已提供且结构完整", peer_status, peer_detail)
    )
    if peer_payload:
        report.checks.extend(
            _peer_payload_checks(peer_payload, sandbox_id=sandbox_id, own_sid=own_sid)
        )
        report.notes.append(
            f"peer_evidence_provenance={PROVENANCE_TRANSCRIBED}: 对端结果由操作者转写，"
            "本工具只能校验其结构与自洽性，无法独立证明它确实在第二个账户下产生。"
        )
        if str(peer_payload.get("evidence_provenance", "")) != PROVENANCE_TRANSCRIBED:
            report.notes.append(
                "peer_evidence_provenance: 对端结果未声明为转写证据；"
                "任何经命令行传入的文件都按转写证据对待。"
            )

    # ---- 本账户对「对端私有目录」的真实拒绝证据（不是解析 DACL） ----
    probe_targets = _known_peer_sids(
        [
            ("peer-result.sid", peer_sid),
            ("manifest.creator_sid", manifest.get("creator_sid", "")),
        ],
        own_sid,
    )[0]
    report.notes.append(f"cross_user_probe_targets={probe_targets or 'none'}")
    if not probe_targets:
        report.checks.extend(
            [
                Check(
                    "cross_user_private_read_denied",
                    "本账户无法读取另一用户的私有日志（真实 ACL 拒绝）",
                    Status.NOT_RUN,
                    "没有已知的对端 SID（对端未执行 as-user，manifest 也无其它创建者）",
                ),
                Check(
                    "cross_user_private_write_denied",
                    "本账户无法写入另一用户的私有目录（真实 ACL 拒绝）",
                    Status.NOT_RUN,
                    "没有已知的对端 SID（对端未执行 as-user，manifest 也无其它创建者）",
                ),
            ]
        )
    else:
        for target_sid in probe_targets:
            report.checks.extend(
                _peer_access_checks(root, target_sid, prefix="cross_user_private")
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
    # P1（第九轮新-4）：admin-owned 沙箱由 Administrators 拥有，evaluate 必须以
    # 提权会话执行 → 该会话恒非标准用户。因此**硬性**把它标成「不能作为 G0 证据」，
    # 而不是靠 eligibility 的副作用；这样即使有人后来放宽身份判定，也不会误绿。
    if root_owner.upper() == _ADMINS_SID:
        report.checks.append(
            Check(
                "admin_owned_not_g0_evidence",
                "admin-owned 沙箱只做 Per-Machine ACL 形态演练，不得作为 G0 跨账户证据",
                Status.NOT_RUN,
                "根所有者是 Administrators：评估者必然非标准用户；"
                "请用默认模式 + 两个真实标准用户各自的 as-user 会话取证",
            )
        )

    report.verdict = aggregate_verdict(report.checks)
    if report.verdict is Verdict.VERIFIED:
        report.notes.append(
            "VERIFIED 仅表示两个真实账户的实测证据齐全且一致；"
            "对端证据的采信仍以操作者转写为前提，不代替人工确认登录方式。"
        )
    elif report.verdict is Verdict.UNVERIFIED:
        report.notes.append(
            "UNVERIFIED: 缺少第二个真实账户的 as-user 结果或跨用户拒绝证据；"
            "不得据此宣称 G0 通过。"
        )
    return report


def _check_names(payload: dict[str, Any]) -> list[str]:
    return [
        str(item.get("name"))
        for item in payload.get("checks", [])
        if isinstance(item, dict)
    ]


def _own_payload_checks(
    payload: dict[str, Any], *, sandbox_id: str, own_sid: str, role: str
) -> list[Check]:
    """校验本账户 as-user 结果：摘要自洽、字段一致、无 FAIL、覆盖必需检查项。"""
    checks: list[Check] = []
    declared = str(payload.get("result_sha256", ""))
    recomputed = _result_digest(payload)
    checks.append(
        Check(
            "own_result_integrity",
            "本账户结果摘要自洽（result_sha256 重算一致）",
            Status.PASS if declared and declared == recomputed else Status.FAIL,
            "sha256-ok" if declared == recomputed and declared else
            f"declared={declared or '<missing>'} recomputed={recomputed}",
        )
    )
    fields_ok = (
        str(payload.get("stage", "")) == "as-user"
        and str(payload.get("sandbox_id", "")) == sandbox_id
        and str(payload.get("sid", "")).upper() == own_sid.upper()
        and str(payload.get("role", "")).upper() == role
        and payload.get("elevated") is False
        and str(payload.get("evidence_provenance", "")) == PROVENANCE_LOCAL
    )
    checks.append(
        Check(
            "own_result_fields_match",
            "本账户结果的 stage/sandbox_id/sid/role/elevated/provenance 与本会话一致",
            Status.PASS if fields_ok else Status.FAIL,
            f"stage={payload.get('stage')} role={payload.get('role')} "
            f"sid={payload.get('sid')} elevated={payload.get('elevated')} "
            f"provenance={payload.get('evidence_provenance')}",
        )
    )

    names = _check_names(payload)
    missing = [name for name in REQUIRED_USER_CHECKS if name not in names]
    checks.append(
        Check(
            "own_result_covers_required_checks",
            "本账户结果包含全部必需检查项",
            Status.PASS if not missing else Status.FAIL,
            f"missing={missing}" if missing else f"{len(REQUIRED_USER_CHECKS)} required",
        )
    )

    failed = [
        str(item.get("name"))
        for item in payload.get("checks", [])
        if isinstance(item, dict) and item.get("status") == Status.FAIL.value
    ]
    checks.append(
        Check(
            "own_result_no_failed_checks",
            "本账户结果中没有任何 FAIL 项",
            Status.PASS if not failed else Status.FAIL,
            f"failed={failed}" if failed else "no failures",
        )
    )

    # 允许 NOT_RUN 的只有「对端私有目录」类检查：evaluate 会在此会话中重新实测，
    # 因此当时对端尚未执行 as-user 是正常状态。``sandbox_evidence_eligible`` 是
    # 沙箱级属性，由 evaluate 自己的同名检查覆盖，不重复计入不完整。
    # 其它 NOT_RUN/SKIPPED 表示本账户证据不完整，不能参与 VERIFIED。
    incomplete = [
        str(item.get("name"))
        for item in payload.get("checks", [])
        if isinstance(item, dict)
        and item.get("status") in (Status.NOT_RUN.value, Status.SKIPPED.value)
        and not str(item.get("name", "")).startswith(REQUIRED_PEER_CHECK_PREFIXES)
        and str(item.get("name")) != "sandbox_evidence_eligible"
    ]
    checks.append(
        Check(
            "own_result_complete",
            "本账户结果除跨用户项外没有 NOT_RUN/SKIPPED",
            Status.PASS if not incomplete else Status.FAIL,
            f"incomplete={incomplete}" if incomplete else "complete",
        )
    )
    return checks


def _peer_payload_checks(
    payload: dict[str, Any], *, sandbox_id: str, own_sid: str
) -> list[Check]:
    """校验对端结果：身份/沙箱/角色/覆盖度/无 FAIL/摘要自洽。"""
    peer_sid = str(payload.get("sid", ""))
    resolved, resolve_detail = (
        lookup_account_sid(peer_sid) if peer_sid else (False, "缺少 peer sid")
    )
    checks: list[Check] = [
        Check(
            "peer_sid_differs_from_own",
            "对端 SID 与本账户 SID 不同（防伪必要条件）",
            Status.PASS if peer_sid and peer_sid.upper() != own_sid.upper() else Status.FAIL,
            f"own={own_sid} peer={peer_sid or '<missing>'}",
        ),
        Check(
            "peer_sid_is_real_account",
            "对端 SID 在本机解析为真实用户账户（LookupAccountSid/SidTypeUser）",
            Status.PASS if resolved else Status.FAIL,
            resolve_detail,
        ),
        Check(
            "peer_sandbox_id_matches",
            "对端结果来自同一沙箱（防拼接伪造）",
            Status.PASS if str(payload.get("sandbox_id", "")) == sandbox_id else Status.FAIL,
            f"own={sandbox_id} peer={payload.get('sandbox_id', '<missing>')}",
        ),
        Check(
            "peer_not_elevated",
            "对端是非提权会话",
            Status.PASS if payload.get("elevated") is False else Status.FAIL,
            f"peer_elevated={payload.get('elevated')}",
        ),
        Check(
            "peer_role_declared",
            "对端结果自述角色为 B（与身份分离一致）",
            Status.PASS if str(payload.get("role", "")).upper() == "B" else Status.FAIL,
            f"peer_role={payload.get('role')}",
        ),
    ]

    declared = str(payload.get("result_sha256", ""))
    recomputed = _result_digest(payload)
    checks.append(
        Check(
            "peer_result_integrity",
            "对端结果摘要自洽（result_sha256 重算一致）",
            Status.PASS if declared and declared == recomputed else Status.FAIL,
            "sha256-ok"
            if declared == recomputed and declared
            else f"declared={declared or '<missing>'} recomputed={recomputed}",
        )
    )

    items = [item for item in payload.get("checks", []) if isinstance(item, dict)]
    names = [str(item.get("name")) for item in items]
    missing = [name for name in REQUIRED_USER_CHECKS if name not in names]
    checks.append(
        Check(
            "peer_result_covers_required_checks",
            "对端结果包含全部必需检查项（防止只写 1 条 pass 的手抄 JSON）",
            Status.PASS if not missing else Status.FAIL,
            f"missing={missing}" if missing else f"{len(REQUIRED_USER_CHECKS)} required",
        )
    )

    bad = [str(item.get("name")) for item in items if item.get("status") != Status.PASS.value]
    checks.append(
        Check(
            "peer_checks_all_pass",
            "对端所有允许/拒绝检查均为 pass",
            Status.PASS if items and not bad else Status.FAIL,
            f"non_pass={bad} total={len(items)}" if bad else f"{len(items)} checks",
        )
    )

    missing_peer = [
        prefix for prefix in REQUIRED_PEER_CHECK_PREFIXES
        if not any(name.startswith(prefix) for name in names)
    ]
    checks.append(
        Check(
            "peer_cross_user_checks_present",
            "对端结果包含对「本账户私有目录」的读/写拒绝证据",
            Status.PASS if not missing_peer else Status.FAIL,
            f"missing={missing_peer}" if missing_peer else "present",
        )
    )
    return checks


def _load_result(path: Path | None) -> dict[str, Any] | None:
    """严格读取一份 as-user 结果；结构不完整即视为不可用（不回落到宽松解析）。"""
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
    if not isinstance(data.get("checks"), list) or not data.get("checks"):
        return None
    if not isinstance(data.get("result_sha256"), str) or not data["result_sha256"]:
        return None
    for key in ("sid", "sandbox_id", "role"):
        if not isinstance(data.get(key), str) or not data[key]:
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
    root_owner = probe.file_owner_sid(root).upper()
    if root_owner == _ADMINS_SID and root_owner != own_sid.upper():
        notes.append("ownership_model=admin-owned: 以提权会话代表 Administrators 清理")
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
    """仅对**本会话代表的所有者**拥有的目录/文件恢复完全控制；不跟随重解析点。

    ``probe._restore_owner_control`` 直接用 ``icacls /T``，会在他人拥有的子目录上
    报错（``/C`` 吞掉）。这里显式逐项判定所有者，避免对他人目录发起 ACL 修改。

    ``admin-owned`` 沙箱的所有者是 `BUILTIN\\Administrators`：提权会话可以代表它
    恢复控制（这是「管理员自己准备的沙箱」），普通用户会话仍然跳过。
    """
    from halcon_mcp.security.probe import _grant

    elevated = probe.is_elevated()
    restored = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            if _is_reparse(current):
                continue
            owner = probe.file_owner_sid(current)
            acts_as_admin = elevated and owner.upper() == _ADMINS_SID
            if owner.upper() != own_sid.upper() and not acts_as_admin:
                continue
            grantee = own_sid if owner.upper() == own_sid.upper() else _ADMINS_SID
            _grant(current, f"*{grantee}:(OI)(CI)F")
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
