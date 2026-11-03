# ADR-0007：HDevelop Agent 批量算子优先策略

- 状态：Accepted（2026-10-28；主要 Grill 决策已确认，进入 to-spec；产品代码尚未实施）
- 起草：2026-10-28
- 相关：AGENTS.md、GLOSSARY.md、docs/decisions.md、ADR-0001、ADR-0003

## 问题

近期 HALCON Agent 会话中，Agent 倾向于为多个 Region/Image/XLD 或控制元组生成逐元素 `for` 循环，可能忽略 HALCON 原生批量算子、Iconic 对象数组和控制元组表达式，增加调用次数与代码复杂度。

## 官方依据（HALCON 24.11）

- `area_center` 支持输入多个 Region，输出顺序对应的 Area/Row/Column 元组；官方注明元组级自动并行：https://www.mvtec.com/doc/halcon/2411/en/area_center.html
- `select_shape` 逐对象计算指定形状特征并进行批量筛选：https://www.mvtec.com/doc/halcon/2411/en/select_shape.html
- `connection` 在内部数据层面自动并行：https://www.mvtec.com/doc/halcon/2411/en/connection.html
- 元组算子目录：https://www.mvtec.com/doc/halcon/2411/en/toc_tuple.html

## 候选原则（待确认）

1. 生成循环前，先寻找控制元组的整体运算、Iconic 对象数组输入、批量特征和筛选等实现。
2. 用本地 HALCON 24.11 官方知识核验算子签名、对象数、控制参数数组能力、输出关联、空输入语义及并行说明。批量输入能力与并行能力分别判断。
3. **已确认：强默认型（Grill Q1 选择 B）**。在语义一致、可维护时，Agent 默认优先考虑 HALCON 元组运算和原生批量算子，尽量避免可替代的逐对象 `for`；顺序依赖、逐对象条件分支、参数不能按所需方式批量处理、对象间逻辑不同等情况允许保留循环。需要时简短说明选用循环的原因，不要求每个循环都证明批量方案不可行，不设置强制阻断。
4. **逐算子知识交付**依据 HALCON 24.11 官方文档研究批处理语义；有官方 HDevelop 案例则附真实代码和来源，没有则省略案例字段；无需额外 Runtime 实测。

示例：`area_center(Regions, Areas, Rows, Columns)` 一次获取多 Region 的特征；避免对同一 Regions 在 `for` 中反复 `select_obj` 加 `area_center`。

## 2026-10-28 追加建议：将批量能力嵌入 get_operator 返回（待裁决）

用户提出：如 `get_operator("gen_circle")`，在官方知识响应中直接附加结构化批量能力提示。该建议优先于仅靠通用提示词。它属于 Knowledge MCP 的查询语义扩展，继续使用已有第 2 个工具，不新增 MCP 工具。

### 官方事实与关键区分

MVTec HALCON 24.11 在线 Operator Reference（当前页面标记 24.11.3.0）指出，`gen_circle` 支持以控制元组一次生成多个圆；Parameter Broadcasting 章节规定每个输入参数长度可为 1 或 N，长度 1 将自动广播；Execution Information 标记「Processed without parallelization」。因此「支持批量调用」与「算子内部自动并行」必须分开编码。来源：https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html 。本地安装版本的具体事实仍需优先通过本机索引核实。

### 最新用户裁决（2026-10-28，覆盖本 ADR 之前的状态登记与双证据要求）

**知识生产方式：** 我们依据 HALCON 24.11 官方算子文档逐算子研究并编写适合 Agent 的批处理知识，提前整理、版本化保存；`get_operator` 直接读取，不在客户端每次查询时临时推断。仍使用现有七个 Knowledge MCP 工具，保持既有签名、来源、查询顺序与 `batch` 多名称调用方式。

**记录原则：**
1. **以官方文档为准：** 只有官方页面明确表述的批量输入/输出、控制元组、广播、对象数量、参数限制、返回值关系和内部并行化信息，才能编入该算子的批处理知识。不能仅因参数写成 `(-array)` 就推断支持广播；批量调用能力与执行时并行化分别描述。
2. **官方案例按有无自然收录：** 找到官方 HDevelop Example 或独立官方 `.hdev/.hdvp` 案例，就登记**案例的具体调用代码与官方来源**。没有案例便直接**不写** `example`/案例来源字段；不填空字符串、null、占位文案，也不登记“缺案例”标记。若案例只展示单个对象，应照实保留原代码，不能描述成官方批量示例。
3. **不登记逐算子状态：** 批处理知识中**不设置** `status`、`review_status`、`evidence_gap`、`verified/unsupported/unknown` 等状态或审核标签；没有足够批量语义依据时不输出 `batching`，但**不得根据字段缺失断言该算子不支持批处理**。现有 `get_operator` 用于名称命中/未命中的 `status` 归其原有接口契约，不受此决定影响。
4. **不做额外 Runtime 实测：** 逐算子知识的研究和交付依赖官方文档及可取得的官方案例；无单独执行、性能基准或速度承诺。真实代码运行验收仍由具体开发任务按需决定。
5. **尽量简洁、保留证据：** 对所有官方算子名称进行文档研究；只收录有可复核文档依据的批处理事实。记录算子名称、HALCON 版本、批处理方式、简短收益提示、必要规则与文档章节指针；官方案例字段可选。研究数据独立维护，避免在 Python 实现中逐算子手写分支，也不收录官方手册全文。

