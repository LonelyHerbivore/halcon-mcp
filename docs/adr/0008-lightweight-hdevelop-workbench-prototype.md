# ADR-0008（Proposed）：轻量 HDevelop 实验工作台最小原型

- 状态：**Proposed（设计评审稿，尚未获得用户最终架构定稿）**
- 日期：2026-11-02
- 范围：HALCON 24.11、Python Runtime Worker、本地 MCP；先做内部原型验证，再决定对外 MCP 接口。
- 关联：ADR-0001（双 MCP/独立 Worker）、ADR-0004（过程输入输出与实验契约）、ADR-0006（取消与恢复）、`docs/specs/halcon-runtime-run-observe.md`（M13）、`docs/runtime-mcp-interface.md`。

## 目标与已存在的能力

让 Agent 像工程师在 HDevelop 中逐步试验：提交一小段合法的 HDevelop 语句，调用 HALCON 执行；下一步直接复用前一步产生的 Image/Region/XLD 和控制元组；沿用 `observe` 取统计或诊断图；最后可导出可重放的标准 HDevelop 程序/Procedure。

**现有能力应复用**：`run_hdevelop`/`validate_hdevelop`、`HDevProcedureCall`、持久 Worker、`ObjectStore`、`inspect_runtime`、Viewport、`observe`、超时/取消、引用失效及进程树回收。当前 `run_hdevelop` 每次创建新的执行调用，`iconic_inputs` 以文件路径导入；已缓存对象按 `run_id` 隔离，跨运行引用会被拒绝。实验工作台需要为同一会话增加一条受控的**内存对象传递通道**，不应放宽旧工具的跨运行隔离规则。

## 聚焦 Grill：3 个真正决定原型成败的问题

### G1：状态到底保留什么、由谁拥有？

**建议**：每个工作台会话绑定一个 Runtime Worker epoch。步骤只在请求中显式声明 `inputs` 和 `exports`，以会话内具名引用表复用原生 HObject 与控制元组；不依赖隐式全局变量、窗口状态或向临时 PNG 序列化。单会话的步骤串行执行。引用标识应包含 `session_id + worker_epoch + version`，拒绝跨会话访问。

原因：HDevEngine 配置和 Procedure 路径存在共享可变状态；现有 Worker 已有对象引用与锁，可以复用。失去 Worker 时，全部会话内原生引用按既有 `worker_restarted` 语义失效，返回明确提示，由 Agent 从保存的步骤重新执行。

### G2：如何把片段变成合法 Procedure，并把报错准确指回片段？

**建议**：首版只接受合法 HDevelop 过程体语句，内部生成带唯一名称/版本的临时 `.hdvp`，通过当前 Worker 中的 `HDevProcedure.load_external` + `HDevProcedureCall` 执行。由生成器创建显式 Iconic/Control 输入和输出声明、XML 转义及临时目录；每步保存 `step_id → 生成的 Procedure → 用户片段行号` 映射。错误回执返回 `step_id`、片段行号、原语句、HALCON 错误码和失败类型。初版拒绝多 Procedure 声明、动态路径改写等需要复杂合成的输入。

原因：最近硬币盲测把 HDevEngine 过程体序号误认成 `.hdev` 物理行号，导致错误归因；只回传 `invalid program lines` 远远不够。让 Agent 看见原始片段错误，是工作台比现有完整脚本模式更有价值的改进之一。

### G3：失败、取消与释放后，前一步状态是否还有效？

**建议**：成功执行并成功收集导出对象后才提交新版本状态。普通语法错误和可恢复的 HALCON 异常不更新引用表，前一步成功的对象继续可用；超时、取消、Worker 崩溃或进程被杀时按 Worker epoch 统一失效，明确披露需要重放。沿用已有进程树回收，补充会话显式 `close`/`release`、对象数量/内存预算、闲置到期回收。临时 Procedure、对象与窗口等由 Worker 管理，失败也应清理该步骤的临时资源。

