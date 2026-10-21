"""ACL 探针回归测试（G0 安全门禁）。

这些测试会在项目 tmp/ 下真实创建目录并修改它们的 ACL，
但不触碰系统目录、不创建账户、不要求提权。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from halcon_mcp.security.acl import (
    SID_AUTHENTICATED_USERS,
    SID_BUILTIN_USERS,
    current_user_sid,
    effective_rights,
)
from halcon_mcp.security.probe import (
    ProbeError,
    create_private_dir,
    file_owner_sid,
    run_probe,
)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows")

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_current_user_sid_format() -> None:
    sid = current_user_sid()
    assert sid.startswith("S-1-5-21-")


def test_effective_rights_detects_read_only_shared_root() -> None:
    rights = effective_rights(PROJECT_ROOT, SID_BUILTIN_USERS)
    # 项目目录本身不应给 Users 组写权限
    assert not rights.can_write


def test_probe_report_all_checks_pass() -> None:
    # 不传路径：探针在 tmp/m0-probe/ 下新建唯一目录，结束后自动删除。
    report = run_probe()
    failed = [c.name + ": " + c.detail for c in report.checks if not c.passed]
    assert not failed, f"探针检查失败: {failed}"
    assert report.passed
    assert len(report.checks) == 12
    assert report.cleanup == "removed"
    assert not Path(report.root).exists()


def test_probe_marks_cross_user_test_unverified() -> None:
    report = run_probe()
    assert any("第二个 Windows 标准用户" in item for item in report.unverified)


def test_create_private_dir_rejects_foreign_owner(workdir: Path) -> None:
    users_root = workdir / "users"
    users_root.mkdir()
    foreign = users_root / "S-1-5-21-0-0-0-1234"
    foreign.mkdir()
    # 该目录由当前用户创建，所有者为当前 SID；用另一个 SID 请求应被拒绝。
    with pytest.raises(ProbeError):
        create_private_dir(users_root, "S-1-5-21-0-0-0-5678")


def test_file_owner_sid_matches_current_user(workdir: Path) -> None:
    assert file_owner_sid(workdir) == current_user_sid()


def test_private_dir_rights_exclude_other_users(workdir: Path) -> None:
    users_root = workdir / "users"
    users_root.mkdir()
    private = create_private_dir(users_root)
    for sid in (SID_BUILTIN_USERS, SID_AUTHENTICATED_USERS):
        rights = effective_rights(private, sid)
        assert not rights.can_write, f"{sid} 不应有写权限"
