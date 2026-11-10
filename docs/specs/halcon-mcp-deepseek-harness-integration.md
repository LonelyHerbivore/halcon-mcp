# HALCON MCP — DeepSeek Harness 官方 MCP Manager 全局接入

> 状态：to-spec 已拟定；目标：Windows Setup.exe 为第三类 Agent 宿主 DeepSeek Harness（DSH）接入 Knowledge MCP 与 Runtime MCP。实施前核对目标 DSH 版本支持的设置写入接口。本规格扩展既有安装器能力，不改变 HALCON Server 协议。

## Problem Statement

使用 DeepSeek Harness 的 HALCON 开发者现在需要自行确认 MCP 管理组件、添加两个 stdio Server，并编辑 DSH 的全局指导词。手工操作容易出现安装顺序错误、Profile 不一致、配置整体覆盖、重复 Server、旧安装路径残留，以及卸载后 MCP 失效配置未被清理。现有 Windows 安装器只提供 Codex 与 Claude Code 的自动接入，DSH 尚未纳入统一生命周期。

## Solution

在现有安装向导的 Agent 多选页增加 DeepSeek Harness。用户勾选后，安装器严格按「官方 MCP Manager 就绪 → 注册 halcon 与 halcon-runtime → 写入全局 HALCON 指导区块 → 验证与回执」执行。对新版 DSH Web/Desktop 已自带的官方 Manager 复用现有实例；仅在确实缺失、且目标版本提供受支持的官方安装/启用方式时安装或激活。兼容条件不满足时标记该宿主接入失败，保留已安装的 HALCON MCP 程序和其他 Agent 配置，不擅自安装第三方替代 Manager。

两个 Server 继续分别启动同一发行版可执行文件的 Knowledge 与 Runtime 入口。配置写入优先通过官方 Settings / ConfigEditor 的修订检查及局部变更能力，保留用户现有和继承的 MCP Server。写入成功后，在实际使用的 DSH Home 下管理 HALCON 指导标记区块。安装、升级、卸载和失败恢复复用现有生命周期归属记录及回执。

## User Stories

1. 作为 DSH 用户，我希望在 HALCON MCP Setup 向导里看到 DeepSeek Harness 选项，以便一次性完成接入。
2. 作为安装用户，我希望 DSH 与 Codex、Claude Code 可以独立勾选，以便只改动所选宿主。
3. 作为 DSH Web 用户，我希望安装器识别已自带的官方 MCP Manager，以便避免重复安装和双挂载。
4. 作为使用兼容但尚未启用 Manager 的用户，我希望安装器先通过官方受支持机制使其就绪，以便后续注册有正确宿主。
5. 作为使用不兼容 DSH 版本的用户，我希望得到明确的阻断原因和手动处理指引，以便不因猜测配置格式损坏现有 Profile。
6. 作为 DSH 用户，我希望全局注册 halcon Knowledge MCP，以便所有适用项目都能查询 HALCON 算子和范例。
7. 作为 DSH 用户，我希望全局注册 halcon-runtime MCP，以便运行、验证和观察 HDevelop 程序。
8. 作为开发者，我希望这两个 Server 启动同一安装根中的可执行文件，以便升级时只更新一套程序。
9. 作为开发者，我希望 Runtime 使用安装器探测并验证过的 Python 绑定环境，以便避免找到系统中错误的 Python。
10. 作为 DSH 用户，我希望新增两个 Server 后原有 MCP Server、凭据和启停状态保持不变，以便不中断已有工作。
11. 作为多 Profile 用户，我希望安装器识别实际被选择的 DSH Profile，以便配置作用于我使用的宿主。
12. 作为使用自定义 DSH_HOME 的用户，我希望指导词写到实际生效的全局路径，以便 DSH 新会话能够加载。
13. 作为 DSH 用户，我希望全局指导词与 Codex/Claude Code 使用同一份 HALCON 开发规范，以便行为一致。
14. 作为 DSH 用户，我希望已有完整 HALCON MCP 标记区块自动更新为最新版，以便不需要手工清理旧提示词。
15. 作为 DSH 用户，我希望自己的 AGENTS.md 其它段落、编码和换行保持不变，以便保留既有偏好。
16. 作为重复安装用户，我希望不会出现重复 Manager、重复 Server 或重复提示词，以便可以安全重试。
17. 作为升级用户，我希望安装器只迁移属于当前安装根的 HALCON 条目，以便新启动路径生效且不覆盖第三方同名服务。
18. 作为安装用户，我希望看到 Manager、每个 Server、指导词和最终探测各自的状态，以便定位部分失败。
19. 作为故障恢复用户，我希望仅重试失败的阶段，以便保留已经成功的 HALCON Knowledge 配置。
20. 作为卸载用户，我希望卸载前正确处理正在运行的本安装根进程，以便避免残留或文件占用。
21. 作为卸载用户，我希望只删除当前安装器能够证明归属的两个 Server 和指导词区块，以便保护其他配置。
22. 作为 DSH 用户，我希望卸载 HALCON MCP 时保留 DSH 官方 Manager，以便其他 MCP Server 继续使用。
23. 作为静默安装用户，我希望不在缺少明确宿主选择的情况下修改 DSH，以便符合现有无人值守安装策略。
24. 作为验收人员，我希望在隔离的 DSH Profile 里真实列举并调用两个 MCP 工具，以便区分配置成功与实际可用。
25. 作为维护者，我希望 Codex/Claude Code 的现有接入、Knowledge/Runtime 分离、stdio 纯协议及 HALCON 许可边界不退化，以便此次改动是增量扩展。

