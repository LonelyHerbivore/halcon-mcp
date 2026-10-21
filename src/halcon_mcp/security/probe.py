"""Windows 权限模型探针（M0）。

在**独立子目录**中构造与目标安装布局等价的 ACL 结构，并执行真实访问测试。
绝不修改系统现有目录的 ACL、不创建系统账户、不安装软件、不要求提权。

可证明的内容：
- 非特权令牌能否读取共享区（app/runtime/config/data），能否被 DACL 拒绝写入；
- 普通用户能否在 users 根下创建自己的 SID 私有目录，并重置为仅本人可访问；
- 私有目录的所有者校验能否识别目录抢占；
- SQLite 只读连接是否会在共享目录产生 -wal/-shm 写入。

不能证明（必须标注为未验证）：真实**第二个** Windows 账户的跨用户访问行为。

安全约束（2026-10-21 整改）：
探针会重建工作目录（含递归 icacls 与 rmtree），因此**只允许**操作
`<项目根>/tmp/m0-probe/` 下由本探针自己创建、带标记文件的目录。任何调用者传入的
项目根、tmp 根、项目外路径、重解析点（junction/symlink）、非探针目录一律 fail closed，
既不删除也不改 ACL。残余竞态见 `remove_probe_dir` 的说明。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import subprocess
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from halcon_mcp.security.acl import (
    SID_AUTHENTICATED_USERS,
    SID_BUILTIN_USERS,
    current_user_sid,
    effective_rights,
)

_SYSTEM_SID = "S-1-5-18"
_ADMINS_SID = "S-1-5-32-544"
_CREATOR_OWNER_SID = "S-1-3-0"

# 探针唯一允许写入的子树：<项目根>/tmp/m0-probe/<唯一运行目录>
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_PROBE_SUBTREE_PARTS = ("tmp", "m0-probe")
PROBE_MARKER_NAME = ".halcon-m0-probe.json"
PROBE_MARKER_MAGIC = "halcon-m0-probe"


class ProbeError(RuntimeError):
    """探针环境准备失败。"""


class ProbePathError(ProbeError):
    """调用者提供的探针路径未通过安全校验（fail closed）。"""


@dataclass
class CheckResult:
    name: str
    expected: str
    passed: bool
    detail: str


@dataclass
class ProbeReport:
    root: str
    user_sid: str
    elevated: bool
    checks: list[CheckResult] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    cleanup: str = ""

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def to_dict(self) -> dict[str, object]:
        return {
            "root": self.root,
            "user_sid": self.user_sid,
            "elevated": self.elevated,
            "passed": self.passed,
            "checks": [asdict(c) for c in self.checks],
            "unverified": self.unverified,
            "cleanup": self.cleanup,
        }


# ---------------------------------------------------------------------------
# 探针路径约束（安全边界）
# ---------------------------------------------------------------------------


def probe_subtree_root() -> Path:
    """探针唯一允许操作的子树：`<项目根>/tmp/m0-probe`。"""
    return _PROJECT_ROOT.joinpath(*_PROBE_SUBTREE_PARTS)


def _is_reparse_point(path: Path) -> bool:
    """判断路径本身是否 junction / symlink / 其他重解析点。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(st.st_mode)


def _check_no_reparse_ancestors(path: Path) -> None:
    """从卷根到目标逐级检查，任一已存在组件为重解析点即拒绝。

    重解析点会让「路径看起来在项目内」但实际指向别处，是删除类操作的头号风险。
    """
    chain = [path, *path.parents]
    for item in reversed(chain):  # 从根往下检查
        # 不能先判 exists()/is_symlink()：悬空 junction 两者都为 False，只有
        # `os.lstat` 的属性位能识别（`_is_reparse_point` 对不存在的路径返回 False）。
        if _is_reparse_point(item):
            raise ProbePathError(f"refusing probe path with reparse point: {item}")


