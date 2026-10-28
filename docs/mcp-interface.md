# MCP 工具接口契约（v1 草案）

## 目标
让不同 Agent 客户端通过 stdio MCP 以受控方式访问 **HALCON 24.11 / HDevelop** 的官方知识。服务提供 tools/list、tools/call；不能假设客户端一定转发 MCP Resources/Prompts 或 Server Instructions。

> **执行能力不在本契约内。** M9 起真实执行由**独立可选**的 Runtime MCP
> （`halcon-mcp runtime serve`，server 名 `halcon-runtime`，三个工具）提供，
> 与本文件的七工具只读知识 MCP 进程/权限分离。本文件的工具集、参数与返回字段
> 不因执行能力存在而改变。接口见 [runtime-mcp-interface.md](runtime-mcp-interface.md)。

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
输入：`name: str`（精确算子名称）；M13 增加可选 `batch: list[str]`（≤10 个名称）与 `detail: "full"|"compact"`（默认 `full`）。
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
输入：`topic: str`；`limit?: int`；`offset?: int`。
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

**ADR-0007 批量优先提示（Issue #18 已实施）：** `halcon_usage_guide(topic="workflow")`
的正文新增第 8 条（其余 topic 与 Tool 描述、Server Instructions 均未改动）：

> 编写多个对象的 HDevelop 操作时，优先考虑控制元组及原生批量算子，参考 `get_operator`
> 返回的批处理提示；若存在顺序依赖、逐对象分支或语义不等价，可使用 `for`。

批处理具体规则由 `get_operator` 结构化结果承载；未修改 Agent 客户端配置模板。

## Server Instructions（开发实现应表达以下意图）
在编写 HALCON 24.11 的 HDevelop 代码前，优先查目标算子的当前版本签名；方案涉及多个算子时查官方示例；涉及标定/匹配/测量/深度学习流程时查询官方技术指南；保留来源；不得声称已实际运行或验证代码。

## 实现状态（2026-10-23，M1–M3 已实现）

七个工具已按本契约在 `src/halcon_mcp/server/` 落地，配套 CLI：
`init` / `doctor` / `index update|verify|status|cleanup` / `serve`。以下为实现时确定的具体字段，
后续变更需同步本文件。

**索引发布语义（M4）**：`serve` 与所有只读连接通过 `data/current.json` 指针解析
实际数据库（`data/versions/knowledge-*.db`）。`index update` 发布新版本并原子切换
指针，**不会**替换正在被读取的文件，因此更新期间已有查询不中断。指针损坏、越界
或指向缺失文件时，工具层返回 `error.code="unavailable"` 并说明如何处理，不打印
堆栈、不静默退回旧数据。

**公共字段**：所有工具结果都带 `ok`、`halcon_version`、`index_built_at`、`origin`
（当前恒为 `local`）。失败时返回 `{"ok": false, "error": {"code", "message"}}`，
`code` 取值：`invalid_argument` / `not_found` / `unavailable` / `unsafe_path` /
`parse_failed` / `read_failed` / `query_failed`。

**search_knowledge**：`kind=all` 时按 operator→example→guide 合并，再对合并序列
统一切片，保证分页可复现；`limit` 上限 30；返回 `total`、`has_more`、
`next_offset`、`match_terms`（实际送入 FTS 的 OR 表达式）。

**get_operator**：命中返回 `status="ok"` 与 `name/signature/one_liner/description/
module/version/help_path/image_params/control_params/see_also/predecessors/
successors/alternatives` 及 `params[]`（`name/kind/type_name/description/
default_value/suggested/value_range`）。未命中返回 `status="unavailable"`（`ok`
仍为 `true`），不含任何签名——**不猜测**。
`description` 最多返回 4000 字符（官方最长约 30 万字符）；被截断时附
`description_truncated=true`、`description_total_chars` 与 `truncated=true`，
完整正文按 `help_path` 打开本机帮助页。

**get_operator 的 M13 扩展（向后兼容，工具数仍为七个）**：

- `detail="compact"`：只返回 `name/kind/status/signature/one_liner/version/source`，
  不带 `description` 与 `params[]`。`source` 就是该算子的官方帮助页绝对路径
  （等价于 full 模式下的 `help_path`），来源追溯不变。