## Implementation Decisions

1. **宿主边界**：新增 DeepSeek Harness 作为现有安装器的第三种 Agent 适配器，保持 Codex/Claude Code 的选择、安装回执、生命周期和静默行为。Agent 默认仍未勾选。
2. **Manager 来源与顺序**：仅使用 DeepSeek 官方 @deepseek-ai/dsh-mcp-manager 及其配套 dsh-mcp-client。检测“包已存在”和“当前目标 Profile 已挂载且可用”两个不同状态。新版 Web/Desktop 内置时复用；缺失时执行该 DSH 版本官方支持的安装/激活流程；不能确认兼容性时停止 DSH 接入并报告，不安装第三方替代品。
3. **Profile 支持范围**：首期以 DSH Web 为必测宿主，Desktop 在可识别并挂载官方 Manager 时支持；TUI 或自定义 Profile 只有确认同等 Manager 与 Settings 能力后才允许接入。注册范围为目标 Host/Profile 的全局配置，不向单独 Agent preset 或工作区注入副本。多 Profile 分别记录状态，不假定所有 Profile 共享 MCP 配置。
4. **服务身份**：DSH Manager 配置两个启用的 stdio Server，名称分别为 halcon、halcon-runtime；入口语义分别为 Knowledge 的 serve、Runtime 的 runtime serve。两者使用同一安装根中的可执行文件；Runtime 传入经安装引导验证的 HALCON_MCP_RUNTIME_PYTHON。
5. **官方持久化接口**：优先使用目标版本公开支持的 Settings / ConfigEditor 局部变更、修订检查与冲突重试；不直接重写整个 servers 映射、不用 Config Patch 整图覆盖，不编辑插件自身的注册条目。开发第一阶段需要用本机实际 DSH 版本验证外部 Setup 进程可用的持久化路径；没有稳定外部入口则给出明确的未接入回执与可操作的官方手动步骤，不能伪称自动注册完成。
6. **配置所有权**：将本安装根、目标原始用户、DSH Home、Profile 身份、Server 名称、目标启动命令/参数、必要运行环境及指导词路径记入现有安装器归属记录。仅更新和删除可核验归属的条目；同名外来 Server、继承层 Server 或后来被用户更改为其他命令的条目一律保留并报告冲突。若删除 Profile 覆盖会暴露下层同名 Server，需按当前生效层判断与报告，不声称该名称已经彻底消失。
7. **指导词**：复用当前版本化的 HALCON Development 指导内容和现有成对标记语义；在 DSH 实际 DSH_HOME 下写入用户级 AGENTS.md。完整旧标记区块直接按新版内容替换；标记缺失半边、重复、乱序或文件变更冲突时拒绝破坏性写入。文件不存在可创建；保留区块外文本、编码、BOM、换行及权限模式。只在 Manager 就绪且至少 Knowledge Server 成功注册后才注入，并把缺失的 Runtime 状态单独报告。
8. **权限与作用域**：沿用现有原始用户上下文与安装根归属校验，不因提权把用户 DSH Profile 写进管理员账户。保持既有“不执行多用户/SID/ACL 自动化验收”的项目决策；不新增系统环境变量、Windows 服务或 C 盘项目构建产物。
9. **失败与重试**：DSH Manager 阶段失败时不进入 Server/指导词写入；Knowledge 与 Runtime 分别记录成功/失败；提示词失败不回滚已成功的 MCP 注册；每步失败不回滚已安装 HALCON MCP 程序。升级、重复运行和重试必须幂等。写入冲突必须读取最新版本后重新校验归属，有限次数重试，不能以覆盖整个配置解决。
10. **卸载**：沿用卸载前当前安装根进程探测与停止策略；只移除经过归属验证的 HALCON Server 及该安装器管理的提示词区块。官方 Manager/Client 及 DSH 应用不由 HALCON MCP 卸载。清理失败写入卸载回执，不删除无法证明归属的第三方配置。
11. **可观察状态**：回执至少区分 DSH 未安装、Profile 不支持、Manager 未就绪、名称冲突、Settings 修订冲突、Knowledge 注册成功、Runtime 注册成功、指导词成功、工具探测成功及部分失败。记录 Profile、目标路径与阶段状态，不记录任何现有 DSH 凭据值。
12. **架构延续**：不修改 Knowledge 七工具契约、Runtime Worker/执行权限、stdio stdout 纯净性、MVTec 资料授权和单安装根政策；本功能只新增宿主接入层。
13. **现有决策协调**：此次新要求扩展 2026-10-27 的 Agent 选择范围和 2026-11-03 的全局指导规则。ADR-0001 以 Knowledge/Runtime 双服务隔离为不变边界，其中历史“手动接入”描述以之后已批准的安装器自动注册决策为准。

