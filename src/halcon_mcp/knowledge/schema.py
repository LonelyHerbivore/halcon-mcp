"""知识库 schema 定义与连接辅助。

设计要点：
- 结构化表保存**元数据与来源指针**，不复制官方原文（版权边界见
  docs/knowledge-sources.md）；原文在查询时按需从官方目录读取；
- FTS5 虚表只索引检索所需的短文本与关键词；
- 查询连接一律 ``mode=ro``（只读 URI），不会在共享目录写 WAL/SHM 侧车文件。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# 2（M13 复查）：procedures 主键由 name 改为 (name, rel_path)，保留同名 procedure 的
# 每个 occurrence；旧索引缺这张表的正确形态，必须整体不可用而不是半可用。
# 3（Issue #18）：新增 operator_batching 表（逐算子策编批处理知识）。批处理知识
# 只对已有算子行有意义，因此构建时按算子名与 operators 关联；旧索引没有这张表，
# 与 schema 2 一样整体判不可用，重建后才有结构化 batching 字段。
SCHEMA_VERSION = 3
DB_FILENAME = "knowledge.db"

SCHEMA_SQL = """
PRAGMA journal_mode=DELETE;
PRAGMA foreign_keys=OFF;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    version TEXT,
    sha256 TEXT,
    mtime REAL,
    size INTEGER,
    indexed_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sources_path ON sources(kind, path);

CREATE TABLE IF NOT EXISTS operators (
    name TEXT PRIMARY KEY,
    signature TEXT,
    one_liner TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    module TEXT NOT NULL DEFAULT '',
    version TEXT,
    help_path TEXT NOT NULL,
    image_params TEXT NOT NULL DEFAULT '',
    control_params TEXT NOT NULL DEFAULT '',
    see_also TEXT NOT NULL DEFAULT '',
    predecessors TEXT NOT NULL DEFAULT '',
    successors TEXT NOT NULL DEFAULT '',
    alternatives TEXT NOT NULL DEFAULT '',
    extras TEXT NOT NULL DEFAULT '{}',
    source_id INTEGER REFERENCES sources(id)
);

CREATE TABLE IF NOT EXISTS operator_params (
    operator TEXT NOT NULL,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    type_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    default_value TEXT,
    suggested TEXT,
    value_range TEXT,
    PRIMARY KEY (operator, position)
);

CREATE TABLE IF NOT EXISTS examples (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    rel_path TEXT NOT NULL,
    abs_path TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    operators TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    applarea TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT '',
    new_in_version TEXT NOT NULL DEFAULT '',
    halcon_version TEXT,
    sha256 TEXT,
    mtime REAL,
    line_count INTEGER NOT NULL DEFAULT 0,
    source_id INTEGER REFERENCES sources(id)
);
CREATE INDEX IF NOT EXISTS idx_examples_rel_path ON examples(rel_path);

CREATE TABLE IF NOT EXISTS example_operators (
    example_id TEXT NOT NULL,
    operator TEXT NOT NULL,
    PRIMARY KEY (example_id, operator)
);
CREATE INDEX IF NOT EXISTS idx_example_operators_op ON example_operators(operator);

CREATE TABLE IF NOT EXISTS guides (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL,
    topic_name TEXT NOT NULL DEFAULT '',
    manual TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    abs_path TEXT,
    url TEXT,
    page INTEGER,
    description TEXT NOT NULL DEFAULT '',
    halcon_version TEXT,
    source_id INTEGER REFERENCES sources(id)
);
CREATE INDEX IF NOT EXISTS idx_guides_topic ON guides(topic_id);