- `batch=[...]`：一次最多 10 个名称，按**请求顺序**逐条返回（重复项保留）；
  超过上限返回 `invalid_argument` 并说明上限。响应含
  `status/requested/returned/limit/results[]/not_found[]`，空名称进
  `invalid_entries[]` 且整体 `status="partial"`。`batch` 与 `name` 同时给出时
  以 `batch` 为准。
- 未收录名称**不产出算子签名**，按 `kind` 区分：`kind="procedure"` 表示它是本机
  `procedures/` 下的官方 procedure 库成员（如 `disp_message`、`dev_update_off`），
  附 `call_form`（取自 `.hdvp`/`.hdpl` 的 `<interface>`，**不是**算子签名）与
  `procedure={library, official_library, rel_path, source, version, summary}`；
  `kind="unknown"` 附 `next_steps[]` 检索指引。
  - `call_form` 是 HDevelop 的**平铺参数列表** `name (p1, p2, …)`（procedure 调用
    没有 `In : Out` 分隔），顺序取 `<interface>` 的文档顺序，**包含**
    `<io>`/`<oo>` 里的对象参数（24.11 实测 66 个含 `<io>`、47 个含 `<oo>`）。
  - `library` 是安装布局里的目录名（`general`/`dl`/`templates`）；
    `official_library` 是官方 `<docu><library>`（如 `MVTec Standard Procedures`）。
  - 同名 procedure 可能出现在多个库文件里（24.11：444 个 occurrence / 432 个名字，
    12 个名字有 2 处定义，其中 6 处参数表不同）。此时响应额外带
    `ambiguous=true` 与 `candidates[]`（每项含 `rel_path/source/call_form/…`），
    **全部候选都列出**；顶层 `call_form` 与 `procedure` 只对应 `candidates[0]`，
    不得当成唯一答案。`ambiguous` 为 false 时不出现这两个字段。
- 官方 procedure 库缺失（安装不带 `procedures/`）时，这类名称退回
  `kind="unknown"`；这是诊断精度降级，不影响算子查询。旧索引没有 `procedures`
  表时同样按未收录处理，不让表名出现在用户可见错误里。
- 单名调用的**算子命中**输出字段与 M13 之前一致；未收录名分支在 M13 起新增
  `kind`/`next_steps`（procedure 命中时还有 `call_form`/`procedure`），
  这是 M13 声明的契约变更，不是逐字兼容。
- `batch` 中单个名称查询失败只影响该条（记 `status="unavailable"` + 原因），
  其余条目照常返回。

**get_operator 的批处理知识（Issue #18 / ADR-0007，工具数仍为七个）**

策编 `knowledge/batching/shards/shard-NN.jsonl` 经 `index update` 写入
`operator_batching` 表，`get_operator` 从同一 SQLite 快照读取。命中且有策编记录时：

- `detail="compact"` 追加 `batching={mode, benefit[, example]}`。`mode` 取受控词表
  `control_tuple` / `control_tuple_broadcast` / `iconic_object_array` /
  `intra_operator_parallel` / `mixed`；`example` **仅在有官方案例时出现**，
  没有就整键省略（不写 null、空串或占位）。
- `detail="full"` 追加 `batching={mode, benefit[, input_rule][, output_rule]
  [, parallel][, limits][, example][, example_source], source_url, source_section
  [, halcon_version]}`。`parallel` 取 `not_parallelized` / `tuple_level` /
  `internal_data_level`，分别对应官方 Execution Information 的三种表述——
  **批量输入能力不等于算子内部并行**，两者是不同字段。
- 没有策编记录的算子**不出现 `batching` 键**；这不是「不支持批处理」的断言，
  只是本索引没有该算子的策编结论。`status` 仍是 `ok`，签名/来源/版本照常。
- 批处理知识**不改变** `signature`、`one_liner`、`version`、`source`（compact）或
  `help_path`（full），也不改变 `extras.execution`（官方 Execution Information 原样保留）。
- `batch=[...]` 的每条结果同样按 `detail` 附加 `batching`，顺序与重复项语义不变。

索引侧：`SCHEMA_VERSION` 升到 3（新增 `operator_batching` 表），schema 1/2 的旧索引
按既有规则整体判不可用并提示 `index update`。策编 JSONL 与分片清单都登记进
`sources`（kind 为 `batching` / `batching_manifest`），因此**只改策编数据也会改变
`content_sha` 并发布新版本**；内容不变时重复构建仍不走新版本。`counts`、
`index update --json` 与 `index verify --json` 新增 `batching` 计数
（`index update --json` 另有 `batching_unmatched[]`，列出策编源有、本机官方索引
没有而被跳过的算子名）。

