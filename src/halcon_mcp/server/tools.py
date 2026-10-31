"""七个 MCP 工具的实现（与协议注册分离，便于单元测试）。

所有工具返回 **JSON-able dict**，统一带：
- ``ok``：是否成功；
- ``halcon_version``、``index_built_at``：数据版本与索引时间；
- ``origin``：``local``（本机官方资料）；
- ``truncated`` / ``has_more`` / ``next_offset``：分页与截断；
- 失败时 ``error`` 为结构化原因（``code`` + ``message``），不返回无说明的空结果。

安全边界：
- 只接受内部索引 ID，绝不接受文件路径；
- 读取前经 :func:`halcon_mcp.security.paths.validate_child_path` 复核；
- 输入有长度上限，输出有字符/条数上限。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from halcon_mcp.config import AppConfig
from halcon_mcp.knowledge.query import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    KnowledgeBase,
    build_match_query,
)
from halcon_mcp.knowledge.schema import KnowledgeError
from halcon_mcp.readers import guides as guide_reader
from halcon_mcp.readers.hdevelop import HDevelopParseError, read_hdevelop
from halcon_mcp.security.paths import UnsafePathError, validate_child_path

MAX_QUERY_CHARS = 200
# M13：一次批量算子查询最多 10 个名称。上限来自复盘基线（一轮 32 次单查），
# 也是「单次请求别把整份算子表拉回来」的硬约束。
MAX_BATCH_NAMES = 10
MAX_EXAMPLE_LINES = 500
MAX_GUIDE_CHARS = guide_reader.MAX_MAX_CHARS
DEFAULT_GUIDE_CHARS = guide_reader.DEFAULT_MAX_CHARS
# 官方描述章节最长可达 30 万字符（get_data_code_2d_results），整段返回会压垮
# 客户端。这里按契约截断并显式披露，完整正文仍可按 help_path 打开原文。
MAX_OPERATOR_DESCRIPTION_CHARS = 4000

USAGE_GUIDE: dict[str, dict[str, str]] = {
    "overview": {
        "title": "HALCON Knowledge MCP 使用总览",
        "body": (
            "本服务提供 HALCON 24.11（HDevelop）的**本机官方资料**检索：算子签名、"
            "官方示例、官方指南。它不执行 HALCON 代码，也不做图像推理。\n\n"
            "可用工具：\n"
            "- search_knowledge：跨算子/示例/指南统一检索；\n"
            "- get_operator：按精确算子名取签名与参数；\n"
            "- search_examples：按关键词或算子找官方示例；\n"
            "- read_example：按示例 ID + 行号读取原始 HDevelop 片段；\n"
            "- get_guide_links：按主题找官方指南与章节/页码；\n"
            "- read_guide_section：读取指南章节或 PDF 页文本；\n"
            "- halcon_usage_guide：本说明（topic=generating 提供 .hdev XML 模板）。\n\n"
            "所有结果都带 halcon_version 与来源路径；查不到时返回 unavailable，"
            "不要凭记忆补全签名。\n"
            "需要交付**可运行**的 .hdev 时，先看 topic=generating：HALCON 24.11 的 "
            ".hdev 是 XML，不能把纯文本代码改名成 .hdev。"
        ),
    },
    "workflow": {
        "title": "推荐的查询流程",
        "body": (
            "1. 先列出**这次真正要用的**算子（通常 5–10 个），用 "
            "get_operator(batch=[...], detail=\"compact\") 一次核对签名与来源。\n"
            "   逐名称单查会把每次 3–7 KB 的 description/params 全部塞进上下文；"
            "compact 只返回 name/signature/one_liner/version/source。\n"
            "   批量上限 10 个名称；需要参数细节时再对那一个算子单独查 detail=\"full\"。\n"
            "2. 名称查不到时看返回的 kind：kind=\"procedure\" 说明它是官方 procedure"
            "库成员（如 disp_message、dev_update_off），按 call_form 调用并 import 对应"
            " .hdvp/.hdpl；kind=\"unknown\" 才按 next_steps 换关键词或用 "
            "search_knowledge(kind=\"operator\") 找正确名称。\n"
            "3. 方案涉及多个算子时，用 search_examples(operator=...) 找官方示例，"
            "再用 read_example 按行段读取真实代码。\n"
            "4. 涉及标定、匹配、测量、深度学习等流程时，用 get_guide_links 找到官方指南，"
            "必要时 read_guide_section 读取章节。\n"
            "5. 回答用户时附上 citation（本地路径或官方链接）与 halcon_version；"
            "compact 结果里的 source 就是可核验的官方帮助页路径。\n"
            "6. 不要声称已运行过这些代码——本服务从不执行 .hdev。\n"
            "7. 要落地脚本时先读 topic=generating：用 XML 模板或 `halcon-mcp hdev new` "
            "生成骨架，用 `hrun.exe -b -P` 确认能加载，再扩展算法。顺序上**先出可加载"
            "初稿再回头补细节**，不要先把整份文档读完。\n"
            "8. 编写多个对象的 HDevelop 操作时，优先考虑控制元组及原生批量算子，"
            "参考 `get_operator` 返回的批处理提示；若存在顺序依赖、逐对象分支或"
            "语义不等价，可使用 `for`。"
        ),
    },
    "version_policy": {
        "title": "版本与来源策略",
        "body": (
            "索引只来自本机安装的 HALCON 24.11.x 官方资源。若本机版本不是 24.11，"
            "服务会拒绝建索引，也不会拿其他版本的签名顶替。\n"
            "结果里的 version 来自该算子帮助页的标题（如 24.11.1.0）；"
            "缺失时退回安装版本并标注。在线 MVTec 链接仅作补充，离线时本地查询保持可用。"
        ),
    },
    "examples": {
        "title": "示例读取约定",
        "body": (
            "read_example 的 line 编号方案是 **procedure_body_flattened**："
            "把文件内所有 procedure 的 body 行按文档顺序展平后从 1 开始编号。"
            "它不等于 HDevelop 显示的行号，也不等于文件物理行号；引用时请一并说明。\n"
            "每次最多返回 500 行，超出的部分用 next_start_line 继续读取。\n\n"
            "**展开的代码行 ≠ 磁盘上的原始 XML 文件。** read_example 返回的是从 "
            "<l> / <c> 节点里取出的纯文本行，可以直接阅读和引用，但不能把这段纯文本"
            "改名保存成 .hdev —— HALCON 24.11 的 .hdev 是 XML 文档，纯文本会被拒绝"
            "加载（'The file is not a valid XML file'）。要生成可加载脚本，请用 "
            "halcon_usage_guide(topic=\"generating\") 里的模板或 `halcon-mcp hdev new`。"
        ),
    },
    "generating": {
        "title": "生成可加载的 .hdev（M7）",
        "body": (
            "HALCON 24.11 的 .hdev / .hdvp 是 **UTF-8 XML**，结构如下"
            "（本机 24.11.1.0 用 `hrun -b -P` 实测可加载，退出码 0）：\n\n"
            "<?xml version='1.0' encoding='utf-8'?>\n"
            '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
            '  <procedure name="main">\n'
            "    <interface />\n"
            "    <body>\n"
            "      <c>* 中文注释 &lt;x&gt; &amp; y</c>\n"
            "      <l>dev_update_off ()</l>\n"
            "      <l>dev_update_on ()</l>\n"
            "    </body>\n"
            '    <docu id="main">\n'
            "      <parameters />\n"
            "    </docu>\n"
            "  </procedure>\n"
            "</hdevelop>\n\n"
            "不要把纯文本 HDevelop 语句直接改名成 .hdev：HALCON 会报 "
            "'The file is not a valid XML file'。\n\n"
            "规则（逐条来自 HALCON 24.11 实测，违反即加载失败）：\n"
            "- 语句进 <l>，注释进 <c>；**非空注释的文本必须以 * 开头**，否则报 "
            "invalid program line；空/纯空白 <c> 实测可加载，无需补 *；\n"
            "- 一个 <l> 只放一条语句：单条语句折行 HALCON 可以加载，但两条语句塞进"
            "同一个 <l> 会报 invalid program line，生成器因此直接拒绝含换行的语句；\n"
            "- 文本按 XML 规则转义：& → &amp;，< → &lt;，> → &gt;；\n"
            "- 可执行入口是名为 main 的 procedure；.hdvp 是被 import 的库文件，"
            "**不能直接当脚本执行**（`hrun -b -P lib.hdvp` 必然失败）；\n"
            "- 同文件可以放多个 procedure（先 main，后其它），实测可加载；\n"
            "- 外部调用名取库文件**主文件名（stem）**，不是文件内的 procedure 名；"
            "因此 .hdvp 的文件名应与 procedure 名一致；\n"
            "- 只 `import` 不会解析库内语句（坏库也能 import 成功），"
            "**必须真实调用一次**才能暴露错误。\n\n"
            "批处理优先：处理多个对象时，先检查 get_operator 的 batching 提示；支持时优先使用控制元组或原生批量算子，存在顺序依赖、逐对象分支或语义差异时保留 for。详见 topic=workflow。\n\n"
            "生成方式（都不需要手写 XML）：\n"
            "  halcon-mcp hdev new out.hdev                  # 最小可加载脚本\n"
            "  halcon-mcp hdev new lib.hdvp --procedure lib  # procedure 骨架\n"
            "  halcon-mcp hdev new lib.hdvp --procedure lib --verify-driver\n"
            "                                     # 同时生成 lib_verify.hdev\n"
            "  Python: halcon_mcp.writers.hdevelop.render_program(...) /\n"
            "          render_verification_driver(...)\n\n"
            "**真实验证命令**（必须先跑，再改算法）：\n"
            '  hrun.exe -b -P "out.hdev"        # 退出码 0 = 严格加载通过\n'
            '  hrun.exe -b -P --dump=CoinCount "out.hdev"   # 需要变量值就加 --dump\n'
            "  # .hdvp 不能直接运行；用 --verify-driver 产出的 driver 验证：\n"
            '  hrun.exe -b -P "lib_verify.hdev"   # driver 内 import lib.hdvp 并调用 lib ()\n'
            "注意 `-d` 是短选项、需要紧跟变量名的方式与版本相关，建议直接用 "
            "--dump=<变量名>。\n\n"
            "**未真实运行不得称 PASS**：结构检查（halcon-mcp hdev check）只证明 XML "
            "与节点结构没问题，不证明算子调用合法、更不证明算法结果正确。"
            "没有 hrun 退出码 0 与变量输出，就如实说“未在 HALCON 运行过”。"
        ),
    },
}


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _base(kb: KnowledgeBase | None) -> dict[str, Any]:
    if kb is None:
        return {"ok": True, "halcon_version": "", "index_built_at": "", "origin": "local"}
    try:
        return {
            "ok": True,
            "halcon_version": kb.halcon_version,
            "index_built_at": kb.built_at,
            "origin": "local",
        }
    except KnowledgeError as exc:
        # 元数据读不出来时（库在运行中被替换/损坏）不能让异常穿透成堆栈：
        # 返回空版本并披露原因，工具层仍给出结构化结果。
        return {
            "ok": True,
            "halcon_version": "",
            "index_built_at": "",
            "origin": "local",
            "metadata_unavailable": str(exc),
        }


def _clamp_limit(limit: int | None, default: int = DEFAULT_LIMIT) -> int:
    if limit is None:
        return default
    return max(1, min(int(limit), MAX_LIMIT))


def _clamp_offset(offset: int | None) -> int:
    return max(0, int(offset or 0))


def _clean_query(query: str | None) -> str | None:
    if query is None:
        return None
    text = query.strip()
    if not text:
        return None
    return text[:MAX_QUERY_CHARS]


@dataclass
class ToolContext:
    """工具运行所需的环境快照。"""

    config: AppConfig
    kb: KnowledgeBase | None
    unavailable_reason: str | None = None

    def resources_roots(self) -> list[Path]:
        """允许读取的官方资源根：HALCON 安装根 + 示例根（通常是两个目录）。"""
        roots: list[Path] = []
        for candidate in (self.config.halcon_root, self.config.examples_root):
            if candidate is not None:
                roots.append(candidate)
        return roots


def _unavailable(ctx: ToolContext) -> dict[str, Any]:
    return _error(
        "unavailable",
        ctx.unavailable_reason or "知识库不可用：请先运行 `halcon-mcp index update`",
    )


def search_knowledge(
    ctx: ToolContext,
    query: str,
    kind: str = "all",
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(query)
    if text is None:
        return _error("invalid_argument", "query 不能为空")
    if kind not in ("all", "operator", "example", "guide"):
        return _error("invalid_argument", "kind 必须是 all/operator/example/guide")
    if ctx.kb is None:
        return _unavailable(ctx)
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        hits, total = ctx.kb.search(text, kind=kind, limit=limited, offset=start)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    results = [
        {
            "id": hit.id,
            "kind": hit.kind,
            "title": hit.title,
            "summary": hit.summary,
            "source": hit.source,
            "version": hit.version,
        }
        for hit in hits
    ]
    payload = _base(ctx.kb)
    payload.update(
        {
            "query": text,
            "kind": kind,
            "results": results,
            "total": total,
            "has_more": start + len(results) < total,
            "next_offset": start + len(results) if start + len(results) < total else None,
            "match_terms": build_match_query(text),
        }
    )
    if not results:
        payload["note"] = (
            "没有命中。可尝试英文官方术语（如 threshold、matching、calibration），"
            "或改用 search_examples(operator=...)。"
        )
    return payload


_OPERATOR_DETAILS = ("full", "compact")

# Issue #18 / ADR-0007：批处理知识的两种投影。
# compact 只给「要不要用批量」的判断依据与存在的官方案例；full 追加经官方文档
# 核验的输入/输出规则、并行与限制、出处。**缺字段就是没有该证据**——这里不做
# 默认值填充，也不输出 null/占位，故绝不能补一个空字符串进去。
_BATCHING_COMPACT_FIELDS = ("mode", "benefit", "example")
_BATCHING_FULL_FIELDS = (
    "mode",
    "benefit",
    "input_rule",
    "output_rule",
    "parallel",
    "limits",
    "example",
    "example_source",
    "source_url",
    "source_section",
    "halcon_version",
)


def _batching_view(operator: dict[str, Any], detail: str) -> dict[str, str] | None:
    """按 detail 投影``operator["batching"]``；没有策编知识时返回 ``None``。

    返回 ``None`` 而不是空 dict：调用方据此**完全不写** batching 键，避免客户端
    把「字段在但为空」读成「已核对且不支持批量」。
    """
    raw = operator.get("batching")
    if not isinstance(raw, dict):
        return None
    fields = _BATCHING_COMPACT_FIELDS if detail == "compact" else _BATCHING_FULL_FIELDS
    view: dict[str, str] = {}
    for key in fields:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            view[key] = value.strip()
    if not view.get("mode") or not view.get("benefit"):
        return None
    return view


def _with_batching(record: dict[str, Any], operator: dict[str, Any], detail: str) -> dict[str, Any]:
    """把批处理证据附加到记录上（有则加，无则不加）。"""
    view = _batching_view(operator, detail)
    if view is not None:
        record["batching"] = view
    return record


def _operator_fields(operator: dict[str, Any]) -> dict[str, Any]:
    """full 模式的算子树：去掉库内原始 batching，换成 full 投影。

    投影保证「没有证据的字段不出现」，而原始 payload 是存储形态（含版本等
    内部字段），直接透传会把存储细节漏成公开契约。
    """
    fields = {key: value for key, value in operator.items() if key != "batching"}
    return _with_batching(fields, operator, "full")

_UNKNOWN_NEXT_STEPS = (
    "用 search_knowledge(kind=\"operator\", query=...) 核对官方名称拼写。",
    "官方 procedure 库成员（如 disp_message、dev_update_off）不是算子，没有 Operator Reference 签名。",
    "确认本机 HALCON 24.11 安装包含 doc/html/reference/operators。",
)


def _compact_operator(name: str, operator: dict[str, Any]) -> dict[str, Any]:
    """精简记录：只保留「写代码要用的那一行」和可核验来源。

    Issue #18：有策编批处理知识时再附 compact 投影（mode/benefit/可选 example）；
    没有就一个 batching 键都不加。
    """
    record = {
        "name": str(operator.get("name") or name),
        "kind": "operator",
        "status": "ok",
        "signature": operator.get("signature"),
        "one_liner": operator.get("one_liner") or "",
        "version": operator.get("version"),
        "source": operator.get("help_path"),
    }
    return _with_batching(record, operator, "compact")


def _procedures_of(ctx: ToolContext, name: str) -> list[dict[str, Any]]:
    """查官方 procedure 的全部 occurrence；测试桩没有该方法时按未收录处理。

    ``KnowledgeError`` 在这里一律当作「没有 procedure 信息」：诊断路径失败不该
    把「未收录」升级成整次查询失败。
    """
    try:
        lookup = getattr(ctx.kb, "procedures", None)
        if lookup is not None:
            found = lookup(name)
            return [dict(row) for row in found] if isinstance(found, list) else []
        # 兼容只有单条接口的实现：它自己会拒绝有歧义的名字。
        single = getattr(ctx.kb, "procedure", None)
        if single is None:
            return []
        found = single(name)
        return [dict(found)] if isinstance(found, dict) else []
    except KnowledgeError:
        return []


def _procedure_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "library": row.get("library"),
            "official_library": row.get("official_library"),
            "rel_path": row.get("rel_path"),
            "source": row.get("source"),
            "version": row.get("halcon_version"),
            "call_form": row.get("signature"),
            "summary": row.get("summary") or "",
        }
        for row in rows
    ]


def _unavailable_entry(ctx: ToolContext, name: str, *, normalized: str) -> dict[str, Any]:
    """未收录名称的可信诊断：是官方 procedure 就说明白，否则给检索指引。

    两条路径都**不产出算子签名**——没有 Operator Reference 页面就没有官方签名。
    同名 procedure 出现在多个库文件里时，必须给出全部候选并标 ambiguous，
    不能挑一条当唯一 call_form。
    """
    found = _procedures_of(ctx, normalized)
    if found:
        candidates = _procedure_candidates(found)
        ambiguous = len(candidates) > 1
        entry: dict[str, Any] = {
            "name": normalized,
            "kind": "procedure",
            "status": "unavailable",
            # 这里刻意不用 "signature" 字段：它取自 .hdvp 的 <interface>，只说明
            # 怎么调用这个 procedure，调用方不得当成官方算子签名引用。
            "call_form": candidates[0].get("call_form"),
            "procedure": {
                "library": found[0].get("library"),
                "official_library": found[0].get("official_library"),
                "rel_path": found[0].get("rel_path"),
                "source": found[0].get("source"),
                "version": found[0].get("halcon_version"),
                "summary": found[0].get("summary") or "",
            },
            "message": (
                "该名称是 HALCON 24.11 官方 procedure 库成员，不是算子；"
                "没有 Operator Reference 签名。call_form 取自库文件 <interface>，"
                "不是算子签名，参数不会被猜测。"
            ),
            "next_steps": [
                "需要调用它时按 call_form 传参，并在代码里 import 对应 .hdvp/.hdpl。",
                "需要算子签名时改用 search_knowledge(kind=\"operator\", query=...)。",
            ],
        }
        if ambiguous:
            # 顶层 call_form / procedure 只是第一个候选，保持既有字段可用；
            # ambiguous 与 candidates[] 才是完整事实，调用方必须按它选库文件。
            entry["ambiguous"] = True
            entry["candidates"] = candidates
            entry["message"] = (
                f"该名称在官方 procedure 库中有 {len(candidates)} 处同名定义"
                "（参数表可能不同），这里不是算子；没有 Operator Reference 签名。"
                "顶层 call_form 与 procedure 只对应 candidates[0]，"
                "请按 candidates[] 选定要 import 的库文件，不要把它当成唯一签名。"
            )
            entry["next_steps"] = [
                "先比对 candidates[].call_form，确认这次要用的库文件再传参。",
                "需要算子签名时改用 search_knowledge(kind=\"operator\", query=...)。",
            ]
        return entry
    return {
        "name": normalized,
        "kind": "unknown",
        "status": "unavailable",
        "message": (
            "本机索引中没有该算子。注意：只支持 HALCON 24.11 的 HDevelop 签名；"
            "参数不会被猜测。"
        ),
        "next_steps": list(_UNKNOWN_NEXT_STEPS),
    }


def _single_operator_payload(
    ctx: ToolContext, normalized: str, operator: dict[str, Any], detail: str
) -> dict[str, Any]:
    payload = _base(ctx.kb)
    if detail == "compact":
        payload.update(_compact_operator(normalized, operator))
        payload["detail"] = "compact"
        return payload
    payload.update({"status": "ok", **_operator_fields(operator)})
    description = str(payload.get("description") or "")
    if len(description) > MAX_OPERATOR_DESCRIPTION_CHARS:
        payload["description"] = description[:MAX_OPERATOR_DESCRIPTION_CHARS]
        payload["description_truncated"] = True
        payload["description_total_chars"] = len(description)
        payload["truncated"] = True
        payload["note"] = (
            "description 已按输出上限截断；完整官方正文请打开 help_path 指向的本地帮助页。"
        )
    return payload


def _batch_operator_payload(
    ctx: ToolContext, names: list[str], detail: str
) -> dict[str, Any]:
    """批量查询：保持请求顺序与重复项，逐条给出可核验来源或未收录诊断。

    省的是**往返次数与上下文体积**：compact 不带 4000 字符的 description 与
    params 列表，同一批算子的输出通常只有逐个全量查询的一小部分。
    """
    results: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    for index, raw in enumerate(names):
        text = str(raw or "").strip()
        if not text:
            invalid.append({"index": index, "error": "名称不能为空"})
            continue
        try:
            operator = ctx.kb.get_operator(text)  # type: ignore[union-attr]
        except KnowledgeError as exc:
            # 单个名称查询失败不能吞掉整批已查到的结果：逐条记录失败原因，
            # 其余条目照常返回。
            results.append(
                {
                    "name": text,
                    "kind": "unknown",
                    "status": "unavailable",
                    "message": f"该名称查询失败: {exc}",
                }
            )
            continue
        if operator is None:
            results.append(_unavailable_entry(ctx, text, normalized=text.lower()))
        elif detail == "compact":
            results.append(_compact_operator(text, operator))
        else:
            record = _base(ctx.kb)
            record.update({"status": "ok", **_operator_fields(operator)})
            description = str(record.get("description") or "")
            if len(description) > MAX_OPERATOR_DESCRIPTION_CHARS:
                # 与单名路径保持同一组披露字段：调用方不该因为换了入口就
                # 少拿到「已截断」的信号。
                record["description"] = description[:MAX_OPERATOR_DESCRIPTION_CHARS]
                record["description_truncated"] = True
                record["description_total_chars"] = len(description)
                record["truncated"] = True
                record["note"] = (
                    "description 已按输出上限截断；完整官方正文请打开 "
                    "help_path 指向的本地帮助页。"
                )
            results.append(record)

    payload = _base(ctx.kb)
    payload.update(
        {
            "status": "ok" if not invalid else "partial",
            "detail": detail,
            "requested": len(names),
            "returned": len(results),
            "limit": MAX_BATCH_NAMES,
            "results": results,
            "not_found": [
                row["name"] for row in results if row.get("status") == "unavailable"
            ],
        }
    )
    if invalid:
        payload["invalid_entries"] = invalid
    return payload


def get_operator(
    ctx: ToolContext,
    name: str | None = None,
    *,
    batch: list[str] | str | None = None,
    detail: str = "full",
) -> dict[str, Any]:
    """按精确名取算子签名；M13 增加可选批量与精简模式，单名旧行为不变。

    - ``name``：单个算子名（既有契约，输出字段一个不改）；
    - ``batch``：最多 :data:`MAX_BATCH_NAMES` 个名称，按请求顺序返回；
    - ``detail="compact"``：只返回 name/signature/one_liner/version/source。

    未收录名称一律不给算子签名：确认是官方 procedure 时说明它是 procedure，
    否则给出检索指引。
    """
    if detail not in _OPERATOR_DETAILS:
        return _error("invalid_argument", "detail 必须是 full 或 compact")
    if batch is not None:
        names = [batch] if isinstance(batch, str) else list(batch)
        if not names:
            return _error("invalid_argument", "batch 不能为空")
        if len(names) > MAX_BATCH_NAMES:
            return _error(
                "invalid_argument",
                f"batch 最多 {MAX_BATCH_NAMES} 个名称（收到 {len(names)} 个）；请分批查询。",
            )
        if ctx.kb is None:
            return _unavailable(ctx)
        return _batch_operator_payload(ctx, names, detail)

    normalized = (name or "").strip()
    if not normalized:
        return _error("invalid_argument", "name 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    try:
        operator = ctx.kb.get_operator(normalized)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if operator is None:
        payload = _base(ctx.kb)
        payload.update(_unavailable_entry(ctx, normalized, normalized=normalized.lower()))
        return payload
    return _single_operator_payload(ctx, normalized, operator, detail)


def search_examples(
    ctx: ToolContext,
    query: str | None = None,
    operator: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(query)
    op = (operator or "").strip().lower() or None
    if text is None and op is None:
        return _error("invalid_argument", "query 与 operator 至少提供一个")
    if ctx.kb is None:
        return _unavailable(ctx)
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        # query 与 operator 同时给出时必须同时生效；只按算子过滤会静默丢弃关键词。
        rows, total = ctx.kb.examples_matching(
            text or "", operator=op, limit=limited, offset=start
        )
        results = [_example_summary(row) for row in rows]
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))

    payload = _base(ctx.kb)
    payload.update(
        {
            "results": results,
            "total": total,
            "has_more": start + len(results) < total,
            "next_offset": start + len(results) if start + len(results) < total else None,
        }
    )
    if text is not None and op is not None:
        payload["filters"] = {"query": text, "operator": op}
    if not results:
        payload["note"] = (
            "没有匹配的官方示例。示例能力依赖本机 HALCONEXAMPLES 目录；"
            "若未安装示例，算子查询仍然可用。"
        )
    return payload


def _example_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "example_id": row.get("id"),
        "title": row.get("title"),
        "summary": row.get("summary") or row.get("description") or "",
        "category": row.get("category"),
        "operators": (row.get("operators") or "").split()[:30],
        "source": row.get("abs_path"),
        "halcon_version": row.get("halcon_version"),
        "line_count": row.get("line_count"),
    }


def read_example(
    ctx: ToolContext,
    example_id: str,
    start_line: int | None = None,
    max_lines: int | None = None,
) -> dict[str, Any]:
    eid = (example_id or "").strip()
    if not eid:
        return _error("invalid_argument", "example_id 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    try:
        row = ctx.kb.example(eid)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if row is None:
        return _error("not_found", f"未知的 example_id: {eid}（只能使用索引中的 ID）")

    path_text = row.get("abs_path")
    if not path_text:
        return _error("unavailable", "该示例没有可用源文件")
    try:
        path = validate_child_path(ctx.resources_roots(), Path(str(path_text)))
    except UnsafePathError as exc:
        return _error("unsafe_path", str(exc))
    try:
        parsed = read_hdevelop(path)
    except HDevelopParseError as exc:
        return _error("parse_failed", str(exc))

    total = len(parsed.lines)
    start = max(1, int(start_line or 1))
    if start > total and total > 0:
        return _error("invalid_argument", f"start_line {start} 超出范围（共 {total} 行）")
    span = max(1, min(int(max_lines or 200), MAX_EXAMPLE_LINES))
    end = min(total, start + span - 1)
    selected = [line for line in parsed.lines if start <= line.number <= end]
    remaining = max(0, total - end)

    payload = _base(ctx.kb)
    payload.update(
        {
            "example_id": eid,
            "title": row.get("title"),
            "source": str(path),
            "halcon_version": parsed.halcon_version,
            # 这里的 lines[] 是从 <l>/<c> 节点里取出的纯文本；磁盘上的原文件是
            # XML。两者不能互换：把纯文本另存成 .hdev 会被 HALCON 拒绝加载。
            "source_format": "hdevelop_xml",
            "code_view": "flattened_procedure_body",
            "raw_xml_note": (
                "lines[] 是解析后的纯文本代码行，不是可直接保存的源文件。"
                "原始文件是 XML（<l> 语句 / <c> 注释，非空注释文本以 * 开头），"
                "位于 source 给出的路径。要生成新的可加载脚本，请用 "
                'halcon_usage_guide(topic="generating") 的模板或 `halcon-mcp hdev new`，'
                "不要把这些代码行直接改名成 .hdev。"
            ),
            "line_scheme": "procedure_body_flattened",
            "physical_line_scheme": "xml_file_line",
            "procedures": [proc.name for proc in parsed.procedures],
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "remaining_lines": remaining,
            "truncated": remaining > 0,
            "next_start_line": end + 1 if remaining > 0 else None,
            "lines": [
                {
                    "line": line.number,
                    "physical_line": line.physical_line,
                    "kind": line.kind,
                    "text": line.text,
                    "procedure": line.procedure,
                }
                for line in selected
            ],
        }
    )
    return payload


def get_guide_links(
    ctx: ToolContext,
    topic: str,
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    text = _clean_query(topic)
    if text is None:
        return _error("invalid_argument", "topic 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    limited = _clamp_limit(limit)
    start = _clamp_offset(offset)
    try:
        # 先按 topic 精确匹配；命中数为 0 才退回 FTS 检索。
        # 注意判据是「总数」而不是「本页是否为空」：否则翻到尾部时会误触发
        # FTS 兜底，把两套排序混在一起，分页就不可复现了。
        rows, total = ctx.kb.guides_for_topic(text, limit=limited, offset=start)
        if total == 0:
            hits, total = ctx.kb.search(text, kind="guide", limit=limited, offset=start)
            found = [ctx.kb.guide(hit.id) for hit in hits]
            rows = [row for row in found if row is not None]
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))

    results = [
        {
            "guide_id": row.get("id"),
            "topic": row.get("topic_name"),
            "manual": row.get("manual"),
            "format": row.get("format"),
            "path": row.get("abs_path"),
            "rel_path": row.get("rel_path"),
            "page": row.get("page"),
            "summary": row.get("description"),
            "halcon_version": row.get("halcon_version"),
            "readable": bool(row.get("abs_path")),
        }
        for row in rows
    ]
    seen = start + len(results)
    payload = _base(ctx.kb)
    payload.update(
        {
            "topic": text,
            "results": results,
            "total": total,
            "has_more": seen < total,
            "next_offset": seen if seen < total else None,
        }
    )
    if not results:
        payload["note"] = (
            "没有匹配的官方指南。指南依赖本机 doc/pdf 与 help/index_manuals_*.xml；"
            "缺失时算子与示例查询仍可用。"
        )
    return payload


def read_guide_section(
    ctx: ToolContext,
    guide_id: str,
    section_or_page: str | int | None = None,
    max_chars: int | None = None,
) -> dict[str, Any]:
    gid = (guide_id or "").strip()
    if not gid:
        return _error("invalid_argument", "guide_id 不能为空")
    if ctx.kb is None:
        return _unavailable(ctx)
    try:
        row = ctx.kb.guide(gid)
    except KnowledgeError as exc:
        return _error("query_failed", str(exc))
    if row is None:
        return _error("not_found", f"未知的 guide_id: {gid}")

    fmt = str(row.get("format") or "").upper()
    raw_page = row.get("page")
    page: int | None = int(raw_page) if isinstance(raw_page, int) else None
    requested = ""
    if section_or_page is not None and str(section_or_page).strip():
        requested = str(section_or_page).strip()
        if fmt == "PDF":
            if not requested.isdigit():
                return _error("invalid_argument", "PDF 指南的 section_or_page 需为页码（正整数）")
            page = int(requested)
        # HTML 指南的 section_or_page 是章节（标题或 1 起始序号），不能在这里
        # 按页码校验——否则会被静默忽略（旧实现就是这样）。
    chars = guide_reader.clamp_max_chars(max_chars)

    path_text = row.get("abs_path")
    if not path_text:
        payload = _base(ctx.kb)
        payload.update(
            {
                "status": "unavailable",
                "guide_id": gid,
                "path": None,
                "rel_path": row.get("rel_path"),
                "message": (
                    "该指南的本地文件不存在，无法提取正文。"
                    "请按 rel_path 对照本机 HALCON 安装目录，或参考 MVTec 官方在线资料。"
                ),
            }
        )
        return payload

    try:
        path = validate_child_path(ctx.resources_roots(), Path(str(path_text)))
    except UnsafePathError as exc:
        return _error("unsafe_path", str(exc))

    try:
        if fmt == "PDF":
            if page is None:
                return _error("invalid_argument", "PDF 指南需要具体页码 section_or_page")
            text_result = guide_reader.read_pdf_page(path, page, max_chars=chars)
        else:
            text_result = guide_reader.read_html_section(
                path, section=requested or None, max_chars=chars
            )
    except guide_reader.GuideReadError as exc:
        return _error("read_failed", str(exc))

    payload = _base(ctx.kb)
    payload.update(
        {
            "status": "ok",
            "guide_id": gid,
            "title": text_result.title,
            "manual": row.get("manual"),
            "format": fmt,
            "path": str(text_result.path),
            "page": text_result.page,
            "text": text_result.text,
            "truncated": text_result.truncated,
            "max_chars": chars,
        }
    )
    if fmt != "PDF":
        payload["section"] = text_result.section
        payload["section_count"] = text_result.section_count
        # 给出可选章节，Agent 才知道下一次该传什么；限制条数避免大页面刷屏。
        payload["section_titles"] = list(text_result.section_titles[:30])
    if text_result.extraction_note:
        payload["extraction_note"] = text_result.extraction_note
    return payload


def halcon_usage_guide(ctx: ToolContext, topic: str = "overview") -> dict[str, Any]:
    key = (topic or "overview").strip()
    entry = USAGE_GUIDE.get(key)
    if entry is None:
        return _error("invalid_argument", f"topic 必须是 {', '.join(USAGE_GUIDE)}")
    payload = _base(ctx.kb)
    payload.update(
        {
            "topic": key,
            "title": entry["title"],
            "content": entry["body"],
            "topics": list(USAGE_GUIDE),
        }
    )
    # 使用说明本身不依赖索引（静态文本），因此仍返回 ok=True；但必须把索引
    # 不可用这一事实结构化披露，避免调用方以为查询结果是基于本机官方资料。
    if ctx.kb is None:
        payload["knowledge_index"] = {
            "available": False,
            "reason": ctx.unavailable_reason
            or "知识库不可用：请先运行 `halcon-mcp index update`",
        }
    return payload


def dumps(payload: dict[str, Any]) -> str:
    """工具结果的统一序列化（UTF-8，不转义中文）。"""
    return json.dumps(payload, ensure_ascii=False, indent=2)
