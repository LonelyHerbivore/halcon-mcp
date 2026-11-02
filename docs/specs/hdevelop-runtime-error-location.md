# HALCON Runtime MCP：HDevelop 错误定位增强（to-spec）

- 状态：Ready for Agent（仅规格，未开始开发）
- 日期：2026-11-02
- GitHub 规格工单：#37（ready-for-agent）
- 背景：#35/#36 硬币检测盲测与安装版 HDevEngine 最小复现
- 关联：M9 错误位置契约、ADR-0001、ADR-0008（后续轻量实验工作台）

## Problem Statement

HALCON HDevEngine 可能只报告「invalid program lines: 44, 42, 45, 43」。当前 Runtime 的正则只支持单数「invalid program line」，因此无法完整映射多条报错；单行映射也可能将多个 Procedure 的 body 节点混合计数。Agent 难以区分 Procedure body 节点序号、XML 物理行号与真实错误语句。

#36 硬币检测实际发生该问题，Agent 误判 dev_set_color / dev_set_line_width 在 HALCON 24.11 不可用；官方知识库和独立 HDevEngine 验证均证明算子正常。实际有问题的语句包括 for、area_center(Index,...)、disp_message、endfor。错误定位不准确造成无效重试和最终脚本失败。

## Solution

在现有 validate_hdevelop 与 run_hdevelop 的失败结果中，保留全部原有 failure 字段，新增 failure.errors[]，逐条列出 HALCON 报出的 body_line、Procedure、对应 XML physical_line、原 HDevelop statement、解析状态与未定位原因。正确处理多行语法错误与多 Procedure；无法准确映射时返回 unresolved，不猜测错误算子。使用当前解析器、Worker 及 Runtime MCP 入口，不新增工具，不重复执行 HDevelop。

## User Stories

1. As an Agent, I want the erroneous HDevelop statement, so that I can edit the correct source.
2. As an Agent, I want all HALCON-reported invalid lines, so that multiple errors are not hidden.
3. As an Agent, I want body_line and physical_line separately, so that I do not mistake one for the other.
4. As an Agent, I want the Procedure identity when certain, so that I can locate the correct body.
5. As an Agent, I want XML comments and for/if/endfor nodes counted, so that control structures map correctly.
6. As an Agent, I want XML entities decoded in statements, so that the text matches valid HDevelop syntax.
7. As an Agent, I want the executed-copy origin known, so that constants rewriting does not confuse file locations.
8. As an Agent, I want an explicit unresolved reason, so that ambiguous locations do not trigger unrelated edits.
9. As an Agent, I want raw error messages retained, so that I can consult HALCON guidance.
10. As an Agent, I want only HALCON-evidenced operator names, so that nearby dev_* calls are not falsely blamed.
11. As an Agent, I want the same diagnostics from validation and execution, so that both workflows are predictable.
12. As an MCP client author, I want legacy scalar failure fields kept, so that existing clients work.
13. As an MCP client author, I want successful/no-observe responses unchanged, so that ordinary usage is unaffected.
14. As a Runtime maintainer, I want bounded diagnostic payloads, so that Agent context use stays reasonable.
15. As a Runtime maintainer, I want unknown or malformed XML to degrade gracefully, so that original errors survive.
16. As a Runtime maintainer, I want synthetic parser tests without HALCON, so that CI remains fast.
17. As a Runtime maintainer, I want real Runtime MCP regression tests, so that actual HDevEngine errors map correctly.
18. As a Runtime maintainer, I want Worker lifetime/observe untouched, so that runtime behavior stays stable.
19. As a workbench implementer, I want reusable location mapping, so that future temporary Procedures can use it.

## Implementation Decisions

