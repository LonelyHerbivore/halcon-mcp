"""M4：共享索引的版本化发布、并发读者、失败恢复与幂等。

这里用合成 HALCON 树（同 test_knowledge_index），不读本机官方资料；「并发读者」
用**真实 SQLite 只读连接**占住旧版本文件，验证 Windows 上「旧文件被占用时
仍能发布新版本」这一核心约束（直接 `os.replace(knowledge.db)` 会 WinError 32）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from halcon_mcp.discovery import discover
from halcon_mcp.knowledge import publish
from halcon_mcp.knowledge.build import BuildError, build_index
from halcon_mcp.knowledge.publish import PublishError, resolve_db_path
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.knowledge.schema import KnowledgeError, connect_readonly
from tests.test_knowledge_index import OPERATOR_PAGE, _build_tree


def _layout(workdir: Path):
    halcon = _build_tree(workdir)
    result = discover(explicit_root=halcon, explicit_examples=workdir / "AppData" / "examples")
    assert result.layout is not None
    return halcon, result.layout


def _touch_operator(halcon: Path, name: str = "dyn_threshold", one_liner: str = "v2") -> None:
    """修改源文件内容，使内容指纹变化（否则幂等路径不会发布新版本）。"""
    page = halcon / "doc" / "html" / "reference" / "operators" / f"{name}.html"
    page.write_text(
        OPERATOR_PAGE.format(name=name, one_liner=one_liner, description=f"{one_liner} desc"),
        encoding="utf-8",
    )


# ---- 发布与指针 ----


def test_index_update_publishes_versioned_db_and_pointer(workdir: Path) -> None:
    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    stats = build_index(layout, db)

    assert stats.published is True
    data = workdir / "data"
    pointer = json.loads((data / "current.json").read_text(encoding="utf-8"))
    assert pointer["db_file"].startswith("versions/knowledge-")
    assert pointer["sha256"] == stats.sha256
    assert pointer["counts"] == {
        "operators": 2,
        "examples": 1,
        "guides": 5,
        "procedures": 1,
    }
    # 入口本身不再是数据库文件；实际数据在 versions/ 下。
    assert not db.exists()
    assert resolve_db_path(db).is_file()


def test_reader_resolves_pointer_and_stays_readonly(workdir: Path) -> None:
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    before = sorted(path.name for path in (workdir / "data").iterdir())

    conn = connect_readonly(db)
    try:
        assert conn.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")
    finally:
        conn.close()
    # 只读连接不得产生 -wal/-shm/-journal 等旁路文件。
    assert sorted(path.name for path in (workdir / "data").iterdir()) == before


def test_legacy_single_db_still_readable(workdir: Path) -> None:
    """没有 current.json 的旧安装目录（M1-M3 布局）必须继续可读。"""
    _, layout = _layout(workdir)
    staging = workdir / "staging" / "knowledge.db"
    build_index(layout, staging)
    produced = resolve_db_path(staging)

    # 构造 legacy 布局：只有一个 data/knowledge.db，没有指针、没有 versions/。
    data = workdir / "data"
    data.mkdir(parents=True)
    legacy = data / "knowledge.db"
    legacy.write_bytes(produced.read_bytes())

    kb = KnowledgeBase(legacy)
    try:
        assert kb.counts()["operators"] == 2
    finally:
        kb.close()


# ---- 并发读者 ----


def test_update_while_reader_holds_old_version(workdir: Path) -> None:
    """核心约束：旧版本被只读连接占用时，更新仍能成功，读者继续读到旧内容。"""
    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)

    reader = connect_readonly(db)
    try:
        assert reader.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
        old_file = resolve_db_path(db)
        _touch_operator(halcon, one_liner="changed while reading")
        stats = build_index(layout, db)  # 不抛异常即证明未被文件占用挡住
        new_file = resolve_db_path(db)
        assert new_file != old_file
        # 已连接的读者仍读旧版本文件（其句柄未断），数据依然自洽。
        assert reader.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
        # 新连接看到新版本。
        fresh = connect_readonly(db)
        try:
            assert fresh.execute("SELECT one_liner FROM operators WHERE name='dyn_threshold'")
            row = fresh.execute(
                "SELECT one_liner FROM operators WHERE name='dyn_threshold'"
            ).fetchone()
            assert "changed while reading" in row[0]
        finally:
            fresh.close()
        assert stats.published is True
    finally:
        reader.close()


def test_update_in_subprocess_while_parent_holds_reader(workdir: Path) -> None:
    """跨进程复现真实场景：父进程持有只读连接，子进程执行 `index update`。"""
    import subprocess
    import sys

    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    reader = connect_readonly(db)
    try:
        assert reader.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
        _touch_operator(halcon, one_liner="from subprocess")
        config_dir = workdir / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.toml").write_text(
            "[halcon]\n"
            f'root = "{halcon.as_posix()}"\n'
            f'examples = "{(workdir / "AppData" / "examples").as_posix()}"\n',
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "halcon_mcp.cli.main",
                "--home",
                str(workdir),
                "index",
                "update",
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=180,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["ok"] is True and payload["operators"] == 2
        # 父进程的旧连接不受影响。
        assert reader.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
    finally:
        reader.close()
    fresh = connect_readonly(db)
    try:
        row = fresh.execute(
            "SELECT one_liner FROM operators WHERE name='dyn_threshold'"
        ).fetchone()
        assert "from subprocess" in row[0]
    finally:
        fresh.close()


def test_locked_old_version_is_reported_not_forced(workdir: Path) -> None:
    """被占用的旧版本删不掉：保留并报告，绝不强杀客户端或强删。"""
    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db, keep_versions=1)
    first = resolve_db_path(db)

    reader = connect_readonly(db)
    try:
        _touch_operator(halcon, one_liner="second")
        # keep=1 表示只保留当前版本，本应删掉 first；但它被占用。
        stats = build_index(layout, db, keep_versions=1)
    finally:
        reader.close()
    assert stats.published is True
    assert first.name in stats.skipped_versions
    assert first.is_file(), "被占用的旧版本不得被强行删除"


# ---- 幂等 ----


def test_repeated_update_with_unchanged_sources_is_idempotent(workdir: Path) -> None:
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    first = build_index(layout, db)
    pointer_first = json.loads((workdir / "data" / "current.json").read_text(encoding="utf-8"))
    versions_first = sorted(path.name for path in (workdir / "data" / "versions").iterdir())

    second = build_index(layout, db)
    pointer_second = json.loads((workdir / "data" / "current.json").read_text(encoding="utf-8"))
    versions_second = sorted(path.name for path in (workdir / "data" / "versions").iterdir())

    assert (second.operators, second.examples, second.guides) == (
        first.operators,
        first.examples,
        first.guides,
    )
    # 内容未变：不产生第二个版本文件，指针内容（含 built_at）保持不变。
    assert versions_second == versions_first
    assert pointer_second == pointer_first
    assert second.sha256 == first.sha256
    assert second.new_version is False
    assert first.new_version is True


def test_changed_source_creates_new_version(workdir: Path) -> None:
    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    _touch_operator(halcon, one_liner="new content")
    build_index(layout, db)
    assert len(list((workdir / "data" / "versions").glob("knowledge-*.db"))) == 2


# ---- 失败与恢复 ----


def test_pointer_write_failure_rolls_back_new_version(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """指针切换失败：新版本文件被回滚，指针仍指旧版本，索引可用。"""
    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    pointer_before = (workdir / "data" / "current.json").read_bytes()
    _touch_operator(halcon, one_liner="v3")

    def _busy(src: object, dst: object) -> None:
        raise PermissionError(5, "拒绝访问", str(dst))

    monkeypatch.setattr(publish.os, "replace", _busy)
    with pytest.raises(BuildError):
        build_index(layout, db)

    assert (workdir / "data" / "current.json").read_bytes() == pointer_before
    assert resolve_db_path(db).is_file()
    kb = KnowledgeBase(db)
    try:
        assert kb.counts()["operators"] == 2
    finally:
        kb.close()
    assert not list((workdir / "data").glob(".build-*"))


def test_corrupt_pointer_is_structured_error(workdir: Path) -> None:
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    (workdir / "data" / "current.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(KnowledgeError) as exc:
        resolve_db_path(db)
    assert "指针" in str(exc.value)


def test_pointer_path_traversal_is_rejected(workdir: Path) -> None:
    """指针被篡改成越界路径时必须拒绝，不能读数据目录之外的文件。"""
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    pointer_file = workdir / "data" / "current.json"
    raw = json.loads(pointer_file.read_text(encoding="utf-8"))
    raw["db_file"] = "../../outside.db"
    pointer_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(KnowledgeError) as exc:
        resolve_db_path(db)
    assert "上级目录" in str(exc.value)


def test_pointer_absolute_path_is_rejected(workdir: Path) -> None:
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    pointer_file = workdir / "data" / "current.json"
    raw = json.loads(pointer_file.read_text(encoding="utf-8"))
    raw["db_file"] = str((workdir / "elsewhere.db").resolve())
    pointer_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(KnowledgeError) as exc:
        resolve_db_path(db)
    assert "绝对路径" in str(exc.value)


def test_missing_version_file_is_structured_error(workdir: Path) -> None:
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    resolve_db_path(db).unlink()
    with pytest.raises(KnowledgeError) as exc:
        resolve_db_path(db)
    assert "不存在" in str(exc.value)


# ---- 残留清理 ----


def test_stale_temp_files_are_cleaned_on_next_update(workdir: Path) -> None:
    """上次崩溃留下的 .build-* 必须被清理，且不能误删正在使用的临时库。"""
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    data = workdir / "data"
    stale = data / ".build-999-1.db"
    stale.write_bytes(b"leftover")
    # 让它看起来像很久以前崩掉留下的（默认只清理静置 10 分钟以上的文件）。
    past = time.time() - 3600
    os.utime(stale, (past, past))
    fresh = data / ".build-998-2.db"
    fresh.write_bytes(b"in progress")
    stats = build_index(layout, db)
    assert not stale.exists(), "静置的临时库应被清理"
    assert fresh.exists(), "刚创建的临时库可能属于并发更新，不得删除"
    assert stats.published is True


def test_cleanup_command_contract(workdir: Path) -> None:
    from halcon_mcp.cli.main import main

    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    _touch_operator(halcon, one_liner="second")
    build_index(layout, db)
    assert len(list((workdir / "data" / "versions").glob("knowledge-*.db"))) == 2

    rc = main(["--home", str(workdir), "index", "cleanup", "--json"])
    assert rc == 0
    # 只保留当前版本。
    assert len(list((workdir / "data" / "versions").glob("knowledge-*.db"))) == 1
    assert resolve_db_path(db).is_file()


def test_cleanup_with_relative_home_keeps_current_version(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--home` 是相对路径时，当前版本不能被误判成旧版本删掉。

    发布时 data_dir 是相对路径，glob 出来的子路径也是相对路径；若直接比较
    `path != current`，绝对/相对混用会让「当前版本」被当成旧版本删除。
    """
    from halcon_mcp.cli.main import main

    _, layout = _layout(workdir)
    build_index(layout, workdir / "data" / "knowledge.db")
    monkeypatch.chdir(workdir)
    rc = main(["--home", ".", "index", "cleanup", "--json"])
    assert rc == 0
    versions = list((workdir / "data" / "versions").glob("knowledge-*.db"))
    assert len(versions) == 1
    assert resolve_db_path(workdir / "data" / "knowledge.db").is_file()


