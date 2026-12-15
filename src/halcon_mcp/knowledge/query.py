"""只读查询层：FTS5 检索、精确算子查询、示例与指南元数据。

安全与可靠性约束：
- 连接一律只读（``mode=ro``），不写共享索引目录；
- 所有 FTS 查询都对用户输入做**引号化**处理，避免 FTS5 语法注入与 MATCH 报错；
- 分页稳定：按固定 ``ORDER BY`` 排序并限制 ``limit`` 上限；
- 查不到就返回空结果，绝不猜测签名。
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from halcon_mcp.knowledge.schema import (
    OPERATOR_CONTENT_REVISION,
    KnowledgeError,
    connect_readonly,
    validate_schema,
)

MAX_LIMIT = 30
DEFAULT_LIMIT = 10

_OP_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_ASCII_TOKEN = re.compile(r"[a-z0-9_]+", re.IGNORECASE | re.ASCII)
MAX_QUERY_TERMS = 32


def read_knowledge_version(db_path: Path) -> str:
    """按实际 DB 路径与修改时间缓存已验证的索引版本。"""
    from halcon_mcp.knowledge.publish import resolve_db_path

    resolved = resolve_db_path(db_path).resolve()
    stat = resolved.stat()
    return _cached_knowledge_version(str(resolved), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=32)
def _cached_knowledge_version(path: str, mtime_ns: int, size: int) -> str:
    knowledge = KnowledgeBase(Path(path))
    try:
        validate_schema(knowledge.open())
        version = knowledge.halcon_version
        if not version:
            raise KnowledgeError("知识索引缺少 halcon_version 元数据。")
        return version
    finally:
        knowledge.close()

# 中文技术词 → 官方英文术语。人工维护的小表（docs/acceptance.md 验收项 6）：
# FTS5 的 unicode61 不会做中文分词，也不做语义映射，必须有这一层。
CN_TERMS: dict[str, tuple[str, ...]] = {
    "阈值": ("threshold", "bin_threshold", "dyn_threshold"),
    "分割": ("segmentation", "threshold", "regiongrowing", "watersheds"),
    "边缘": ("edges", "edges_sub_pix", "edge"),
    "亚像素": ("sub_pix", "subpixel"),
    "轮廓": ("contour", "xld", "gen_contour"),
    "区域": ("region", "connection", "select_shape"),
    "形状": ("shape", "select_shape", "shape_trans"),
    "模板匹配": ("matching", "find_shape_model", "create_shape_model"),
    "匹配": ("matching", "match"),
    "标定": ("calibration", "calibrate_cameras", "camera_calibration"),
    "相机标定": ("camera_calibration", "calibrate_cameras"),
    "测量": ("measure", "measure_pos", "metrology"),
    "一维测量": ("measure", "measure_pos", "1d_measuring"),
    "二维测量": ("metrology", "2d_metrology"),
    "形态学": ("morphology", "opening", "closing", "erosion1", "dilation1"),
    "腐蚀": ("erosion", "erosion1"),
    "膨胀": ("dilation", "dilation1"),
    "开运算": ("opening",),
    "闭运算": ("closing",),
    "滤波": ("filter", "gauss_filter", "mean_image", "median_image"),
    "平滑": ("smooth", "gauss_filter", "mean_image"),
    "图像": ("image", "read_image"),
    "读取图像": ("read_image",),
    "灰度": ("gray", "rgb1_to_gray", "min_max_gray"),
    "彩色": ("color", "rgb", "decompose3"),
    "二值化": ("threshold", "bin_threshold", "binary_threshold"),
    "连通域": ("connection", "connected", "regions"),
    "特征": ("features", "region_features"),
    "面积": ("area", "area_center"),
    "中心": ("center", "area_center"),
    "仿射变换": ("affine", "affine_trans_image", "vector_to_hom_mat2d"),
    "变换": ("transform", "affine_trans_image"),
    "深度学习": ("deep", "dl_", "deep_learning"),
    "分类": ("classification", "classify", "create_class"),
    "条码": ("bar_code", "barcode", "find_bar_code"),
    "二维码": ("data_code", "data_code_2d", "find_data_code_2d"),
    "光学字符识别": ("ocr", "read_ocr"),
    "字符识别": ("ocr", "read_ocr"),
    "三维": ("3d", "xyz", "surface"),
    "点云": ("point_cloud", "xyz"),
    "立体视觉": ("stereo", "binocular_disparity"),
    "手眼标定": ("hand_eye", "calibrate_hand_eye"),
    # 实测基线 24.11.1.0 的 index_manuals_en.xml 中的官方主题：rectification、
    # 2D projective transformation、circle、mosaicking、surface inspection。
    "图像拉直": ("rectification", "rectify"),
    "透视矫正": ("projective transformation", "rectification"),
    "透视校正": ("projective transformation", "rectification"),
    "圆形标记点": ("circle", "metrology"),
    "圆形定位": ("circle", "metrology"),
    "圆形": ("circle", "ellipse"),
    "mark点": ("circle", "metrology"),
    "mark 点": ("circle", "metrology"),
    "图像配准": ("mosaicking", "transformation"),
    "配准": ("mosaicking", "transformation"),
    "图像拼接": ("mosaicking",),
    "缺陷检测": ("surface inspection", "texture inspection"),
    "缺陷分析": ("surface inspection", "texture inspection"),
    "表面缺陷": ("surface inspection", "texture inspection"),
}

# 中文查询若在映射表里没有命中，直接把这些词也塞进 FTS 只会把结果变成噪音，
# 因此只保留 ASCII 词元 + 中英映射结果。


def _quote(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _query_terms(text: str) -> tuple[list[str], list[str], list[str]]:
    """按最长登记短语消费文本，分别保留原词、可信首义及其他扩展。"""
    lowered = re.sub(r"\s+", " ", text.lower())
    phrases = sorted(CN_TERMS, key=lambda phrase: (-len(phrase), phrase))
    matched: list[str] = []
    remaining: list[str] = []
    position = 0
    while position < len(lowered):
        phrase = next(
            (
                p for p in phrases
                if lowered.startswith(p, position)
                and not (
                    p[0].isascii()
                    and position > 0
                    and _ASCII_TOKEN.fullmatch(lowered[position - 1])
                )
            ),
            None,
        )
        if phrase is None:
            remaining.append(lowered[position])
            position += 1
        else:
            matched.append(phrase)
            remaining.append(" ")
            position += len(phrase)
    # 场景专业词已命中时，通用词只会稀释相关度；单独查询仍可用。
    generic = {"图像", "区域", "特征", "中心", "形状", "变换", "灰度"}
    if any(p not in generic for p in matched):
        matched = [p for p in matched if p not in generic]
    original = list(dict.fromkeys(_ASCII_TOKEN.findall("".join(remaining))))[:MAX_QUERY_TERMS]
    budget = MAX_QUERY_TERMS - len(original)
    preferred = list(dict.fromkeys(CN_TERMS[p][0] for p in matched))[:budget]
    expanded = list(dict.fromkeys([*preferred, *(term for p in matched for term in CN_TERMS[p])]))[:budget]
    return original, preferred, expanded


def build_match_query(text: str) -> str:
    """将原始专业词及有界映射转成安全的 FTS5 OR 表达式。"""
    original, preferred, expanded = _query_terms(text)
    terms = list(dict.fromkeys([*original, *preferred, *expanded]))[:MAX_QUERY_TERMS]
    return " OR ".join(_quote(term) for term in terms)


def expand_terms(text: str) -> tuple[list[str], list[str]]:
    """返回有界的 (保留 ASCII 词元, 中文映射英文词)。"""
    original, preferred, expanded = _query_terms(text)
    mapped = list(dict.fromkeys([*preferred, *expanded]))[: MAX_QUERY_TERMS - len(original)]
    return original, mapped


@dataclass(frozen=True)
class SearchHit:
    id: str
    kind: str
    title: str
    summary: str
    source: str
    version: str | None
    score: float


class KnowledgeBase:
    """只读知识库句柄。

    sqlite3 连接不能跨线程使用，而 MCP SDK 会把同步工具放到工作线程执行。
    因此这里按线程缓存连接（``threading.local``），每个线程各持一个只读连接；
    meta 只在首次读取时取一次，之后跨线程共享。
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._local = threading.local()
        self._meta: dict[str, str] | None = None
        self._meta_lock = threading.Lock()

    def open(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect_readonly(self.db_path)
            self._local.conn = conn
        return conn

    def _load_meta(self) -> dict[str, str]:
        with self._meta_lock:
            if self._meta is None:
                try:
                    rows = self.open().execute("SELECT key, value FROM meta").fetchall()
                except sqlite3.Error as exc:
                    # 打开后库被替换/损坏时也要走结构化降级，不能让 DatabaseError
                    # 穿透成堆栈（工具层只捕获 KnowledgeError）。
                    raise KnowledgeError(f"读取索引元数据失败: {exc}") from exc
                self._meta = {row["key"]: row["value"] for row in rows}
            return self._meta

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    @property
    def halcon_version(self) -> str:
        return self._load_meta().get("halcon_version", "")

    @property
    def built_at(self) -> str:
        return self._load_meta().get("built_at", "")

    @property
    def operator_migration(self) -> dict[str, str]:
        revision = self._load_meta().get("operator_content_revision", "")
        return {
            "state": "current" if revision == OPERATOR_CONTENT_REVISION else "refresh_required",
            "current_revision": revision or "missing",
            "target_revision": OPERATOR_CONTENT_REVISION,
        }

    def _rows(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        try:
            return list(self.open().execute(sql, params).fetchall())
        except sqlite3.Error as exc:
            raise KnowledgeError(f"查询失败: {exc}") from exc

    # ---- 检索 ----

    def search(
        self,
        query: str,
        *,
        kind: str = "all",
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> tuple[list[SearchHit], int]:
        """按类别检索。``kind="all"`` 时按 operator→example→guide 顺序合并，
        再对合并序列做统一的 offset/limit 切片，保证分页可复现。"""
        match = build_match_query(query)
        if not match:
            return [], 0
        limit = max(1, min(limit, MAX_LIMIT))
        offset = max(0, offset)
        if kind == "operator":
            hits, total = self._search_operators(match, limit, offset)
            return hits, total
        if kind == "example":
            hits, total = self._search_examples(match, limit, offset)
            return hits, total
        if kind == "guide":
            hits, total = self._search_guides(match, limit, offset, query=query)
            return hits, total
        if kind != "all":
            raise KnowledgeError(f"未知的检索类别: {kind}")

        # 合并检索：每类各取 offset+limit 条，拼成一个确定性序列后再切片。
        want = offset + limit
        operators, op_total = self._search_operators(match, want, 0)
        examples, ex_total = self._search_examples(match, want, 0)
        guides, gd_total = self._search_guides(match, want, 0, query=query)
        merged = [*operators, *examples, *guides]
        return merged[offset : offset + limit], op_total + ex_total + gd_total

    def _search_operators(
        self, match: str, limit: int, offset: int
    ) -> tuple[list[SearchHit], int]:
        total = self._rows(
            "SELECT count(*) AS c FROM operator_fts WHERE operator_fts MATCH ?", (match,)
        )[0]["c"]
        rows = self._rows(
            "SELECT f.operator_name AS name, o.one_liner, o.signature, o.version,"
            " o.help_path, bm25(operator_fts) AS score"
            " FROM operator_fts f JOIN operators o ON o.name = f.operator_name"
            " WHERE operator_fts MATCH ?"
            " ORDER BY score, f.operator_name LIMIT ? OFFSET ?",
            (match, limit, offset),
        )
        return [
            SearchHit(
                id=row["name"],
                kind="operator",
                title=row["name"],
                summary=row["one_liner"] or row["signature"] or "",
                source=row["help_path"],
                version=row["version"],
                score=float(row["score"]),
            )
            for row in rows
        ], int(total)

    def _search_examples(
        self, match: str, limit: int, offset: int
    ) -> tuple[list[SearchHit], int]:
        total = self._rows(
            "SELECT count(*) AS c FROM example_fts WHERE example_fts MATCH ?", (match,)
        )[0]["c"]
        rows = self._rows(
            "SELECT f.example_id, e.title, e.summary, e.abs_path, e.halcon_version,"
            " bm25(example_fts) AS score"
            " FROM example_fts f JOIN examples e ON e.id = f.example_id"
            " WHERE example_fts MATCH ?"
            " ORDER BY score, f.example_id LIMIT ? OFFSET ?",
            (match, limit, offset),
        )
        return [
            SearchHit(
                id=row["example_id"],
                kind="example",
                title=row["title"],
                summary=row["summary"] or "",
                source=row["abs_path"],
                version=row["halcon_version"] or self.halcon_version,
                score=float(row["score"]),
            )
            for row in rows
        ], int(total)

    def _search_guides(
        self, match: str, limit: int, offset: int, *, query: str = ""
    ) -> tuple[list[SearchHit], int]:
        original, preferred, _ = _query_terms(query)
        ranking = ""
        ranking_params: list[object] = []
        if preferred:
            # 英文查询沿用原排序；混合查询先完整原词，再高置信映射，最后同义扩展。
            generic = {"image", "images", "region", "features", "center", "gray"}
            professional = [term for term in original if term not in generic]
            groups = ([professional] if professional else []) + [preferred]
            clauses = []
            for rank, terms in enumerate(groups):
                expression = " AND ".join(_quote(term) for term in terms)
                clauses.append(
                    "WHEN f.guide_key IN (SELECT guide_key FROM guide_fts "
                    f"WHERE guide_fts MATCH ?) THEN {rank} "
                )
                ranking_params.append(expression)
            ranking = "CASE " + "".join(clauses) + f"ELSE {len(groups)} END, "
        total = self._rows(
            "SELECT count(*) AS c FROM guide_fts WHERE guide_fts MATCH ?", (match,)
        )[0]["c"]
        rows = self._rows(
            "SELECT f.guide_key, g.topic_name, g.manual, g.rel_path, g.abs_path,"
            " g.halcon_version, bm25(guide_fts) AS score"
            " FROM guide_fts f JOIN guides g ON g.id = f.guide_key"
            " WHERE guide_fts MATCH ?"
            f" ORDER BY {ranking}score, f.guide_key LIMIT ? OFFSET ?",
            (match, *ranking_params, limit, offset),
        )
        return [
            SearchHit(
                id=row["guide_key"],
                kind="guide",
                title=row["topic_name"],
                summary=f"{row['manual']} — {row['rel_path']}".strip(" —"),
                source=row["abs_path"] or row["rel_path"],
                version=row["halcon_version"],
                score=float(row["score"]),
            )
            for row in rows
        ], int(total)

    # ---- 精确查询 ----

    def get_operator(self, name: str) -> dict[str, object] | None:
        normalized = name.strip().lower()
        if not _OP_NAME.match(normalized):
            return None
        rows = self._rows("SELECT * FROM operators WHERE name = ?", (normalized,))
        if not rows:
            return None
        row = rows[0]
        params = self._rows(
            "SELECT name, kind, type_name, description, default_value, suggested, value_range"
            " FROM operator_params WHERE operator = ? ORDER BY position",
            (normalized,),
        )
        return {
            "name": row["name"],
            "signature": row["signature"],
            "one_liner": row["one_liner"],
            "description": row["description"],
            "description_normalized": row["description_normalized"],
            "module": row["module"],
            "version": row["version"],
            "help_path": row["help_path"],
            "image_params": row["image_params"].split(),
            "control_params": row["control_params"].split(),
            "see_also": row["see_also"].split(),
            "predecessors": row["predecessors"].split(),
            "successors": row["successors"].split(),
            "alternatives": row["alternatives"].split(),
            "extras": row["extras"],
            "params": [dict(param) for param in params],
        }

    def procedures(self, name: str) -> list[dict[str, object]]:
        """按精确名查官方 procedure 库成员，返回**全部** occurrence。

        同一个名字可能出现在多个库文件里（实测基线 24.11.1.0 中有 12 个名字有 2 处定义，其中
        6 处参数表不同）。调用方必须看到全部候选再判断用哪一个，不能拿第一条
        当唯一答案。排序固定为 ``rel_path``，保证结果可复现。
        """
        normalized = name.strip().lower()
        if not _OP_NAME.match(normalized):
            return []
        try:
            rows = self._rows(
                "SELECT * FROM procedures WHERE name = ? ORDER BY rel_path", (normalized,)
            )
        except KnowledgeError:
            # 旧索引没有 procedures 表：这只是诊断能力降级，不能让 get_operator
            # 把「未收录」报成查询失败（表名不该出现在用户可见错误里）。
            return []
        return [
            {
                "name": row["name"],
                "kind": "procedure",
                # library 是安装目录名；official_library 是官方 <docu><library>。
                "library": row["library"],
                "official_library": row["official_library"],
                "rel_path": row["rel_path"],
                "source": row["abs_path"],
                "signature": row["signature"],
                "summary": row["summary"],
                "halcon_version": row["halcon_version"],
            }
            for row in rows
        ]

    def procedure(self, name: str) -> dict[str, object] | None:
        """只取一个 occurrence 的兼容入口；调用方应先看 :meth:`procedures`。

        名字恰好只有一个定义时返回该记录；有多个定义时返回 ``None``——返回
        任意一条都会让调用方误以为它是唯一答案。
        """
        found = self.procedures(name)
        return found[0] if len(found) == 1 else None

    def operator_names(self, names: list[str]) -> dict[str, dict[str, object] | None]:
        """批量精确查询：一次连接取多条，保持调用方给出的名称语义。

        单连接逐条 ``SELECT`` 就够：索引在本地且带主键，批量入口省的是
        **往返与上下文**，不必为此引入更复杂的 SQL。
        """
        return {name: self.get_operator(name) for name in names}

    def example(self, example_id: str) -> dict[str, object] | None:
        rows = self._rows("SELECT * FROM examples WHERE id = ?", (example_id.strip(),))
        return dict(rows[0]) if rows else None

    def examples_all(self) -> list[dict[str, object]]:
        """返回示例元数据，供算子过滤的源码回源校验使用。"""
        return [dict(row) for row in self._rows("SELECT * FROM examples ORDER BY id")]

    def examples_matching_all(
        self, query: str, *, operator: str | None = None
    ) -> list[dict[str, object]]:
        """不分页返回候选示例，严格过滤由工具层用源码确认。"""
        match = build_match_query(query)
        if not match and operator is None:
            return []
        if not match:
            return self.examples_all()
        if operator is None:
            rows = self._rows(
                "SELECT e.* FROM example_fts f JOIN examples e ON e.id = f.example_id "
                "WHERE example_fts MATCH ? ORDER BY bm25(example_fts), e.id",
                (match,),
            )
        else:
            rows = self._rows(
                "SELECT e.* FROM example_fts f JOIN examples e ON e.id = f.example_id "
                "JOIN example_operators eo ON eo.example_id = e.id "
                "WHERE example_fts MATCH ? AND eo.operator = ? "
                "ORDER BY bm25(example_fts), e.id",
                (match, operator.strip().lower()),
            )
        return [dict(row) for row in rows]

    def examples_for_operator(
        self, operator: str, *, limit: int = DEFAULT_LIMIT, offset: int = 0
    ) -> tuple[list[dict[str, object]], int]:
        operator = operator.strip().lower()
        total = self._rows(
            "SELECT count(*) AS c FROM example_operators WHERE operator = ?", (operator,)
        )[0]["c"]
        rows = self._rows(
            "SELECT e.* FROM examples e"
            " JOIN example_operators eo ON eo.example_id = e.id"
            " WHERE eo.operator = ? ORDER BY e.id LIMIT ? OFFSET ?",
            (operator, max(1, min(limit, MAX_LIMIT)), max(0, offset)),
        )
        return [dict(row) for row in rows], int(total)

    def examples_matching(
        self,
        query: str,
        *,
        operator: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> tuple[list[dict[str, object]], int]:
        """示例检索；``operator`` 非空时在同一查询里叠加算子过滤。

        两者同时给出必须**同时生效**：只按算子返回、静默忽略关键词会让调用方
        以为结果已经按关键词筛过。
        """
        match = build_match_query(query)
        if not match:
            if operator is not None:
                return self.examples_for_operator(operator, limit=limit, offset=offset)
            return [], 0
        limit = max(1, min(limit, MAX_LIMIT))
        offset = max(0, offset)
        if operator is None:
            hits, total = self._search_examples(match, limit, offset)
            found = [self.example(hit.id) for hit in hits]
            return [row for row in found if row is not None], total

        op = operator.strip().lower()
        total = self._rows(
            "SELECT count(*) AS c FROM example_fts f"
            " JOIN example_operators eo ON eo.example_id = f.example_id"
            " WHERE example_fts MATCH ? AND eo.operator = ?",
            (match, op),
        )[0]["c"]
        rows = self._rows(
            "SELECT e.* FROM example_fts f"
            " JOIN example_operators eo ON eo.example_id = f.example_id"
            " JOIN examples e ON e.id = f.example_id"
            " WHERE example_fts MATCH ? AND eo.operator = ?"
            " ORDER BY bm25(example_fts), f.example_id LIMIT ? OFFSET ?",
            (match, op, limit, offset),
        )
        return [dict(row) for row in rows], int(total)

    def guide(self, guide_key: str) -> dict[str, object] | None:
        rows = self._rows("SELECT * FROM guides WHERE id = ?", (guide_key.strip(),))
        return dict(rows[0]) if rows else None

    def guides_for_topic(
        self, topic: str, *, limit: int = DEFAULT_LIMIT, offset: int = 0
    ) -> tuple[list[dict[str, object]], int]:
        """按 topic_id / topic_name 精确匹配指南，返回 (当页行, 真实总数)。

        总数必须来自库内 count 而不是本页长度，否则调用方会把「翻页」误当成
        「只有这么多指南」。
        """
        name = topic.strip()
        total = self._rows(
            "SELECT count(*) AS c FROM guides WHERE topic_id = ? OR topic_name = ?",
            (name, name),
        )[0]["c"]
        rows = self._rows(
            "SELECT * FROM guides WHERE topic_id = ? OR topic_name = ?"
            " ORDER BY id LIMIT ? OFFSET ?",
            (name, name, max(1, min(limit, MAX_LIMIT)), max(0, offset)),
        )
        return [dict(row) for row in rows], int(total)

    def counts(self) -> dict[str, int]:
        # 走 _rows：损坏的库统一转成 KnowledgeError，调用方才能降级而不是崩栈。
        # procedures 缺失（旧索引）不拖垮算子/示例/指南计数：这里是只读诊断，
        # 报告 0 并附索引状态比整批失败更有用；启动期的 schema 校验已拦截旧库。
        procedures = self._count_optional("procedures")
        return {
            "operators": int(self._rows("SELECT count(*) AS c FROM operators")[0]["c"]),
            "examples": int(self._rows("SELECT count(*) AS c FROM examples")[0]["c"]),
            "guides": int(self._rows("SELECT count(*) AS c FROM guides")[0]["c"]),
            "procedures": procedures,
        }

    def _count_optional(self, table: str) -> int:
        try:
            return int(self._rows(f"SELECT count(*) AS c FROM {table}")[0]["c"])
        except KnowledgeError:
            return 0
