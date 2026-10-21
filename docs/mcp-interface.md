# MCP 工具接口契约（v1 草案）

## 目标
让不同 Agent 客户端通过 stdio MCP 以受控方式访问 **HALCON 24.11 / HDevelop** 的官方知识。服务提供 tools/list、tools/call；不能假设客户端一定转发 MCP Resources/Prompts 或 Server Instructions。

## 协议要求
- stdout 只输出标准 MCP JSON-RPC；日志、诊断和异常使用 stderr。
- MCP 服务器不应在 serve 启动时弹出终端交互向导。初始化由 init 负责。
- 所有工具应返回明确的 HALCON 版本、数据来源、是否截断、是否来自本地、缺失原因。
- 默认限制返回条数和长度，提供偏移/分页；结构化错误代替无说明的空结果。
- 默认只读；不得执行 .hdev、修改用户项目或写系统配置。

## 计划公开的 Tools
### 1. search_knowledge
输入：`query: str`（必选）；`kind: "all"|"operator"|"example"|"guide"`；`limit: int`（默认 10，最大 30）；`offset: int`（默认 0）。
输出：带 `id/kind/title/summary/source/version` 的列表及 `total/has_more`。
规则：SQLite FTS5 + 规范化算子名及关键词；不加载向量模型；空查询拒绝。

### 2. get_operator
输入：`name: str`（精确算子名称）。
输出：官方定义的 HDevelop 算子调用形式、图像和控制参数、类型、描述、关联算子、帮助文档出处；若数据不可证实，明确 `unavailable`，绝不猜测参数。
规则：首先查本机匹配版本的官方元数据/HTML，严格禁止跨版本自动替代。

### 3. search_examples
输入：`query?: str`；`operator?: str`；`limit?: int`；`offset?: int`，二者至少有一个。
输出：官方 HDevelop 示例 ID、标题、源路径、引用算子、简要说明、依赖资源。
规则：索引官方 .hdev 和 .hdvp，按需读取内容，不自动复制大批示例文件。

### 4. read_example
输入：`example_id: str`；`start_line?: int`；`max_lines?: int`（默认 200，设置上限）。
输出：原始 HDevelop 代码片段、行号、完整文件路径、剩余行数、依赖、来源。
规则：示例 ID 由内部索引产生，禁止用户传入任意绝对路径；UTF-8/编码兼容、安全分页。

### 5. get_guide_links
输入：`topic: str`；`limit?: int`。
输出：匹配官方指南/章节的名称、相关度说明、HALCON 版本、已发现的本地 PDF/HTML 路径和 MVTec 官方 URL。
规则：在线资源只作为官方知识补充，不把另一版本内容伪装为 24.11 支持。

### 6. read_guide_section（受本地文件可用性约束）
输入：`guide_id: str`、`section_or_page: str|int`、`max_chars?: int`。
输出：该章节或页的可提取文字、页码、原文件路径/URL、是否因图表/扫描无法完整解析。
规则：按需读取，无须预先批量转换所有 PDF；无法准确提取时提示用户/Agent 参考原始页面，不能编造图像或公式内容。

### 7. halcon_usage_guide
输入：`topic?: "overview"|"workflow"|"version_policy"|"examples"`。
输出：给 Agent 的标准使用说明：何时搜索、何时核对 operator 签名、如何组合示例、何时查官方在线来源、如何引用来源。
规则：Tool 描述本身也要包含适用场景；Server Instructions 为增强，不能作为唯一入口。

## Server Instructions（开发实现应表达以下意图）
在编写 HALCON 24.11 的 HDevelop 代码前，优先查目标算子的当前版本签名；方案涉及多个算子时查官方示例；涉及标定/匹配/测量/深度学习流程时查询官方技术指南；保留来源；不得声称已实际运行或验证代码。

## 工具返回原则
- 完整长文本由分页/游标读取；不一次性倾倒所有官方文件。
- 结果统一附带 `origin: local|official_web` 和 `halcon_version`，以及 `citation_path_or_url`。
- 对不存在的资源返回可操作的原因（未安装、未入库、文件变化、官方链接不可用），不返回无依据推荐。
- 所有工具需要单元测试与 JSON Schema 合约测试；最终确定参数后更新本文和 README。