def test_status_command_reports_integrity(workdir: Path) -> None:
    from halcon_mcp.cli.main import main

    halcon, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    rc = main(["--home", str(workdir), "index", "status", "--json"])
    assert rc == 0
    # 篡改版本文件后状态必须报不一致（hash 不匹配）。
    target = resolve_db_path(db)
    target.write_bytes(target.read_bytes() + b"tamper")
    rc = main(["--home", str(workdir), "index", "status", "--json"])
    assert rc == 1


def test_publish_error_class_is_not_leaked(workdir: Path) -> None:
    """高层接口只暴露 BuildError；PublishError 是实现细节。"""
    from halcon_mcp.knowledge import build as build_module

    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"

    def _fail(*args: object, **kwargs: object) -> object:
        raise PublishError("模拟发布失败")

    original = build_module.publish.publish_version
    build_module.publish.publish_version = _fail  # type: ignore[assignment]
    try:
        with pytest.raises(BuildError):
            build_module.build_index(layout, db)
    finally:
        build_module.publish.publish_version = original  # type: ignore[assignment]


# ---- 独立复验补充的回归（2026-10-23） ----


def test_non_utf8_pointer_is_structured_error(workdir: Path) -> None:
    """指针被截断成非 UTF-8 字节时必须是 KnowledgeError，不能抛 UnicodeDecodeError。

    CLI（doctor/status/update）与 serve 的降级路径只捕获 KnowledgeError；让
    UnicodeDecodeError 穿透会打印堆栈甚至让 serve 直接退出。
    """
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    (workdir / "data" / "current.json").write_bytes(b"\xff\xfe{}")
    with pytest.raises(KnowledgeError) as exc:
        resolve_db_path(db)
    assert "指针" in str(exc.value)