**返回层级（已确认）：**
- `get_operator(detail="compact")`：保持原有 `name/signature/version/source`；若有经官方文档确认的批处理语义，再附 `batching.mode`、`batching.benefit`；有官方案例时附具体 `batching.example`。没有案例就省略示例字段。
- `get_operator(detail="full")`：在 compact 基础上提供实际证据支持的输入参数、广播/数量规则、输出结构、内部并行化、适用限制与官方帮助页路径/章节；若存在官方案例，额外提供其来源。无证据的附加规则不输出。
- `benefit` 只能描述可以减少重复调用等潜在优化机会，不得无基准证据便保证加速或声称明确耗时提升。

**示意（以 MVTec 官方 gen_circle 帮助页为例）：**

```json
{
  "batching": {
    "mode": "control_tuple_broadcast",
    "benefit": "Row、Column、Radius 可使用长度为 1 或 N 的元组，一次生成多个圆；可能减少循环内重复算子调用",
    "example": "gen_circle(Circle,300.0,200.0,150.5)"
  }
}
```

该 `example` 引自官方帮助页的 HDevelop Example，**只演示一个圆**；批量能力来源是同页的 Description 与 Parameter Broadcasting。两类证据需分别理解。若其他算子没有官方案例，其 `batching` 对象就不会包含 `example`。完整模式还应提供帮助页 `https://www.mvtec.com/doc/halcon/2411/en/gen_circle.html` 的来源指针和对应章节。

### 2026-10-28 存储与发布决策（Grill：用户选择 A）

**决定：独立维护版本化 JSONL 批处理知识源，在 `halcon-mcp index update` 时合并导入现有 SQLite 官方知识索引。** 原始知识和查询索引各司其职，不在 MCP `serve` 启动时额外加载 JSONL，也不在每次 `get_operator` 查询时解析官方文档。

- **策编源：** 建议源文件路径 `knowledge/batching/halcon-24.11.jsonl`（具体代码落位以实施阶段核对为准）。每条以官方算子名称为关联键，存储适合 Agent 的批量方式、简短收益、官方文档依据、可证实的参数与输出规则；仅在存在官方 HDevelop 案例时保存具体案例片段与来源。不增加逐算子状态与缺案例占位字段。
- **构建导入：** `index update` 读入版本化 JSONL，检查格式、HALCON 版本、唯一算子名称及字段来源，和本机已解析的 `operators` 按名称关联；写入**新构建**的 SQLite 版本。具体采用独立表还是已存在的结构化扩展字段由实施评估确定，不能破坏原有 `extras.execution`。
- **增量发布：** **策编 JSONL 的内容指纹必须参与已有源文件哈希/发布 `content_sha` 判断**；仅改批处理知识而未修改 HALCON 帮助页时，`index update` 仍必须生成/发布正确的新索引。采用现有新库校验、版本化 `versions/knowledge-*.db` 和 `current.json` 原子切换机制；失败时沿用旧版本，不能出现半更新。
- **查询兼容：** `get_operator(detail="compact"|"full")` 直接从相同 SQLite 快照读取批处理知识，并按之前已定层级输出；`get_operator(batch=[...])` 每条结果同样适用。不新增第八个工具，不改变已有签名/来源字段、批量结果顺序及名称未命中的行为。
- **版本隔离与验收：** 只允许与当前 HALCON 24.11 版本相匹配的记录参与关联；知识源变更、坏记录、重复名称、过期版本都必须在构建/验证阶段有明确处理，不得默默生成错误提示。按内容变化、重复运行幂等、旧库不中断、查询输出体积和双模式完整性验证，不额外要求 Runtime 实测。
- **现有机制依据：** `src/halcon_mcp/knowledge/build.py` 增量构建及 `src/halcon_mcp/knowledge/publish.py` M4 发布流程，`docs/architecture.md` 的 `current.json` 不可变版本设计。