原因：原生进程崩溃后很难保证内存中的 HALCON 对象仍可用。对外暴露清晰的状态失效和重放路径，比尝试强行恢复损坏的内存状态稳妥。

## 领域模型（最小）

- **WorkbenchSession**：`session_id`、`worker_epoch`、步骤历史、引用版本表、超时/资源预算。
- **Step**：`step_id`、原始 HDevelop 片段、显式输入/导出、生成的临时 Procedure 及源行映射、执行状态。
- **Binding**：原生 Image/Region/XLD 或控制元组的具名引用及版本；只有成功 Step 才发布。
- **Observation**：沿用现有 Inspector/Viewport 与 `observe`，拿真实对象统计和可选预览；独立于算法精度验收。
- **ReplayArtifact**：步骤与依赖序列，可导出为标准 `.hdev` 和按需 `.hdvp`，在新 Worker 中从头执行以验证可重现性。

推荐使用流程：`open session → step(code, inputs, exports, observe?) → inspect/next step → export/replay → close`。**原型先走内部 Python/Worker 测试缝隙**；验证成功后再讨论是否新增一个薄 MCP 工具，保留全部已有 Runtime 工具和旧契约。

## MVP 验收（只设 4 个硬门槛）

1. **连续两步复用**：第一步用原始硬币图生成 Region，第二步直接用前一步的原生 Image/Region 计算面积与中心；无需重新 `read_image` 或落盘转 PNG；`observe` 输出与该步对象一致。
2. **错误可定位、状态可回退**：故意提供一个非法算子签名或错误的对象类型；返回原始片段行号与语句，失败后成功步骤的引用和结果保持可查询。
3. **生命周期可靠**：循环多次创建/释放步骤，对象引用总量不持续失控；关闭会话、Worker 超时/重启后旧引用明确失效，新会话仍能正常执行。
4. **产物可重放**：从已成功的步骤导出 `.hdev`（必要时配 `.hdvp`），用全新 Runtime Worker 执行，输出的计数、面积/中心与实验会话一致（容差由测试声明）。

达不到任一硬门槛就停留在内部原型阶段，保留失败证据，不立即设计公开 MCP Schema。

## 明确延期，避免范围膨胀

完整 HDevelop IDE、断点调试器、多 Worker 并行会话、隐式跨会话持久状态、任意 Python 表达式执行、自动生成黄金标注、算法质量/精度优化均留待后续。预览是诊断证据；算法是否达标由独立 Golden/实际任务验收。

## 简要术语

- **Step**：一段带显式输入输出的 HDevelop 试验。
- **Binding**：会话内具名且带版本的 HALCON 原生对象/元组引用。
- **Commit-on-success**：Step 完整成功后才对后续步骤开放新引用。
- **Replay**：在新的 Worker 中按步骤重建并验证结果，避免依赖不可复原的内存状态。

## 审查结论

当前最重要的补充就是 **显式状态所有权、片段级错误映射、失败回滚/失效语义**；这些决定是否能安全做成轻量工作台。实现前无需继续细抠具体超时秒数、每种对象的预算字节、未来 MCP 工具名称等细节，在原型阶段测得边界后再定。

## 审查来源与限制

- 本地已验收的 Worker、Controller、Inspector/Viewport、Runtime MCP 契约及上述 ADR。
- MVTec HDevEngine 官方介绍：https://www.mvtec.com/products/halcon/features-tools/development-tools-programming/hdevengine
- 本机 `grill-with-docs` 只包含对 `grilling`、`domain-modeling` 的委托；这两个子技能在当前本机技能目录中未找到。本次曾尝试通过 Claude Code 直接调用该技能，但 CLI 返回 `unrecognized_model` 并超时。因此以上是遵循其“关键问题质询 + 领域模型成文”方法的替代审查，**未宣称完成两个子技能调用**。
