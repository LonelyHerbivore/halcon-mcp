# AGENTS.md — HALCON Knowledge MCP

本文件是 D:\Halcon MCP 项目的 AI 开发强制约束。开发前先阅读 README.md、docs/decisions.md 以及与任务相关的 docs 文档。

## 项目目标
构建面向其他 HALCON 开发者的 **独立、本地、通用** HALCON Knowledge MCP v1：为 Agent 按需提供 HALCON 24.11 官方算子签名（仅 HDevelop）、官方 HDevelop 示例和官方技术指南/链接。MCP 通过 stdio 通信，Python 实现，Windows Setup.exe 发布。

## 已冻结决策（不可擅自改动）
- v1 **仅支持 HALCON 24.11.x + HDevelop**，不提供 C#、Python、C++ 算子签名。
- 仅索引 MVTec 官方算子、官方范例、官方技术指南；不扫描用户自有项目、不纳入第三方教程。
- 本地优先，官方在线链接按需补充；不使用 Embedding / 向量数据库。SQLite FTS5 及结构化索引即可。
- MCP 提供明确的工具描述、Server Instructions，以及可通过 Tool 读取的 AI 使用指南；不得仅依赖客户端转发 MCP Resources 或 Prompts。
- 不做 HALCON 程序执行、调试、图像推理、代码修改等功能（v1 范围外）。
- stdio 通信；严禁日志/安装输出污染标准输出（stdout 仅 MCP 协议消息，日志走 stderr/受控文件）。
- 发行 Windows Setup.exe，使用本机 F:\Inno Setup 6\ISCC.exe（构建器可配置，不写死在公开产物内）。
- 安装时发现 HALCON 版本、官方资源位置，缺失时询问用户指定；用户自行选择安装根目录。
- 所有文件都在**同一安装根目录的子目录**中；所有 Windows 用户共用程序和**只读**官方知识索引，管理员才可更新；用户运行数据独立隔离。
- 绝不自动检测、注册或修改 Codex / Claude Code / WebCodex 配置；README/终端仅提供手动接入示例。
- 程序安装包不得夹带 MVTec 商业组件、受限官方文档或授权数据。用户本机合法安装资料仅建立符合授权的索引；版权边界见 docs/knowledge-sources.md。

## 本机开发范围
- 唯一默认项目根目录：D:\Halcon MCP；源码、脚本、测试产物、构建、日志统一使用该目录下的子目录。
- HALCON 24.11 本机参考实例：F:\Halcon24\MVTec\HALCON-24.11-Progress-Steady；只能作为开发机检查结果，不能写死为其他用户的安装位置。
- 不向 C 盘放任何项目文件、缓存、测试结果；无关目录只读，禁止修改用户现有 HALCON 安装内容。
- 未经用户明确要求，不运行 Setup、不安装软件、不更改系统环境变量/ACL、不注册 Agent 客户端。
- 优先使用 Git Bash / POSIX Bash，避免将 PowerShell 当作默认后台。

## 工程实现原则
1. 分离 cli、mcp server、discover、index、reader、packaging；主程序与安装器不得紧耦合。
2. 源目录只读；索引增量更新、可恢复且幂等。工具输出带官方来源路径/URL、版本和截断信息。
3. 精确算子名称查询高于模糊匹配；不得凭检索结果推断 HALCON 签名。
4. 文件查询需限制在确认的官方资源根目录；拒绝路径穿越、符号链接逃逸；限制查询大小、页数、超时。
5. 本地索引含版本信息；不混入不兼容的新版本内容；网页链接可能不可访问，退化成离线查询。
6. 对同一安装根目录设置严格 Windows ACL：程序/数据库不允许普通用户修改；每用户数据目录必须隔离。对权限模型作真实验证，不能仅靠 Python 路径检查。
7. 管理员索引更新不能影响现有读取者：优先离线构建新索引、校验后受控原子切换。锁定失败必须明确报告，不能损坏数据库。
8. Python 依赖版本锁定、格式化/静态检查、单元与集成测试、安装/卸载/升级回归测试。
9. 任何实现不得扩大用户确认的 v1 功能范围；有架构冲突时先指出风险并记录文档，再选择保守方案。

## 开发步骤与交付
- 实施顺序：环境发现 -> 官方资源扫描 -> 索引/查询 -> MCP Tools & Instructions -> 权限/并发 -> Setup -> 端到端验收。
- 每次修改应明确改动文件路径、验证结果、已知风险；不要声称未运行的测试已通过。
- 接口行为与验收见 docs/mcp-interface.md、docs/acceptance.md；安装行为见 docs/installer-security.md。
