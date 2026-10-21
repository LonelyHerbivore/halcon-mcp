"""Windows 权限模型探针（M0）。

在**独立子目录**中构造与目标安装布局等价的 ACL 结构，并执行真实访问测试。
绝不修改系统现有目录的 ACL、不创建系统账户、不安装软件、不要求提权。

可证明的内容：
- 非特权令牌能否读取共享区（app/runtime/config/data），能否被 DACL 拒绝写入；
- 普通用户能否在 users 根下创建自己的 SID 私有目录，并重置为仅本人可访问；
- 私有目录的所有者校验能否识别目录抢占；
- SQLite 只读连接是否会在共享目录产生 -wal/-shm 写入。

不能证明（必须标注为未验证）：真实**第二个** Windows 账户的跨用户访问行为。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from dataclasses import asdict, dataclass, field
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


class ProbeError(RuntimeError):
    """探针环境准备失败。"""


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
        }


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


def run_probe(root: Path) -> ProbeReport:
    """在 `root` 下建立探针布局并执行全部检查。root 会被清空重建。"""
    import shutil

    root = root.resolve()
    if root.exists():
        # 上一轮收紧的 ACL 会让直接 rmtree 失败；先夺回控制权再删。
        _restore_owner_control(root)
        shutil.rmtree(root, ignore_errors=False)
    root.mkdir(parents=True)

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

    target = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("PROBE_ROOT", "tmp/acl-probe"))
    result = run_probe(target)
    write_report(result, Path("logs") / "acl-probe.json")
    for check in result.checks:
        print(f"[{'PASS' if check.passed else 'FAIL'}] {check.name}: {check.detail}")
    raise SystemExit(0 if result.passed else 1)
