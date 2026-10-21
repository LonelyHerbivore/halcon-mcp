"""只读 ACL 目录下 SQLite 共享索引的可打开性与副作用测试（G0 关键约束）。

本机实测（Windows 11 / NTFS / SQLite 3.49.1）：
- `journal_mode=DELETE` 的库在收紧为 Users:(RX) 的目录中可被 `mode=ro` 读取，
  重复打开不产生 -journal/-wal/-shm 旁路文件，写入被拒绝；
- `journal_mode=WAL` 的库在相同目录下行为不稳定：有时可打开（无 -shm 需求场景），
  有时报 "unable to open database file"。这种不确定性本身足以否决 WAL，
  故共享索引必须使用 DELETE 日志模式发布，且所有断言只覆盖确定行为。

详见 docs/m0-report.md 的「SQLite 共享只读」一节。
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from halcon_mcp.security.acl import SID_BUILTIN_USERS, current_user_sid, effective_rights

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="依赖 Windows icacls")

READ_ONLY = ":(OI)(CI)RX"


def _icacls(*args: str) -> None:
    subprocess.run(["icacls", *args], capture_output=True, check=False)


def _lock_readonly(path: Path) -> None:
    _icacls(
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"*{current_user_sid()}{READ_ONLY}",
        f"*{SID_BUILTIN_USERS}{READ_ONLY}",
    )


def _unlock(path: Path) -> None:
    # 所有者仍持有 WRITE_DAC，可自行恢复；随后删除目录。
    _icacls(str(path), "/grant", f"*{current_user_sid()}:(OI)(CI)F", "/T", "/C", "/Q")


@pytest.fixture()
def shared_dir(workdir: Path):
    root = workdir / "data"
    root.mkdir()
    yield root
    _unlock(root)


def _make_db(path: Path, journal_mode: str) -> None:
    conn = sqlite3.connect(path)
    try:
        applied = conn.execute(f"PRAGMA journal_mode={journal_mode}").fetchone()[0]
        assert applied.lower() == journal_mode.lower()
        conn.execute("CREATE VIRTUAL TABLE fts USING fts5(body)")
        conn.execute("INSERT INTO fts(body) VALUES ('threshold 阈值')")
        conn.commit()
    finally:
        conn.close()


def test_delete_mode_readonly_works_under_locked_acl(shared_dir: Path) -> None:
    db = shared_dir / "knowledge.db"
    _make_db(db, "DELETE")
    _lock_readonly(shared_dir)
    assert not effective_rights(shared_dir, current_user_sid()).can_write
    before = sorted(p.name for p in shared_dir.iterdir())

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT body FROM fts WHERE fts MATCH 'threshold'").fetchone()
    finally:
        conn.close()

    assert sorted(p.name for p in shared_dir.iterdir()) == before


def test_readonly_connection_cannot_write_under_locked_acl(shared_dir: Path) -> None:
    db = shared_dir / "knowledge.db"
    _make_db(db, "DELETE")
    _lock_readonly(shared_dir)

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO fts(body) VALUES ('注入')")
    finally:
        conn.close()


def test_delete_mode_repeated_opens_leave_no_sidecars(shared_dir: Path) -> None:
    db = shared_dir / "knowledge.db"
    _make_db(db, "DELETE")
    _lock_readonly(shared_dir)
    before = sorted(p.name for p in shared_dir.iterdir())

    for _ in range(5):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            assert conn.execute("SELECT body FROM fts WHERE fts MATCH 'threshold'").fetchone()
        finally:
            conn.close()

    assert sorted(p.name for p in shared_dir.iterdir()) == before


# 注：WAL 模式在只读 ACL 下曾观察到两种结果（可打开 / "unable to open database file"），
# 取决于 -shm 是否已存在与关闭时是否干净检查点，行为不确定，因此不做断言，
# 只作为「共享索引必须使用 DELETE 日志模式」的依据记录在 docs/m0-report.md。
