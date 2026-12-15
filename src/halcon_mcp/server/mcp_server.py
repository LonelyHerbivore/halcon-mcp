"""stdio MCP Server：注册七个工具并启动。

stdout 只允许 MCP 协议消息：任何诊断都必须走 stderr（AGENTS.md）。
工具返回 ``str``（序列化后的 JSON），失败也用结构化 JSON 表达，避免客户端把
正常业务错误当成协议错误。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from halcon_mcp import __version__
from halcon_mcp.config import AppConfig, load_config
from halcon_mcp.knowledge.publish import resolve_db_path
from halcon_mcp.knowledge.query import KnowledgeBase
from halcon_mcp.knowledge.schema import KnowledgeError, validate_schema
from halcon_mcp.server import tools
from halcon_mcp.versioning import (
    VersionPolicyError,
    halcon_bin_from_path,
    read_bootstrap_result,
    read_install_version,
)

SERVER_NAME = "halcon-knowledge"

INSTRUCTIONS = (
    "本服务提供本机 HALCON（HDevelop）官方知识，只读、离线优先；资源版本来自本机安装。\n"
    + tools.SOLUTION_DISCOVERY_GUIDANCE
    + "编写 HALCON 代码前：用 get_operator 核对目标算子的当前签名；"
    "涉及多个算子时用 search_examples 找官方示例并用 read_example 读取。\n"
    "所有工具 result 均为紧凑 JSON 字符串，可由普通 json.loads 还原。结果带 halcon_version 与来源路径，引用时请一并给出；已完成 Runtime bootstrap 时，"
    "本地知识版本与 Runtime 不一致会附 knowledge_compatibility=UNVERIFIED 告警，不影响默认只读查询。"
    "设置 HALCON_MCP_STRICT_KNOWLEDGE_VERSION=1 可启用严格版本模式。\n"
    "查询失败会返回 status=unavailable 的结构化说明，不要据此臆测签名。\n"
    "本服务不执行 .hdev、不调试代码、不做图像推理。"
)


def _log(message: str) -> None:
    print(f"[halcon-mcp] {message}", file=sys.stderr, flush=True)


def build_context(config: AppConfig | None = None) -> tools.ToolContext:
    """加载配置与只读知识库；失败时返回带原因的降级上下文（服务仍可启动）。"""
    cfg = config or load_config()
    kb: KnowledgeBase | None = None
    reason: str | None = None
    runtime_version: str | None = None
    current_root = None
    current_version = None
    try:
        from halcon_mcp.discovery import registry_candidates

        roots = []
        raw_bin = os.environ.get("HALCON_MCP_HALCON_BIN", "").strip().strip('"').strip()
        if raw_bin:
            roots.append(Path(raw_bin).parent.parent)
        raw_root = os.environ.get("HALCONROOT", "").strip().strip('"').strip()
        if raw_root:
            roots.append(Path(raw_root))
        if cfg.halcon_root is not None:
            roots.append(cfg.halcon_root)
        path_bin = halcon_bin_from_path()
        if path_bin is not None:
            roots.append(path_bin.parent.parent)
        roots.extend(registry_candidates())
        for root in roots:
            try:
                current_version = str(read_install_version(root))
            except (OSError, VersionPolicyError):
                continue
            current_root = root
            break
    except Exception:
        pass
    receipt = read_bootstrap_result(
        cfg.home / "runtime" / "bootstrap-result.json",
        current_install_version=current_version,
        current_install_root=current_root,
    ) if current_root is not None else None
    if receipt is not None:
        value = receipt.get("native_version")
        runtime_version = value if isinstance(value, str) and value else None
    db_path = cfg.db_path
    try:
        # 入口可能是 legacy 的 knowledge.db，也可能由 current.json 指针指向
        # versions/ 下的具体版本；不存在 / 指针损坏都走同一条结构化降级。
        resolved = resolve_db_path(db_path)
    except KnowledgeError as exc:
        reason = (
            f"{exc}。请以管理员身份运行 `halcon-mcp index update` "
            "生成索引（需要本机 HALCON 20.11 或更高版本的官方资料）。"
        )
    else:
        db_path = resolved
        candidate = KnowledgeBase(db_path)
        try:
            candidate.open()
            # 0 字节文件与别的 SQLite 库都能通过 connect_readonly 的探针，
            # 必须再验证 meta/schema_version 才算是本项目的索引。
            validate_schema(candidate.open())
        except KnowledgeError as exc:
            candidate.close()
            reason = str(exc)
        else:
            kb = candidate
    strict = os.environ.get("HALCON_MCP_STRICT_KNOWLEDGE_VERSION", "").strip().lower() in {
        "1", "true", "yes",
    }
    return tools.ToolContext(
        config=cfg, kb=kb, unavailable_reason=reason,
        runtime_version=runtime_version, strict_knowledge_version=strict,
    )


def create_server(ctx: tools.ToolContext | None = None) -> MCPServer:
    context = ctx or build_context()
    server = MCPServer(
        name=SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    @server.tool(
        description=(
            "统一检索 本机 HALCON 官方知识（算子/示例/指南）。"
            '复杂视觉任务选择算法前，用 kind="guide" 发现官方方案；'
            "kind=all 保持算子/示例/指南顺序。简单阈值、形态学或已指定算子可直查算子与示例；"
            "精确签名请再用 get_operator 核对。"
        )
    )
    def search_knowledge(
        query: str, kind: str = "all", limit: int = 10, offset: int = 0
    ) -> str:
        return tools.dumps(
            tools.search_knowledge(context, query, kind=kind, limit=limit, offset=offset)
        )

    @server.tool(
        description=(
            "按精确算子名返回 本机 HALCON 的 HDevelop 签名、输入输出参数、"
            "默认值、关联算子和帮助文档来源。名称不存在时返回 status=unavailable，"
            "绝不猜测参数。需要核对多个算子时用 batch 一次查询（最多 10 个），"
            "默认 full 正文已去重，仍保留兼容字段 description、总字符数、截断与规范化标记；"
            "description_normalize=false 可在一个兼容周期内恢复旧正文与 4000 字符截断。"
            "detail=\"compact\" 保留签名、来源及适用的单位/坐标 attention。"
            "parameter 可按正式参数名或结果名（如 orientation）定向读取，先定位再截断。"
            "单算子可用 description_offset/description_limit（按 Unicode 字符、上限 8000）分页；"
            "显式分页始终使用去重正文，分页参数不能与 batch 同传。"
        )
    )
    def get_operator(
        name: str | None = None,
        batch: list[str] | None = None,
        detail: str = "full",
        parameter: str | None = None,
        description_offset: int | None = None,
        description_limit: int | None = None,
        description_normalize: bool = True,
    ) -> str:
        return tools.dumps(
            tools.get_operator(
                context,
                name,
                batch=batch,
                detail=detail,
                parameter=parameter,
                description_offset=description_offset,
                description_limit=description_limit,
                description_normalize=description_normalize,
            )
        )

    @server.tool(
        description=(
            "检索本机官方 HDevelop 示例：可按关键词、也可按算子名过滤。"
            "返回示例 ID（配合 read_example 读取源码）、标题、类别与引用算子。"
            "所有结果摘要均优先回源确认官方算子，源码不可读时标记 UNVERIFIED；"
            "operators_total 是去重后的官方算子名称数量，不是调用次数。"
            "operator 过滤另提供 matched_procedures；同名/专精示例优先。"
        )
    )
    def search_examples(
        query: str | None = None,
        operator: str | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> str:
        return tools.dumps(
            tools.search_examples(
                context, query=query, operator=operator, limit=limit, offset=offset
            )
        )

    @server.tool(
        description=(
            "按示例 ID 读取官方 .hdev/.hdvp 源码片段。只能使用索引中的 example_id，"
            "不接受文件路径。行号方案为 procedure_body_flattened，结果会明确标注。"
            "默认 format=\"text\" 返回紧凑 code 行文本；format=\"json\" 完整保留旧 lines[] 结构。"
        )
    )
    def read_example(
        example_id: str,
        start_line: int = 1,
        max_lines: int = 200,
        format: str = "text",
    ) -> str:
        return tools.dumps(
            tools.read_example(
                context,
                example_id,
                start_line=start_line,
                max_lines=max_lines,
                format=format,
            )
        )

    @server.tool(
        description=(
            "按主题查找 HALCON 官方技术指南（Solution Guide、用户指南等）的章节与页码，"
            "开放式或复杂视觉任务选择算法前优先使用，按目标、约束和图像变化选关键词。"
            "简单阈值、形态学或已指定算子可直查算子与示例；无相关条目时转向 search_examples / get_operator。"
            "返回本地 PDF/HTML 路径与可读性标记；保留来源、版本、页码，命中后按需用 read_guide_section 阅读。"
            "候选路线需经独立 Runtime 实测检测质量。总条数由 total 给出；"
            "has_more 为 true 时用 next_offset 继续翻页。"
        )
    )
    def get_guide_links(topic: str, limit: int = 10, offset: int = 0) -> str:
        return tools.dumps(
            tools.get_guide_links(context, topic, limit=limit, offset=offset)
        )

    @server.tool(
        description=(
            "读取指南的具体章节（HTML）或页（PDF）文本，长度受限。"
            "方案发现时按需读取少量相关页，保留版本、来源及页码；页面不可读时记录实际状态，"
            "转向官方示例、算子与实测。图表/公式可能无法提取，"
            "此时会返回 extraction_note 提示查阅原始页面。"
        )
    )
    def read_guide_section(
        guide_id: str, section_or_page: str | int | None = None, max_chars: int = 4000
    ) -> str:
        return tools.dumps(
            tools.read_guide_section(
                context, guide_id, section_or_page=section_or_page, max_chars=max_chars
            )
        )

    @server.tool(
        description=(
            "返回本 MCP 的使用说明：复杂视觉任务的条件化官方方案发现、简单任务直查、"
            "何时查签名、如何批量核对算子、如何组合示例、"
            "如何引用来源与据实归因执行错误，以及如何生成可被 HALCON 加载的 .hdev"
            '（优先用独立 Runtime MCP 的 edit_hdevelop_code(mode="create") 提交纯代码，'
            "含读取/编辑/验证流程与 CLI 备选方式）。"
            "topic 可选 overview/workflow/version_policy/examples/generating。"
        )
    )
    def halcon_usage_guide(topic: str = "overview") -> str:
        return tools.dumps(tools.halcon_usage_guide(context, topic))

    return server


def serve(config: AppConfig | None = None) -> int:
    cfg = config or load_config()
    ctx = build_context(cfg)
    if ctx.kb is None:
        _log(ctx.unavailable_reason or "知识库不可用")
    else:
        try:
            counts = ctx.kb.counts()
            version = ctx.kb.halcon_version
        except KnowledgeError as exc:
            # 扫描日志句同样不能变成堆栈：这里只报告可读原因，服务继续以
            # 工具层的结构化 unavailable 降级运行。
            _log(f"知识库读取失败，索引按不可用处理: {exc}")
        else:
            _log(
                f"HALCON {version} 索引已加载 "
                f"(operators={counts.get('operators', 0)}, "
                f"examples={counts.get('examples', 0)}, guides={counts.get('guides', 0)})"
            )
    create_server(ctx).run("stdio")
    return 0


def main(config: AppConfig | None = None) -> int:
    return serve(config)


__all__ = ["build_context", "create_server", "serve", "main"]
