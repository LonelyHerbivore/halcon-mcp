"""G0 跨账户 ACL 验证工具的安全单测（仅当前用户，不模拟跨账户）。

覆盖范围（全部在项目 `tmp/m0-probe/` 单层自建目录内，结束后清理）：

- 拒绝：非白名单路径、错误根、相对路径、相似前缀、嵌套路径、junction/symlink；
- 标记防伪：owner 与 marker 记录不符、run_id 不符、marker 缺失/被篡改；
- 阶段状态：未到终态拒绝清理、`force` 才行；
- 判定聚合：缺第二用户或对端结果 → `UNVERIFIED`；对端结果为错误 SID /
  不同沙箱 / 提权会话 / 非 pass → `FAILED`；
- 结果聚集：`evaluate` 不会因为对端文件「看起来像」就判 verified；
- 日志不泄漏：拒绝读取他人日志时返回值里不含文件内容；
- 清理：只删自己的私有目录，不越权删除他人目录（用 `FileOwner` 不可伪造性验证）。

**本文件不创建账户、不使用 runas、不尝试越权访问**——真实两用户测试必须由
两个真实标准用户各自登录执行，见 `docs/g0-cross-user-verification.md`。
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from halcon_mcp.security import cross_user, probe
from halcon_mcp.security.cross_user import (
    RESULT_NAME,
    SANDBOX_PREFIX,
    Check,
    Status,
    Verdict,
    aggregate_verdict,
    cleanup_sandbox,
    evaluate_sandbox,
    prepare_sandbox,
    remove_own_private_dir,
    run_as_user,
    validate_sandbox,
)
from halcon_mcp.security.probe import PROBE_MARKER_NAME, ProbeError, ProbePathError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows")

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_cli() -> object:
    """按路径加载 `scripts/g0_cross_user.py`（scripts 不是包，不能直接 import）。"""
    spec = importlib.util.spec_from_file_location(
        "g0_cross_user_cli", PROJECT_ROOT / "scripts" / "g0_cross_user.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sandbox_path() -> Path:
    return probe.probe_subtree_root() / f"{SANDBOX_PREFIX}test-{os.urandom(4).hex()}"


def _make_writable(root: Path) -> None:
    """测试内临时放开 ACL，以便篡改 marker。

    `prepare` 会把沙箱收紧为「Users 只读」，这是被测行为本身；测试要模拟
    「别人改坏了 marker」就必须先由所有者恢复控制。只作用于本用例自建的沙箱，
    且随后立即由 cleanup 走正式流程删除。
    """
    probe._restore_owner_control(root)


def _sandbox_id(root: Path) -> str:
    return json.loads((root / PROBE_MARKER_NAME).read_text(encoding="utf-8"))["sandbox_id"]


def _base_user_checks(*, peer_status: str = "not-run") -> list[dict[str, str]]:
    """构造「覆盖全部必需检查项」的合成结果条目。

    仅用于单测 evaluate 的**结构校验**逻辑；它不代表任何真实账户的证据。
    """
    checks = [
        {"name": name, "status": "pass", "expected": "synthetic", "detail": "synthetic"}
        for name in cross_user.REQUIRED_USER_CHECKS
    ]
    for prefix in cross_user.REQUIRED_PEER_CHECK_PREFIXES:
        checks.append(
            {
                "name": f"{prefix}[000000]",
                "status": peer_status,
                "expected": "synthetic",
                "detail": "synthetic",
            }
        )
    return checks


def _result_payload(
    root: Path,
    *,
    role: str,
    sid: str,
    checks: list[dict[str, str]],
    **overrides: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "stage": "as-user",
        "verdict": "unverified",
        "role": role,
        "sid": sid,
        "user": "synthetic-test",
        "elevated": False,
        "sandbox": str(root),
        "sandbox_id": _sandbox_id(root),
        "checks": checks,
        "notes": [],
        "result_path": "",
        "evidence_provenance": cross_user.PROVENANCE_LOCAL,
    }
    explicit_digest = overrides.pop("result_sha256", None)
    payload.update(overrides)
    payload["result_sha256"] = explicit_digest or cross_user._result_digest(payload)
    return payload


def _write_own_result(
    root: Path, *, checks: list[dict[str, str]] | None = None, **overrides: object
) -> Path:
    """在**自己的**私有目录写入一份合成 as-user 结果（单测 evaluate 用）。

    这是本机唯一的可写位置；用例只校验 evaluate 的聚合与结构校验逻辑，
    不声称该结果是真实账户证据。
    """
    own_sid = probe.current_user_sid()
    private = probe.create_private_dir(root / "users", own_sid)
    payload = _result_payload(
        root,
        role=str(overrides.pop("role", "A")),
        sid=str(overrides.pop("sid", own_sid)),
        checks=checks if checks is not None else _base_user_checks(),
        **overrides,
    )
    target = private / RESULT_NAME
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def _write_peer_result(
    root: Path, target_dir: Path, *, sid: str, role: str = "B", **overrides: object
) -> Path:
    """把「人工转写的对端结果」写到可写目录（tmp_path），而不是沙箱内。

    默认构造一份**覆盖全部必需检查项**的合成结果，以便单独验证某个防伪/覆盖度
    分支；需要验证「手写 1 条 pass」时显式传 ``checks=[...]``。
    """
    checks = overrides.pop("checks", None)
    payload = _result_payload(
        root,
        role=role,
        sid=sid,
        checks=checks if checks is not None else _base_user_checks(peer_status="pass"),
        **overrides,
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "peer-result.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


@pytest.fixture()
def prepared() -> Path:
    # 本机账户属于 Administrators（UAC 过滤令牌非管理员），因此只能做本机流程
    # 演练：显式请求 allow_admin_account，沙箱会被标记为非证据，结论恒 UNVERIFIED。
    root, report = prepare_sandbox(_sandbox_path(), allow_admin_account=True)
    assert report.verdict is Verdict.UNVERIFIED
    try:
        yield root
    finally:
        # 用例可能故意破坏 marker（校验类用例），因此收尾不能依赖 cleanup 的
        # marker 校验：先尝试正式流程，失败则只对**本用例自建**目录恢复控制后删除。
        if os.path.lexists(root):
            try:
                cleanup_sandbox(root, force=True)
            except (ProbePathError, OSError):
                probe._restore_owner_control(root)
                shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# 路径与白名单
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PROJECT_ROOT,
        lambda: PROJECT_ROOT / "tmp",
        lambda: PROJECT_ROOT.parent,
        lambda: Path.home(),
        lambda: PROJECT_ROOT / "src",
        lambda: PROJECT_ROOT / "tmp" / "acl-probe",
        lambda: probe.probe_subtree_root() / "g0-cross-evil" / "nested",
        lambda: probe.probe_subtree_root().parent / f"{SANDBOX_PREFIX}evil",
        lambda: Path("tmp/m0-probe/g0-cross-rel"),
    ],
    ids=[
        "project-root",
        "tmp-root",
        "project-parent",
        "home",
        "src",
        "legacy",
        "nested",
        "similar-prefix",
        "relative",
    ],
)
def test_validate_sandbox_rejects_dangerous_paths(factory) -> None:
    with pytest.raises(ProbePathError):
        validate_sandbox(factory(), require_owner=False)


def test_validate_sandbox_rejects_non_g0_directory() -> None:
    """M0 探针自己的 run-* 目录不是 G0 沙箱（前缀不符），必须拒绝。"""
    run_dir = probe.create_probe_workdir()
    try:
        with pytest.raises(ProbePathError, match="not a g0 cross-user sandbox"):
            validate_sandbox(run_dir, require_owner=True)
    finally:
        probe.remove_probe_dir(run_dir)


def test_validate_sandbox_rejects_marker_owner_mismatch(prepared: Path) -> None:
    """marker 声称的所有者与真实目录所有者不一致时拒绝（防伪造）。"""
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["user_sid"] = "S-1-5-21-0-0-0-9999"
    marker.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProbePathError, match="marker owner"):
        validate_sandbox(prepared, require_owner=True)


def test_validate_sandbox_rejects_tampered_run_id(prepared: Path) -> None:
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["run_id"] = "some-other-run"
    marker.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProbePathError, match="mismatched marker run_id"):
        validate_sandbox(prepared, require_owner=False)


def test_validate_sandbox_rejects_foreign_magic(prepared: Path) -> None:
    _make_writable(prepared)
    (prepared / PROBE_MARKER_NAME).write_text(
        json.dumps({"magic": "not-our-magic", "run_id": prepared.name}), encoding="utf-8"
    )
    with pytest.raises(ProbePathError, match="foreign directory"):
        validate_sandbox(prepared, require_owner=False)


def test_validate_sandbox_rejects_missing_marker(prepared: Path) -> None:
    _make_writable(prepared)
    (prepared / PROBE_MARKER_NAME).unlink()
    with pytest.raises(ProbePathError, match="missing sandbox marker"):
        validate_sandbox(prepared, require_owner=False)


def test_validate_sandbox_rejects_symlinked_marker(prepared: Path) -> None:
    """marker 被替换成重新解析点时必须拒绝（不能跟随到外部文件）。"""
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    data = marker.read_text(encoding="utf-8")
    outside = prepared / "marker-copy.json"
    outside.write_text(data, encoding="utf-8")
    marker.unlink()
    proc = subprocess.run(
        ["cmd", "/c", "mklink", str(marker), str(outside)], capture_output=True, check=False
    )
    if proc.returncode != 0:
        outside.unlink()
        marker.write_text(data, encoding="utf-8")
        pytest.skip("本机无法创建符号链接（权限或卷限制）")
    try:
        with pytest.raises(ProbePathError):
            validate_sandbox(prepared, require_owner=False)
    finally:
        marker.unlink(missing_ok=True)
        outside.unlink(missing_ok=True)
        marker.write_text(data, encoding="utf-8")


def test_validate_sandbox_rejects_hardlinked_marker(prepared: Path) -> None:
    """marker 有多个硬链接时拒绝：校验的文件可能不是实际写入的那份。"""
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    twin = prepared / "marker-twin.json"
    try:
        os.link(marker, twin)
    except OSError:  # pragma: no cover - 非 NTFS/权限限制
        pytest.skip("本机无法创建硬链接")
    try:
        with pytest.raises(ProbePathError, match="hard links"):
            validate_sandbox(prepared, require_owner=False)
    finally:
        twin.unlink(missing_ok=True)


def test_prepare_refuses_existing_path(prepared: Path) -> None:
    with pytest.raises(ProbePathError, match="refusing to reuse"):
        prepare_sandbox(prepared, allow_admin_account=True)


def _fake_identity(
    *,
    elevated: bool,
    account_admin: bool | None,
    elevation_type: int | None = None,
    admin_membership: str | None = None,
) -> cross_user.IdentityInfo:
    """构造身份 test-double。

    第十轮起 ``is_standard_user`` 同时看 ``elevation_type`` 与 ``admin_membership``，
    因此这里把两者按 ``account_admin`` 推导成自洽的形状，避免造出「OS 上不可能
    同时存在」的组合（那会让用例验证到不真实的判定路径）。
    """
    if admin_membership is None:
        admin_membership = (
            "enabled" if account_admin is True else "absent" if account_admin is False else "unknown"
        )
    if elevation_type is None:
        if elevated:
            elevation_type = cross_user.TOKEN_ELEVATION_FULL
        elif account_admin is True:
            elevation_type = cross_user.TOKEN_ELEVATION_LIMITED
        elif account_admin is False:
            elevation_type = cross_user.TOKEN_ELEVATION_DEFAULT
        else:
            elevation_type = None
    return cross_user.IdentityInfo(
        elevated=elevated,
        token_in_administrators=False,
        account_in_administrators=account_admin,
        account_probe="test-double",
        elevation_type=elevation_type,
        admin_membership=admin_membership,
    )


def test_prepare_refuses_admin_account_at_library_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """库函数本身也必须校验账号级身份（不能只靠 CLI 兜底，P3 E.3）。"""
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=True)
    )
    with pytest.raises(ProbePathError, match="standard user account"):
        prepare_sandbox(_sandbox_path())


def test_prepare_fails_closed_when_account_membership_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """查不出账号组成员身份时按「非标准用户」处理（fail closed）。"""
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=None)
    )
    with pytest.raises(ProbePathError, match="standard user account"):
        prepare_sandbox(_sandbox_path())


def test_prepare_admin_owned_requires_elevation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=True)
    )
    with pytest.raises(ProbePathError, match="requires an elevated session"):
        prepare_sandbox(_sandbox_path(), admin_owned=True)


def test_prepare_marks_admin_drill_as_non_evidential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式允许的管理员演练：可以跑，但沙箱永久标记为非证据。"""
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=True)
    )
    root, report = prepare_sandbox(_sandbox_path(), allow_admin_account=True)
    try:
        manifest = json.loads((root / cross_user.MANIFEST_NAME).read_text(encoding="utf-8"))
        assert manifest["non_evidential_reason"]
        assert report.verdict is Verdict.UNVERIFIED
        eligible = {c.name: c for c in report.checks}["sandbox_evidence_eligible"]
        assert eligible.status is Status.NOT_RUN
        as_user_report, _ = run_as_user(root, role="A")
        names = {c.name: c for c in as_user_report.checks}
        assert names["sandbox_evidence_eligible"].status is Status.NOT_RUN
        assert as_user_report.verdict is not Verdict.VERIFIED
    finally:
        cleanup_sandbox(root, force=True)