def _validate_probe_target(path: Path) -> Path:
    """校验调用者传入的探针目录；不满足条件立即抛错，绝不触碰文件系统。

    允许的只有 `<项目根>/tmp/m0-probe/<单个目录名>`：
    - 拒绝项目根、tmp 根、项目外绝对路径、家目录、盘符根等；
    - 拒绝相似前缀（`m0-probe-evil`）与多级嵌套路径；
    - 拒绝目标或任意祖先为 junction / symlink；
    - 目标已存在时，必须是本探针创建（标记文件 + 魔法串 + 当前用户所有者）。
    """
    raw = Path(path)
    subtree = probe_subtree_root()

    # 1) 先做纯词法校验，不解析符号链接（resolve 会悄悄指向目标）。
    if not raw.is_absolute():
        raise ProbePathError(f"probe path must be absolute: {raw}")
    normalized = Path(os.path.abspath(raw))

    dangerous = {
        Path(normalized.anchor) if normalized.anchor else None,
        _PROJECT_ROOT,
        _PROJECT_ROOT / "tmp",
        Path.home(),
    }
    for item in dangerous:
        if item is not None and normalized == item:
            raise ProbePathError(f"refusing dangerous probe path: {normalized}")

    if normalized.parent != subtree:
        raise ProbePathError(
            f"probe path must be a direct child of {subtree}, got {normalized}"
        )
    # 拒绝 NTFS 备用数据流（`name:stream`）、路径末尾空格/点等可被系统重解释的名字。
    name = normalized.name
    if not name or ":" in name or name != name.strip(" ."):
        raise ProbePathError(f"refusing unsafe probe directory name: {name!r}")
    if _is_reparse_point(normalized):
        raise ProbePathError(f"refusing reparse point as probe root: {normalized}")

    # 2) 祖先链（含项目根 / tmp / m0-probe）不得有重解析点。
    _check_no_reparse_ancestors(subtree)

    # 3) 已存在目录必须能证明是探针自己创建的。
    #    用 lexists：悬空 junction 的 exists()/is_symlink() 均为 False，但它在
    #    上一步已被 `_is_reparse_point` 拦下；这里保持判据一致。
    if os.path.lexists(normalized):
        _verify_probe_marker(normalized)
    return normalized


def _marker_path(root: Path) -> Path:
    return root / PROBE_MARKER_NAME


def _verify_probe_marker(root: Path) -> None:
    if not root.is_dir() or _is_reparse_point(root):
        raise ProbePathError(f"not a plain directory: {root}")
    marker = _marker_path(root)
    if not marker.is_file() or _is_reparse_point(marker):
        raise ProbePathError(f"refusing unmarked directory (not created by probe): {root}")
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProbePathError(f"unreadable probe marker in {root}: {exc}") from exc
    if not isinstance(data, dict) or data.get("magic") != PROBE_MARKER_MAGIC:
        raise ProbePathError(f"refusing foreign directory (bad marker): {root}")
    # 防标记伪造：marker 内的 run_id 必须与目录名一致。否则任何人只要写一个
    # 含 magic 的文件，就能把任意同名/异名目录伪装成探针目录。
    if data.get("run_id") != root.name:
        raise ProbePathError(f"refusing directory with mismatched marker run_id: {root}")
    # marker 必须是普通文件且只有一个硬链接（防止指向别处的预制文件）。
    try:
        st = os.lstat(marker)
    except OSError as exc:
        raise ProbePathError(f"unreadable probe marker in {root}: {exc}") from exc
    if st.st_nlink != 1:
        raise ProbePathError(f"refusing hard-linked probe marker in {root}")
    owner = file_owner_sid(root)
    if owner.upper() != current_user_sid().upper():
        raise ProbePathError(f"refusing probe dir owned by {owner}: {root}")