## Testing Decisions

测试优先选取**安装器全局注册/卸载这一条高层行为缝隙**，通过隔离 DSH Home 与 Profile、模拟官方 Settings 适配边界和检查客户端可见结果验证；避免分别绑定 Inno Pascal 或 Python 适配器内部函数的实现细节。沿用既有安装器生命周期、全局指导、客户端注册及真实 HALCON Runtime 的回归思路。

1. **选择与顺序**：不勾选 DSH 不写 DSH；勾选时必须先验证官方 Manager，后注册 Server，再写指导词；静默安装无显式宿主选择时保持 DSH 不变。
2. **官方 Manager 状态矩阵**：已内置并挂载、安装但未挂载、兼容版本可激活、缺失且无受支持安装方式、目标 Profile 不存在或不支持；每项返回准确状态，不双挂载。
3. **DSH Config 合并**：已有第三方 Server、不同启停状态、继承配置、加密凭据引用、同名冲突、用户同时更新；成功时只有所拥有的两项发生预期变化，失败时配置字节或语义不受损。
4. **路径与用户**：自定义 DSH_HOME、DSH 安装根含空格/中文、不同 Profile、真实用户身份和管理员执行身份不一致的拒绝写入路径。测试使用合成 Home/Profile，不重新加入项目明确移除的跨账户 ACL 门禁。
5. **注册幂等性**：初装、重复安装、升级及单阶段重试不得产生额外条目；Python Runtime 路径更新后归属记录与服务实际启动参数保持一致。
6. **指导词回归**：新建、追加、更新、重复运行无变化、标记损坏、区块外中文内容保留，以及常见 BOM/CRLF/UTF-16 情况；移除后不破坏其它文本。
7. **降级路径**：Runtime 初始化失败时 Knowledge 仍能可用并有明确部分失败回执；Manager 失败时不动 Server 与指导文件；Settings 写入失败与卸载清理失败都有可复核信息。
8. **卸载归属**：自有两项清理、外来同名保留、用户事后修改的项保留、继承 Server 恢复的状态披露、官方 Manager 保留；已有程序占用时沿用当前安装器交互/静默停止政策。
9. **真实 DSH 验收**：在经授权的测试 Profile 中安装官方 Manager（若需）、注册两个 Server，确认 DSH 工具列表有对应 MCP 工具；调用 Knowledge 算子查询，Runtime 在 HALCON 24.11 可用环境下执行最小 HDevelop 验证/运行，再启动新会话核对全局指导词加载。
10. **发行门禁**：原有 Codex/Claude Code、CLI、MCP stdio、HALCON Runtime 与 Inno Setup 编译测试继续通过；真实安装/升级/卸载与 DSH Web 实测分别标记 PASS、FAIL 或 UNVERIFIED，不将静态配置存在等同连接成功。

## Out of Scope

- 新增自制或第三方 DSH MCP 管理插件，替代官方 Manager。
- 修改或升级用户整个 DSH 安装、覆盖其 Profile 所有 MCP 配置。
- 为每个工作区或 Agent preset 复制全局 HALCON Server，或改变 DSH 的权限/认证机制。
- 合并 Knowledge 与 Runtime 为一个 Server、修改 HALCON 运行协议或算法工具。
- 改动 HALCON 24.11 安装、MVTec 商业文件、系统环境变量、Windows SID/ACL 机制。
- 静默安装自动猜测 DSH Profile 并注册，或自动删除异项目同名 Server。
- 未经额外授权在开发机直接运行 Setup.exe、修改实际 DSH 配置或重启正在运行的 DSH。

## Further Notes

### 先行兼容核验

正式实施首任务为读取目标机已安装 DSH 的版本、活跃 Profile 与官方 Manager 装配状态，验证“外部 Windows 安装器如何通过受支持的 Settings 接口持久化两个 MCP 条目”。这是决定自动安装是否可交付的关键技术门禁。若最新 Web/Desktop 已自带 Manager，验收“先安装官方 MCP 插件”的等价行为是确认官方组件已安装且可用，不要求重复执行安装命令。

### 官方参考

- 官方 MCP Manager：https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-manager/README.md
- 官方 MCP 总览：https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/mcp.md
- 官方 Settings 实现：https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/settings/settings/src/index.ts
- 官方全局指导词：https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/context/agent-instructions/README.md

### 相关项目依据

- 既有全局 Agent 注册规格、2026-10-27 和 2026-11-03 决策，已定义勾选注册与指导区块更新机制。
- ADR-0001 固化 Knowledge/Runtime 分离；本规格仅扩展 DSH 宿主。
- 所有真实机器接入动作属于后续实施及授权验收，不属于本次 to-spec。

### 交付与排期

该规格可直接进入 to-tickets；建议工单按“DSH 版本/Settings 验证及适配器 → 安装器与指导词 → 生命周期与回归”三个紧凑工作包划分。GitHub Issue 发布时使用 ready-for-agent 标签。