CREATE VIRTUAL TABLE IF NOT EXISTS operator_fts USING fts5(
    operator_name UNINDEXED, name, one_liner, signature, keywords,
    tokenize = 'unicode61 remove_diacritics 2'
);
-- M13：官方 HDevelop procedure 库（<root>/procedures）。
-- 与 operators 严格分开：procedure 没有 Operator Reference 页面，不能当算子签名返回。
-- 主键含 rel_path：同一个名字可以出现在多个库文件里（24.11 实测 444 个 occurrence
-- 只有 432 个名字，其中 6 个同名定义的参数表不同）。用 name 做唯一键会把它们
-- 静默压成一条，查询时给出误导性的唯一 call_form。
-- library 是安装布局里的目录名（general/dl/templates）；official_library 是官方
-- <docu><library>（如 "MVTec Standard Procedures"）。两者不同，不能互相顶替。
CREATE TABLE IF NOT EXISTS procedures (
    name TEXT NOT NULL,
    library TEXT NOT NULL DEFAULT '',
    official_library TEXT,
    rel_path TEXT NOT NULL,
    abs_path TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    halcon_version TEXT,
    source_id INTEGER REFERENCES sources(id),
    PRIMARY KEY (name, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_procedures_library ON procedures(library);

-- Issue #18：逐算子策编批处理知识（ADR-0007）。
-- 独立成表而不是塞进 operators.extras：策编源是人工维护、按算子名关联的独立
-- 数据源，混进 extras 会让「官方解析结果」与「策编结论」无法区分，且策编内容
-- 的增减会改写官方解析行。这里保持 operators 是纯官方解析结果。
-- 无行 = 没有策编知识；**不得**据此断言算子不支持批处理（不设状态字段）。
-- payload 是 JSON：只含有官方依据的字段，缺字段表示没有该证据。
CREATE TABLE IF NOT EXISTS operator_batching (
    operator TEXT PRIMARY KEY,
    halcon_version TEXT NOT NULL,
    payload TEXT NOT NULL,
    source_id INTEGER REFERENCES sources(id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS example_fts USING fts5(
    example_id UNINDEXED, title, description, keywords,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS guide_fts USING fts5(
    guide_key UNINDEXED, topic, manual, description, keywords,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

# FTS 与主表用业务主键 JOIN（operator 名、example id、guide key）。
# 不使用隐式 rowid：重建/增量更新后 rowid 会漂移，JOIN 会静默错位。


class KnowledgeError(Exception):
    """知识库不可用或查询非法。"""


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """以只读 URI 打开知识库；不创建任何旁路文件。

    ``db_path`` 是**索引入口**：若同级目录存在 ``current.json`` 版本指针，实际
    打开的是指针指向的版本文件（M4 版本化发布，见
    :mod:`halcon_mcp.knowledge.publish`）；没有指针时退回该路径本身。

    文件不是 SQLite 库（损坏、被替换成随机字节）时也转换成 :class:`KnowledgeError`：
    调用方的降级路径只认识这一种异常，放 ``sqlite3.DatabaseError`` 穿透会变成堆栈。
    """
    from halcon_mcp.knowledge.publish import resolve_db_path

    db_path = resolve_db_path(Path(db_path))
    uri = db_path.resolve().as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        # connect() 是惰性的：坏文件要到第一次实际读页才会报错，先探一次。
        conn.execute("PRAGMA schema_version").fetchone()
    except sqlite3.Error as exc:
        raise KnowledgeError(f"无法打开知识库 {db_path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    return conn


def connect_write(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def validate_schema(conn: sqlite3.Connection) -> None:
    """确认连接指向本项目生成的索引。

    ``connect_readonly`` 只能识别「不是 SQLite」的坏文件；0 字节文件与别的
    SQLite 库都能正常打开，``PRAGMA schema_version`` 也不会报错。这里补上
    结构校验：没有 ``meta`` 表、或 ``schema_version`` 与当前版本不符，都
    转成 :class:`KnowledgeError`，让调用方走同一条结构化降级路径。
    """
    # 旧索引（例如 M12 没有 procedures 表）在这里整体判不可用，工具层返回
    # 结构化 unavailable；只有部分表存在会让 counts()/procedures() 在运行期
    # 才抛错，那正是 M13 复查确认的缺陷。
    problem = schema_problem(conn)
    if problem is not None:
        raise KnowledgeError(problem)


def schema_problem(conn: sqlite3.Connection) -> str | None:
    """非抛异常版的 schema 检查，供 doctor / index verify / 安装自检使用。

    返回 ``None`` 表示与当前版本一致；否则返回**可读原因**（含 `index update`
    指引）。旧索引缺表时不要让调用方在 ``count(*) FROM procedures`` 上撞原始
    sqlite 错误——那既说不上版本，也给不出迁移动作。
    """
    try:
        rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    except sqlite3.Error as exc:
        return f"知识库不是有效的 HALCON MCP 索引（缺少 meta 表）: {exc}"
    found = rows.get("schema_version")
    if found == str(SCHEMA_VERSION):
        return None
    return (
        f"知识库 schema 版本不匹配: 期望 {SCHEMA_VERSION}，实际 {found or '缺失'}。"
        "旧版索引缺少本版本新增的表/列，请以管理员身份运行 "
        "`halcon-mcp index update` 重建索引。"
    )


def read_meta(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM meta").fetchall()
    return {row["key"]: row["value"] for row in rows}


def schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0
