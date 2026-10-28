"""从官方资源构建知识索引（离线、可重复、幂等）。

流程（docs/architecture.md / docs/knowledge-sources.md）：
1. 在**临时文件**中建新库，全部写入完成并 ``PRAGMA integrity_check`` 通过后，
   才原子替换目标库；失败时旧库保持原样，绝不半途覆盖。
2. 每个源文件记录 sha256 + mtime + size；更新时只重解析变化的文件，未变化的
   直接沿用旧行（增量）。
3. 只保存元数据与来源指针，不复制官方原文/示例正文。

阶段耗时（本机 24.11.1.0，2712 个算子页）约 15–30 秒，属于可接受的一次性成本。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from halcon_mcp.discovery import ResourceLayout
from halcon_mcp.knowledge import publish
from halcon_mcp.knowledge.batching import (
    BatchingError,
    load_batching,
    version_compatible,
)
from halcon_mcp.knowledge.schema import SCHEMA_VERSION, create_schema
from halcon_mcp.readers.hdevelop import HDevelopParseError, read_hdevelop
from halcon_mcp.readers.operators import OperatorParseError, parse_operator_html
from halcon_mcp.readers.procedures import (
    PROCEDURE_SUFFIXES,
    ProcedureParseError,
    parse_procedure_file,
)

_OP_HELP_REL = Path("doc") / "html" / "reference" / "operators"
_EXAMPLE_INDEX_FILES = ("index_examples_en_US.xml",)
_FILE_INDEX_FILES = ("index_examples_file_en_US.xml",)
_MANUAL_INDEX_FILES = ("index_manuals_en_US.xml",)


class BuildError(Exception):
    """索引构建失败。"""


@dataclass
class BuildStats:
    operators: int = 0
    examples: int = 0
    guides: int = 0
    # M13：官方 procedure 库成员数（与算子分开计数，不参与「必须有算子」判定）。
    # 这是 **occurrence** 数；同名定义在不同库文件里各算一次。
    procedures: int = 0
    # 去重后的 procedure 名字数，用于把 444 个 occurrence 与 432 个名字说清楚。
    procedure_names: set[str] = field(default_factory=set)
    # 同名多定义的次数（name 出现在 >1 个库文件里）；>0 时摘要必须提示歧义。
    procedure_name_collisions: int = 0
    # Issue #18：导入的策编批处理记录数；unmatched 是策编源里有、本机官方索引里
    # 没有的算子名（安装缺少某些模块时会出现，跳过并如实报告，不假装有这项知识）。
    batching: int = 0
    batching_unmatched: list[str] = field(default_factory=list)
    params: int = 0
    reused: int = 0
    parsed: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    version: str = ""
    db_bytes: int = 0
    # M4 发布信息（publish 阶段填充）
    db_file: str = ""
    sha256: str = ""
    published: bool = False
    removed_versions: list[str] = field(default_factory=list)
    skipped_versions: list[str] = field(default_factory=list)
    stale_temp_files: list[str] = field(default_factory=list)
    new_version: bool = False

    def summary(self) -> str:
        parts = [
            f"operators={self.operators}",
            f"examples={self.examples}",
            f"guides={self.guides}",
            # 括号里必须同时出现：occurrence 总数、去重名字数、有多处定义的名字数。
            f"procedures={self.procedures}"
            f"(names={len(self.procedure_names)},"
            f"multi_definition={self.procedure_name_collisions})",
            f"batching={self.batching}"
            f"(unmatched={len(self.batching_unmatched)})",
            f"params={self.params}",
            f"reused={self.reused}",
            f"parsed={self.parsed}",
            f"failed={len(self.failed)}",
            f"elapsed={self.elapsed:.1f}s",
            f"db={self.db_bytes} bytes",
        ]
        if self.published:
            parts.append(f"sha256={self.sha256[:12]}")
            parts.append(f"removed_versions={len(self.removed_versions)}")
            parts.append(f"locked_versions={len(self.skipped_versions)}")
        return " ".join(parts)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _source_id(
    conn: sqlite3.Connection, kind: str, path: Path, version: str | None, data: bytes
) -> int:
    digest = _sha256(data)
    stat = path.stat()
    row = conn.execute(
        "SELECT id, sha256, mtime, size FROM sources WHERE kind = ? AND path = ?",
        (kind, str(path)),
    ).fetchone()
    if row is not None and row["sha256"] == digest:
        conn.execute(
            "UPDATE sources SET mtime = ?, size = ?, indexed_at = ? WHERE id = ?",
            (stat.st_mtime, stat.st_size, _now(), row["id"]),
        )
        return int(row["id"])
    if row is not None:
        conn.execute(
            "UPDATE sources SET version = ?, sha256 = ?, mtime = ?, size = ?, indexed_at = ?"
            " WHERE id = ?",
            (version, digest, stat.st_mtime, stat.st_size, _now(), row["id"]),
        )
        return int(row["id"])
    cursor = conn.execute(
        "INSERT INTO sources(kind, path, version, sha256, mtime, size, indexed_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (kind, str(path), version, digest, stat.st_mtime, stat.st_size, _now()),
    )
    return int(cursor.lastrowid or 0)


def _operator_keywords(name: str, one_liner: str, params: list[str]) -> str:
    tokens = [name, name.replace("_", " "), one_liner]
    tokens.extend(p.replace("_", " ") for p in params)
    return " ".join(tokens)


def _previous_state(db_path: Path, layout: ResourceLayout) -> bool:
    """旧库可增量的前提：schema 版本与 HALCON 版本都一致。

    schema 升级（M13 复查把 procedures 主键改掉并升到 2）后旧库一律全量重建，
    不能沿用旧行：表结构不同，``INSERT ... SELECT *`` 会按列序错位复制。
    """
    import sqlite3 as _sqlite

    if not db_path.is_file():
        return False
    try:
        conn = _sqlite.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    except _sqlite.Error:
        return False
    try:
        rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    except _sqlite.Error:
        return False
    finally:
        conn.close()
    return (
        rows.get("schema_version") == str(SCHEMA_VERSION)
        and rows.get("halcon_version") == str(layout.version)
    )


def _reusable_source(conn: sqlite3.Connection, kind: str, path: Path, digest: str) -> int | None:
    """旧库里同一路径且内容哈希未变时返回旧 source_id。"""
    try:
        row = conn.execute(
            "SELECT id FROM old.sources WHERE kind = ? AND path = ? AND sha256 = ?",
            (kind, str(path), digest),
        ).fetchone()
    except sqlite3.Error:
        return None
    return int(row["id"]) if row else None


def _reuse_operator(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM old.operators WHERE name = ?", (name,)).fetchone()
    if row is None:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO operators SELECT * FROM old.operators WHERE name = ?", (name,)
    )
    conn.execute(
        "INSERT INTO operator_params SELECT * FROM old.operator_params WHERE operator = ?",
        (name,),
    )
    conn.execute(
        "INSERT INTO operator_fts(operator_name, name, one_liner, signature, keywords)"
        " SELECT operator_name, name, one_liner, signature, keywords"
        " FROM old.operator_fts WHERE operator_name = ?",
        (name,),
    )
    return True


def _index_operators(
    conn: sqlite3.Connection, layout: ResourceLayout, stats: BuildStats, previous: bool
) -> None:
    directory = layout.operators_dir
    if directory is None:
        return
    version = str(layout.version)
    for path in sorted(directory.glob("*.html")):
        data = path.read_bytes()
        digest = _sha256(data)
        name = path.stem
        if (
            previous
            and _reusable_source(conn, "operator_help", path, digest) is not None
            and _reuse_operator(conn, name)
        ):
            stats.operators += 1
            stats.reused += 1
            continue
        try:
            doc = parse_operator_html(data.decode("utf-8", errors="replace"), source=path)
        except (OperatorParseError, OSError) as exc:
            stats.failed.append(f"{path.name}: {exc}")
            continue
        if doc.signature is None:
            # 目录里同时放着 Class 页（HBarCode 等）与导航页（toc_*/index*），
            # 它们没有 HDevelop 调用形式，不是算子。v1 只承诺算子查询，跳过并计数。
            stats.skipped += 1
            continue
        source_id = _source_id(conn, "operator_help", path, version, data)
        conn.execute(
            "INSERT OR REPLACE INTO operators("
            " name, signature, one_liner, description, module, version, help_path,"
            " image_params, control_params, see_also, predecessors, successors,"
            " alternatives, extras, source_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                doc.name,
                doc.signature,
                doc.one_liner,
                doc.description,
                doc.module,
                doc.version or version,
                str(path),
                " ".join(doc.image_params),
                " ".join(doc.control_params),
                " ".join(doc.see_also),
                " ".join(doc.predecessors),
                " ".join(doc.successors),
                " ".join(doc.alternatives),
                json.dumps(doc.extras, ensure_ascii=False),
                source_id,
            ),
        )
        conn.execute("DELETE FROM operator_params WHERE operator = ?", (doc.name,))
        conn.executemany(
            "INSERT INTO operator_params("
            " operator, position, name, kind, type_name, description,"
            " default_value, suggested, value_range) VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (
                    doc.name,
                    index,
                    param.name,
                    param.kind,
                    param.type_name,
                    param.description,
                    param.default,
                    param.suggested,
                    param.value_range,
                )
                for index, param in enumerate(doc.parameters)
            ],
        )
        params = [param.name for param in doc.parameters]
        conn.execute("DELETE FROM operator_fts WHERE operator_name = ?", (doc.name,))
        conn.execute(
            "INSERT INTO operator_fts(operator_name, name, one_liner, signature, keywords)"
            " VALUES (?,?,?,?,?)",
            (
                doc.name,
                doc.name,
                doc.one_liner,
                doc.signature or "",
                _operator_keywords(doc.name, doc.one_liner, params),
            ),
        )
        stats.operators += 1
        stats.parsed += 1


def _parse_examples_index(index_path: Path) -> list[dict[str, str]]:
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(index_path.read_bytes())
    except (ET.ParseError, OSError) as exc:
        raise BuildError(f"无法解析示例索引 {index_path}: {exc}") from exc
    entries: list[dict[str, str]] = []
    for element in root.findall("example"):
        entry = {
            "name": (element.findtext("name") or "").strip(),
            "desc": (element.findtext("desc") or "").strip(),
            "path": (element.findtext("path") or "").strip(),
            "industry": (element.findtext("industry") or "").strip(),
            "applarea": (element.findtext("applarea") or "").strip(),
            "method": (element.findtext("method") or "").strip(),
            "newinversion": (element.findtext("newinversion") or "").strip(),
        }
        entry["operators"] = " ".join(
            (op.text or "").strip() for op in element.findall("operator") if op.text
        )
        if entry["name"]:
            entries.append(entry)
    return entries


def _reuse_example(conn: sqlite3.Connection, example_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM old.examples WHERE id = ?", (example_id,)).fetchone()
    if row is None:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO examples SELECT * FROM old.examples WHERE id = ?",
        (example_id,),
    )
    conn.execute(
        "INSERT INTO example_operators SELECT * FROM old.example_operators"
        " WHERE example_id = ?",
        (example_id,),
    )
    conn.execute(
        "INSERT INTO example_fts(example_id, title, description, keywords)"
        " SELECT example_id, title, description, keywords FROM old.example_fts"
        " WHERE example_id = ?",
        (example_id,),
    )
    return True


def _index_examples(
    conn: sqlite3.Connection, layout: ResourceLayout, stats: BuildStats, previous: bool
) -> None:
    examples_dir = layout.examples_dir
    if examples_dir is None:
        return
    index_path = layout.root / "help" / _EXAMPLE_INDEX_FILES[0]
    if not index_path.is_file():
        return
    version = str(layout.version)
    index_data = index_path.read_bytes()
    _source_id(conn, "example_index", index_path, version, index_data)

    for entry in _parse_examples_index(index_path):
        rel_path = (Path(entry["path"]) / entry["name"]).as_posix()
        abs_path = examples_dir / rel_path
        example_id = Path(entry["name"]).stem
        if (
            previous
            and abs_path.is_file()
            and _reusable_source(conn, "example", abs_path, _sha256(abs_path.read_bytes()))
            is not None
            and _reuse_example(conn, example_id)
        ):
            stats.examples += 1
            stats.reused += 1
            continue
        operators = entry["operators"].split()
        summary = entry["desc"]
        halcon_version: str | None = None
        digest: str | None = None
        mtime: float | None = None
        line_count = 0
        if abs_path.is_file():
            data = abs_path.read_bytes()
            digest = _sha256(data)
            mtime = abs_path.stat().st_mtime
            source_id = _source_id(conn, "example", abs_path, version, data)
            try:
                parsed = read_hdevelop(abs_path)
                halcon_version = parsed.halcon_version
                operators = list(dict.fromkeys([*operators, *parsed.operators()]))
                # 官方索引里的 desc 是权威描述；文件内首个注释常是章节标题
                # （如 "Initialize the program"），只在 desc 缺失时兜底使用。
                if not summary:
                    summary = parsed.comment_summary()
                line_count = len(parsed.lines)
            except HDevelopParseError as exc:
                stats.failed.append(f"{rel_path}: {exc}")
                source_id = _source_id(conn, "example", abs_path, version, data)
        else:
            source_id = None
            stats.failed.append(f"{rel_path}: 索引条目指向的示例文件缺失")

        conn.execute(
            "INSERT OR REPLACE INTO examples("
            " id, title, description, summary, rel_path, abs_path, category, operators,"
            " industry, applarea, method, new_in_version, halcon_version, sha256, mtime,"
            " line_count, source_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                example_id,
                Path(entry["name"]).name,
                entry["desc"],
                summary,
                rel_path,
                str(abs_path),
                entry["path"].rstrip("/").replace("hdevelop/", "", 1),
                " ".join(operators),
                entry["industry"],
                entry["applarea"],
                entry["method"],
                entry["newinversion"],
                halcon_version,
                digest,
                mtime,
                line_count,
                source_id,
            ),
        )
        conn.execute("DELETE FROM example_operators WHERE example_id = ?", (example_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO example_operators(example_id, operator) VALUES (?, ?)",
            [(example_id, op) for op in operators],
        )
        conn.execute("DELETE FROM example_fts WHERE example_id = ?", (example_id,))
        keywords = " ".join(
            [
                entry["name"].replace("_", " "),
                entry["industry"].replace(".", " "),
                entry["applarea"].replace(".", " "),
                entry["method"].replace(".", " "),
                " ".join(operators),
            ]
        )
        conn.execute(
            "INSERT INTO example_fts(example_id, title, description, keywords)"
            " VALUES (?,?,?,?)",
            (example_id, Path(entry["name"]).name, summary, keywords),
        )
        stats.examples += 1
        stats.parsed += 1


def _index_procedures(
    conn: sqlite3.Connection, layout: ResourceLayout, stats: BuildStats
) -> None:
    """索引官方 procedure 库（M13）。缺失不报错，只是诊断能力降级。

    与算子索引完全分开：这些名字**不是**算子，任何签名都只来自库文件的
    ``<interface>``，用于把 ``get_operator`` 的 unavailable 说清楚。

    主键是 ``(name, rel_path)``：24.11 实测 444 个 occurrence 只有 432 个不同名字，
    同名定义分散在不同库文件里且参数表可能不同。按 name 唯一会静默丢定义，
    查询就会给出误导性的唯一 call_form，因此每个 occurrence 都保留一行。
    """
    root = layout.procedures_dir
    if root is None:
        return
    version = str(layout.version)
    occurrences: dict[str, int] = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in PROCEDURE_SUFFIXES or not path.is_file():
            continue
        # 读文件与解析都要能降级：procedure 索引只是诊断能力，单个文件被占用
        # 或权限不足不能把整次 index update 拖垮（与「缺失不报错」同一语义）。
        try:
            data = path.read_bytes()
            source_id = _source_id(conn, "procedure", path, version, data)
            docs = parse_procedure_file(path, root=root)
        except (ProcedureParseError, OSError) as exc:
            stats.failed.append(f"{path.name}: {exc}")
            continue
        for doc in docs:
            conn.execute(
                "INSERT OR REPLACE INTO procedures("
                " name, library, official_library, rel_path, abs_path, signature,"
                " summary, halcon_version, source_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    doc.name.lower(),
                    doc.library,
                    doc.official_library,
                    doc.rel_path,
                    str(path),
                    doc.signature(),
                    doc.summary,
                    doc.halcon_version or version,
                    source_id,
                ),
            )
            stats.procedures += 1
            stats.procedure_names.add(doc.name.lower())
            occurrences[doc.name.lower()] = occurrences.get(doc.name.lower(), 0) + 1
    stats.procedure_name_collisions = sum(1 for count in occurrences.values() if count > 1)


def _index_batching(conn: sqlite3.Connection, source_dir: Path | None, stats: BuildStats) -> None:
    """导入策编批处理知识（Issue #18）。

    三件事必须同时成立，否则整次构建失败（旧索引不受影响）：

    1. 记录合法（字段、受控词表、MVTec 官方来源）；
    2. 关联得上已解析的官方算子 —— 策编知识以算子名为键，名字对不上说明
       策编源与本机安装版本/拼写不一致，静默丢弃等于假装有这项知识；
    3. 内容指纹覆盖面：JSONL 作为 ``sources`` 的一行登记，因此只改策编数据也会
       得到不同的 ``content_sha`` 并发布新版本。

    ``source_dir`` 为 ``None`` 或目录不存在表示本次安装没有策编源：这是合法的
    降级（`get_operator` 照常给签名，只是不带 batching），不是错误。
    """
    if source_dir is None or not Path(source_dir).is_dir():
        return
    try:
        records = load_batching(Path(source_dir))
    except BatchingError as exc:
        raise BuildError(f"策编批处理知识导入失败: {exc}") from exc
    if not records:
        return
    mismatched = [
        record.operator
        for record in records
        if not version_compatible(record.halcon_version, stats.version)
    ]
    if mismatched:
        raise BuildError(
            f"策编批处理知识的 HALCON 版本与本机安装 {stats.version} 不兼容: "
            + ", ".join(mismatched[:10])
            + f"（共 {len(mismatched)} 个）。不得用其他版本的批处理语义顶替。"
        )
    # 增量构建会把旧库的 sources 整体带过来（见 build_index 的 INSERT SELECT），
    # 而策编源目录可以在研究/集成时指向别处。若不清理，历史路径会永久留在
    # sources 里并被 `_content_fingerprint` 计入，导致「源内容相同却算出不同指纹」
    # 的抖动。这里先删掉旧的策编类来源行，指纹只反映**当前**这一次的策编源。
    conn.execute("DELETE FROM sources WHERE kind IN ('batching', 'batching_manifest')")
    for path in sorted(Path(source_dir).rglob("*.jsonl")):
        data = path.read_bytes()
        _source_id(conn, "batching", path, str(stats.version), data)
    manifest = Path(source_dir) / "halcon-24.11.manifest.json"
    if manifest.is_file():
        # 清单本身也参与指纹：改分片范围（而非条目）也必须算内容变化。
        _source_id(conn, "batching_manifest", manifest, str(stats.version), manifest.read_bytes())
    known = {row[0] for row in conn.execute("SELECT name FROM operators")}
    for record in records:
        if record.operator not in known:
            # 策编源有、本机官方索引没有：多半是本机安装缺该模块或策编名拼错。
            # 不能写进库（会给出本机不存在的算子知识），也不能静默丢掉——
            # 计入 stats 并在 `index update` / 安装自检里逐条报告。
            stats.batching_unmatched.append(record.operator)
            continue
        conn.execute(
            "INSERT OR REPLACE INTO operator_batching(operator, halcon_version, payload, source_id)"
            " VALUES (?,?,?,NULL)",
            (
                record.operator,
                record.halcon_version,
                json.dumps(record.stored_payload(), ensure_ascii=False, sort_keys=True),
            ),
        )
        stats.batching += 1


def _resolve_html_guide(halcon_root: Path, rel: str) -> Path | None:
    """指南索引里的 HTML 路径相对仓库的 ``doc/html/reference/operators``。"""
    candidate = halcon_root / "doc" / "html" / "reference" / "operators" / rel
    return candidate if candidate.is_file() else None


def _index_guides(
    conn: sqlite3.Connection, layout: ResourceLayout, stats: BuildStats
) -> None:
    import xml.etree.ElementTree as ET

    version = str(layout.version)
    for index_name in _MANUAL_INDEX_FILES:
        index_path = layout.root / "help" / index_name
        if not index_path.is_file():
            continue
        try:
            root = ET.fromstring(index_path.read_bytes())
        except (ET.ParseError, OSError) as exc:
            stats.failed.append(f"{index_name}: {exc}")
            continue
        _source_id(conn, "manual_index", index_path, version, index_path.read_bytes())
        for topic_index, topic in enumerate(root.findall("topic")):
            topic_id = topic.get("id") or f"topic{topic_index}"
            topic_name = topic.get("name") or topic_id
            for entry_index, entry in enumerate(topic.findall("entry")):
                rel = (entry.findtext("path") or "").strip()
                if not rel:
                    continue
                fmt = (entry.findtext("format") or "").strip() or Path(rel).suffix[1:]
                manual = (entry.findtext("manual") or "").strip()
                page_text = (entry.findtext("page") or "").strip()
                desc = (entry.findtext("desc") or "").strip()
                guide_key = f"{topic_id}#{entry_index}"
                abs_path: Path | None = None
                if fmt.upper() == "PDF":
                    candidate = layout.root / rel
                    if candidate.is_file():
                        abs_path = candidate
                    else:
                        abs_path = layout.root / "doc" / "pdf" / "solution_guide" / Path(rel).name
                        abs_path = abs_path if abs_path.is_file() else None
                elif fmt.upper() == "HTML":
                    abs_path = _resolve_html_guide(layout.root, rel)
                conn.execute(
                    "INSERT OR REPLACE INTO guides("
                    " id, topic_id, topic_name, manual, format, rel_path, abs_path, url,"
                    " page, description, halcon_version, source_id)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        guide_key,
                        topic_id,
                        topic_name,
                        manual,
                        fmt.upper(),
                        rel,
                        str(abs_path) if abs_path else None,
                        None,
                        int(page_text) if page_text.isdigit() else None,
                        desc,
                        version,
                        None,
                    ),
                )
                conn.execute("DELETE FROM guide_fts WHERE guide_key = ?", (guide_key,))
                keywords = " ".join(
                    [topic_name, manual, rel, desc, topic_id.replace("_", " ")]
                )
                conn.execute(
                    "INSERT INTO guide_fts(guide_key, topic, manual, description, keywords)"
                    " VALUES (?,?,?,?,?)",
                    (guide_key, topic_name, manual, desc, keywords),
                )
                stats.guides += 1


def build_index(
    layout: ResourceLayout,
    db_path: Path,
    *,
    keep_versions: int | None = None,
    batching_root: Path | None = None,
) -> BuildStats:
    """在临时库中构建索引，校验后发布为新版本并切换指针。

    ``db_path`` 是**索引入口**（``<home>/data/knowledge.db``），不是实际数据
    文件：M4 起索引按版本存放于 ``<data>/versions/``，由 ``current.json`` 指针
    指向当前生效版本。这样更新时正在查询的客户端仍持有旧版本文件，不会被
    Windows 的文件占用规则打断（见 :mod:`halcon_mcp.knowledge.publish`）。

    ``batching_root`` 是**策编批处理知识源根**（``<root>/knowledge/batching``，
    Issue #18）。``None`` 表示本次构建不导入策编知识——CLI `index update` 与
    `setup` 会显式传入 :func:`~halcon_mcp.knowledge.batching.default_batching_root`；
    测试用的合成树因此不受仓库策编源影响。

    增量策略：若指针指向的旧库存在且 HALCON 版本相同，未变化的源文件（sha256
    相同）直接复制旧行，不重新解析；变化的文件重解析。无论是否增量，最终都
    产出完整新库，因此重复执行结果一致（幂等：同内容不会产生第二个版本）。
    """
    started = time.time()
    db_path = Path(db_path)
    data_dir = db_path.parent
    data_dir.mkdir(parents=True, exist_ok=True)
    # 上次异常退出留下的 .build-*/.tmp-* 先清；删不掉（仍被占用）的记录下来报告。
    stats = BuildStats(version=str(layout.version))
    stats.stale_temp_files = [
        path.name for path in publish.cleanup_stale_temp_files(data_dir)
    ]
    temp_path = data_dir / f".build-{os.getpid()}-{time.time_ns()}.db"
    previous_db: Path | None = None
    with contextlib.suppress(Exception):
        previous_db = publish.resolve_db_path(db_path)
    previous = previous_db is not None and _previous_state(previous_db, layout)
    conn = sqlite3.connect(temp_path)
    conn.row_factory = sqlite3.Row
    try:
        if previous and previous_db is not None:
            # ATTACH 的 URI 形式在本机 sqlite 上被拒绝（SQLITE_USE_URI 未开），
            # 只能传普通路径；旧库只参与 SELECT，不会产生写入或旁路文件。
            conn.execute("ATTACH DATABASE ? AS old", (str(previous_db.resolve()),))
        create_schema(conn)
        if previous:
            # sources 必须先整体带过来：复用路径不会为未变化的文件重新登记，
            # 少了这一步，新库的 sources 只剩变化项，下一次增量就会退化成全量重解析。
            conn.execute("INSERT INTO sources SELECT * FROM old.sources")
        _index_operators(conn, layout, stats, previous)
        # 增量复用不会走逐参数插入路径，统一按库内实际行数统计。
        stats.params = int(
            conn.execute("SELECT count(*) FROM operator_params").fetchone()[0]
        )
        _index_examples(conn, layout, stats, previous)
        _index_guides(conn, layout, stats)
        _index_procedures(conn, layout, stats)
        # 策编批处理知识：与官方算子按名字关联，放在算子建好之后。
        _index_batching(conn, Path(batching_root) if batching_root is not None else None, stats)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('halcon_version', ?)",
            (str(layout.version),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('halcon_root', ?)",
            (str(layout.root),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('examples_root', ?)",
            (str(layout.examples_dir) if layout.examples_dir else "",),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('built_at', ?)", (_now(),)
        )
        if stats.operators == 0:
            # 没有算子索引就没有 v1 的核心能力。仍写出「成功」会让脚本化流程误判。
            if layout.operators_dir is None:
                detail = "安装根缺少 doc/html/reference/operators"
            else:
                detail = "目录存在但没有任何可解析的 HDevelop 算子页"
            raise BuildError(
                f"索引中没有任何算子（{detail}）。请确认 --halcon-root 指向完整的 "
                "HALCON 24.11 安装；需要示例/指南以外的能力时先补齐官方文档。"
            )
        conn.commit()
        check = conn.execute("PRAGMA integrity_check").fetchone()
        content_sha = _content_fingerprint(
            conn,
            {
                "operators": stats.operators,
                "examples": stats.examples,
                "guides": stats.guides,
                "procedures": stats.procedures,
            },
        )
    except BaseException:
        # 建库中途失败（解析异常、磁盘错误…）也要清掉临时库，否则数据目录会
        # 残留 .build* 文件；旧库此时仍未被触碰。
        # Windows 上无法删除仍被打开的 SQLite 文件，必须先关闭连接再删
        # （sqlite3 的 close() 可重复调用，finally 里那次是安全的空操作）。
        conn.close()
        _discard_temp(temp_path)
        raise
    finally:
        conn.close()
    if not check or check[0] != "ok":
        _discard_temp(temp_path)
        raise BuildError(f"新索引完整性检查失败: {check[0] if check else 'unknown'}")

    # 发布：新库先落到 versions/（纯新增），再原子切换指针。旧版本文件仍被
    # 只读客户端打开着也不会影响这一步——详见 publish 模块的说明。
    counts = {
        "operators": stats.operators,
        "examples": stats.examples,
        "guides": stats.guides,
        "procedures": stats.procedures,
    }
    try:
        published = publish.publish_version(
            temp_path,
            data_dir,
            schema_version=SCHEMA_VERSION,
            halcon_version=str(layout.version),
            built_at=_now(),
            counts=counts,
            content_sha=content_sha,
            keep=(
                keep_versions
                if keep_versions is not None and keep_versions > 0
                else publish.DEFAULT_KEEP_VERSIONS
            ),
        )
    except publish.PublishError as exc:
        _discard_temp(temp_path)
        raise BuildError(str(exc)) from exc
    stats.elapsed = time.time() - started
    stats.db_bytes = published.size
    stats.db_file = str(published.db_path)
    stats.sha256 = published.sha256
    stats.published = True
    stats.new_version = published.new_version
    stats.removed_versions = [path.name for path in published.removed_versions]
    stats.skipped_versions = [path.name for path in published.skipped_versions]
    # stale_leftovers 是「找到但删不掉」的残渣（能删的不会出现在这里）。
    stats.stale_temp_files = [
        *stats.stale_temp_files,
        *(path.name for path in published.stale_leftovers),
    ]
    return stats


def _discard_temp(temp_path: Path) -> None:
    """尽力删除临时库；删除失败不能掩盖原本的错误。"""
    with contextlib.suppress(OSError):
        temp_path.unlink()


def _content_fingerprint(conn: sqlite3.Connection, counts: dict[str, int]) -> str:
    """内容指纹：HALCON 版本 + 各类计数 + 源文件 (kind, path, sha256) 摘要。

    用于「重复更新不产生新版本」的幂等判定。**不含 built_at/mtime**，否则每次
    运行都会得出不同指纹，幂等就失效了。
    """
    digest = hashlib.sha256()
    row = conn.execute("SELECT value FROM meta WHERE key = 'halcon_version'").fetchone()
    digest.update(str(row["value"] if row else "").encode("utf-8"))
    digest.update(repr(sorted(counts.items())).encode("utf-8"))
    for source in conn.execute(
        "SELECT kind, path, sha256 FROM sources ORDER BY kind, path"
    ):
        digest.update(f"{source['kind']}\0{source['path']}\0{source['sha256']}\n".encode())
    return digest.hexdigest()