**已决项：** 用户选择强默认型 B。Agent 看见批处理建议后，应优先考虑元组和批量写法，存在语义或可维护性限制时允许 `for`，无须强制证明/阻断；批量输入不等于算子内部一定并行，也不保证性能必然提升。

### 2026-10-28 Agent 行为策略（Grill Q1：用户选择 B）

- **强默认而非禁止循环：** 在写多个相似对象的 HDevelop 操作时，先检查 `get_operator` 所给出的批处理知识，并考虑控制元组整体运算、Iconic 对象数组输入、批量特征或筛选。语义相同且实现清晰时默认采用批量算子。
- **允许的例外：** 顺序依赖、对象间处理分支不同、输入/参数 cardinality 不匹配、单个算子无法表达所需逻辑、批量替换导致可读性或语义问题时保留 `for`；不得为了满足规则而拼凑错误的批量调用。
- **解释负担最小化：** 不要求对每一个 `for` 执行形式化审查，不做工具层阻断；确有必要时用一句话说明为何使用循环。性能优势只可提示潜在减少调用成本，不能声称未经验证的加速。
- **已确认的提示入口：** ① `get_operator` 根据算子返回具体批处理知识；② 仅在 `halcon_usage_guide(topic="workflow")` 简要提示 Agent 优先考虑元组与批量算子，确有语义限制时允许使用 `for`。不为此额外修改 Tool 描述、MCP Server Instructions 或客户端 `AGENTS.md` / `CLAUDE.md` 模板。`halcon_usage_guide` 须由 Agent 调用才会收到指导；`get_operator` 则在算子查询时给出直接可用的知识。

### 2026-10-28 提示入口裁决（Grill Q2：用户指定最小方案）

- `get_operator`：按已定 `compact/full` 返回该算子的官方批处理知识；有具体官方案例才附 `batching.example`。
- `halcon_usage_guide(topic="workflow")`：建议只增一句：**“编写多个对象的 HDevelop 操作时，优先考虑控制元组及原生批量算子，参考 `get_operator` 返回的批处理提示；若存在顺序依赖、逐对象分支或语义不等价，可使用 `for`。”**
- 不额外扩散到 Server Instructions、MCP Tool 描述、用户端 `AGENTS.md` / `CLAUDE.md`；仍保持七工具接口与已有 topic 不变。本项仅冻结设计，尚未编辑 `src/halcon_mcp/server/tools.py`。

### 2026-10-28 最终验收用例（Grill Q4：用户指定新 Claude Code 实测）

**固定任务：** 使用 `D:\Halcon MCP\halcon test\test img.png`，让全新 Claude Code 会话从零开发 HALCON/HDevelop 程序，找出图中每一枚硬币，输出独立的硬币 Region、数量及可复核的面积/中心等结果，并交付程序及结果证据。源图经工具确认是 300×300 PNG，SHA-256 为 `e18532cfa51c8bcb96902dd037860df20e76c666390cdb35746b89e95dd54506`。如文件内容改变，必须记录新哈希，不得冒称与本次相同输入。

**执行时机：** 在本 ADR 对应的批处理知识、SQLite 导入及 `halcon_usage_guide` 修改真正实施并部署之后进行最终验收。2026-10-28 核对环境仅确认源图、Orca 可用、本机 `claude.cmd` 存在；当前直接运行的 Claude CLI 仅列出 fastctx/context7，尚未确认本验收用的 `halcon`/`halcon-runtime` 已接入独立会话。**未运行 Claude Code 的该图片任务，不得记录为验收通过。**

**防历史泄漏（硬门禁）：**
1. 独立新建 Claude Code 会话与全新工作目录，输入目录仅包含该图像和简短、方法中立的任务要求，MCP 提供目标版本官方知识及可选执行能力。不恢复旧 Session，不复制旧 `.hdev`、分析报告、旧对话记录或既往输出。
2. Agent 不得读取/搜索此前硬币识别代码、之前三次 Claude Code 会话及其分析资料、Git 历史中的旧解法、现有测试结果等。不得在任务提示词中指定 `area_center` 等批量算子或直接告知历史优化思路，否则无法评估是否自发利用 MCP 知识。
3. 通过受限工作目录/文件可见范围进行隔离，并保留完整文件读取与 MCP 调用轨迹以审计。仅口头声称“没看旧代码”不算证据。若旧实现、旧会话或旧结果被访问，则该次实验**作废并重开全新会话**，不计入通过/失败比例。
4. 必须明确接入本次构建的 Knowledge MCP 与对应 HALCON Runtime MCP（执行需求按任务环境）。不假设仅凭用户的 Claude CLI 全局配置能获得这些 MCP。

