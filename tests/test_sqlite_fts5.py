"""SQLite FTS5 可用性与只读访问测试（G0 技术验证）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def _create_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE VIRTUAL TABLE operator_fts USING fts5(name, signature)")
        conn.executemany(
            "INSERT INTO operator_fts(name, signature) VALUES (?, ?)",
            [
                ("threshold", "threshold(Image : Region : MinGray, MaxGray : )"),
                ("edges_sub_pix", "edges_sub_pix(Image : Edges : Filter, Alpha, ... : )"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def test_fts5_available_in_provided_sqlite() -> None:
    """判据是真实建表 + 检索，而不是读取可能不可见的编译选项。"""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE fts USING fts5(body)")
        conn.execute("INSERT INTO fts(body) VALUES ('threshold 阈值')")
        hit = conn.execute("SELECT body FROM fts WHERE fts MATCH 'threshold'").fetchone()
    finally:
        conn.close()
    assert sqlite3.sqlite_version_info >= (3, 20, 0)
    assert hit == ("threshold 阈值",)


def test_fts5_exact_operator_match(workdir: Path) -> None:
    db = workdir / "knowledge.db"
    _create_db(db)
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT name, signature FROM operator_fts WHERE operator_fts MATCH ? ",
            ('name:"threshold"',),
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("threshold", "threshold(Image : Region : MinGray, MaxGray : )")]


def test_readonly_connection_creates_no_sidecar(workdir: Path) -> None:
    db = workdir / "knowledge.db"
    _create_db(db)
    before = sorted(p.name for p in workdir.iterdir())

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT count(*) FROM operator_fts").fetchone()[0] == 2
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as ro:
            try:
                ro.execute("INSERT INTO operator_fts(name, signature) VALUES ('x','y')")
                raise AssertionError("只读连接不应允许写入")
            except sqlite3.OperationalError:
                pass
    finally:
        conn.close()

    after = sorted(p.name for p in workdir.iterdir())
    assert before == after, f"只读连接产生了旁路文件: {set(after) - set(before)}"
