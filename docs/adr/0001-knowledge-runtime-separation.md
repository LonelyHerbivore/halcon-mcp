# ADR-0001: Knowledge MCP 与 Runtime MCP 分离

- 状态：Accepted，归档已有冻结决策。
- 原决策日期：2026-10-24；本次整理日期：2026-10-24。
- 决策来源：`docs/decisions.md` 的 M7、M9、M10 决策；`AGENTS.md`。
- 关联契约：`docs/mcp-interface.md`、`docs/runtime-mcp-interface.md`。

## 背景

Knowledge MCP 为 HALCON 24.11 官方知识查询建立只读接口。M7-M12 在此基础上逐步增加程序生成、真实执行、对象观察与参数实验。用户可以按需选择执行能力，既有知识客户端继续使用原接口。

## 决策

1. Knowledge MCP 继续由 `halcon-mcp serve` 启动，保留七工具、只读官方资源及 stdout 纯协议。
2. Runtime MCP 由 `halcon-mcp runtime serve` 单独启动，用户显式启用；HALCON 执行发生在独立 Worker 子进程。
3. 实现使用 Python 与官方匹配版本绑定；Runtime 环境与知识服务依赖管理分离，原始对象引用绑定 Worker 生命周期。
4. 用户程序参数改写使用隔离副本，原始脚本与图像保持只读；运行有路径约束、超时和进程树回收。
5. 客户端接入保持手动；发行包中的 MVTec 内容继续受既有许可和产物审计要求约束。

## 影响

- 知识服务和 Runtime 分别维护协议兼容与启动条件。
- 对象保真、显示映射、参数实验和算法精度各自提供对应证据。
- 超时、取消、重启及引用失效通过结构化状态披露。
- 强隔离及 Windows 多用户/SID/ACL 自动化验证沿用现有范围决策。

## 取舍

合并服务可减少启动入口；分离服务保留显式执行授权及旧知识客户端兼容性，因此采用现有双服务架构。

## 当前复盘

本 ADR 记录既有架构。本轮 grill 已完成，下一交付目标、Golden 审核规则及实验通用性已记录于后续 ADR；规格输入和待决项见 `docs/project-review-2026-10-24.md` §8。