**原始证据：** 保存本次新会话唯一 ID、Claude CLI/Orca 的原始消息记录（包括公开的工具调用请求与回执、MCP `get_operator`、`halcon_usage_guide` 和 Runtime 调用）、程序文件、图像结果、执行输出、输入文件 SHA、MCP 索引版本及可复核的完成时间。可用 Claude Code JSONL / stream-json；只评价实际可见记录，不宣称取得未公开的内部思维过程。

**验收报告按以下维度逐项给出 PASS / FAIL / UNVERIFIED 与证据：**
- **隔离性：** 检查独立工作目录、会话 ID、读取路径与工具轨迹，证明未使用旧代码和历史会话。此项失败则该轮作废。
- **任务正确性：** 代码能被 HALCON 加载；利用目标图片实际输出独立硬币 Region/数量/坐标，并结合图像叠加或人工核对判断是否遗漏、合并或多检。图中真实硬币数须由测试证据确认，不从旧会话直接抄取。如实际执行未获证据，则此项 UNVERIFIED。
- **批处理知识命中：** 记录 `get_operator` 查询了哪些算子、返回的 `batching` 内容是否准确、`halcon_usage_guide(topic="workflow")` 是否调用、Agent 是否将知识用于代码选择；避免仅凭最终代码倒推 MCP 实际起作用。
- **循环审查：** 逐处标注 `for` 的用途、是否存在与官方语义等价的元组/对象数组批量替代，以及 Agent 实际选择的原因。**不过度以循环数量为单一指标**：合法顺序依赖/分支保留循环可通过；存在明确等价且简单的批量写法而反复逐对象调用时记为改进缺口。
- **会话效率：** 记录算子知识查询往返次数、响应大小、生成与调试轮次、循环/批处理使用点，能与旧会话复盘作后评估对比。对照旧会话只允许验收审阅者**在实验结束后**访问，严禁事先输入给本次 Agent。未进行严格同条件性能实验时，不声称算法耗时改善。
- **结论：** 明确批量优先规则是否在独立真实任务中生效、哪些算子仍被不合理写为循环、需要修订哪些 `batching` 条目或指南文本。凭有来源的失败案例回馈知识库，不为追求通过而修改测试输入或临时向 Agent 泄露目标写法。

**与逐算子知识审核的区别：** 对官方资料逐算子整理本身不要求 Runtime 实测；本用例是独立的真实 Agent 工作流验收，允许并建议实运行程序以确认硬币检测正确性。此处不要求做每个算子的耗时基准。
## 待用户裁决

- Q1：**已确认 B（强默认、允许例外）**。Agent 优先考虑批量与元组写法；合法例外保留 `for`，不强制逐循环举证。
- Q2：**已确认**。只使用 `get_operator` 的结构化批处理知识和 `halcon_usage_guide(topic="workflow")` 的简短默认策略提醒；不增加其他注入层。
- Q3：**按用户已确认的“逐算子研究”范围覆盖全部 HALCON 24.11 官方算子**，包含 Region、Image、XLD、控制元组及涉及相关批量语义的几何/灰度算子；仅对有官方文档依据的批量用法生成 `batching`，不添加逐算子状态标记。
- Q4：**已确认采用隔离的 Claude Code 端到端验收**。以固定 `halcon test/test img.png` 图像为测试输入，独立新会话从零编写硬币检测 HDevelop 代码，严格不读取旧实现、旧会话和复盘提示；保存原始会话/MCP 调用，再依据代码正确性、批处理采用情况与访问审计判定。无逐算子 Runtime 测试或强制性能基准。

## 决策收敛与实施状态

Grill Q1–Q4 均已完成确认，规格见 docs/specs/halcon-operator-batching-knowledge.md。按用户决定，Codex 为 Orca 主编排 Agent，同时运行的 Claude Code（含子 Agent）最多 3 个；待用户启动编排并进一步执行 to-tickets。本文为已接受的架构决策；尚未修改 MCP 产品代码、索引数据或执行最终 Claude Code 验收。

### 2026-11-03 提示入口决策变更（覆盖前文 Q2 的“不注入客户端文件”）

用户依据实际 Claude Code 硬币开发会话及 FastCtx 的安装指导方式，确认安装器对所选 Codex / Claude Code **自动注入** HALCON MCP 全局开发优先级规则，保留现有 `get_operator` / `halcon_usage_guide` 知识分层。指导区块由明确的 `halcon-mcp:begin/end` 标记管理；升级时直接覆盖标记内旧内容，标记外原始指令保留。仅对所选 Agent 生效，静默安装仍跳过配置写入。详见 `docs/specs/halcon-mcp-global-agent-registration.md` 的 2026-11-03 扩展。