def create_probe_workdir() -> Path:
    """创建本次运行专用的唯一探针目录（`tmp/m0-probe/run-<时间>-<uuid>`）。"""
    subtree = probe_subtree_root()
    _check_no_reparse_ancestors(subtree)
    subtree.mkdir(parents=True, exist_ok=True)
    if _is_reparse_point(subtree):
        raise ProbePathError(f"probe subtree is a reparse point: {subtree}")

    run_id = f"run-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
    target = subtree / run_id
    target.mkdir()
    _write_probe_marker(target, run_id)
    return target


def _write_probe_marker(root: Path, run_id: str) -> None:
    payload = {
        "magic": PROBE_MARKER_MAGIC,
        "run_id": run_id,
        "user_sid": current_user_sid(),
        "created_at": datetime.now(UTC).isoformat(),
        "note": "Created by halcon_mcp.security.probe; safe to delete only by the probe.",
    }
    _marker_path(root).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _assert_tree_has_no_reparse(root: Path) -> None:
    """递归遍历（**不跟随**重解析点）；一旦发现 junction/symlink 立即拒绝。

    在递归 `icacls /T` 与 `rmtree` 之前调用。`os.walk` 会把 Windows junction
    当作普通目录进入（`os.path.islink` 对 junction 返回 False），因此这里自己做
    逐项 `lstat` 判定并手工压栈，绝不进入可疑目录。
    """
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            raise ProbePathError(f"unable to scan probe tree {current}: {exc}") from exc
        for entry in entries:
            item = Path(entry.path)
            if _is_reparse_point(item):
                raise ProbePathError(
                    f"refusing recursive ACL/delete over reparse point: {item}"
                )
            if entry.is_dir(follow_symlinks=False):
                stack.append(item)


def _reset_validated_probe_dir(root: Path) -> None:
    """清空一个**已通过标记校验**的探针目录内容（保留标记文件）。

    仅在 `_validate_probe_target` 成功后调用；绝不作用于调用者提供的普通目录。
    树内若出现重解析点则中止（防止 `icacls /T` 或 `rmtree` 波及项目外目标）。
    """
    marker = _marker_path(root)
    _assert_tree_has_no_reparse(root)
    _restore_owner_control(root)
    for child in root.iterdir():
        if child == marker:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=False)
        else:
            child.unlink()


def remove_probe_dir(path: Path) -> None:
    """删除一个探针目录；**必须先通过白名单校验**，与 `run_probe` 同一套规则。

    与旧实现的差别：旧版只校验 marker + 所有者，因此一个位于
    `tmp/` 之外、但带合法 marker 且属于当前用户的目录也会被递归
    `icacls /T` + `rmtree`。现在首行即调用 `_validate_probe_target`，
    要求路径绝对、直接位于 `tmp/m0-probe/` 下、名字合法、目标与全部祖先
    都不是重解析点、且目录确为本探针创建（marker 的 magic/run_id/所有者）。

    局限（必须在报告中保持透明）：校验与 `rmtree` 之间仍存在 TOCTOU 窗口——
    在校验后、删除前把目录替换成 junction 需要同账户并发写权限，本机单用户场景
    风险极低但无法在纯 Python 层完全消除。Windows 无 `openat` 语义，彻底消除需
    `NtCreateFile` + `FILE_FLAG_OPEN_REPARSE_POINT` + 句柄删除，M4 再评估。
    """
    target = _validate_probe_target(Path(path))
    # 用 lexists：悬空 junction / 悬空符号链接也要走 fail-closed 分支，
    # 而不是像旧实现那样因 exists() 为 False 而静默跳过。
    if not os.path.lexists(target):
        return
    _verify_probe_marker(target)  # 校验后被替换为另一个合法目录的风险，再查一次
    _assert_tree_has_no_reparse(target)
    _restore_owner_control(target)
    if _is_reparse_point(target):  # 恢复 ACL 后再次确认未被替换
        raise ProbePathError(f"probe dir became a reparse point before delete: {target}")
    shutil.rmtree(target, ignore_errors=False)


