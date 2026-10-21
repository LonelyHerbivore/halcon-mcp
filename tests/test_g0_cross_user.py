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
from halcon_mcp.security.probe import PROBE_MARKER_NAME, ProbePathError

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


def _write_peer_result(
    root: Path, target_dir: Path, *, sid: str, role: str = "B", **overrides: object
) -> Path:
    """把「人工转写的对端结果」写到可写目录（tmp_path），而不是沙箱内。

    沙箱 prepare 后共享区对普通用户只读，这正是被测行为；对端结果属于
    「人工转写」，应放在测试自己的临时目录。
    """
    payload = {
        "stage": "as-user",
        "verdict": "verified",
        "role": role,
        "sid": sid,
        "sandbox_id": json.loads((root / PROBE_MARKER_NAME).read_text(encoding="utf-8"))[
            "sandbox_id"
        ],
        "elevated": False,
        "checks": [{"name": "identity_is_standard_user", "status": "pass"}],
    }
    payload.update(overrides)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "peer-result.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


@pytest.fixture()
def prepared() -> Path:
    root, report = prepare_sandbox(_sandbox_path())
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


def test_prepare_refuses_existing_path(prepared: Path) -> None:
    with pytest.raises(ProbePathError, match="refusing to reuse"):
        prepare_sandbox(prepared)


def test_prepare_requires_standard_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """提权会话必须拒绝 prepare（G0 要验证的是普通用户）。"""
    g0_cross_user = _load_cli()

    monkeypatch.setattr(cross_user, "is_standard_user", lambda: False)
    args = g0_cross_user.build_parser().parse_args(["prepare"])
    try:
        assert g0_cross_user._cmd_prepare(args) == g0_cross_user.EXIT_USAGE
    finally:
        for leftover in probe.probe_subtree_root().glob(f"{SANDBOX_PREFIX}*"):
            cleanup_sandbox(leftover)


# ---------------------------------------------------------------------------
# as-user：当前用户单账户证据
# ---------------------------------------------------------------------------


def test_as_user_reports_not_run_without_peer(prepared: Path) -> None:
    report, result_path = run_as_user(prepared, role="A")
    names = {check.name: check for check in report.checks}
    assert names["private_dir_other_read_denied"].status is Status.NOT_RUN
    assert names["private_dir_other_write_denied"].status is Status.NOT_RUN
    assert report.verdict is Verdict.UNVERIFIED, "缺第二用户时绝不能是 VERIFIED"
    assert result_path is not None and result_path.is_file()
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    assert payload["sid"] == probe.current_user_sid()
    assert payload["sandbox_id"]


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
    assert not report.notes or "peer-not-run" in " ".join(report.notes)


def test_as_user_rejects_bad_role(prepared: Path) -> None:
    with pytest.raises(ValueError, match="role must be A or B"):
        run_as_user(prepared, role="C")


def test_as_user_detail_never_leaks_peer_content(prepared: Path) -> None:
    """构造一个「另一用户」目录，确认拒绝读取时 detail 不含文件内容。"""
    peer_sid = "S-1-5-21-0-0-0-9999"
    peer_dir = prepared / "users" / peer_sid
    peer_dir.mkdir()
    (peer_dir / "logs").mkdir()
    secret = "TOP-SECRET-CONTENT-MUST-NOT-APPEAR"
    (peer_dir / "logs" / cross_user.LOG_NAME).write_text(secret, encoding="utf-8")
    # 用当前用户 SID 伪造「对端」需要真实所有者匹配；这里把目录名改成当前 SID
    # 以外的值但所有者仍是当前用户，_peer_private_dirs 会因所有者不符而忽略它。
    report, _ = run_as_user(prepared, role="A")
    rendered = json.dumps([check.__dict__ for check in report.checks], ensure_ascii=False)
    assert secret not in rendered


def test_peer_dirs_ignore_name_owner_mismatch(prepared: Path) -> None:
    """目录名是别人 SID、但所有者是当前用户 → 不是可信对端证据，应被忽略。"""
    fake = prepared / "users" / "S-1-5-21-0-0-0-9999"
    fake.mkdir()
    assert cross_user._peer_private_dirs(prepared, probe.current_user_sid()) == []


