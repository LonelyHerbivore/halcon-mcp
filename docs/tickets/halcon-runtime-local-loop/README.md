# HALCON-MCP 本机开发闭环票据

父规格：[GitHub #1](https://github.com/LonelyHerbivore/halcon-mcp/issues/1)；[本地规格](../../specs/halcon-mcp-local-development-loop.md)。

用户批准 14 张票据的粒度及依赖后发布。所有票据均为 OPEN，带 `ready-for-agent` 标签，并通过 GitHub 原生子任务关联父规格；阻塞采用原生关系。

执行状态：**暂停**。本次完成票据发布及关系核验，后续实施、硬币识别及 M13/M14 调度等待用户安排。标签用于规格流转。

## 票据索引

| 顺序 | Issue | 交付 | 直接阻塞 |
| --- | --- | --- | --- |
| 01 | [#2](https://github.com/LonelyHerbivore/halcon-mcp/issues/2) | [Golden 审核状态与证据校验](01-golden-review.md) | 无 |
| 02 | [#3](https://github.com/LonelyHerbivore/halcon-mcp/issues/3) | [图像身份与 Golden 证据链](02-image-identity.md) | 无 |
| 03 | [#4](https://github.com/LonelyHerbivore/halcon-mcp/issues/4) | [空间归因与评价回执修复](03-spatial-attribution.md) | 无 |
| 04 | [#5](https://github.com/LonelyHerbivore/halcon-mcp/issues/5) | [自定义输出映射的参数实验](04-output-mapping.md) | 无 |
| 05 | [#6](https://github.com/LonelyHerbivore/halcon-mcp/issues/6) | [Procedure 输入驱动的参数实验](05-procedure-inputs.md) | #5 |
| 06 | [#7](https://github.com/LonelyHerbivore/halcon-mcp/issues/7) | [显式评价目标与候选排序](06-objectives-ranking.md) | #5 |
| 07 | [#8](https://github.com/LonelyHerbivore/halcon-mcp/issues/8) | [MCP 取消与断连恢复](07-cancellation-recovery.md) | 无 |
| 08 | [#9](https://github.com/LonelyHerbivore/halcon-mcp/issues/9) | [参数实验总时限硬截止](08-hard-deadline.md) | #8 |
| 09 | [#10](https://github.com/LonelyHerbivore/halcon-mcp/issues/10) | [证据保留与磁盘不足处理](09-evidence-retention.md) | 无 |
| 10 | [#11](https://github.com/LonelyHerbivore/halcon-mcp/issues/11) | [M12 独立复验与人工 Golden 门禁](10-m12-independent-gate.md) | #2、#3、#4、#6、#7、#9、#10 |
| 11 | [#12](https://github.com/LonelyHerbivore/halcon-mcp/issues/12) | [M13 知识查询精简与来源核验](11-m13-knowledge-efficiency.md) | #11 |
| 12 | [#13](https://github.com/LonelyHerbivore/halcon-mcp/issues/13) | [M14 会话采集与导出就绪](12-m14-session-readiness.md) | #12 |
| 13 | [#14](https://github.com/LonelyHerbivore/halcon-mcp/issues/14) | [全新 Claude Code 硬币开发验收](13-fresh-claude-acceptance.md) | #13 |
| 14 | [#15](https://github.com/LonelyHerbivore/halcon-mcp/issues/15) | [完整会话分析与交付汇总](14-session-analysis.md) | #14 |

## 核验与恢复

- [批准清单](manifest.json)：依赖采用上表的本地顺序号，14 条直接边，均指向较早票据。
- [发布凭据](publication-receipts.json)：实际 Issue 编号、REST ID、URL、创建时间及已设置关系。
- [核验记录](verification.json)：从 GitHub 回读正文、OPEN 状态、标签、14 个子任务及全部 14 条阻塞边；记录带时区时间和源码基线。
- [发布前父规格快照](parent-before.json)：供核对父规格正文、标题、状态及评论数。

父规格正文按 LF 换行并移除末尾空白后的 SHA-256 为 `8a7478426fd5550ea54ca18b90fd2e6b2855e1bf80af54a57635df60146b7a27`。发布后正文、标题、OPEN 状态及评论数保持原样。

恢复时先读用户最新安排、父规格和目标票据，再核对原生阻塞关系。产品实现沿用新的 A 开发、结算后新的 B 独立真实 HALCON 验收；失败返回修复，B 保持产品源码只读。中文报告、本地提交、原始输入只读、Knowledge 七工具兼容及 stdout 纯协议要求继续适用。

当前仅做文档及 GitHub 票据核验，真实 HALCON 测试按后续实施票据运行。