1. **保持接口：** 仅增强 Runtime 错误规范化和位置映射，现有 MCP 工具名称、参数、成功返回、旧 failure.kind/message/detail/error_code/operator/procedure/body_line/physical_line/statement 全部兼容。
2. **支持多行：** 同时识别 HDevEngine 单数和复数语法错误，按原消息顺序提取所有位置，去重、限制数组长度并披露截断，保留原始错误消息。普通具名 Procedure 的单行运行错误继续支持。
3. **新增 errors：** failure.errors[] 每项包含 body_line、body_line_scheme、procedure（可确定时）、physical_line、statement、resolved 和可选 note/reason。旧 scalar 字段保持既有语义，仅在可靠时映射主错误；禁止猜测无法确认的位置。
4. **Procedure 独立编号：** body_line 是有关 Procedure 的 body 直接子节点序号（从 1 开始，包含 <c> 注释），physical_line 是实际 HDevelop XML 的物理行。不同 Procedure 各自映射，不能将它们拼接成一个索引。Procedure 身份不明且不能唯一定位时返回 unresolved。
5. **显示源文件归属：** 如果执行采用 constants 改写后的隔离副本，错误行位置首先对应实际送入 HDevEngine 的文件；只有原件与副本位置映射经验证一致，才声称原始文件 physical_line 相同。保持用户原件 SHA 和不变性。
6. **正确归因：** for/if/endfor、注释、XML 转义按节点映射；HDevEngine 报错附近存在 dev_set_color 等合法算子不能作为“不支持算子”的证据。只有 HALCON 明确给出 operator 时才归因具体算子。
7. **稳健和限额：** XML 解析失败、错误格式未知、位置超界或 Procedure 模糊时，保留现有分类及原始 message，附 unresolved 状态；单条语句和错误列表长度受限，返回 JSON 安全。
8. **复用现有代码：** 使用已有错误解析、XML body 节点映射、Worker 错误包装层。无需新增知识库字段、新依赖、新 MCP 工具及安装器流程。
9. **执行不变：** 继续沿用 Worker 生命周期、超时/取消、对象引用、参数化隔离、observe 单次执行、stdout 纯 MCP 协议。诊断不得再次运行脚本。
10. **支持未来扩展：** 把解析与映射整理为可复用帮助函数，以便 ADR-0008 的临时 Procedure 后续接入；该工作台本次不实现。

## Testing Decisions

**主要验收缝隙：真实 MCP 客户端 → validate_hdevelop / run_hdevelop。** 优先覆盖用户可观察的错误回执；纯解析角落案例再以轻量单测验证，复用既有 Runtime 回归机制。

1. **历史回归（必须）：** 将 #36 失败的硬币 .hdev 转换为可移植测试夹具。真实 HALCON 返回四个 body 节点时，正确指向 for、area_center(Index, ...)、disp_message、endfor；明确排除将 dev_set_color 和 dev_set_line_width 错误归因。以实际 XML 及 HALCON 消息校验，不预设错误的物理行号。
2. **单行/多行：** 单个错误、多个错误、顺序变化、重复行号、过长错误均给出完整或明确截断的准确结果。
3. **多 Procedure：** 不同 Procedure 相同 body_line 时，分别找到本 Procedure；身份缺失或模糊时明确 unresolved。
4. **语法结构：** 含注释、嵌套 for/if、XML < 与 & 转义的输入可正确关联物理行、解析后的语句。
5. **改写副本：** constants 在隔离 XML 副本中执行后，来源和行号正确；原始文件 SHA 保持不变。
6. **未知错误：** XML 不合法、找不到位置、HALCON 不认识的格式不会覆盖原始 failure，也不会让 Worker 新增异常。
7. **兼容性：** 已有文件路径/算子参数错误、旧 failure 字段、成功脚本、observe 省略与开启、超时/取消等回归保持通过。
8. **真实 HALCON：** HALCON 24.11 的 Runtime MCP stdio 实测错误位置，stdout 协议不受诊断日志污染；无需 HALCON 的解析单测可以在 CI 常规运行。

## Out of Scope

轻量 HDevelop 实验台、临时 Procedure 工作会话及跨步对象复用；自动修改 HDevelop 代码；算法或 Golden 精度优化；新增 MCP 工具；Knowledge MCP 改造；多 Worker 并发或进程隔离改造；无法预见的所有 HALCON 错误格式（使用可靠退化即可）。

## Further Notes

现有 Runtime 已有单行解析、body→物理行映射和 Worker 错误封装，只需增强现有缝隙。M9 已规定 body_line 为 Procedure body 直接子节点序号（含注释），physical_line 为 XML 物理行，必须沿用。#36 原始错误日志可作为真实证据，CI 测试夹具不应固定本机绝对路径。主验收入口沿用项目已认可的 Runtime/observe 真 MCP 测试方式。本规格无关键未决架构选择；规格发布不意味着启动实现，须另行派发和独立 Reviewer 验收后再合入 main。
