# Orca 项目编排规则

本文件集中维护本项目的协调方式与成本约束。Orca 命令、生命周期和恢复操作以
当前 `orca skills get orchestration` 返回的官方指南为准；当前用户授权决定任务范围。

## 开始与派单

- 首次编排操作前加载官方指南，恢复时核对 Run、Task、Dispatch、运行环境及 Git 基线。
- 产品修改交本票全新 Claude Code Worker，按当前默认模型配置启动并执行 `/implement`。
  内置 `/code-review` 保留 Standards、Spec 两个并行审查子代理。
- 派单固定 base_sha，写清需求、修改权限、兼容约束、失败路径和可观察验收证据。
- 独立票可并行；全量检查、真实 HALCON 与完整 stdio 验证共享单一重负载槽，
  由协调者授权和交还。Worker 自主完成授权范围内的实现、测试、审查与修复。

## Claude Code 的 Bash 执行方式（用户 2026-10-29 更新）

- 所有新启动及正在执行的 Claude Code Developer、Reviewer、独立审查 subagent，在需要执行 Bash 命令时**优先使用已接入的 fastctx MCP `run` 工具**，避免原生 Bash 工具反复触发 auto mode 不可用弹窗。
- fastctx `run` 使用 **Git Bash / Posix Bash**，显式指定非空 `cwd`，指向当前票在 `D:/Halcon MCP` 下的独立 Worktree；不得把命令落到其他票工作树或 C 盘项目目录。
- 若 fastctx 未接入、不可用或不能支持当前命令，先说明实际限制，再决定是否有必要使用替代执行途径；不得无说明地大量回退到会触发 auto mode 提示的原生 Bash。
- Orca 任务状态、worker_done、消息/ACK 仍以官方 orchestration lifecycle 为准；可用 fastctx Git Bash 执行 Orca CLI，不改变权限、独立审查或证据门禁。

## 低频监督

- 每个 Run 保持一个活动的正式消费等待。默认使用
  `check --wait --timeout-ms 900000`；外层执行工具也采用其支持的长阻塞等待。
- 等待工具处理心跳和保活；业务消息、执行错误及用户指令触发协调者处理。
  后台等待仍在运行时，继续复用该任务，以长阻塞读取结果。
- 空结果后恢复等待。连续三次完整空等待后，按官方指南枚举 Worker，
  核对分页、liveness 和 nextAction；活跃且无需操作时继续等待。
- 终端深入读取的触发条件：Worker 提问、明确阻碍、安全风险、证据冲突、
  验收失败或官方恢复流程要求。每次限定目标 Dispatch、相关时间段和输出行数。
- 正常开发阶段由 Worker 自主推进；协调者在阶段产出后集中验收。
  面向用户的更新聚焦实质进展、需要决策的问题与阻碍。
- Claude API 故障时保留现场和会话，等待用户修复后继续。

## 证据与验收

- 每票维护一个短证据索引：Task/Dispatch、base/head、报告及原始日志路径、
  已核验提交、未决事项和下一步。复用现有票据目录和交接材料。
- 原始命令、日志、失败材料与真实 HALCON 证据留在项目树中；
  后续读取优先提交差异、追加段落和争议部分。
- 固定提交的同一证据核验一次；提交变化或出现反证时，复核受影响部分。
- 先形成本地检查点提交，再让内置双轴审查覆盖本票完整 diff。
  Worker 修复发现项、提交并复验；协调者重点核需求覆盖、关键实证及剩余风险。
- 正式完成报告包含中文总结、本地提交、命令结果、证据路径及
  PASS/FAIL/UNVERIFIED。人工门禁等待用户审核。
- 持续履行官方闭环：worker-start → check --wait → 核对有效 worker_done →
  处理全部消息 → 决定资源归属 → ACK → 继续调度。

## 固定算子分片专项流程（Issue #17）

以下规则只适用于 Issue #17 的固定算子分片票 #19–#30，不改变普通工单和其他
里程碑的通用流程：

- #18 数据契约与 12 片清单完成并集成后，**同时推进的固定算子分片 Ticket 总数最多 6 张**；以 Ticket 为计数单位，同票内 Developer、Reviewer、独立 subagent 和测试 Agent 均归属原 Ticket，不单独计数。**不设置 Claude Code 进程总并发上限**。
- 一个 Ticket 从派发 Developer 到 Reviewer 复核、集成结算期间持续占用一个 Ticket 名额；新派单前核对当前活动 Ticket 数。
- 每个分片票必须配置两个独立 Claude Code 会话：一个 Worker 实施，一个 Reviewer
  审查；Reviewer 不得复用 Worker 会话，也不得跨票修改代码。
- Worker 完成后发送 `worker_done`，协调者核验提交、测试、官方证据和报告，再启动
  对应 Reviewer。Reviewer 必须发送明确的 `review_passed` 或 `review_failed`。
- `review_failed` 时，Reviewer 可直接在其独立审查工作树修改必要文件并提交修复；
  Reviewer 随后必须派生独立 subagent 复核修复 diff。Reviewer 可重复“修改 →
  subagent 复核”循环，直到 subagent 明确 `review_passed`；原 Worker 修复回路
  仅作为 Reviewer 无法安全修改时的备选路径。
- 协调者核验 Reviewer/subagent 的 `review_passed`、最终提交和证据后，才能 ACK、
  结算资源并关闭该票。Reviewer 不得把未复核的自改提交直接判定为通过。
- 每个分片票的完成证据必须包含 Worker/Reviewer 的 Task、Dispatch、提交、报告、
  原始测试日志和 PASS/FAIL/UNVERIFIED 结论。

## 上下文与交接

- 在票据结算或明确阶段边界形成短检查点；记录有效权威、提交、证据、
  未决项及下一步，原始材料通过路径按需读取。
- 用户要求更换协调者时，新协调者读取检查点并按官方指南接管 Run；
  接管后由新协调者消费消息，旧协调者结束监督。
- 执行中断时保留可恢复检查点；恢复、重派和释放依照官方生命周期回执处理。
- 用量接口可用时，按票记录协调者与 Worker 用量、空等待和终端读取次数；
  缺少计量数据时标注 UNVERIFIED。预算阈值遵循用户授权。

## 本轮停止点

- #9 完整结算后，新开 Codex 接替协调者，继续 #10/#11。
- #11 包含 M12 复验及人工 Golden 审核；M12 结算后暂停。
- #12–#15 与正式全新 Claude Code 硬币识别测试继续等待用户安排。