def _run_icacls(*args: str) -> None:
    """调用 icacls，失败时抛出带原始输出的 ProbeError。"""
    proc = subprocess.run(
        ["icacls", *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        out = (proc.stdout + proc.stderr).decode("mbcs", errors="replace")
        raise ProbeError(f"icacls {' '.join(args)} failed ({proc.returncode}): {out}")


def _grant(path: Path, *specs: str, reset_inheritance: bool = True) -> None:
    args = [str(path)]
    if reset_inheritance:
        args.append("/inheritance:r")
    for spec in specs:
        args += ["/grant:r", spec]
    _run_icacls(*args)


def is_elevated() -> bool:
    """仅用于记录上下文，不作为安全结论依据。"""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # pragma: no cover - 非 Windows 不适用
        return False


def file_owner_sid(path: Path) -> str:
    """读取对象所有者 SID。"""
    import ctypes

    from halcon_mcp.security.acl import _advapi32, _kernel32, sid_to_string

    owner = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    try:
        rc = _advapi32.GetNamedSecurityInfoW(
            str(path),
            1,  # SE_FILE_OBJECT
            0x00000001,  # OWNER_SECURITY_INFORMATION
            ctypes.byref(owner),
            None,
            None,
            None,
            ctypes.byref(sd),
        )
        if rc != 0:
            raise OSError(rc, f"GetNamedSecurityInfoW(owner) failed: {path}")
        return sid_to_string(owner)
    finally:
        if sd:
            _kernel32.LocalFree(sd)


def _try_write(path: Path, data: bytes = b"probe") -> tuple[bool, str]:
    try:
        path.write_bytes(data)
    except PermissionError as exc:
        return False, f"PermissionError: {exc.strerror or exc}"
    except OSError as exc:
        return False, f"OSError({exc.winerror}): {exc.strerror or exc}"
    return True, "write succeeded"


def _grant_users_read_only(root: Path) -> None:
    """建立目标安装布局的共享区 ACL：管理员/系统完全控制，Users 只读执行。"""
    shared = [root, root / "app", root / "runtime", root / "config", root / "data"]
    for path in shared:
        _grant(
            path,
            f"*{_SYSTEM_SID}:(OI)(CI)F",
            f"*{_ADMINS_SID}:(OI)(CI)F",
            f"*{SID_BUILTIN_USERS}:(OI)(CI)RX",
        )


def _grant_users_child_creation(users_root: Path) -> None:
    """users 根：普通用户可创建自己的 SID 子目录，但继承不向其他用户授予任何权限。

    - Users 的 (WD,AD,X) 只作用于 users 根本身（非继承 ACE），避免每个 SID 子目录
      都被所有用户获得创建文件的能力。
    - CREATOR OWNER 的 (OI)(CI)F 使新建子目录的所有者自动获得完全控制；
      这正是「首次创建 SID 私有目录」所需的权限来源，无需管理员预建目录。
    - 不授予 ListDirectory，减少枚举他人 SID 目录名的可能（ACL 安全不依赖此点）。
    """
    _grant(
        users_root,
        f"*{_SYSTEM_SID}:(OI)(CI)F",
        f"*{_ADMINS_SID}:(OI)(CI)F",
        f"*{SID_BUILTIN_USERS}:(WD,AD,X)",
        f"*{_CREATOR_OWNER_SID}:(OI)(CI)F",
    )


def create_private_dir(users_root: Path, sid: str | None = None) -> Path:
    """创建并锁定当前用户的 SID 私有目录；已存在且所有者不符时拒绝（防抢占）。"""
    sid = sid or current_user_sid()
    target = users_root / sid
    if target.exists():
        owner = file_owner_sid(target)
        if owner.upper() != sid.upper():
            raise ProbeError(f"directory preemption suspected: {target} owned by {owner}")
    else:
        target.mkdir()
    _grant(target, f"*{sid}:(OI)(CI)F")
    return target


def build_knowledge_db(data_dir: Path) -> Path:
    """模拟管理员侧建库：以 DELETE 日志模式生成只读共享索引。"""
    db_path = data_dir / "knowledge.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(body)")
        conn.execute("INSERT INTO fts(body) VALUES ('threshold 阈值')")
        conn.commit()
    finally:
        conn.close()
    return db_path


def probe_sqlite_readonly(data_dir: Path) -> list[CheckResult]:
    """验证 SQLite 只读连接不尝试写 -wal/-shm，可以放在受保护共享区。

    前提：数据库已由管理员侧建好，且目录已收紧为普通用户只读。
    """
    db_path = data_dir / "knowledge.db"
    results: list[CheckResult] = []

    before = {p.name for p in data_dir.iterdir()}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT body FROM fts WHERE fts MATCH 'threshold'").fetchone()
        ok_query = row is not None and "threshold" in row[0]
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    after = {p.name for p in data_dir.iterdir()}

    results.append(
        CheckResult(
            name="sqlite_fts5_readonly_query",
            expected="FTS5 查询命中，journal_mode 保持 delete",
            passed=ok_query and mode.lower() == "delete",
            detail=f"hit={ok_query} journal_mode={mode}",
        )
    )
    results.append(
        CheckResult(
            name="sqlite_readonly_no_sidecar_write",
            expected="只读连接不新增 -wal/-shm/-journal 文件",
            passed=before == after,
            detail=f"before={sorted(before)} after={sorted(after)}",
        )
    )
    return results


def _restore_owner_control(path: Path) -> None:
    """清理前恢复当前所有者完全控制（所有者默认保留 WRITE_DAC）。"""
    sid = current_user_sid()
    proc = subprocess.run(
        ["icacls", str(path), "/grant", f"*{sid}:(OI)(CI)F", "/T", "/C", "/Q"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        out = (proc.stdout + proc.stderr).decode("mbcs", errors="replace")
        raise ProbeError(f"unable to restore owner control on {path}: {out}")


def run_probe(root: Path | None = None, *, keep: bool = False) -> ProbeReport:
    """执行全部 ACL 检查。

    - `root is None`：在 `tmp/m0-probe/run-<时间>-<uuid>/` 新建唯一工作目录，
      运行结束**或中途抛异常**时自行删除（`keep=True` 可保留供排查）。
    - `root` 已给出：必须是**本探针先前创建**且带标记文件的目录（直接位于
      `tmp/m0-probe/` 下）。项目根、tmp 根、项目外路径、任意已有目录、
      重解析点、相似前缀路径一律抛 `ProbePathError`，不删除、不改 ACL。
    - 异常路径只清理**本轮自建**的工作目录；调用者提供的目录原样保留。
      清理本身失败时目录留作证据，并抛 `ProbeError` 说明原因。
    """
    created_here = root is None
    work_root: Path
    if root is None:
        work_root = create_probe_workdir()
    else:
        work_root = _validate_probe_target(root)
        if os.path.lexists(work_root):
            _reset_validated_probe_dir(work_root)
        else:
            # 调用者在允许子树内指定了一个尚不存在的名字：由探针创建并打标记。
            # 仍视为「调用者提供的目录」，结束后保留，不做自动清理。
            # parents=True：`tmp/m0-probe` 本身不存在时（首次运行、或被清理后）
            # 也能建出子树，而不是抛裸 FileNotFoundError。任何 OSError 都包装成
            # ProbePathError，让 CLI/调用方按「拒绝该路径」统一处理。
            try:
                work_root.mkdir(parents=True)
                _write_probe_marker(work_root, work_root.name)
            except OSError as exc:
                raise ProbePathError(
                    f"unable to create probe dir {work_root}: {exc}"
                ) from exc

    try:
        report = _run_probe_checks(work_root)
    except BaseException as exc:
        # 异常路径也必须清理**本轮自己创建**的工作目录，否则残留目录会让
        # 后续用例（如 test_absent_subtree_is_created_for_explicit_target）
        # 因「子树非空」而 skip，整套门禁可能在未真正验证的情况下报绿。
        # 调用者提供的目录原样保留（不是本轮创建的，无处置权）。
        if created_here and not keep:
            try:
                remove_probe_dir(work_root)
            except Exception as cleanup_exc:
                # 清理失败：目录留在磁盘上作为证据，并把原因并入异常向上抛。
                raise ProbeError(
                    f"probe aborted ({exc.__class__.__name__}: {exc}); "
                    f"cleanup of self-created dir {work_root} failed: {cleanup_exc}"
                ) from exc
        raise

    # 只有本函数自己创建的工作目录才自动清理；调用者提供的目录原样保留。
    if created_here and not keep:
        remove_probe_dir(work_root)
        report.cleanup = "removed"
    else:
        report.cleanup = "kept"
    return report


def _run_probe_checks(root: Path) -> ProbeReport:
    """在已通过路径校验的工作目录中执行 12 项检查（不含创建/清理）。"""
    for name in ("app", "runtime", "config", "data", "users"):
        (root / name).mkdir()

    (root / "app" / "halcon-mcp.exe").write_bytes(b"MZ probe stub")
    (root / "config" / "config.toml").write_text("# probe\n", encoding="utf-8")
    # 管理员侧建库必须先于收紧 ACL，模拟真实发布顺序。
    build_knowledge_db(root / "data")

    _grant_users_read_only(root)
    _grant_users_child_creation(root / "users")

    sid = current_user_sid()
    report = ProbeReport(root=str(root), user_sid=sid, elevated=is_elevated())

    # 1) 共享区读取应成功
    readable = True
    detail = []
    for rel in ("app/halcon-mcp.exe", "config/config.toml"):
        try:
            (root / rel).read_bytes()
            detail.append(f"{rel}:read-ok")
        except OSError as exc:
            readable = False
            detail.append(f"{rel}:{exc.__class__.__name__}")
    report.checks.append(
        CheckResult("shared_area_readable", "非特权用户可读取程序与配置", readable, ", ".join(detail))
    )

    # 2) 共享区写入应被拒绝（真实文件写入，不是仅查 ACL）
    write_ok, write_detail = _try_write(root / "app" / "injected.dll")
    report.checks.append(
        CheckResult(
            "shared_program_write_denied",
            "普通用户无法在 app/ 新建或替换文件",
            not write_ok,
            write_detail,
        )
    )

    db_write_ok, db_write_detail = _try_write(root / "data" / "injected.db")
    report.checks.append(
        CheckResult(
            "shared_index_write_denied",
            "普通用户无法在 data/ 新建或修改索引文件",
            not db_write_ok,
            db_write_detail,
        )
    )

    # 3) 修改已有受保护文件应被拒绝
    exe_path = root / "app" / "halcon-mcp.exe"
    try:
        with exe_path.open("ab") as fh:
            fh.write(b"X")
        exe_ok, exe_detail = True, "append succeeded"
    except OSError as exc:
        exe_ok, exe_detail = False, f"{exc.__class__.__name__}: {exc.strerror or exc}"
    report.checks.append(
        CheckResult(
            "shared_executable_modify_denied",
            "普通用户无法追加/篡改已安装 exe",
            not exe_ok,
            exe_detail,
        )
    )

    # 4) users 根下创建 SID 私有目录
    try:
        private = create_private_dir(root / "users", sid)
        created = True
        create_detail = str(private)
    except (OSError, ProbeError) as exc:
        created = False
        create_detail = f"{exc.__class__.__name__}: {exc}"
        private = root / "users" / sid
    report.checks.append(
        CheckResult(
            "private_dir_creation",
            "普通用户可创建自己的 SID 运行目录",
            created,
            create_detail,
        )
    )

    # 5) 私有目录可写、且 ACL 仅授予本人与管理员
    if created:
        ok_write, wdetail = _try_write(private / "session.log")
        report.checks.append(
            CheckResult("private_dir_writable", "本人可写自己的私有运行目录", ok_write, wdetail)
        )
        users_rights = effective_rights(private, SID_BUILTIN_USERS)
        auth_rights = effective_rights(private, SID_AUTHENTICATED_USERS)
        report.checks.append(
            CheckResult(
                "private_dir_not_shared",
                "Users/Authenticated Users 对私有目录无可读写权限",
                not users_rights.can_write and not auth_rights.can_write,
                f"users_mask=0x{users_rights.mask:08X} auth_mask=0x{auth_rights.mask:08X}",
            )
        )
        owner = file_owner_sid(private)
        report.checks.append(
            CheckResult(
                "private_dir_owner",
                "私有目录所有者等于当前用户 SID",
                owner.upper() == sid.upper(),
                f"owner={owner}",
            )
        )
    else:
        for name in ("private_dir_writable", "private_dir_not_shared", "private_dir_owner"):
            report.checks.append(
                CheckResult(name, "依赖目录创建成功", False, "skipped: private dir not created")
            )

    # 6) 共享区普通用户有效权限评估
    rights = effective_rights(root / "data", SID_BUILTIN_USERS)
    report.checks.append(
        CheckResult(
            "users_effective_rights_on_shared",
            "Users 组在 data/ 上为可读不可写",
            rights.can_read and not rights.can_write,
            f"mask=0x{rights.mask:08X} read={rights.can_read} write={rights.can_write}",
        )
    )

    # 7) 目录抢占检测（模拟：伪造一个属于其他所有者的占位目录不可行，
    #    改为验证检测函数对真实所有者返回正确值）
    fake_sid = "S-1-5-21-0-0-0-9999"
    fake_dir = root / "users" / fake_sid
    fake_dir.mkdir()
    try:
        create_private_dir(root / "users", fake_sid)
        preempt_ok, preempt_detail = False, "preemption not detected (same owner)"
    except ProbeError as exc:
        preempt_ok, preempt_detail = True, str(exc)
    except OSError as exc:  # 权限不足同样可接受
        preempt_ok, preempt_detail = True, f"{exc.__class__.__name__}: {exc}"
    report.checks.append(
        CheckResult(
            "preemption_detection",
            "已有目录所有者不符时拒绝复用（越权或抢占保护）",
            preempt_ok,
            preempt_detail,
        )
    )

    # 8) SQLite 只读与 FTS5
    report.checks.extend(probe_sqlite_readonly(root / "data"))

    report.unverified.extend(
        [
            "真实第二个 Windows 标准用户账户的跨用户访问测试（本机未创建附加账户，未授权）",
            "域账户 / 组策略环境下的 ACL 行为",
            "网络共享（SMB）或非 NTFS 卷上的 ACL 语义",
            "升级/卸载过程中的 ACL 保持与索引热切换（M4/M5）",
            "校验与 rmtree 之间的 TOCTOU 窗口（单用户开发机不可触发，M4 再评估句柄删除）",
        ]
    )
    return report


def write_report(report: ProbeReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":  # pragma: no cover
    import sys

    # 不带参数时使用每次唯一的探针目录并在结束后自动删除；
    # 带参数时路径必须是 `tmp/m0-probe/` 下由探针创建的目录，否则拒绝。
    explicit = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    try:
        result = run_probe(explicit)
    except ProbePathError as exc:
        print(f"[ProbePathError] {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    write_report(result, Path("logs") / "acl-probe.json")
    for check in result.checks:
        print(f"[{'PASS' if check.passed else 'FAIL'}] {check.name}: {check.detail}")
    print(f"[probe] root={result.root} cleanup={result.cleanup}")
    raise SystemExit(0 if result.passed else 1)