索引侧新增 `procedures` 表（`<root>/procedures` 下的 `.hdvp`/`.hdpl`），主键为
`(name, rel_path)`：同名不同库文件各保留一行，不静默覆盖。与 `operators` 分开
计数；`counts`、`index update --json`、`current.json` 的 `procedures` 都是
**occurrence 数**（24.11 为 444），构建摘要另给去重名数与多定义名数。
`procedures` 不参与「必须有算子」的构建门槛。

**索引 schema 版本**：M13 复查把 `SCHEMA_VERSION` 升到 2（`procedures` 主键与新增
`official_library` 列）；Issue #18 因新增 `operator_batching` 表升到 3。schema 1/2 的
旧索引（含 M12、M13 初版）在启动时被判不可用，`get_operator` 返回结构化 `unavailable`
并提示 `halcon-mcp index update`；`doctor`/`index verify`/安装自检同样按版本给出原因，
不在缺表处抛原始 sqlite 错误。升级只需重建索引，旧库保留到新版本发布成功后再清理。

**search_examples**：`query` 与 `operator` 至少给一个；**两者同时给出时都会被应用**
（FTS 命中与算子过滤在同一查询里叠加，结果额外带 `filters`），不会静默忽略关键词。
条目含 `example_id`、`title`、`summary`、`category`、`operators`、
`source`（绝对路径）、`halcon_version`、`line_count`。

**read_example**：只能传索引中的 `example_id`，绝不接受路径。行号方案为
`procedure_body_flattened`（所有 procedure 的 body 行按文档顺序展平，从 1 起）。
返回 `start_line`/`end_line`/`total_lines`/`remaining_lines`/`truncated`/
`next_start_line`/`lines[]`；`max_lines` 上限 500。
每行还带 `physical_line`（`physical_line_scheme=xml_file_line`），即该语句在原始
`.hdev` XML 文件中的物理行号，可直接按行打开原文件核对。

**get_guide_links**：条目含 `guide_id`（形如 `TopicId#序号`）、`topic`、`manual`、
`format`（PDF/HTML）、`path`、`rel_path`、`page`、`summary`、`readable`。
`total` 是库内真实匹配条数，`has_more` / `next_offset` 支持逐页取回全部结果
（先按 topic 精确匹配，仅当精确匹配为 0 时才退回 FTS 排序）。
本地文件缺失时 `readable=false`，仍给出 `rel_path` 供人工核对。

**read_guide_section**：PDF 的 `section_or_page` 是页码（缺省时用索引里的 `page`）；
HTML 的 `section_or_page` 是**章节**——1 起始的序号或标题子串（如 `"Camera Parameters"`），
不传则返回整页正文。HTML 结果额外带 `section`、`section_count`、`section_titles`；
章节找不到时返回 `read_failed` 并列出可用章节。
`max_chars` 上限 20000。图表/扫描页无法提取时返回 `extraction_note`，不编造内容。

**halcon_usage_guide**：`topic` 取 `overview|workflow|version_policy|examples`。

索引不可用时，除 `halcon_usage_guide` 外的工具统一返回
`error.code="unavailable"` 并说明如何生成索引。索引文件损坏（不是 SQLite 库）
也走这条降级路径：连接阶段就把 `sqlite3.DatabaseError` 转成可读原因，不打印堆栈。
「能打开但不是本项目的库」（0 字节文件、缺少 `meta` 表、`meta.schema_version`
不等于当前 `SCHEMA_VERSION`）在启动阶段同样判为不可用。`halcon_usage_guide`
的正文是静态文本，仍返回 `ok=true`，但会附带
`knowledge_index: {available, reason}` 说明索引状态。`serve` 的启动日志只输出
可读原因，不打印堆栈，也不会污染 stdout。

## 工具返回原则
- 完整长文本由分页/游标读取；不一次性倾倒所有官方文件。
- 结果统一附带 `origin: local|official_web` 和 `halcon_version`，以及 `citation_path_or_url`。
- 对不存在的资源返回可操作的原因（未安装、未入库、文件变化、官方链接不可用），不返回无依据推荐。
- 所有工具需要单元测试与 JSON Schema 合约测试；最终确定参数后更新本文和 README。