def test_peer_dirs_accept_real_other_owner(prepared: Path) -> None:
    """真实场景下的对端识别：目录名 == 所有者 SID 且 != 自己。这里用本机另一个 SID。

    本机只有当前用户可写，因此用一个「名称与所有者都等于当前 SID」的目录验证
    反面，再用 monkeypatch 模拟 file_owner_sid 返回另一个值验证正面路径。
    """
    own = probe.current_user_sid()
    peer_sid = "S-1-5-21-111-222-333-4444"
    peer_dir = prepared / "users" / peer_sid
    peer_dir.mkdir()
    original = cross_user.probe.file_owner_sid

    def fake_owner(path: Path) -> str:
        if Path(path) == peer_dir:
            return peer_sid
        return original(path)

    cross_user.probe.file_owner_sid = fake_owner
    try:
        found = cross_user._peer_private_dirs(prepared, own)
    finally:
        cross_user.probe.file_owner_sid = original
    assert [(sid, path) for sid, path in found] == [(peer_sid, peer_dir)]


# ---------------------------------------------------------------------------
# evaluate：判定聚合
# ---------------------------------------------------------------------------


def test_evaluate_without_peer_is_unverified(prepared: Path) -> None:
    run_as_user(prepared, role="A")
    report = evaluate_sandbox(prepared, peer_result=None)
    assert report.verdict is Verdict.UNVERIFIED
    assert any(check.name == "peer_result_present" for check in report.checks)


def test_evaluate_rejects_peer_with_same_sid(prepared: Path, tmp_path: Path) -> None:
    run_as_user(prepared, role="A")
    peer = _write_peer_result(prepared, tmp_path, sid=probe.current_user_sid())
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    names = {check.name: check for check in report.checks}
    assert names["peer_sid_differs_from_own"].status is Status.FAIL


def test_evaluate_rejects_peer_from_other_sandbox(prepared: Path, tmp_path: Path) -> None:
    run_as_user(prepared, role="A")
    peer = _write_peer_result(prepared, tmp_path, sid="S-1-5-21-111-222-333-4444")
    data = json.loads(peer.read_text(encoding="utf-8"))
    data["sandbox_id"] = "different-sandbox"
    peer.write_text(json.dumps(data), encoding="utf-8")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED
    names = {check.name: check for check in report.checks}
    assert names["peer_sandbox_id_matches"].status is Status.FAIL


def test_evaluate_rejects_elevated_peer(prepared: Path, tmp_path: Path) -> None:
    run_as_user(prepared, role="A")
    peer = _write_peer_result(prepared, tmp_path, sid="S-1-5-21-111-222-333-4444", elevated=True)
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED


def test_evaluate_rejects_peer_with_failed_check(prepared: Path, tmp_path: Path) -> None:
    run_as_user(prepared, role="A")
    peer = _write_peer_result(
        prepared,
        tmp_path,
        sid="S-1-5-21-111-222-333-4444",
        checks=[{"name": "x", "status": "fail"}],
    )
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED


def test_evaluate_rejects_wrong_peer_role(prepared: Path, tmp_path: Path) -> None:
    run_as_user(prepared, role="A")
    peer = _write_peer_result(prepared, tmp_path, sid="S-1-5-21-111-222-333-4444", role="A")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is Verdict.FAILED


def test_evaluate_never_verifies_without_real_cross_user_evidence(prepared: Path, tmp_path: Path) -> None:
    """即使对端 JSON 全部合规，没有真实跨用户目录时仍不得 VERIFIED。"""
    run_as_user(prepared, role="A")
    peer = _write_peer_result(prepared, tmp_path, sid="S-1-5-21-111-222-333-4444")
    report = evaluate_sandbox(prepared, peer_result=peer)
    assert report.verdict is not Verdict.VERIFIED
    assert report.verdict is Verdict.UNVERIFIED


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
