"""探针路径安全约束的回归测试（M0 整改 P0，无破坏性）。

覆盖的拒绝场景：
- 项目根、tmp 根、盘符根、用户家目录；
- 项目外绝对路径（C 盘 / 其他盘）；
- 已有非探针目录（含相似前缀 `m0-probe-evil`、`tmp/acl-probe` 旧布局）；
- symlink / junction 指向的真实目录；
- 相对路径。

所有用例都断言：抛 `ProbePathError`，且路径上的**哨兵文件仍在**（未被删除、未被递归 icacls）。
不测试性删除任何真实目录。
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from halcon_mcp.security import probe
from halcon_mcp.security.probe import (
    PROBE_MARKER_NAME,
    ProbePathError,
    _validate_probe_target,
    create_probe_workdir,
    remove_probe_dir,
    run_probe,
)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SENTINEL = "sentinel-do-not-delete.txt"


def _assert_sentinel_alive(directory: Path, *, nested: bool = False) -> None:
    target = directory / SENTINEL if not nested else directory / "keep" / SENTINEL
    assert target.is_file(), f"哨兵文件丢失: {target}"
    assert target.read_text(encoding="utf-8") == "sentinel"


def _make_sentinel(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / SENTINEL
    path.write_text("sentinel", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PROJECT_ROOT,
        lambda: PROJECT_ROOT / "tmp",
        lambda: PROJECT_ROOT.parent,
        lambda: Path(os.environ.get("SYSTEMDRIVE", "C:") + os.sep),
        lambda: Path.home(),
        lambda: PROJECT_ROOT / "src",
        lambda: PROJECT_ROOT / "tmp" / "acl-probe",
    ],
    ids=["project-root", "tmp-root", "project-parent", "drive-root", "home", "src", "legacy-probe"],
)
def test_rejects_dangerous_targets_without_touching(factory) -> None:
    target = factory()
    with pytest.raises(ProbePathError):
        run_probe(target)


def test_rejects_external_absolute_path_without_creating_anything() -> None:
    """项目外路径（含 C 盘）必须被拒绝，且测试不创建、不删除、不改 ACL。

    本用例刻意**不写**项目外目录：任务约束禁止任何 C 盘写入与目录外变更。
    因此改用「不存在的项目外路径」，并断言拒绝后它仍未存在。
    """
    external = Path(os.environ.get("SYSTEMDRIVE", "C:")) / "halcon-m0-probe-should-not-exist"
    assert not external.exists()
    with pytest.raises(ProbePathError):
        run_probe(external)
    assert not external.exists(), "被拒绝的路径不应被创建"


def test_rejects_unmarked_existing_dir_inside_probe_subtree() -> None:
    subtree = probe.probe_subtree_root()
    target = subtree / "run-unmarked-foreign"
    target.mkdir(parents=True, exist_ok=True)
    sentinel = _make_sentinel(target)
    try:
        with pytest.raises(ProbePathError):
            run_probe(target)
        # 未标记目录绝不被清空或改 ACL。
        assert sentinel.is_file()
    finally:
        sentinel.unlink(missing_ok=True)
        target.rmdir()


def test_rejects_similar_prefix_path() -> None:
    subtree = probe.probe_subtree_root()
    for bad in (subtree.parent / "m0-probe-evil", Path(str(subtree) + "-evil")):
        with pytest.raises(ProbePathError):
            _validate_probe_target(bad)


def test_rejects_nested_path_below_probe_run_dir() -> None:
    run_dir = create_probe_workdir()
    try:
        nested = run_dir / "app"
        nested.mkdir()
        with pytest.raises(ProbePathError):
            run_probe(nested)  # 不是 m0-probe 的直接子目录
    finally:
        remove_probe_dir(run_dir)


def test_rejects_relative_path() -> None:
    with pytest.raises(ProbePathError):
        _validate_probe_target(Path("tmp/x"))


def test_rejects_marked_dir_whose_marker_is_tampered() -> None:
    run_dir = create_probe_workdir()
    try:
        (run_dir / PROBE_MARKER_NAME).write_text('{"magic": "something-else"}', encoding="utf-8")
        with pytest.raises(ProbePathError):
            _validate_probe_target(run_dir)
    finally:
        # 恢复合法标记后允许清除，避免污染 tmp。
        (run_dir / PROBE_MARKER_NAME).unlink()
        for child in list(run_dir.iterdir()):
            child.unlink()
        run_dir.rmdir()


def test_rejects_symlinked_probe_dir_and_keeps_target() -> None:
    """junction/symlink 指向真实目录时，拒绝且真实目录与其内容完好。"""
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    real = subtree / "real-data-not-a-probe"
    sentinel = _make_sentinel(real)
    link = subtree / "run-link-escape"
    if link.exists() or link.is_symlink():
        link.unlink()
    created = _make_junction(link, real)
    if not created:
        pytest.skip("本机无法创建 junction/symlink（权限或卷限制）")
    try:
        with pytest.raises(ProbePathError):
            run_probe(link)
        assert sentinel.is_file(), "symlink 目标被误删/误改"
        assert (real / SENTINEL).read_text(encoding="utf-8") == "sentinel"
    finally:
        _remove_link(link)
        sentinel.unlink(missing_ok=True)
        real.rmdir()


def test_rejects_reparse_point_inside_ancestor_chain() -> None:
    """若 tmp/m0-probe 本身被替换为 junction，必须拒绝。"""
    subtree = probe.probe_subtree_root()
    target = subtree / "run-ancestor-check"
    target.mkdir(parents=True, exist_ok=True)
    sentinel = _make_sentinel(target)
    real_subtree = subtree.parent / "m0-probe-real"
    moved = False
    try:
        if subtree.exists():
            subtree.rename(real_subtree)
            moved = True
        if not _make_junction(subtree, real_subtree):
            pytest.skip("本机无法创建 junction/symlink")
        with pytest.raises(ProbePathError):
            run_probe(subtree / "run-ancestor-check")
        assert sentinel.is_file()
    finally:
        if moved or subtree.is_symlink():
            _remove_link(subtree)
        if (subtree.is_symlink() or not subtree.exists()) and real_subtree.exists():
            with contextlib.suppress(OSError):
                real_subtree.rename(subtree)
        sentinel.unlink(missing_ok=True)
        if target.exists():
            target.rmdir()
        if real_subtree.exists() and not real_subtree.is_symlink():
            with contextlib.suppress(OSError):
                real_subtree.rmdir()


def test_rejects_dangling_junction_ancestor() -> None:
    """悬空 junction 作为祖先也必须被识别（第二轮复验 P0-A）。

    悬空 junction 的 `exists()` 与 `is_symlink()` 都为 False，只有 `os.lstat`
    属性位能识别；旧实现因此漏检，依赖后续 `mkdir` 的 FileExistsError 兜底。
    """
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    real_subtree = subtree.parent / "m0-probe-dangling-real"
    if _lexists(real_subtree):
        pytest.skip("暂存目录已被占用，跳过（避免影响其它用例）")
    moved = False
    try:
        subtree.rename(real_subtree)
        moved = True
        # 指向一个不存在的位置 → 悬空 junction。
        dangling_target = subtree.parent / "m0-probe-dangling-missing"
        if not _make_junction(subtree, dangling_target):
            pytest.skip("本机无法创建 junction")
        assert not subtree.exists(), "前置条件：junction 应为悬空"
        assert _lexists(subtree), "前置条件：junction 本身应存在"
        with pytest.raises(ProbePathError):
            probe._check_no_reparse_ancestors(subtree)
        with pytest.raises(ProbePathError):
            run_probe(subtree / "run-dangling")
    finally:
        _remove_link(subtree)
        if moved and real_subtree.exists() and not _lexists(subtree):
            real_subtree.rename(subtree)


def test_rejects_marked_dir_containing_nested_junction() -> None:
    """已标记目录内部藏有 junction 时，递归 icacls/rmtree 必须被阻止。"""
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    outside = subtree / "real-outside-tree"
    sentinel = _make_sentinel(outside)
    run_dir = create_probe_workdir()
    link = run_dir / "nested-link"
    if not _make_junction(link, outside):
        remove_probe_dir(run_dir)
        sentinel.unlink(missing_ok=True)
        pytest.skip("本机无法创建 junction/symlink")
    try:
        with pytest.raises(ProbePathError):
            run_probe(run_dir)  # 复用已标记目录时也要先查树内重解析点
        assert sentinel.is_file(), "junction 目标被递归操作波及"
    finally:
        _remove_link(link)
        remove_probe_dir(run_dir)
        sentinel.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            outside.rmdir()


def test_run_probe_accepts_its_own_marked_dir() -> None:
    run_dir = create_probe_workdir()
    try:
        report = run_probe(run_dir)  # 复用已标记目录：应清空重建而不是抛错
        assert report.passed
        assert report.cleanup == "kept"  # 调用者提供的目录不自动删除
        assert Path(report.root).is_dir()
    finally:
        remove_probe_dir(run_dir)


def test_absent_child_under_subtree_is_created_and_kept() -> None:
    """允许子树内尚不存在的名字：探针创建并打标记，但结束后不自动删除。

    显式确保 `tmp/m0-probe` 存在，不依赖其它用例先建出子树（第二轮复验 P0-B：
    删掉子树后单跑本用例曾因裸 FileNotFoundError 而 FAILED）。
    """
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    # 名字带 uuid：即使同会话内有残留或并发执行，也不会互相争用而走到 skip
    # （skip 会让这条证据凭空消失，见第四轮复验对「固定共享路径」的结论）。
    target = subtree / f"run-explicit-new-{uuid.uuid4().hex[:8]}"
    try:
        report = run_probe(target)
        assert report.passed
        assert report.cleanup == "kept"
        assert (target / PROBE_MARKER_NAME).is_file()
    finally:
        remove_probe_dir(target)
        assert not target.exists()


def test_absent_subtree_is_created_for_explicit_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """子树完全不存在时（首次运行场景），显式路径也必须能创建成功。

    覆盖 `run_probe(root)` 在 `tmp/m0-probe` 缺失时不再抛裸 FileNotFoundError。

    隔离方式：把探针的 `_PROJECT_ROOT` 指向本用例专属的临时项目根（位于
    pytest 会话唯一 basetemp 内），从而真实构造「子树不存在」的前提。
    旧实现用「子树非空就 skip」规避干扰，结果是这条证据可能凭空消失而门禁仍绿
    （第三轮复验 §5.3）；现在该用例永不 skip，也不会移动/删除其它用例的数据。
    """
    fake_root = tmp_path / "fake-project"
    fake_root.mkdir()
    monkeypatch.setattr(probe, "_PROJECT_ROOT", fake_root)

    subtree = probe.probe_subtree_root()
    assert subtree == fake_root / "tmp" / "m0-probe"
    assert not subtree.exists(), "前置条件：子树必须不存在"

    try:
        report = run_probe(subtree / "run-subtree-missing")
        assert report.passed
        assert report.cleanup == "kept"
        assert (subtree / "run-subtree-missing" / PROBE_MARKER_NAME).is_file()
        assert subtree.is_dir()
    finally:
        # 探针把共享区 ACL 收紧到「普通用户不可写」，直接 rmtree 会 Permission denied；
        # 必须走白名单删除接口（会先恢复所有者控制）。否则 pytest 的 basetemp 清理
        # 会失败并在 .cache 里堆积不可删的会话目录。
        with contextlib.suppress(ProbePathError):
            remove_probe_dir(subtree / "run-subtree-missing")


# ---------------------------------------------------------------------------
# remove_probe_dir 的删除白名单（第三轮复验 P1：可删非白名单路径）
# ---------------------------------------------------------------------------


def test_remove_probe_dir_rejects_non_whitelisted_path(tmp_path: Path) -> None:
    """带合法 marker + 当前用户所有者的**非白名单**目录也不得被删除。

    旧实现在 `remove_probe_dir` 里只校验 marker 与所有者，因此任何这样的目录
    都会被递归 `icacls /T` + `rmtree`（第三轮复验实测 `tmp/acc3-remove-neg`）。
    现在必须与 `run_probe` 走同一套白名单校验，且**不动**该目录。

    目录位置：本用例此前用固定的 `PROJECT_ROOT/tmp/acc4-remove-neg`，两个并发
    pytest 进程共用同一路径，会互相删除对方的 marker/sentinel（第四轮复验
    §B.2 实测 1/20 ~ 3/15 失败）。改用 `tmp_path`：它随会话唯一 basetemp 变化
    （PID+uuid），既保持「项目内、白名单外、同所有者、带合法标记」这一被测语义，
    又天然按进程隔离且无需手工清理。
    """
    outside = tmp_path / "acc4-remove-neg"
    outside.mkdir(parents=True, exist_ok=True)
    # 前置条件：确实是「白名单外」，否则本用例测的就不是白名单拒绝了。
    assert probe.probe_subtree_root() not in outside.parents
    assert outside.parent != probe.probe_subtree_root()

    marker = outside / PROBE_MARKER_NAME
    marker.write_text(
        f'{{"magic": "halcon-m0-probe", "run_id": "{outside.name}"}}', encoding="utf-8"
    )
    sentinel = _make_sentinel(outside)
    try:
        with pytest.raises(ProbePathError):
            remove_probe_dir(outside)
        assert sentinel.is_file(), "非白名单目录被删除/清空（应当拒绝且不动）"
        assert marker.is_file()
        assert outside.is_dir()
    finally:
        # 未发生 ACL 变更，可直接递归清理；ignore_errors 保证 finally 不再抛。
        shutil.rmtree(outside, ignore_errors=True)


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PROJECT_ROOT,
        lambda: PROJECT_ROOT / "tmp",
        lambda: PROJECT_ROOT.parent,
        lambda: Path.home(),
        lambda: PROJECT_ROOT / "src",
        lambda: PROJECT_ROOT / "tmp" / "acl-probe",
        lambda: probe.probe_subtree_root().parent / "m0-probe-evil",
    ],
    ids=["project-root", "tmp-root", "project-parent", "home", "src", "legacy", "similar-prefix"],
)
def test_remove_probe_dir_rejects_dangerous_targets(factory) -> None:
    """危险的删除目标必须 fail closed：抛错且不做任何删除/ACL 变更。"""
    with pytest.raises(ProbePathError):
        remove_probe_dir(factory())


def test_remove_probe_dir_rejects_relative_path() -> None:
    with pytest.raises(ProbePathError):
        remove_probe_dir(Path("tmp/m0-probe/run-x"))


def test_remove_probe_dir_rejects_forged_marker_run_id() -> None:
    """防标记伪造：marker 的 run_id 必须等于目录名，否则拒绝删除。"""
    run_dir = create_probe_workdir()
    try:
        marker = run_dir / PROBE_MARKER_NAME
        marker.write_text(
            '{"magic": "halcon-m0-probe", "run_id": "some-other-run"}', encoding="utf-8"
        )
        sentinel = _make_sentinel(run_dir)
        with pytest.raises(ProbePathError):
            remove_probe_dir(run_dir)
        assert sentinel.is_file(), "伪造标记的目录不得被删除"
        # 恢复合法标记后用白名单接口正常删除，避免污染 tmp。
        marker.unlink()
        sentinel.unlink()
        (run_dir / SENTINEL).unlink(missing_ok=True)
        run_dir.rmdir()
    finally:
        if _lexists(run_dir):
            with contextlib.suppress(OSError):
                remove_probe_dir(run_dir)


def test_remove_probe_dir_rejects_unmarked_dir_in_subtree() -> None:
    """白名单子树内、但没有标记的目录同样拒绝（并保留哨兵）。"""
    subtree = probe.probe_subtree_root()
    target = subtree / "run-unmarked-delete"
    sentinel = _make_sentinel(target)
    try:
        with pytest.raises(ProbePathError):
            remove_probe_dir(target)
        assert sentinel.is_file()
    finally:
        sentinel.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            target.rmdir()


def test_remove_probe_dir_silently_ignores_absent_whitelisted_path() -> None:
    """白名单内不存在的路径不是错误（探针正常清理后的常见状态）。"""
    subtree = probe.probe_subtree_root()
    subtree.mkdir(parents=True, exist_ok=True)
    remove_probe_dir(subtree / "run-does-not-exist")
    assert not _lexists(subtree / "run-does-not-exist")


# ---------------------------------------------------------------------------
# run_probe 异常路径的自我清理（第三轮复验 P3）
# ---------------------------------------------------------------------------


def _fail_grant(*_args: object, **_kwargs: object) -> None:
    raise probe.ProbeError("injected failure after workdir creation")


def test_run_probe_cleans_up_own_workdir_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """探针执行中途抛异常时，本轮自建的工作目录必须被删除，不留残留。"""
    before = set(probe.probe_subtree_root().glob("run-*")) if probe.probe_subtree_root().exists() else set()
    monkeypatch.setattr(probe, "_grant_users_read_only", _fail_grant)
    with pytest.raises(probe.ProbeError, match="injected failure"):
        run_probe()
    after = set(probe.probe_subtree_root().glob("run-*")) if probe.probe_subtree_root().exists() else set()
    assert after <= before, f"异常路径遗留了工作目录: {sorted(after - before)}"


def test_run_probe_keeps_callers_dir_when_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """调用者提供的目录在异常时必须原样保留（不是本轮创建的，无处置权）。"""
    run_dir = create_probe_workdir()
    try:
        monkeypatch.setattr(probe, "_grant_users_read_only", _fail_grant)
        with pytest.raises(probe.ProbeError, match="injected failure"):
            run_probe(run_dir)
        assert run_dir.is_dir(), "调用者提供的目录不得被自动删除"
        assert (run_dir / PROBE_MARKER_NAME).is_file()
    finally:
        monkeypatch.undo()
        remove_probe_dir(run_dir)


# ---------------------------------------------------------------------------
# junction / symlink 辅助（Git Bash 环境，避免额外依赖）
# ---------------------------------------------------------------------------


def _lexists(path: Path) -> bool:
    """`exists()`/`is_symlink()` 对悬空 junction 都为 False，必须用 lexists。"""
    return os.path.lexists(path)


def _make_junction(link: Path, target: Path) -> bool:
    """优先用 mklink /J（目录 junction，无需管理员），失败则退回 os.symlink。"""
    if _lexists(link):
        return False
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0 and _lexists(link):
        return True
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


def _remove_link(link: Path) -> None:
    """只删除链接本身，绝不跟随到目标（rd 对 junction 不递归）。"""
    if not _lexists(link):
        return
    subprocess.run(["cmd", "/c", "rd", str(link)], capture_output=True, check=False)
    if _lexists(link):
        with contextlib.suppress(OSError):
            link.unlink()