def test_versions_path_occupied_by_file_is_build_error(workdir: Path) -> None:
    """`data/versions` 被同名文件占用时建目录失败，必须转成 BuildError。"""
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    data = workdir / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "versions").write_bytes(b"not a directory")
    with pytest.raises(BuildError):
        build_index(layout, db)
    assert not list(data.glob(".build-*")), "失败后不得残留临时库"


def test_update_heals_corrupted_version_file(workdir: Path) -> None:
    """内容未变但版本文件被截断时，`index update` 必须重建而不是沿用坏文件。"""
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    target = resolve_db_path(db)
    target.write_bytes(b"SQLite format 3\x00" + b"\x00" * 512)

    second = build_index(layout, db)

    assert second.new_version is True
    # 版本文件必须已被恢复成可读数据库，且与指针记录的哈希一致。
    resolved = resolve_db_path(db)
    assert resolved.read_bytes()[:15] == b"SQLite format 3"
    status = publish.index_status(workdir / "data")
    assert status["sha256_matches"] is True
    conn = connect_readonly(db)
    try:
        assert conn.execute("SELECT count(*) FROM operators").fetchone()[0] == 2
    finally:
        conn.close()


def test_prune_keeps_version_pointed_by_pointer(workdir: Path) -> None:
    """清理时不得删除「指针当前指向的版本」，即使它是别的发布者的 target。

    两次并发 `index update`：先发布者只知道自己刚写的 target，若它还删掉
    指针已切到的新版本，指针就会悬空。
    """
    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db, keep_versions=1)
    older = resolve_db_path(db)

    # 手工模拟「另一个发布者」：复制出一个较新的版本并把指针指向它。
    data = workdir / "data"
    newer = data / "versions" / "knowledge-29991231T235959-deadbeef.db"
    newer.write_bytes(older.read_bytes())
    pointer = json.loads((data / "current.json").read_text(encoding="utf-8"))
    pointer["db_file"] = newer.relative_to(data).as_posix()
    (data / "current.json").write_text(json.dumps(pointer), encoding="utf-8")

    build_index(layout, db, keep_versions=1)

    assert newer.is_file(), "指针指向的版本被误删"
    assert resolve_db_path(db).is_file()