def test_prepare_failure_does_not_leave_terminal_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ACL 收紧失败时不得留下「自称 prepared」的残骸（P2 E.2）。"""
    stages: list[str] = []
    original_write = cross_user._write_marker
    original_update = cross_user._update_stage

    def record_write(root: Path, *, sandbox_id: str, stage: str) -> None:
        stages.append(stage)
        original_write(root, sandbox_id=sandbox_id, stage=stage)

    def record_update(root: Path, stage: str) -> None:
        stages.append(stage)
        original_update(root, stage)

    def failing_acl(_root: Path) -> None:
        raise ProbeError("synthetic ACL failure")

    monkeypatch.setattr(cross_user, "_write_marker", record_write)
    monkeypatch.setattr(cross_user, "_update_stage", record_update)
    monkeypatch.setattr(probe, "_grant_users_read_only", failing_acl)
    target = _sandbox_path()
    with pytest.raises(ProbeError):
        prepare_sandbox(target, allow_admin_account=True)
    assert "prepared" not in stages, "ACL 失败前不得写入终态阶段"
    assert not os.path.lexists(target), "失败的 prepare 必须回收自建目录"


def test_may_act_as_owner_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """admin-owned 沙箱只有提权会话才能代表所有者执行 evaluate/cleanup。"""
    own = probe.current_user_sid()
    assert cross_user._may_act_as_owner(own) is True

    monkeypatch.setattr(probe, "current_user_sid", lambda: "S-1-5-21-0-0-0-9999")
    monkeypatch.setattr(probe, "is_elevated", lambda: False)
    assert cross_user._may_act_as_owner(cross_user._ADMINS_SID) is False
    monkeypatch.setattr(probe, "is_elevated", lambda: True)
    assert cross_user._may_act_as_owner(cross_user._ADMINS_SID) is True
    assert cross_user._may_act_as_owner("S-1-5-21-111-222-333-4444") is False


def test_finalize_stage_records_owner_sid(prepared: Path) -> None:
    """admin-owned 交接后 marker 必须记录 Administrators，否则后续校验会误判伪造。"""
    import contextlib

    path = prepared / PROBE_MARKER_NAME
    original = path.read_text(encoding="utf-8")
    try:
        with contextlib.suppress(PermissionError):
            cross_user._update_stage(prepared, "prepared", owner_sid=cross_user._ADMINS_SID)
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["user_sid"] == cross_user._ADMINS_SID
            assert data["stage"] == "prepared"
    finally:
        with contextlib.suppress(PermissionError):
            path.write_text(original, encoding="utf-8")


def test_cli_export_writes_only_inside_project(prepared: Path, tmp_path: Path) -> None:
    """--export 只允许项目根内的绝对路径，且不能写回沙箱。"""
    g0_cross_user = _load_cli()
    _, result_path = run_as_user(prepared, role="A")
    assert result_path is not None

    exported = g0_cross_user._export_result(result_path, str(tmp_path / "peer-copy.json"))
    assert exported.read_bytes() == result_path.read_bytes()

    for bad in ("relative/path.json", "C:/Windows/Temp/peer.json", str(prepared / "peer.json")):
        with pytest.raises(ProbePathError):
            g0_cross_user._export_result(result_path, bad)


def test_cli_as_user_can_export(prepared: Path, tmp_path: Path) -> None:
    g0_cross_user = _load_cli()
    target = tmp_path / "exported.json"
    args = g0_cross_user.build_parser().parse_args(
        ["as-user", "--sandbox", str(prepared), "--role", "A", "--export", str(target)]
    )
    code = g0_cross_user._cmd_as_user(args)
    assert code in (g0_cross_user.EXIT_OK, g0_cross_user.EXIT_FAIL, g0_cross_user.EXIT_UNVERIFIED)
    assert target.is_file()
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["result_sha256"] == cross_user._result_digest(payload)


def test_prepare_requires_standard_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """管理员账户未显式授权时，CLI 必须在创建任何目录前拒绝。"""
    g0_cross_user = _load_cli()
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=True)
    )
    args = g0_cross_user.build_parser().parse_args(["prepare"])
    try:
        assert g0_cross_user._cmd_prepare(args) == g0_cross_user.EXIT_USAGE
    finally:
        for leftover in probe.probe_subtree_root().glob(f"{SANDBOX_PREFIX}*"):
            cleanup_sandbox(leftover, force=True)


# ---------------------------------------------------------------------------
# as-user：当前用户单账户证据
# ---------------------------------------------------------------------------


def test_as_user_never_claims_verified(prepared: Path) -> None:
    """单会话即使全部 PASS 也只能到 UNVERIFIED；本机账户是管理员时则为 FAILED。"""
    report, result_path = run_as_user(prepared, role="A")
    assert report.verdict is not Verdict.VERIFIED
    assert result_path is not None and result_path.is_file()
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    assert payload["sid"] == probe.current_user_sid()
    assert payload["sandbox_id"] == _sandbox_id(prepared)
    assert payload["evidence_provenance"] == cross_user.PROVENANCE_LOCAL
    assert payload["result_sha256"] == cross_user._result_digest(payload)


def test_as_user_identity_check_uses_account_level_not_filtered_token(prepared: Path) -> None:
    """身份检查必须反映**账号级**结论，而不是只看 UAC 过滤令牌。"""
    report, _ = run_as_user(prepared, role="A")
    identity = cross_user.identity_info()
    check = {c.name: c for c in report.checks}["identity_is_standard_user"]
    assert check.status is (Status.PASS if identity.is_standard_user else Status.FAIL)
    assert "account_admin=" in check.detail
    assert report.elevated is False


def test_as_user_denies_shared_writes_and_allows_reads(prepared: Path) -> None:
    report, _ = run_as_user(prepared, role="A")
    names = {check.name: check for check in report.checks}
    for name in (
        "shared_read_app_binary",
        "shared_read_config",
        "shared_read_knowledge_db",
        "shared_write_app_denied",
        "shared_modify_exe_denied",
        "shared_modify_config_denied",
        "shared_modify_db_denied",
        "shared_create_new_db_denied",
        "private_dir_create_own",
        "private_write_own_log",
        "sqlite_fts5_readonly_query",
        "sqlite_readonly_no_sidecar_write",
    ):
        assert names[name].status is Status.PASS, name
        if name.endswith("_denied"):
            assert "(5)" in names[name].detail, names[name].detail  # 真实 ERROR_ACCESS_DENIED
    assert names["private_dir_other_read_denied"].status is Status.NOT_RUN
    assert names["private_dir_other_write_denied"].status is Status.NOT_RUN


def test_as_user_rejects_bad_role(prepared: Path) -> None:
    with pytest.raises(ValueError, match="role must be A or B"):
        run_as_user(prepared, role="C")


def test_as_user_detail_never_leaks_peer_content(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目录状态被判为可信（present）时读取会**成功**：detail 只回报结果类型，不含内容。

    本机只有一个账户，无法制造「他人拥有且名字匹配真实 SID」的目录；因此这里
    monkeypatch ``_peer_dir_state`` 直接给出 ``present``，以便驱动真实读取分支，
    验证「读取成功 ⇒ 跨用户检查 FAIL」与「detail 不回显内容」。
    """
    peer_sid = "S-1-5-21-0-0-0-9999"
    peer_dir = prepared / "users" / peer_sid
    peer_dir.mkdir()
    (peer_dir / "logs").mkdir()
    secret = "TOP-SECRET-CONTENT-MUST-NOT-APPEAR"
    log = peer_dir / "logs" / cross_user.LOG_NAME
    log.write_text(secret, encoding="utf-8")
    monkeypatch.setattr(cross_user, "_peer_dir_state", lambda *_a: ("present", "test-double"))
    checks = cross_user._peer_access_checks(prepared, peer_sid)
    rendered = json.dumps([c.__dict__ for c in checks], ensure_ascii=False)
    assert secret not in rendered
    read_check = {c.name: c for c in checks}[f"private_dir_other_read_denied[{peer_sid[-6:]}]"]
    assert read_check.status is Status.FAIL