def test_status_accepts_legacy_single_db(workdir: Path) -> None:
    """旧布局（只有 knowledge.db、没有指针）是可用状态，status 必须返回 0。"""
    from halcon_mcp.cli.main import main

    _, layout = _layout(workdir)
    staging = workdir / "staging" / "knowledge.db"
    build_index(layout, staging)
    data = workdir / "data"
    data.mkdir(parents=True)
    (data / "knowledge.db").write_bytes(resolve_db_path(staging).read_bytes())

    assert main(["--home", str(workdir), "index", "status"]) == 0


def test_cleanup_reports_locked_temp_as_failure(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """临时文件删不掉时 `index cleanup` 必须返回非 0，不能假报「清理完成」。"""
    from halcon_mcp.cli.main import main

    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)
    capsys.readouterr()

    locked = workdir / "data" / ".build-777-1.db"
    holder = sqlite3.connect(locked)
    try:
        holder.execute("CREATE TABLE t(x)")
        holder.commit()
        rc = main(["--home", str(workdir), "index", "cleanup", "--json"])
    finally:
        holder.close()

    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert locked.name in payload["locked_stale"]


def test_cleanup_skips_temp_file_owned_by_live_process(workdir: Path) -> None:
    """M4 遗留竞态：`index cleanup` 不得删掉并发 `index update` 正在写的临时库。

    临时文件名里带创建者 PID。清理用 min_age_seconds=0 时，单靠静置时长会把
    刚建的 `.build-<pid>-*` 当成残渣删掉；存活 PID 的文件必须跳过。
    """
    from halcon_mcp.cli.main import main

    _, layout = _layout(workdir)
    db = workdir / "data" / "knowledge.db"
    build_index(layout, db)

    live = workdir / "data" / f".build-{os.getpid()}-1.db"
    live.write_bytes(b"in progress")
    dead_pid = _dead_pid()
    stale = workdir / "data" / f".build-{dead_pid}-1.db"
    stale.write_bytes(b"leftover")

    rc = main(["--home", str(workdir), "index", "cleanup", "--json"])

    assert rc == 0
    assert live.is_file(), "存活进程的临时文件被误删"
    assert not stale.exists(), "已死进程的临时文件应被清理"


def test_cleanup_keeps_live_temp_but_reports_dead_ones(workdir: Path) -> None:
    """PID 存活判定用于保护；无法解析 PID 的旧式临时文件仍按静置时长处理。"""
    data = workdir / "data"
    data.mkdir(parents=True)
    live = data / f".build-{os.getpid()}-2.db"
    live.write_bytes(b"x")
    legacy = data / "knowledge.db.build-1.db"
    legacy.write_bytes(b"x")

    leftovers = publish.cleanup_stale_temp_files(data, min_age_seconds=0)

    assert leftovers == ()
    assert live.is_file()
    assert not legacy.exists()


def test_cleanup_stale_respects_min_age_for_dead_pids(workdir: Path) -> None:
    data = workdir / "data"
    data.mkdir(parents=True)
    fresh = data / f".build-{_dead_pid()}-3.db"
    fresh.write_bytes(b"x")

    assert publish.cleanup_stale_temp_files(data, min_age_seconds=600) == ()
    assert fresh.is_file()


def _dead_pid() -> int:
    """找一个肯定不存在的 PID（用 4 字节上限内的极大值）。"""
    return 0xFFFFFFF0