# ---------------------------------------------------------------------------
# 跨用户探测：不枚举 users 根，只用已知 SID 直访
# ---------------------------------------------------------------------------


def test_known_peer_sids_skips_self_and_invalid() -> None:
    own = probe.current_user_sid()
    found, source = cross_user._known_peer_sids(
        [
            ("peer-result.sid", own),
            ("manifest.creator_sid", "not-a-sid"),
            ("manifest.creator_sid", "S-1-5-21-111-222-333-4444"),
        ],
        own,
    )
    assert found == ["S-1-5-21-111-222-333-4444"]
    assert source == "manifest.creator_sid"


def test_peer_access_uses_direct_path_without_listing_users_root(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """users 根没有 ListDirectory：探测不得依赖枚举（真实 ACL 下枚举会失败）。"""
    peer_sid = "S-1-5-21-111-222-333-4444"
    (prepared / "users" / peer_sid).mkdir()

    def forbidden_listdir(self: Path) -> object:  # pragma: no cover - 不应被调用
        raise AssertionError(f"must not enumerate {self}")

    monkeypatch.setattr(Path, "iterdir", forbidden_listdir)
    checks = cross_user._peer_access_checks(prepared, peer_sid)
    assert len(checks) == 2


def test_peer_access_absent_dir_is_not_run(prepared: Path) -> None:
    peer_sid = "S-1-5-21-111-222-333-4444"
    checks = cross_user._peer_access_checks(prepared, peer_sid)
    assert {c.status for c in checks} == {Status.NOT_RUN}
    assert all("不存在" in c.detail for c in checks)


def test_peer_access_missing_log_is_not_permission_evidence(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """对端目录存在但日志文件缺失 → 不是权限拒绝证据（P1 追加-2）。

    目录身份校验用 test-double 置为 ``present``（本机无法造出他人拥有的真实
    SID 目录），以驱动「缺文件」这条真实分支。
    """
    peer_sid = "S-1-5-21-111-222-333-4444"
    (prepared / "users" / peer_sid).mkdir()
    monkeypatch.setattr(cross_user, "_peer_dir_state", lambda *_a: ("present", "test-double"))
    checks = {c.name: c for c in cross_user._peer_access_checks(prepared, peer_sid)}
    read_check = checks[f"private_dir_other_read_denied[{peer_sid[-6:]}]"]
    assert read_check.status is Status.NOT_RUN
    assert "不是权限证据" in read_check.detail


# ---- 第八轮审查回归：新-1（junction 写穿）/ 新-2（单账户伪造 VERIFIED） ----


def _junction(link: Path, target: Path) -> bool:
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0 and os.path.lexists(link)


def test_peer_access_never_touches_junction_target(
    prepared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新-1：对端目录是 junction 时**绝不做任何 I/O**，目标目录哨兵保持不变。

    第八轮实测旧实现绕过状态检查直接写 ``g0-intrusion.txt``，把内容写穿到了
    junction 目标。这里用哨兵文件断言「目标目录未新增任何文件」，并断言两条检查
    都不是 PASS（不能靠 NOT_RUN 掩盖写盘）。
    """
    target = tmp_path / "junction-target"
    target.mkdir()
    sentinel = target / "victim.txt"
    sentinel.write_text("untouched", encoding="utf-8")
    peer_sid = "S-1-5-21-111-222-333-4444"
    link = prepared / "users" / peer_sid
    if not _junction(link, target):
        pytest.skip("本机无法创建 junction")

    before = sorted(p.name for p in target.iterdir())
    # 任何 I/O 都必须经过这两个入口；把它们换成记录器即可证明「没碰过该路径」。
    touched: list[str] = []

    def _record(value: object) -> None:
        touched.append(str(value))

    real_read = cross_user._try_read_bytes
    real_write = cross_user._try_create_exclusive
    monkeypatch.setattr(
        cross_user, "_try_read_bytes", lambda p: (_record(p), real_read(p))[1]
    )
    monkeypatch.setattr(
        cross_user, "_try_create_exclusive", lambda p, *a, **k: (_record(p), real_write(p, *a, **k))[1]
    )
    checks = cross_user._peer_access_checks(prepared, peer_sid)

    assert sorted(p.name for p in target.iterdir()) == before, "junction 目标被写入"
    assert touched == [], f"对端目录状态非 present 时不应发生任何 I/O: {touched}"
    assert {c.status for c in checks} == {Status.NOT_RUN}
    assert all("重解析点" in c.detail for c in checks)
    assert sentinel.read_text(encoding="utf-8") == "untouched"


def test_peer_dir_state_rejects_fake_sid_directory(prepared: Path) -> None:
    """新-2：``users/<虚构 SID>``（本用户自己创建）必须被判为 owners-mismatch。

    「目录名写着别人的 SID」什么也不能证明；所有者仍是当前用户 → 拒绝采信（FAIL），
    且**不发生任何读/写**（否则单账户就能自造「跨用户被拒」证据）。
    """
    fake = FAKE_PEER_SID
    peer_dir = prepared / "users" / fake
    peer_dir.mkdir()
    (peer_dir / "logs").mkdir()
    (peer_dir / "logs" / cross_user.LOG_NAME).write_text("forged", encoding="utf-8")

    state, detail = cross_user._peer_dir_state(peer_dir, fake)
    assert state == "owner-mismatch"
    assert "目录名不构成身份" in detail

    checks = cross_user._peer_access_checks(prepared, fake)
    assert {c.status for c in checks} == {Status.FAIL}
    assert not any(p.name.startswith(cross_user.PROBE_WRITE_PREFIX) for p in peer_dir.iterdir())


def test_peer_dir_state_uses_os_owner_not_directory_name(prepared: Path) -> None:
    """所有者校验用的是 OS 事实（``file_owner_sid``），不是目录名。"""
    own = probe.current_user_sid()
    peer_dir = prepared / "users" / own  # 名字是自己的 SID、所有者也是自己
    peer_dir.mkdir()
    state, detail = cross_user._peer_dir_state(peer_dir, own)
    assert state == "present", detail

    # 换成「别人的 SID」→ 同一个目录立刻变成不可采信。
    other = _other_real_user_sid() or FAKE_PEER_SID
    state2, _ = cross_user._peer_dir_state(peer_dir, other)
    assert state2 == "owner-mismatch"


def test_peer_dir_state_rejects_unresolvable_sid(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SID 无法在本机解析为用户账户 → 不可采信（即使所有者凑巧匹配）。"""
    fake = FAKE_PEER_SID
    peer_dir = prepared / "users" / fake
    peer_dir.mkdir()
    monkeypatch.setattr(probe, "file_owner_sid", lambda _p: fake)
    state, detail = cross_user._peer_dir_state(peer_dir, fake)
    assert state == "not-a-real-account", detail


def test_run_as_user_refuses_private_dir_named_for_another_sid(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新-2 建议 4：私有目录的**实际所有者**必须 == 当前会话 SID，否则拒绝写入结果。

    本机无法真的把目录所有者改成别人（需要管理员/SeRestore），因此用 test-double
    让 ``probe.create_private_dir`` 返回一个「名字是自己的 SID、所有者是别人」的
    目录，验证库层会把结果写入之前就 fail closed。
    """
    own = probe.current_user_sid()
    other = _other_real_user_sid() or FAKE_PEER_SID
    private = prepared / "users" / own
    private.mkdir(exist_ok=True)
    monkeypatch.setattr(probe, "create_private_dir", lambda *_a, **_k: private)
    monkeypatch.setattr(probe, "file_owner_sid", lambda _p: other)
    with pytest.raises(ProbePathError, match="owned by"):
        cross_user._create_private_dir(prepared / "users", own)


def test_probe_write_never_creates_files(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """跨用户写探针**完全不写盘**：只做访问权检查，目录内不新增任何文件。

    第九轮实现仍是「建一个随机名探针文件再删」，在 TOCTOU 窗口内可能写到任意路径
    （第九轮 P2 新-5）。第十轮改为 ``CreateFileW(FILE_ADD_FILE)`` 访问检查。
    """
    peer_sid = "S-1-5-21-111-222-333-4444"
    peer_dir = prepared / "users" / peer_sid
    peer_dir.mkdir()
    pre_existing = peer_dir / "g0-intrusion.txt"
    pre_existing.write_text("keep", encoding="utf-8")
    before = sorted(p.name for p in peer_dir.iterdir())
    monkeypatch.setattr(cross_user, "_peer_dir_state", lambda *_a: ("present", "test-double"))

    created: list[str] = []
    real_create = cross_user._try_create_exclusive

    def tracking(path: Path, *args, **kwargs):
        created.append(str(path))
        return real_create(path, *args, **kwargs)

    monkeypatch.setattr(cross_user, "_try_create_exclusive", tracking)
    cross_user._peer_access_checks(prepared, peer_sid)

    assert created == [], f"跨用户探针不得创建文件: {created}"
    assert sorted(p.name for p in peer_dir.iterdir()) == before
    assert pre_existing.read_text(encoding="utf-8") == "keep"


def test_access_check_reports_real_access_denied(prepared: Path) -> None:
    """访问检查用真实 DACL：deny ACE 下读/写都必须是 5（不是缺文件）。"""
    own = probe.current_user_sid()
    private = prepared / "users" / own
    private.mkdir(exist_ok=True)
    (private / "logs").mkdir(exist_ok=True)
    log = private / "logs" / cross_user.LOG_NAME
    log.write_text("nonce", encoding="utf-8")

    granted = cross_user._access_check(log, cross_user._FILE_READ_DATA, directory=False)
    assert granted.ok is True, granted.detail

    subprocess.run(
        ["icacls", str(private), "/deny", f"*{own}:(OI)(CI)(F)"],
        capture_output=True,
        check=False,
    )
    try:
        read = cross_user._access_check(log, cross_user._FILE_READ_DATA, directory=False)
        write = cross_user._access_check(private, cross_user._FILE_ADD_FILE, directory=True)
    finally:
        subprocess.run(
            ["icacls", str(private), "/remove:d", f"*{own}"], capture_output=True, check=False
        )
    assert read.winerror == 5 and read.denied, read.detail
    assert write.winerror == 5 and write.denied, write.detail
    # 日志内容全程未被读取/回显。
    assert log.read_text(encoding="utf-8") == "nonce"


def test_access_check_refuses_reparse_point_without_following(
    prepared: Path, tmp_path: Path
) -> None:
    """``FILE_FLAG_OPEN_REPARSE_POINT`` + tag 复核：打开的是 link 本身，绝不落到 target。

    普通用户通常无法创建文件符号链接（需要特权），因此这里用 junction 覆盖
    「目录重解析点」这条真实可用的路径。
    """
    target = tmp_path / "junction-target"
    target.mkdir()
    sentinel = target / "victim.txt"
    sentinel.write_text("secret", encoding="utf-8")
    # 沙箱根 ACL 已收紧为 Users:RX；users 根才允许创建（WD/AD）。
    link = prepared / "users" / "link-to-outside"
    if not _junction(link, target):
        pytest.skip("本机无法创建 junction")
    before = sorted(p.name for p in target.iterdir())
    attempt = cross_user._access_check(link, cross_user._FILE_ADD_FILE, directory=True)
    assert attempt.ok is False
    assert "重解析点" in attempt.detail
    assert "secret" not in attempt.detail
    assert sorted(p.name for p in target.iterdir()) == before, "junction 目标被改动"
    assert sentinel.read_text(encoding="utf-8") == "secret"


def test_peer_read_refuses_reparse_log_file(
    prepared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """日志本身是重解析点时不做 I/O（只报 NOT_RUN，不跟随）。"""
    peer_sid = "S-1-5-21-111-222-333-4444"
    peer_dir = prepared / "users" / peer_sid
    (peer_dir / "logs").mkdir(parents=True)
    outside = tmp_path / "outside.log"
    outside.write_text("secret", encoding="utf-8")
    log = peer_dir / "logs" / cross_user.LOG_NAME
    proc = subprocess.run(
        ["cmd", "/c", "mklink", str(log), str(outside)], capture_output=True, check=False
    )
    if proc.returncode != 0:
        pytest.skip("本机无法创建符号链接")
    monkeypatch.setattr(cross_user, "_peer_dir_state", lambda *_a: ("present", "test-double"))
    checks = {c.name: c for c in cross_user._peer_access_checks(prepared, peer_sid)}
    read_check = checks[f"private_dir_other_read_denied[{peer_sid[-6:]}]"]
    assert read_check.status is Status.NOT_RUN
    assert "重解析点" in read_check.detail


def test_manifest_files_empty_is_not_vacuous_pass(prepared: Path) -> None:
    """第九轮 P3 新-7：``files`` 被清空后不得报「0 files unchanged」= PASS。"""
    check = cross_user._manifest_check(prepared, {"files": {}})
    assert check.status is Status.FAIL
    assert "缺少必需的共享文件条目" in check.detail
    for required in cross_user.REQUIRED_SHARED_FILES:
        assert required in check.detail

    partial = {"files": {"app/halcon-mcp.exe": "deadbeef"}}
    assert cross_user._manifest_check(prepared, partial).status is Status.FAIL


def test_capability_boundary_uses_live_owner_not_manifest(prepared: Path) -> None:
    """第九轮 P3 新-6：把 manifest 的 ownership_model 改成 admin-owned 不能静默掉披露。"""
    manifest_path = prepared / cross_user.MANIFEST_NAME
    _make_writable(prepared)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["ownership_model"] == "standard-user-owned"
    data["ownership_model"] = "admin-owned"
    data["manifest_sha256"] = cross_user._manifest_digest(data)  # 所有者能重算
    manifest_path.write_text(json.dumps(data), encoding="utf-8")

    report, _ = run_as_user(prepared, role="A")
    notes = "\n".join(report.notes)
    assert "capability-boundary" in notes, notes
    assert "owner 保留 WRITE_DAC" in notes
    # 判定仍以实时所有者为准，并显式标出 manifest 字段被改写。
    assert "manifest-ownership-model" in notes
    assert f"live_owner={probe.current_user_sid()}" in notes


def test_admin_owned_sandbox_is_hardcoded_non_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """第九轮 P1 新-4：admin-owned 沙箱在判定链上**硬性**封顶为 UNVERIFIED。

    不创建真实 admin-owned 沙箱（需要提权）；这里只验证判定分派：
    当沙箱根所有者是 Administrators 时，evaluate 必须增加
    ``admin_owned_not_g0_evidence = NOT-RUN``，且不可能 VERIFIED。
    """
    root, _ = prepare_sandbox(_sandbox_path(), allow_admin_account=True)
    original_owner = probe.file_owner_sid
    original_marker = cross_user._read_marker

    def fake_owner(path: Path) -> str:
        if Path(path) == root:
            return cross_user._ADMINS_SID
        return original_owner(path)

    def fake_marker(path: Path) -> dict[str, object]:
        # 模拟 admin-owned 交接后的 marker（所有者记录为 Administrators）。
        data = dict(original_marker(path))
        data["user_sid"] = cross_user._ADMINS_SID
        return data

    try:
        assert cross_user._may_act_as_owner(cross_user._ADMINS_SID) is False
        monkeypatch.setattr(cross_user, "_read_marker", fake_marker)
        monkeypatch.setattr(probe, "file_owner_sid", fake_owner)
        monkeypatch.setattr(probe, "is_elevated", lambda: True)
        assert cross_user._may_act_as_owner(cross_user._ADMINS_SID) is True
        report = evaluate_sandbox(root, peer_result=None)
        assert report.verdict is not Verdict.VERIFIED
        check = _names(report)["admin_owned_not_g0_evidence"]
        assert check.status is Status.NOT_RUN
        assert "Administrators" in check.detail
    finally:
        monkeypatch.undo()
        if os.path.lexists(root):
            cleanup_sandbox(root, force=True)


def test_manifest_digest_detects_owner_rewrite(prepared: Path) -> None:
    """新-2：所有者改写 manifest 的 non_evidential_reason 后摘要不自洽 → 不可采信。

    同时断言：即使攻击者把摘要**重算一致**（所有者确实能做到），
    ``evaluate`` 仍不会因此变成 VERIFIED（静态哈希不是认证）。
    """
    manifest_path = prepared / cross_user.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["manifest_sha256"] == cross_user._manifest_digest(data)

    # prepare 后共享区是 Users:RX；所有者保留 WRITE_DAC，可恢复写权限后改写
    # （这正是「所有者能篡改 manifest」的架构限制，必须在测试里如实复现）。
    _make_writable(prepared)
    data["non_evidential_reason"] = ""
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    _, digest_ok = cross_user._load_manifest(prepared)
    assert digest_ok is False

    # 重算摘要后「自洽」——但沙箱本身仍是非证据沙箱，且没有真实对端证据。
    data["manifest_sha256"] = cross_user._manifest_digest(data)
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    _, digest_ok_after = cross_user._load_manifest(prepared)
    assert digest_ok_after is True
    _write_own_result(prepared)
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is not Verdict.VERIFIED
    names = _names(report)
    assert names["sandbox_creator_not_administrator"].status is not Status.PASS
    assert names["evaluate_identity_is_standard_user"].status is Status.NOT_RUN
    # 关键：即使 manifest 字段已被「清洗」且摘要自洽，资格判定仍必须是 NOT_RUN。
    assert names["sandbox_evidence_eligible"].status is Status.NOT_RUN


def test_evaluate_identity_uses_live_probe_not_manifest(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新-2：``evaluate`` 必须**实时**探测身份，不能只信 manifest 字段。

    本机账户实际是管理员账号：即使把 manifest 的 non_evidential_reason 清空并
    重算摘要，``evaluate_identity_is_standard_user`` 仍必须 NOT_RUN。
    """
    manifest_path = prepared / cross_user.MANIFEST_NAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    _make_writable(prepared)  # 所有者恢复写权限后改写（架构限制，如实复现）
    data["non_evidential_reason"] = ""
    data["manifest_sha256"] = cross_user._manifest_digest(data)
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    _write_own_result(prepared)
    report = evaluate_sandbox(prepared, peer_result=None)
    names = _names(report)
    assert names["evaluate_identity_is_standard_user"].status is Status.NOT_RUN
    assert report.verdict is not Verdict.VERIFIED


def test_evaluate_never_verified_for_single_account_forgery(
    prepared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新-2 端到端：单账户伪造 peer 目录 + deny ACE + 伪造 JSON **不得** VERIFIED。

    复现第八轮 §2.2 的三步手法（全部在项目 tmp/ 内）：
    ① ``users/<虚构 SID>`` + deny ACE；② 伪造 peer JSON；③ 直接 evaluate。
    断言退出码语义对应的 ``report.verdict is not VERIFIED``，且伪造目录被判 FAIL。
    """
    fake = FAKE_PEER_SID
    peer_dir = prepared / "users" / fake
    peer_dir.mkdir()
    (peer_dir / "logs").mkdir()
    (peer_dir / "logs" / cross_user.LOG_NAME).write_text("forged", encoding="utf-8")
    subprocess.run(
        ["icacls", str(peer_dir), "/deny", f"*{probe.current_user_sid()}:(OI)(CI)(F)"],
        capture_output=True,
        check=False,
    )
    try:
        _write_own_result(prepared)
        peer = _write_peer_result(prepared, tmp_path, sid=fake)
        report = evaluate_sandbox(prepared, peer_result=peer)
    finally:
        subprocess.run(
            ["icacls", str(peer_dir), "/remove:d", f"*{probe.current_user_sid()}"],
            capture_output=True,
            check=False,
        )
    assert report.verdict is not Verdict.VERIFIED
    names = _names(report)
    assert names["peer_sid_is_real_account"].status is Status.FAIL
    assert names[f"cross_user_private_write_denied[{fake[-6:]}]"].status is Status.FAIL


def test_single_standard_user_session_cannot_forge_verified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """新-2 的最强形式：**假装本机是标准用户**（只替换身份探测），仍然不能 VERIFIED。

    第八轮实测的攻击链是「真实标准用户 + 伪造 peer 目录 + 伪造 peer JSON」。
    本机只有管理员账户，因此用 test-double 把身份探测变成标准用户，其余全部走
    真实代码路径（真实 ACL、真实 owner 查询、真实 LookupAccountSid）。
    """
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=False)
    )
    root, report = prepare_sandbox(_sandbox_path())
    try:
        assert report.verdict is Verdict.UNVERIFIED
        own_report, _ = run_as_user(root, role="A")
        assert own_report.verdict is not Verdict.VERIFIED

        fake = FAKE_PEER_SID
        peer_dir = root / "users" / fake
        peer_dir.mkdir()
        (peer_dir / "logs").mkdir()
        (peer_dir / "logs" / cross_user.LOG_NAME).write_text("forged", encoding="utf-8")
        subprocess.run(
            ["icacls", str(peer_dir), "/deny", f"*{probe.current_user_sid()}:(OI)(CI)(F)"],
            capture_output=True,
            check=False,
        )
        try:
            peer = _write_peer_result(root, tmp_path, sid=fake)
            evaluated = evaluate_sandbox(root, peer_result=peer)
        finally:
            subprocess.run(
                ["icacls", str(peer_dir), "/remove:d", f"*{probe.current_user_sid()}"],
                capture_output=True,
                check=False,
            )
        names = _names(evaluated)
        assert evaluated.verdict is Verdict.FAILED, evaluated.verdict
        assert names["peer_sid_is_real_account"].status is Status.FAIL
        assert names[f"cross_user_private_write_denied[{fake[-6:]}]"].status is Status.FAIL
    finally:
        if os.path.lexists(root):
            cleanup_sandbox(root, force=True)


def test_identity_info_fails_closed_with_bypass_privileges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """持有 SeRestore/SeTakeOwnership 等特权的会话不能算标准用户（可伪造所有者）。"""
    monkeypatch.setattr(cross_user, "_risky_privileges", lambda: ["SeRestorePrivilege"])
    monkeypatch.setattr(cross_user, "_token_in_administrators", lambda: False)
    monkeypatch.setattr(cross_user, "_account_in_administrators", lambda: (False, "test"))
    monkeypatch.setattr(probe, "is_elevated", lambda: False)
    info = cross_user.identity_info()
    assert info.is_standard_user is False
    assert "bypass_privileges=SeRestorePrivilege" in info.detail()


# ---------------------------------------------------------------------------
# 第十轮：身份判定必须覆盖「真实标准用户」（第九轮 P0 新-3）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("elevation_type", "membership", "elevated", "expected_class", "standard"),
    [
        # 真实标准用户：非 UAC 拆分 + 不在管理员组。
        (cross_user.TOKEN_ELEVATION_DEFAULT, "absent", False, "standard-user", True),
        # UAC 未提权的管理员账号（过滤令牌，组为 deny-only）。
        (cross_user.TOKEN_ELEVATION_LIMITED, "deny-only", False, "uac-filtered-admin", False),
        # 提权管理员。
        (cross_user.TOKEN_ELEVATION_FULL, "enabled", True, "elevated-admin", False),
        # UAC 关闭时的管理员账号（非拆分 + 组启用）。
        (cross_user.TOKEN_ELEVATION_DEFAULT, "enabled", False, "admin-account", False),
        # 判定不出（查询失败 / 域账户组解析失败）→ fail closed。
        (None, "unknown", False, "unknown", False),
        (cross_user.TOKEN_ELEVATION_DEFAULT, "unknown", False, "unknown", False),
        (cross_user.TOKEN_ELEVATION_DEFAULT, "deny-only", False, "unknown", False),
    ],
)
def test_identity_classification_matrix(
    elevation_type: int | None,
    membership: str,
    elevated: bool,
    expected_class: str,
    standard: bool,
) -> None:
    """四种身份必须被准确区分；unknown 一律 fail closed（不假定为标准用户）。"""
    info = cross_user.IdentityInfo(
        elevated=elevated,
        token_in_administrators=False,
        account_in_administrators=None if membership == "unknown" else membership != "absent",
        account_probe="matrix",
        elevation_type=elevation_type,
        admin_membership=membership,
    )
    assert info.classification == expected_class
    assert info.is_standard_user is standard


@pytest.mark.parametrize(
    ("elevated", "token_admin", "account_admin"),
    [
        # P3-A：属性自身必须拒绝自相矛盾的输入，即使 admin_membership 声称 absent。
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (True, True, True),
    ],
)
def test_identity_property_fails_closed_on_contradictory_input(
    elevated: bool, token_admin: bool, account_admin: bool
) -> None:
    """``is_standard_user`` 必须自校验 ``elevated``/``token_in_administrators``。

    第十轮复验 P3-A：旧实现只看 ``admin_membership``/``elevation_type``，
    构造 `elevated=True + membership=absent + elevation_type=1` 会返回 True。
    真实 API 下不可达，但属性不能依赖「上游一定自洽」。
    """
    info = cross_user.IdentityInfo(
        elevated=elevated,
        token_in_administrators=token_admin,
        account_in_administrators=account_admin,
        account_probe="contradiction",
        elevation_type=cross_user.TOKEN_ELEVATION_DEFAULT,
        admin_membership="absent",
    )
    assert info.is_standard_user is False


def test_identity_property_accepts_only_fully_consistent_standard_shape() -> None:
    """自洽的标准用户形状仍然必须是 True（防止过度收紧）。"""
    info = cross_user.IdentityInfo(
        elevated=False,
        token_in_administrators=False,
        account_in_administrators=False,
        account_probe="consistent",
        elevation_type=cross_user.TOKEN_ELEVATION_DEFAULT,
        admin_membership="absent",
        user_sid="S-1-5-21-0-0-0-1001",
    )
    assert info.is_standard_user is True
    assert info.classification == cross_user.IDENTITY_STANDARD_USER


# ---------------------------------------------------------------------------
# 第十一轮：本地化 / 域账户 / 环境变量污染（只模拟，不建真实账号）
# ---------------------------------------------------------------------------


def test_local_administrators_uses_localized_group_name_from_sid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-A：必须用 SID 解析出的**本地化**组名，而不是硬编码 "Administrators"。

    模拟德文系统（本机实际为中文，`NetLocalGroupGetMembers("管理员")` 返回 2220），
    断言传给 `NetLocalGroupGetMembers` 的组名来自 `LookupAccountSidW(S-1-5-32-544)`。
    """
    looked_up: list[str] = []
    queried: list[str] = []

    def fake_name_for_sid(sid: str) -> tuple[bool, str, str, int]:
        looked_up.append(sid)
        if sid.upper() == cross_user._ADMINS_SID.upper():
            return True, "BUILTIN", "Administratoren", cross_user._SID_TYPE_ALIAS
        return False, "", "", -1

    def fake_members(group: str) -> tuple[int, list[str]]:
        queried.append(group)
        if group == "Administrators":
            return 2220, []  # 英文名在本地化系统上不存在
        return 0, ["S-1-5-21-0-0-0-500"]

    monkeypatch.setattr(cross_user, "_account_name_for_sid", fake_name_for_sid)
    monkeypatch.setattr(cross_user, "_net_local_group_members", fake_members)

    assert cross_user._local_administrators() == ["S-1-5-21-0-0-0-500"]
    assert looked_up == [cross_user._ADMINS_SID]
    assert queried == ["Administratoren"], "必须使用本地化组名，而不是英文硬编码"


def test_local_administrators_never_falls_back_to_english_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本地化名查询失败时**不得**回退英文名重试（那会信任一个查错的组）。"""
    queried: list[str] = []

    monkeypatch.setattr(
        cross_user,
        "_account_name_for_sid",
        lambda _sid: (True, "BUILTIN", "Administratoren", cross_user._SID_TYPE_ALIAS),
    )

    def fake_members(group: str) -> tuple[int, list[str]]:
        queried.append(group)
        return 2220, []

    monkeypatch.setattr(cross_user, "_net_local_group_members", fake_members)
    assert cross_user._local_administrators() is None
    assert queried == ["Administratoren"]


def test_local_administrators_returns_none_when_group_name_unresolvable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """解析不出本地化组名 → None（不可判定），绝不回退硬编码英文名。"""
    monkeypatch.setattr(
        cross_user, "_account_name_for_sid", lambda _sid: (False, "", "", -1)
    )
    assert cross_user._local_administrators() is None


def test_local_administrators_rejects_non_alias_sid_name_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SID 解析成非组类型（如 SidTypeUser）时也判不可判定。"""
    monkeypatch.setattr(
        cross_user,
        "_account_name_for_sid",
        lambda _sid: (True, "BUILTIN", "Administrators", cross_user._SID_TYPE_USER),
    )
    assert cross_user._local_administrators() is None


def test_current_user_account_name_ignores_poisoned_username_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-B：账户名必须来自令牌 SID，`USERNAME` 被污染也不能改变结果。"""
    real_sid = probe.current_user_sid()
    monkeypatch.setenv("USERNAME", "no-such-user-xyz")
    resolved, account = cross_user._current_user_account_name()
    assert resolved is True
    assert real_sid  # 令牌 SID 仍是权威来源
    assert "no-such-user-xyz" not in account
    assert account.split("\\")[-1]


def test_local_groups_ignores_poisoned_username_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """即使用 `USERNAME` 指向另一个标准用户，管理员身份也不能被洗白。"""
    monkeypatch.setenv("USERNAME", "DefaultAccount")
    groups = cross_user._local_groups_of_current_user()
    # 真实 API：应返回当前管理员账户的组；无论如何都必须包含 Administrators SID。
    assert groups is not None
    assert cross_user._ADMINS_SID.upper() in {g.upper() for g in groups}


def test_identity_info_cannot_be_downgraded_by_username_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """端到端：把 `USERNAME` 指向别的账户也不能让本机管理员被判成标准用户。

    本机账户实际属于 Administrators（UAC 过滤）。旧实现用 `USERNAME` 去反查本机组，
    若把环境变量改成不存在的账户，查询失败 → `None` → fail closed（不会假绿）；
    现在改为令牌 SID → 账户名，身份结论完全不受环境变量影响。
    """
    real = cross_user.identity_info()
    for poisoned in ("no-such-user-xyz", "DefaultAccount", "Guest", ""):
        monkeypatch.setenv("USERNAME", poisoned)
        info = cross_user.identity_info()
        assert info.admin_membership == real.admin_membership, poisoned
        assert info.is_standard_user == real.is_standard_user, poisoned
    # 本机是 UAC 过滤的管理员：绝不能被环境变量洗白成标准用户。
    assert real.is_standard_user is False
    assert real.classification == cross_user.IDENTITY_UAC_FILTERED_ADMIN


def test_local_groups_is_none_when_token_identity_unresolvable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """令牌 SID 解析不出账户名 → None（域不可达等）→ fail closed。"""
    monkeypatch.setattr(
        cross_user, "_current_user_account_name", lambda: (False, "unresolvable")
    )
    assert cross_user._local_groups_of_current_user() is None


def test_local_groups_none_when_group_name_has_no_sid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本机组名解析不出 SID → None（无法排除间接管理员）。"""
    monkeypatch.setattr(
        cross_user, "_current_user_account_name", lambda: (True, "DOMAIN\\alice")
    )
    monkeypatch.setattr(
        cross_user, "_net_user_get_local_groups", lambda _name: (0, ["MysteryGroup"])
    )
    monkeypatch.setattr(cross_user, "_sid_for_account_name", lambda _n: (False, ""))
    assert cross_user._local_groups_of_current_user() is None


def test_local_groups_none_when_group_query_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """域账户查询失败（例如域不可达 2221）→ None，绝不假定为非管理员。"""
    monkeypatch.setattr(
        cross_user, "_current_user_account_name", lambda: (True, "CONTOSO\\alice")
    )
    monkeypatch.setattr(cross_user, "_net_user_get_local_groups", lambda _n: (2221, []))
    monkeypatch.setattr(cross_user, "_sid_for_account_name", lambda _n: (False, ""))
    assert cross_user._local_groups_of_current_user() is None


def test_local_groups_bare_name_fallback_requires_same_sid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """裸名回退只在「解析回同一 SID」时允许（防同名本地账户混淆）。"""
    real_sid = probe.current_user_sid()
    calls: list[str] = []

    def fake_query(account: str) -> tuple[int, list[str]]:
        calls.append(account)
        if "\\" in account:
            return 2221, []  # DOMAIN\user 形式在本机不可解析
        return 0, ["Administrators"]

    monkeypatch.setattr(
        cross_user, "_current_user_account_name", lambda: (True, "CONTOSO\\alice")
    )
    monkeypatch.setattr(cross_user, "_net_user_get_local_groups", fake_query)
    # 裸名解析到**不同** SID → 必须拒绝，不能采信那条组的查询结果。
    monkeypatch.setattr(
        cross_user, "_sid_for_account_name", lambda _n: (True, "S-1-5-21-9-9-9-9999")
    )
    assert cross_user._local_groups_of_current_user() is None
    assert calls == ["CONTOSO\\alice"], "SID 不符时不得发起裸名查询"

    # 解析到**同一** SID → 允许回退，并正确返回组 SID。
    calls.clear()
    monkeypatch.setattr(cross_user, "_sid_for_account_name", lambda _n: (True, real_sid))
    groups = cross_user._local_groups_of_current_user()
    assert calls == ["CONTOSO\\alice", "alice"]
    assert groups is not None


def test_local_groups_uses_administrators_sid_from_localized_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本机组名是本地化形式时，仍能映射回 S-1-5-32-544（不依赖英文名）。"""
    monkeypatch.setattr(
        cross_user, "_current_user_account_name", lambda: (True, "CONTOSO\\alice")
    )
    monkeypatch.setattr(
        cross_user, "_net_user_get_local_groups", lambda _n: (0, ["Administratoren"])
    )
    monkeypatch.setattr(
        cross_user,
        "_sid_for_account_name",
        lambda name: (True, cross_user._ADMINS_SID) if name == "Administratoren" else (False, ""),
    )
    assert cross_user._local_groups_of_current_user() == [cross_user._ADMINS_SID]


def test_access_check_reports_undetermined_when_tag_query_fails() -> None:
    """P3-B：`GetFileInformationByHandleEx` 失败 → 不可判定，而不是 ok=True。

    旧实现会落到 `AccessAttempt(True, ...)`，被下游映射成「隔离失效 FAIL」。
    正确语义是「没有证据」→ `undetermined` → `NOT_RUN`。
    """
    attempt = cross_user._tag_query_verdict(False, 0, 0)
    assert attempt is not None
    assert attempt.ok is False
    assert attempt.winerror is None
    assert attempt.undetermined
    assert "不可判定" in attempt.detail
    assert cross_user._peer_attempt_status(attempt) is Status.NOT_RUN
    assert cross_user._peer_attempt_status(attempt) is not Status.PASS


@pytest.mark.parametrize(
    ("ok", "attributes", "tag", "expected"),
    [
        # 查询成功且是普通对象 → None（调用方继续按「访问成功」处理）。
        (True, 0x10, 0, None),
        # 查询成功但是重解析点（属性位或 tag 任一命中）。
        (True, 0x410, 0, "重解析点"),
        (True, 0x10, 0xA0000003, "重解析点"),
        # 查询失败 → 不可判定（不是「访问成功」）。
        (False, 0, 0, "不可判定"),
    ],
)
def test_tag_query_verdict_semantics(
    ok: bool, attributes: int, tag: int, expected: str | None
) -> None:
    attempt = cross_user._tag_query_verdict(ok, attributes, tag)
    if expected is None:
        assert attempt is None
        return
    assert attempt is not None
    assert expected in attempt.detail
    assert attempt.ok is False


def test_standard_user_token_without_linked_token_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**第九轮 P0 的根因回归**：真实标准用户令牌没有 ``TokenLinkedToken``。

    旧实现用「有无链接令牌」推断账号身份，导致真实标准用户恒被判为非标准用户，
    `prepare` 直接拒绝、整条 G0 链不可达。这里按真实标准用户的 OS 形状
    （``TokenElevationType=Default``、令牌里没有 Administrators、本机组查询为空）
    驱动**真实** ``identity_info()`` 路径（只 monkeypatch 三个 OS 查询函数）。
    """
    # 本机组里只有别的管理员（不含当前用户），令牌里也没有该组。
    monkeypatch.setattr(cross_user, "_local_administrators", lambda: ["S-1-5-21-0-0-0-500"])
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "absent")
    monkeypatch.setattr(cross_user, "_local_groups_of_current_user", lambda: [])
    monkeypatch.setattr(cross_user, "_elevation_type", lambda: cross_user.TOKEN_ELEVATION_DEFAULT)
    monkeypatch.setattr(cross_user, "_token_in_administrators", lambda: False)
    monkeypatch.setattr(cross_user, "_risky_privileges", lambda: [])
    monkeypatch.setattr(probe, "is_elevated", lambda: False)

    info = cross_user.identity_info()
    assert info.account_in_administrators is False, info.detail()
    assert info.classification == "standard-user", info.detail()
    assert info.is_standard_user is True

    # 端到端：真实标准用户形状可以 prepare 出「可作为证据」的沙箱。
    root, report = prepare_sandbox(_sandbox_path())
    try:
        eligible = {c.name: c for c in report.checks}["sandbox_evidence_eligible"]
        assert eligible.status is Status.PASS, eligible.detail
        manifest = json.loads((root / cross_user.MANIFEST_NAME).read_text(encoding="utf-8"))
        assert manifest["non_evidential_reason"] == ""
    finally:
        if os.path.lexists(root):
            cleanup_sandbox(root, force=True)


def test_uac_filtered_admin_is_not_standard_even_without_linked_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UAC 过滤的管理员账号（组为 deny-only）不能被当成标准用户。"""
    monkeypatch.setattr(
        cross_user, "_local_administrators", lambda: [probe.current_user_sid()]
    )
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "deny-only")
    monkeypatch.setattr(cross_user, "_local_groups_of_current_user", lambda: [cross_user._ADMINS_SID])
    monkeypatch.setattr(cross_user, "_elevation_type", lambda: cross_user.TOKEN_ELEVATION_LIMITED)
    monkeypatch.setattr(cross_user, "_token_in_administrators", lambda: False)
    monkeypatch.setattr(cross_user, "_risky_privileges", lambda: [])
    monkeypatch.setattr(probe, "is_elevated", lambda: False)
    info = cross_user.identity_info()
    assert info.classification == "uac-filtered-admin"
    assert info.is_standard_user is False


def test_membership_conflict_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """令牌里有 Administrators、组成员列表却说不在 → 两个事实冲突，fail closed。"""
    monkeypatch.setattr(cross_user, "_local_administrators", lambda: [])
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "enabled")
    monkeypatch.setattr(cross_user, "_local_groups_of_current_user", lambda: [])
    admin, reason = cross_user._account_in_administrators()
    assert admin is None
    assert "conflict" in reason


def test_unknown_group_query_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """组查询失败时不能假定标准用户（返回 None → 不可判定）。"""
    monkeypatch.setattr(cross_user, "_local_administrators", lambda: None)
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "absent")
    monkeypatch.setattr(cross_user, "_local_groups_of_current_user", lambda: [])
    admin, reason = cross_user._account_in_administrators()
    assert admin is None
    assert "unknown" in reason


def test_domain_user_with_unreachable_groups_is_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """域用户的本机组查询失败（域不可达 / SAM 无同名账户）→ 不可判定，显式 UNVERIFIED。

    不会因为「查不到组」就假定他不是管理员（那样会把域管理员洗成标准用户）。
    """
    monkeypatch.setattr(cross_user, "_local_administrators", lambda: ["S-1-5-21-0-0-0-500"])
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "absent")
    monkeypatch.setattr(cross_user, "_local_groups_of_current_user", lambda: None)
    monkeypatch.setattr(probe, "current_user_sid", lambda: "S-1-5-21-7-7-7-1001")
    admin, reason = cross_user._account_in_administrators()
    assert admin is None
    assert "unknown" in reason
    assert "user_groups=unavailable" in reason


def test_indirect_admin_group_membership_is_detected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """用户经「间接本机组」进入 Administrators 时也必须识别（P0 新-3 的必要间接组）。"""
    monkeypatch.setattr(cross_user, "_local_administrators", lambda: ["S-1-5-21-0-0-0-999"])
    monkeypatch.setattr(cross_user, "_admin_group_in_token", lambda: "absent")
    monkeypatch.setattr(
        cross_user, "_local_groups_of_current_user", lambda: [cross_user._ADMINS_SID]
    )
    admin, reason = cross_user._account_in_administrators()
    assert admin is True, reason


def test_uac_admin_account_cannot_prepare_evidence_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UAC 未提权的管理员组账户 ≠ 真正普通用户：prepare 必须拒绝。"""
    monkeypatch.setattr(
        cross_user, "identity_info", lambda: _fake_identity(elevated=False, account_admin=True)
    )
    with pytest.raises(ProbePathError, match="standard user account"):
        prepare_sandbox(_sandbox_path())


@pytest.mark.parametrize(
    ("attempt", "peer_expected", "shared_expected"),
    [
        # 真实拒绝：两侧都算通过。
        (cross_user.AccessAttempt(False, 5, "AccessDenied"), Status.PASS, Status.PASS),
        # 成功写入/读取：隔离失效，两侧都是 FAIL。
        (cross_user.AccessAttempt(True, None, "succeeded"), Status.FAIL, Status.FAIL),
        # 缺文件/路径错误：不是权限证据（对端仅 NOT_RUN；共享区属布局错误 → FAIL）。
        (cross_user.AccessAttempt(False, 2, "FileNotFound"), Status.NOT_RUN, Status.FAIL),
        (cross_user.AccessAttempt(False, 3, "PathNotFound"), Status.NOT_RUN, Status.FAIL),
        # 其它错误（共享冲突等）：不可判定，绝不能算拒绝。
        (cross_user.AccessAttempt(False, 32, "SharingViolation"), Status.NOT_RUN, Status.NOT_RUN),
    ],
)
def test_access_attempt_status_mapping(attempt, peer_expected, shared_expected) -> None:
    assert cross_user._peer_attempt_status(attempt) is peer_expected
    assert cross_user._denied_status(attempt) is shared_expected


def test_winerror_falls_back_to_errno() -> None:
    """Python 3.12 的 OSError 常常没有 winerror；必须按 errno 回退。"""
    import errno as errno_module

    assert cross_user._winerror_of(OSError(errno_module.ENOENT, "gone")) == 2
    assert cross_user._winerror_of(OSError(errno_module.EACCES, "denied")) == 5
    assert cross_user._winerror_of(OSError(errno_module.EINVAL, "bad name")) == 123
    unknown = OSError(9999, "unknown")
    assert cross_user._winerror_of(unknown) is None
    unknown_attempt = cross_user.AccessAttempt(False, cross_user._winerror_of(unknown), "x")
    assert unknown_attempt.undetermined and not unknown_attempt.denied


# ---------------------------------------------------------------------------
# evaluate：判定聚合
# ---------------------------------------------------------------------------


FAKE_PEER_SID = "S-1-5-21-111-222-333-4444"


def _other_real_user_sid() -> str | None:
    """本机**真实存在**、且不等于当前账户的用户 SID（用于结构测试的对端身份）。

    第八轮之后 ``evaluate`` 要求对端 SID 能在本机解析为 ``SidTypeUser``，
    因此结构类用例不能再用虚构 SID 冒充「正常对端」。找不到就 skip。
    """
    own = probe.current_user_sid().upper()
    for sid in cross_user._local_administrators() or []:
        if sid.upper() != own and cross_user.lookup_account_sid(sid)[0]:
            return sid
    return None


PEER_SID = _other_real_user_sid() or FAKE_PEER_SID


def _require_real_peer_sid() -> str:
    if PEER_SID == FAKE_PEER_SID:
        pytest.skip("本机找不到第二个真实用户 SID，无法构造「正常对端」结构用例")
    return PEER_SID


def _names(report) -> dict[str, Check]:
    return {check.name: check for check in report.checks}


def test_evaluate_without_peer_is_unverified(prepared: Path) -> None:
    _write_own_result(prepared)
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.UNVERIFIED
    assert any(check.name == "peer_result_present" for check in report.checks)


def test_evaluate_without_own_result_is_unverified(prepared: Path) -> None:
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.UNVERIFIED
    assert _names(report)["own_result_present"].status is Status.NOT_RUN


def test_evaluate_corrupt_own_result_is_failed(prepared: Path) -> None:
    """文件存在但结构残缺 → 坏输入，判 FAILED（不能退回 UNVERIFIED）。"""
    private = probe.create_private_dir(prepared / "users", probe.current_user_sid())
    (private / RESULT_NAME).write_text('{"checks": []}', encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["own_result_present"].status is Status.FAIL


def test_evaluate_rejects_peer_with_same_sid(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=probe.current_user_sid())
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["peer_sid_differs_from_own"].status is Status.FAIL


def test_evaluate_rejects_peer_from_other_sandbox(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    data = json.loads(peer.read_text(encoding="utf-8"))
    data["sandbox_id"] = "different-sandbox"
    data["result_sha256"] = cross_user._result_digest(data)  # 摘要自洽，只留沙箱不符
    peer.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    names = _names(report)
    assert names["peer_sandbox_id_matches"].status is Status.FAIL
    assert names["peer_result_integrity"].status is Status.PASS


def test_evaluate_rejects_elevated_peer(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID, elevated=True)
    assert evaluate_sandbox(prepared, peer_result=peer).verdict is Verdict.FAILED


def test_evaluate_rejects_peer_with_failed_check(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    checks = _base_user_checks(peer_status="pass")
    checks[0] = {**checks[0], "status": "fail"}
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID, checks=checks)
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["peer_checks_all_pass"].status is Status.FAIL


def test_evaluate_rejects_wrong_peer_role(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID, role="A")
    assert evaluate_sandbox(prepared, peer_result=peer).verdict is Verdict.FAILED


# ---- P0 追加：伪造/残缺输入不得产出假绿 ----


def test_evaluate_rejects_single_item_forged_peer(prepared: Path, tmp_path: Path) -> None:
    """只含 1 条 pass 的手抄 JSON 必须 FAILED（P1 追加-4）。"""
    _write_own_result(prepared)
    peer = _write_peer_result(
        prepared,
        tmp_path,
        sid=PEER_SID,
        checks=[{"name": "identity_is_standard_user", "status": "pass"}],
    )
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    names = _names(report)
    assert names["peer_result_covers_required_checks"].status is Status.FAIL
    assert names["peer_cross_user_checks_present"].status is Status.FAIL


def test_evaluate_rejects_peer_with_tampered_digest(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    data = json.loads(peer.read_text(encoding="utf-8"))
    data["checks"][0]["status"] = "pass"
    data["notes"] = ["tampered after signing"]  # 改了内容但没重算摘要
    peer.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["peer_result_integrity"].status is Status.FAIL


def test_evaluate_rejects_peer_without_digest(prepared: Path, tmp_path: Path) -> None:
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    data = json.loads(peer.read_text(encoding="utf-8"))
    data.pop("result_sha256")
    peer.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["peer_result_present"].status is Status.FAIL


def test_evaluate_reads_own_result_checks_not_just_presence(prepared: Path) -> None:
    """本账户自己的结果里有 FAIL 时必须 FAILED（P0-1 的复现条件）。"""
    checks = _base_user_checks(peer_status="pass")
    checks[0] = {**checks[0], "status": "fail"}
    _write_own_result(prepared, checks=checks)
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["own_result_no_failed_checks"].status is Status.FAIL


@pytest.mark.parametrize(
    ("field", "value", "check_name"),
    [
        ("sid", "S-1-5-21-0-0-0-9999", "own_result_fields_match"),
        ("sandbox_id", "another-sandbox", "own_result_fields_match"),
        ("role", "B", "own_result_fields_match"),
        ("elevated", True, "own_result_fields_match"),
        ("stage", "evaluate", "own_result_fields_match"),
    ],
)
def test_evaluate_rejects_tampered_own_result(
    prepared: Path, field: str, value: object, check_name: str
) -> None:
    _write_own_result(prepared, **{field: value})
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.FAILED
    assert _names(report)[check_name].status is Status.FAIL


def test_evaluate_rejects_own_result_with_bad_digest(prepared: Path) -> None:
    path = _write_own_result(prepared)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["checks"][0]["status"] = "fail"
    path.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["own_result_integrity"].status is Status.FAIL


def test_evaluate_rejects_incomplete_own_result(prepared: Path) -> None:
    _write_own_result(prepared, checks=[{"name": "x", "status": "pass"}])
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.FAILED
    assert _names(report)["own_result_covers_required_checks"].status is Status.FAIL


def test_evaluate_marks_peer_evidence_as_transcribed(prepared: Path, tmp_path: Path) -> None:
    """对端结果必须被标注为「操作者转写」，不得冒充本机会话证据。"""
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert any(
        cross_user.PROVENANCE_TRANSCRIBED in note for note in report.notes
    ), report.notes


def test_evaluate_never_verifies_without_real_cross_user_evidence(
    prepared: Path, tmp_path: Path
) -> None:
    """即使对端 JSON 全部合规、自己的结果也合规，没有真实跨用户拒绝仍不得 VERIFIED。"""
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.UNVERIFIED
    names = _names(report)
    assert names[f"cross_user_private_read_denied[{PEER_SID[-6:]}]"].status is Status.NOT_RUN


def test_evaluate_non_evidential_sandbox_cannot_verify(prepared: Path, tmp_path: Path) -> None:
    """本机演练沙箱（管理员账户准备）永远不能 VERIFIED。"""
    _write_own_result(prepared)
    peer = _write_peer_result(prepared, tmp_path, sid=PEER_SID)
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is not Verdict.VERIFIED
    assert _names(report)["sandbox_evidence_eligible"].status is Status.NOT_RUN


def test_aggregate_verdict_semantics() -> None:
    assert aggregate_verdict([Check("a", "e", Status.PASS)]) is Verdict.VERIFIED
    assert aggregate_verdict([Check("a", "e", Status.PASS), Check("b", "e", Status.NOT_RUN)]) is (
        Verdict.UNVERIFIED
    )
    assert aggregate_verdict([Check("a", "e", Status.SKIPPED)]) is Verdict.UNVERIFIED
    assert aggregate_verdict([Check("a", "e", Status.FAIL)]) is Verdict.FAILED


# ---------------------------------------------------------------------------
# cleanup：阶段状态与不越权
# ---------------------------------------------------------------------------


def test_cleanup_refuses_non_terminal_stage(prepared: Path) -> None:
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["stage"] = "preparing"
    marker.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProbePathError, match="refusing to clean"):
        cleanup_sandbox(prepared)
    assert prepared.is_dir(), "拒绝清理时目录必须保留"


def test_cleanup_force_allows_interrupted_prepare(prepared: Path) -> None:
    _make_writable(prepared)
    marker = prepared / PROBE_MARKER_NAME
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["stage"] = "preparing"
    marker.write_text(json.dumps(data), encoding="utf-8")
    report = cleanup_sandbox(prepared, force=True)
    assert report.verdict is Verdict.VERIFIED
    assert not prepared.exists()


def test_cleanup_removes_prepared_sandbox(prepared: Path) -> None:
    run_as_user(prepared, role="A")
    report = cleanup_sandbox(prepared)
    assert report.verdict is Verdict.VERIFIED
    assert report.removed
    assert not prepared.exists()


def test_cleanup_rejects_non_owner(prepared: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe, "current_user_sid", lambda: "S-1-5-21-0-0-0-9999")
    with pytest.raises(ProbePathError, match="only the sandbox owner"):
        cleanup_sandbox(prepared)
    assert prepared.is_dir()


def test_cleanup_keeps_evidence_when_delete_fails(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """删除失败时保留目录与失败原因，判定为 FAILED（不静默吞掉）。

    说明：本机 Python 的 `shutil.rmtree` 会自动清除只读位，无法用只读文件真实
    制造删除失败；因此这里**显式替换** `_delete_tree` 让它报告一次失败且不删除，
    以单测「失败留证 + 绝不放行」这条判定分支。真实删除能力本身由其它用例覆盖。
    """

    def failing_delete(path: Path, failures: list[str]) -> None:
        failures.append(f"{path}: PermissionError")

    monkeypatch.setattr(cross_user, "_delete_tree", failing_delete)
    report = cleanup_sandbox(prepared)
    assert report.removed is False
    assert report.verdict is Verdict.FAILED
    assert report.leftovers, "必须列出残留路径作为证据"
    assert any("delete-error" in note for note in report.notes)
    monkeypatch.undo()
    assert cleanup_sandbox(prepared).removed


def test_cleanup_marks_foreign_leftover_unverified(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """残留若属于他人，判定应为 UNVERIFIED（需对方在自己会话处理），而非 FAILED。

    这是对判定分支的单元验证：真实「他人拥有」状态需要第二个账户，本机无法制造，
    因此显式 monkeypatch 两个决策函数，并且在断言里注明是模拟。
    """
    monkeypatch.setattr(cross_user, "_delete_tree", lambda _path, _failures: None)
    monkeypatch.setattr(cross_user, "_is_foreign_private", lambda _p, _own: True)
    report = cleanup_sandbox(prepared)
    assert report.removed is False
    assert report.verdict is Verdict.UNVERIFIED
    assert any("越权" in note for note in report.notes)


def test_restore_owned_subtree_never_grants_foreign_dirs(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """恢复控制时必须跳过他人拥有的路径（不对其发起 icacls）。"""
    from halcon_mcp.security import probe as probe_module

    peer = prepared / "users" / "S-1-5-21-111-222-333-4444"
    peer.mkdir()
    granted: list[Path] = []
    original_owner = probe_module.file_owner_sid

    def fake_owner(path: Path) -> str:
        if Path(path) == peer:
            return "S-1-5-21-111-222-333-4444"
        return original_owner(path)

    monkeypatch.setattr(probe_module, "file_owner_sid", fake_owner)
    monkeypatch.setattr(
        probe_module, "_grant", lambda path, _spec: granted.append(Path(path))
    )
    cross_user._restore_owned_subtree(prepared, probe_module.current_user_sid())
    assert peer not in granted, "不得对他人拥有的目录执行 icacls"
    assert prepared in granted


def test_remove_own_private_dir_only_deletes_own(prepared: Path) -> None:
    run_as_user(prepared, role="A")
    own = prepared / "users" / probe.current_user_sid()
    assert own.is_dir()
    assert remove_own_private_dir(prepared) is True
    assert not own.exists()
    assert prepared.is_dir(), "不得删除整个沙箱"
    cleanup_sandbox(prepared)


def test_remove_own_private_dir_refuses_foreign_owner(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = prepared / "users" / probe.current_user_sid()
    own.mkdir()
    original = probe.file_owner_sid

    def fake_owner(path: Path) -> str:
        # 只有「自己的私有目录」被模拟为他人所有；沙箱根本身仍需通过校验。
        if Path(path) == own:
            return "S-1-5-21-0-0-0-9999"
        return original(path)

    monkeypatch.setattr(probe, "file_owner_sid", fake_owner)
    with pytest.raises(ProbePathError, match="owned by another user"):
        remove_own_private_dir(prepared)
    assert own.is_dir()


def test_stub_contains_no_official_content(prepared: Path) -> None:
    """共享数据必须是合成 stub：不得夹带 MVTec 官方内容。"""
    manifest = json.loads((prepared / cross_user.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["stub_kind"] == "synthetic-stub-no-official-content"
    blob = (prepared / "app" / "halcon-mcp.exe").read_bytes()
    assert b"MVTec" not in blob and b"HALCON" not in blob
    config = (prepared / "config" / "config.toml").read_text(encoding="utf-8")
    assert "MVTec" not in config and "HALCON" not in config


def test_result_file_lives_in_private_dir(prepared: Path) -> None:
    _, result_path = run_as_user(prepared, role="A")
    assert result_path is not None
    own = prepared / "users" / probe.current_user_sid()
    assert result_path.parent == own
    assert result_path.name == RESULT_NAME
